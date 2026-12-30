#!/usr/bin/python3
"""One private day per disk. This file also runs alone on the recovery machine."""
import argparse
from contextlib import closing, contextmanager, nullcontext
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time

# Only the last finished database, never the working file or its journals.
SOURCES = {
    "data/backups": "daily records without device logins",
    "data/uploads": "chat files",
    "data/wallpapers": "owner pictures",
    "data/client": "installers",
    "data/films": "drawn animations",
    "config": "settings",
    "private": "local rules and names",
    ".work/seats": "seat state and holds",
    ".work/opus-handoff": "handover",
    ".work/keys": "signing keys",
    "units": "user services and overrides",
    "hub.bundle": "all Git refs and their history",
    "second_copy.py": "restore without a checkout",
}
DAILY = re.compile(r"hub-(\d{4}-\d\d-\d\d)\.sqlite3")
LIST = "manifest.json"


class Stop(Exception):
    """Only safe messages may reach the log."""


def require(ok, reason):
    if not ok:
        raise Stop(reason)


def configured(root, settings):
    if "copy_folder" in settings:
        folder = settings["copy_folder"]
        return str(Path(folder)) if isinstance(folder, str) and folder else folder
    # The original installation has its own unit and no setting.
    slug = settings.get("slug", "agents")
    unit = root/"config/systemd"/(slug+"-copy.service")
    if unit.is_file():
        for line in unit.read_text().splitlines():
            if line.startswith("ExecStart="):
                return line.split()[-1]


def drives(node):
    """Follow partitions and stacked Linux block devices to their disks."""
    node = node.resolve(strict=True)
    if (node/"partition").exists():
        node = node.parent
    children = list((node/"slaves").iterdir())
    if children:
        return set().union(*(drives(child) for child in children))
    return {node} if (node/"device").exists() else set()


def mounted(root, disk):
    try:
        def physical(path):
            dev = path.stat().st_dev
            return drives(Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}"))
        target = physical(disk)
        return bool(target and any(p.is_mount() for p in (disk, *disk.parents) if p != Path("/"))
                    and all((source := physical(p)) and target.isdisjoint(source) for p in (root, root/"data")))
    except OSError:
        return False


def private_parent(folder):
    info = folder.stat()
    return info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022


def destination(root, disk, check_mount):
    require(disk.is_absolute() and disk.resolve() == disk and root not in disk.parents
            and disk.is_dir() and check_mount(root, disk), "Need another mounted disk")
    info = disk.stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700
            and private_parent(disk.parent), "Need own private folder and safe parent")
    room(disk)
    try:
        with tempfile.TemporaryDirectory(dir=disk) as tmp:
            path = Path(tmp)/"probe"
            path.touch(mode=0o600)
            require(stat.S_IMODE(path.stat().st_mode) == 0o600, "Need private file permissions")
            os.link(path, path.with_name("link"))
            sync(Path(tmp))
    except OSError:
        raise Stop("Need a writable disk with private files, hard links and folder sync") from None


def room(path, extra=0):
    total, _, free = shutil.disk_usage(path)
    require(free-extra >= max(20_000_000_000, total/20), "Low disk space")


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, data):
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with f:
            f.write(json.dumps(data, sort_keys=True).encode())
        sync(f.name)
        os.replace(f.name, path)
    except BaseException:
        Path(f.name).unlink(missing_ok=True)
        raise
    sync(path.parent)


@contextmanager
def reader(path):
    # A parent can be swapped after the walk. Pin each component before opening the next. O_PATH: a service may pass
    # through a folder, "/" for one, that it may not list.
    parent = os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for part in path.absolute().parent.parts[1:]:
            child = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as f:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "Expected a plain file")
        yield f
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)


def stream(src, dest=None, *, pipe=False):
    digest, size = hashlib.sha256(), 0
    with dest.open("xb") if dest else nullcontext() as out:
        if out:
            os.fchmod(out.fileno(), 0o600)
        while True:
            start = time.monotonic()
            block = src.read(1024*1024)
            if not block:
                break
            digest.update(block)
            if out:
                if pipe:
                    room(dest.parent, len(block))
                out.write(block)
            if not pipe:
                os.posix_fadvise(src.fileno(), size, len(block), os.POSIX_FADV_DONTNEED)
            size += len(block)
            time.sleep(max(0, len(block)/100_000_000-(time.monotonic()-start)))
        if out:
            out.flush()
            os.fsync(out.fileno())
            os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return [size, digest.hexdigest()]


def measure(path):
    with reader(path) as f:
        return stream(f)


def stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def transfer(src, dest, old=None, reserve=True):
    for _ in range(2):
        try:
            with reader(src) as f:
                before = stamp(os.fstat(f.fileno()))
                # A damaged record is no reason to depend on yesterday's inode.
                link = (old and isinstance(old[1], list) and len(old[1]) == 2
                        and old[1][0] == before[2] and stream(f) == old[1])
                if link:
                    os.link(old[0], dest, follow_symlinks=False)
                    record = old[1]
                else:
                    if reserve:
                        room(dest.parent, before[2])
                    f.seek(0)
                    record = stream(f, dest)
                if before == stamp(src.lstat()) == stamp(os.fstat(f.fileno())) and record[0] == before[2]:
                    return record
        except FileNotFoundError:
            pass
        dest.unlink(missing_ok=True)
    name = "private file "+hashlib.sha256(os.fsencode(src)).hexdigest()[:12]
    if src.parent.name in ("uploads", "wallpapers") and src.parent.parent.name == "data":
        name = ascii(src.name)[1:-1]
    raise Stop("Changed twice: "+name[:100])


def walk(folder, allowed=None):
    for p in folder.iterdir():
        if allowed and not allowed(p.name):
            continue
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            yield from walk(p)
        elif stat.S_ISREG(mode):
            yield p


def sources(root, units):
    # The installed Hub and the public edition use different unit prefixes.
    require((root/"config/systemd").resolve() == root/"config/systemd", "Linked unit folder")
    try:
        with reader(root/"config/hub.json") as settings:
            prefix = json.load(settings).get("slug", "agents")
    except FileNotFoundError:
        prefix = "agents"
    require(isinstance(prefix, str) and re.fullmatch(r"[a-z][a-z0-9]{0,15}", prefix), "Invalid unit prefix")
    unit = re.compile(rf"(?:{prefix}-[\w@.-]+|(?:codex|claude)-{prefix}-hub|tmux-spawn-)\.(?:service|timer|scope)(?:\.d)?")
    for key in SOURCES:
        if key == "hub.bundle":
            continue
        if key == "second_copy.py":
            yield key, Path(__file__)
            continue
        folder = units if key == "units" else root/key
        require(folder.resolve() == folder, "Linked source folder")
        if key == "data/backups":
            # Store.backup names files by local day and keeps future days after a clock correction.
            today = date.today()
            files = [p for p in folder.iterdir() if (match := DAILY.fullmatch(p.name))
                     and stat.S_ISREG(p.lstat().st_mode) and date.fromisoformat(match[1]) <= today]
            require(files, "No daily database")
            latest = max(files)
            # A stalled daily job must not age out good days with the same old records.
            require((today-date.fromisoformat(DAILY.fullmatch(latest.name)[1])).days <= 2, "Daily database is stale")
            journals = [str(latest)+end for end in ("-wal", "-journal")]
            require(not any(map(os.path.lexists, journals)), "Daily database has a journal")
            yield key+"/"+latest.name, latest
            require(not any(map(os.path.lexists, journals)), "Daily database has a journal")
        elif folder.exists() or key == "config":
            for p in walk(folder, unit.fullmatch if key == "units" else None):
                yield key+"/"+str(p.relative_to(folder)), p


GIT = ["git", "--no-optional-locks", "-c", "pack.threads=1", "-c", "pack.windowMemory=64m"]


def bundle(root, dest):
    with subprocess.Popen([*GIT, "bundle", "create", "-", "--all"], cwd=root,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        with proc.stdout:
            record = stream(proc.stdout, dest, pipe=True)
        require(proc.wait() == 0, "Git bundle failed")
        return record


def inventory(folder):
    result = {}
    for p in folder.rglob("*"):
        mode = p.lstat().st_mode
        require(stat.S_ISDIR(mode) or stat.S_ISREG(mode), "Unexpected link or special file")
        if stat.S_ISREG(mode) and p != folder/LIST:
            result[str(p.relative_to(folder))] = p
    return result


def manifest(folder, day=None):
    with reader(folder/LIST) as f:
        data = json.load(f)
    require(isinstance(data, dict) and isinstance(data.get("files"), dict), "Invalid manifest")
    require(data["day"] == (day or folder.name) and data["format"] == "hub-copy-1", "Unknown day")
    return data


# Table, column, and the independent checksum on old originals, when present.
PICTURE_COLUMNS = (
    ("report_pictures", "data", "sha256"), ("report_pictures", "preview", None),
    ("ask_pictures", "data", "sha256"), ("ask_pictures", "preview", None),
    ("seat_files", "data", None),
)


def picture_keys(db):
    """Shared by the daily job and this standalone restore. Never treat old BLOBs as names."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    keys = set()
    for table, column, checksum in PICTURE_COLUMNS:
        if table not in tables:
            continue
        for key, digest in db.execute(f"SELECT {column},{checksum or column} FROM {table} "
                                      f"WHERE typeof({column}) NOT IN ('blob','null')"):
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or key != digest:
                raise sqlite3.DatabaseError("Bad picture reference")
            keys.add(key)
    return keys


def check_files(db, files):
    for key in picture_keys(db):
        record = files.get("data/objects/"+key)
        require(record and record[1] == key, "Missing or changed picture")
    # Older databases predate these tables. Unsent uploads can expire after the daily snapshot.
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "uploads" in tables:
        for ident, name, size, digest in db.execute("SELECT id,name,size,sha256 FROM uploads WHERE message IS NOT NULL"):
            require(files.get(f"data/uploads/{ident}/{name}") == [size, digest], "Missing or changed attachment")
    if "wallpapers" in tables:
        for ident, shape, size in db.execute("SELECT id,shape,size FROM wallpapers"):
            base = f"data/wallpapers/{ident}-{shape}"
            large = files.get(base+".webp")
            small = files.get(base+"-small.webp")
            require(large and small and large[0] and small[0] and large[0]+small[0] == size,
                    "Missing or changed wallpaper")


def verify(folder, files, linked=None, *, git=GIT, env=None):
    actual = inventory(folder)
    require(actual.keys() == files.keys() and {"hub.bundle", "second_copy.py"} <= actual.keys(), "File list mismatch")
    for name, path in actual.items():
        record = measure(path)
        if record != files[name] and linked and name in linked:
            # A bad old inode must not block every future day. Replace only our staging link.
            path.unlink()
            require(transfer(linked[name], path) == files[name], "Source changed during verification")
            record = measure(path)
        require(record == files[name], "File check failed")
    daily = [p for p in actual.values() if p.parent == folder/"data/backups" and DAILY.fullmatch(p.name)]
    require(len(daily) == 1, "Missing daily database")
    try:
        with closing(sqlite3.connect(daily[0].as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            db.execute("SELECT 1 FROM seat_messages LIMIT 1")
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                    and not db.execute("PRAGMA foreign_key_check").fetchone()
                    and not db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('devices','device_code','device_home','project_access')").fetchone(),
                    "Bad daily database")
            check_files(db, files)
    except sqlite3.Error:
        raise Stop("Bad daily database") from None
    with tempfile.TemporaryDirectory(dir=folder.parent) as repo:
        # Verify alone reads the header. Unpack into this disposable repo to check the pack too.
        for args in (["init", "--bare", "-q"], ["bundle", "verify", folder/"hub.bundle"],
                     ["bundle", "unbundle", folder/"hub.bundle"]):
            require(subprocess.run([*git, *args], cwd=repo, env=env, capture_output=True).returncode == 0, "Invalid Git bundle")


def days(disk):
    found = {}
    for p in disk.iterdir():
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", p.name) or not stat.S_ISDIR(p.lstat().st_mode):
            continue
        try:
            data = manifest(p)
            if data["inode"] == p.stat().st_ino:
                found[date.fromisoformat(p.name)] = p
        except (Stop, OSError, ValueError, TypeError, KeyError):
            continue
    return found


def publish(root, disk, units, day, previous):
    old = manifest(previous)["files"] if previous else {}
    final = disk/day.isoformat()
    require(not os.path.lexists(final), "Day already exists")
    with tempfile.TemporaryDirectory(dir=disk, prefix=".partial-") as tmp:
        stage = Path(tmp)/final.name
        stage.mkdir(mode=0o700)
        files, linked = {}, {}

        def add(name, src):
            dest = stage/name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            prior = None
            if name in old and name.startswith(("data/objects/", "data/uploads/", "data/client/", "data/films/", "data/wallpapers/")):
                path = previous/name
                if path.resolve() == path and path.is_file():
                    prior = path, old[name]
            files[name] = transfer(src, dest, prior)
            if prior and dest.stat().st_nlink > 1:
                linked[name] = src
            return dest

        for name, src in sources(root, units):
            dest = add(name, src)
            if name.startswith("data/backups/"):
                # Only the files named by this finished day. No stray files or later messages.
                with closing(sqlite3.connect(dest.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
                    for key in picture_keys(db):
                        add("data/objects/"+key, src.parent/"objects"/key)
        files["hub.bundle"] = bundle(root, stage/"hub.bundle")
        data = dict(format="hub-copy-1", day=stage.name, inode=stage.stat().st_ino, files=files)
        save(stage/LIST, data)
        require(manifest(stage) == data, "Manifest mismatch")
        verify(stage, files, linked)
        room(disk)
        for path in reversed(list(stage.rglob("*"))):
            if path.is_dir():
                sync(path)
        sync(stage)
        stage.rename(final)
        sync(disk)
    return final


@contextmanager
def directory_lock(disk):
    fd = os.open(disk, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def keep(dates):
    """Newest day in each of the last distinct weeks and months, plus recent days."""
    newest = sorted(dates, reverse=True)
    retained = set(newest[:14])
    for count, bucket in ((8, lambda d: d.isocalendar()[:2]), (12, lambda d: (d.year, d.month))):
        seen = set()
        for day in newest:
            if bucket(day) not in seen:
                retained.add(day)
                seen.add(bucket(day))
                if len(seen) == count:
                    break
    return retained


def prune(disk, current):
    # A wrong clock can leave a future copy. Keep it outside the retention count.
    known = {day: path for day, path in days(disk).items() if day <= current}
    for day in known.keys()-keep(known)-{current}:
        folder = known[day]
        # A copied manifest, an extra file or a changed tree is not ours to remove.
        try:
            data = manifest(folder)
            paths = inventory(folder)
            if paths.keys() != data["files"].keys() or data["inode"] != folder.stat().st_ino:
                continue
            if any(measure(p) != data["files"][key] for key, p in paths.items()):
                continue
        except (Stop, OSError, ValueError, KeyError, TypeError):
            continue
        parents = {q for p in paths.values() for q in p.parents if folder in q.parents}
        if any(p.is_dir() and p not in parents for p in folder.rglob("*")):
            continue
        # Withdraw an expired day before removing any of its listed files.
        expired = disk/(".expired-"+folder.name)
        if os.path.lexists(expired):
            continue
        folder.rename(expired)
        sync(disk)
        for name in paths:
            (expired/name).unlink()
        (expired/LIST).unlink()
        for p in sorted(parents, reverse=True):
            (expired/p.relative_to(folder)).rmdir()
        expired.rmdir()
    sync(disk)


def backup(root, disk, units, day, mounted=mounted):
    require((root/"data").resolve() == root/"data", "Linked data folder")
    status = root/"data/second-copy.json"
    try:
        with reader(status) as f:
            result = json.load(f)
        result = {key: int(result[key]) for key in ("good", "bytes", "days")}
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        result = dict(good=0, bytes=0, days=0)
    try:
        destination(root, disk, mounted)
        with directory_lock(disk) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            known = days(disk)
            if day in known:
                final = known[day]
                verify(final, manifest(final)["files"])
            else:
                final = publish(root, disk, units, day, known.get(max(known, default=None)))
            prune(disk, day)
            # A second run on one day only checks the copy again. Its age stays that of the copy.
            made = int((final/"manifest.json").stat().st_mtime)
            result = dict(good=made, bytes=sum(r[0] for r in manifest(final)["files"].values()),
                          days=len(days(disk)), error="")
            save(status, dict(result, at=int(time.time())))
            return final
    except BlockingIOError:
        raise
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Stop) else type(exc).__name__
        save(status, dict(result, at=int(time.time()), error=reason))
        raise Stop(reason) from None


def restore(disk, day, into):
    require(re.fullmatch(r"\d{4}-\d\d-\d\d", day) and date.fromisoformat(day).isoformat() == day, "Use YYYY-MM-DD")
    folder = disk/day
    require(folder.resolve() == folder and into.resolve() == into and disk not in into.parents
            and into != disk and (not into.exists() or into.is_dir() and not any(into.iterdir())),
            "Choose an empty folder outside the copy disk folder")
    data = manifest(folder)
    files = data["files"]
    actual = inventory(folder)
    require(actual.keys() == files.keys(), "Incomplete day")
    with tempfile.TemporaryDirectory(dir=into.parent) as tmp:
        stage = Path(tmp)/day
        stage.mkdir(mode=0o700)
        for name, src in actual.items():
            dest = stage/name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            require(transfer(src, dest, reserve=False) == files[name], "Damaged file")
        save(stage/LIST, data)
        verify(stage, files)
        stage.rename(into)
        sync(into.parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--restore", nargs=2, metavar=("DAY", "INTO"))
    args = parser.parse_args()
    os.umask(0o077)
    os.nice(10)
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    subprocess.run(["ionice", "-c3", "-p", str(os.getpid())], check=True)
    disk = args.target.absolute()
    if args.restore:
        day, into = args.restore
        restore(disk, day, Path(into).absolute())
        print("Checked. Follow the recovery guide in the README to clone hub.bundle and install the daily database. Keep workers off.")
    else:
        root = Path(__file__).resolve().parents[1]
        with reader(root/"config/hub.json") as f:
            if configured(root, json.load(f)) != str(disk):
                return
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
        require(config.is_absolute(), "Expected an absolute settings folder")
        backup(root, disk, config/"systemd/user", datetime.now(timezone.utc).date())


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        raise SystemExit("Another copy is running")
    except Exception as exc:
        raise SystemExit(str(exc) if isinstance(exc, Stop) else type(exc).__name__)
