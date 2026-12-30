"""Daily encrypted backup. Run from the Hub root with python3 -B -m ops.cloud_copy."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
import zlib

from hub import cloud
from hub.cloud import ROOT, Stop
from hub.store import disk_full
from ops import second_copy as second


def second_disk():
    """The folder of the second copy, as the settings name it. Without one a folder that is not there, and so nothing starts."""
    try:
        folder = second.configured(ROOT, json.loads((ROOT/"config/hub.json").read_text()))
    except (OSError, ValueError, AttributeError):
        folder = None
    return Path(folder) if folder and isinstance(folder, str) else ROOT/"no-second-disk"


DISK = second_disk()
REPO = DISK.with_name(cloud.SLUG+"-cloud")
BIN = ROOT/".work/cloud/bin/restic"
MAX = 25_000_000_000
DAY = 5_000_000_000
STAGING = ".cloud-"
CHUNK = 8*1024*1024


def stamp(path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(item.st_mode):
        raise Stop("source")
    return second.stamp(item)


PRIVATE = (".env", "*.env", "*login*.txt", "*.pem", "*.key", "*.p12", "*.pass",
           "id_*", "credentials*", "auth.json", "accounts.json", "cookies*")


def private_name(name):
    lower = name.lower()
    return any(fnmatchcase(lower, pattern) for pattern in PRIVATE)


# No inherited repository, credentials, user config, hooks or lazy network fetches.
GIT = [*second.GIT, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
       "-c", "pack.deltaCacheSize=32m", "-c", "index.threads=1"]
GIT_ENV = dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")


def check_trees(options, width):
    # Inspect every tree in the private bundle, including tags and repeated blobs
    # with different names. Never read blob contents into Python.
    with tempfile.TemporaryFile(dir=options["cwd"]) as trees:
        with subprocess.Popen([*GIT, "cat-file", "--batch-all-objects", "--batch-check=%(objecttype) %(objectname)"],
                              stdout=subprocess.PIPE, **options) as listing:
            for line in listing.stdout:
                if line.startswith(b"tree "):
                    trees.write(line[5:])
            if listing.wait():
                raise Stop("source")
        trees.seek(0)
        with subprocess.Popen([*GIT, "cat-file", "--batch"], stdin=trees, stdout=subprocess.PIPE, **options) as batch:
            stream = batch.stdout
            while header := stream.readline():
                _, kind, length = header.split()
                if kind != b"tree" or int(length) > 64*1024*1024:
                    raise Stop("source")
                tree = stream.read(int(length))
                pos = 0
                while pos < len(tree):
                    start = tree.index(b" ",pos)+1
                    end = tree.index(b"\0",start)
                    if private_name(os.fsdecode(tree[start:end])):
                        raise Stop("source")
                    pos = end+1+width
                if pos != len(tree) or stream.read(1) != b"\n":
                    raise Stop("source")
            if batch.wait():
                raise Stop("source")


def bundle(path, dest):
    def git(*args, output=subprocess.DEVNULL):
        result = subprocess.run([*GIT, *args], stdin=subprocess.DEVNULL, stdout=output, **options)
        if result.returncode:
            raise Stop("source")
        return result.stdout

    if not path.is_dir() or (path/".git").is_symlink():
        raise Stop("source")
    options = dict(cwd=path, env=GIT_ENV | {"GIT_CEILING_DIRECTORIES":str(path.parent)}, stderr=subprocess.DEVNULL)
    if git("rev-parse", "--is-shallow-repository",output=subprocess.PIPE).strip() != b"false":
        raise Stop("source")
    kind = git("rev-parse", "--show-object-format",output=subprocess.PIPE).strip().decode()
    if kind not in ("sha1","sha256"):
        raise Stop("source")
    git("bundle","create",dest,"--all")
    size = dest.stat().st_size
    if size > MAX:
        raise Stop("large")
    with tempfile.TemporaryDirectory(dir=dest.parent) as repo:
        options["cwd"] = repo
        git("init","--bare","--template=","--object-format="+kind)
        git("bundle","verify",dest)
        git("bundle","unbundle",dest)
        check_trees(options, 20 if kind=="sha1" else 32)
    return size


def newest(path, pattern, after, exclude):
    if not isinstance(pattern, str) or not pattern or "/" in pattern:
        raise Stop("source")
    choices = sorted(p for p in path.iterdir() if fnmatchcase(p.name, pattern)
                     and not private_name(p.name) and not any(fnmatchcase(p.name, g) for g in exclude)
                     and stat.S_ISDIR(p.lstat().st_mode))
    if after is not None and choices:
        marker = path/after
        if (Path(after).is_absolute() or ".." in Path(after).parts or marker.resolve() != marker
                or any(private_name(part) for part in Path(after).parts)):
            raise Stop("source")
        result = stamp(marker)
        if not result or result[3] <= choices[-1].lstat().st_mtime_ns:
            choices.pop()
    if not choices:
        raise Stop("source")
    return choices[-1]


class Changed(Exception):
    """The file was replaced, truncated or edited during this attempt."""


def copy_once(src, dest, room):
    before = stamp(src)
    if not before:
        raise Changed
    if before[2] > room:
        raise Stop("large")
    try:
        with second.reader(src) as reader, dest.open("xb") as writer:
            info = os.fstat(reader.fileno())
            if second.stamp(info) != before:
                raise Changed
            os.fchmod(writer.fileno(), 0o600 | (info.st_mode & 0o100))
            left = before[2]
            while left:
                block = reader.read(min(left, 1024*1024))
                if not block:
                    raise Changed
                writer.write(block)
                left -= len(block)
    except FileNotFoundError:
        raise Changed from None
    if stamp(src) != before:
        raise Changed
    os.utime(dest, ns=(before[3], before[3]))
    return before[2]


def database(path, dest, room):
    # SQLite can write a shared memory file even with mode=ro. Open only a private pair.
    wal = Path(str(path)+"-wal")
    journal = Path(str(path)+"-journal")
    before = stamp(path), stamp(wal)
    if stamp(journal):
        raise Stop("source")
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        db = Path(scratch)/"db"
        if copy_once(path, db, room) == 0:
            raise Stop("source")
        if before[1]:
            copy_once(wal, db.with_name("db-wal"), MAX)
        if before != (stamp(path), stamp(wal)) or stamp(journal):
            raise Changed
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(dest)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise Stop("source")
    return dest.stat().st_size


def selected(path, spec, trusted):
    omit, include = spec.get("exclude", []), spec.get("include")
    if not path.is_dir():
        yield path, Path()
        return
    base = newest(path, spec["newest"], spec.get("after"), omit) if "newest" in spec else path
    if base.resolve() != base:
        raise Stop("source")

    def fail(error):
        # Others work while this runs. A folder that was removed since its parent was listed holds nothing to keep.
        if not isinstance(error, FileNotFoundError) or not base.is_dir():
            raise Stop("source")

    for folder, dirs, files, fd in os.fwalk(base, onerror=fail):
        if len(Path(folder).relative_to(path).parts)+1 >= spec.get("depth", 1000):
            dirs.clear()  # Millions of files can lie below. Nobody walks through them for a few notes on top.
        for group in (dirs, files):
            for item in group.copy():
                child = Path(folder)/item
                rel = child.relative_to(path)
                if ((not trusted and private_name(item)) or any(fnmatchcase(item, g) or fnmatchcase(str(rel), g) for g in omit)):
                    group.remove(item)
                    continue
                if group is files and include is not None and not any(fnmatchcase(str(rel), g) for g in include):
                    continue
                try:
                    mode = os.stat(item, dir_fd=fd, follow_symlinks=False).st_mode
                except FileNotFoundError:
                    if group is dirs:
                        group.remove(item)
                        continue
                    mode = 0  # Count a vanished file like any other change.
                if stat.S_ISLNK(mode):
                    group.remove(item)
                elif group is files:
                    yield child, rel


def stage(out, sources, *, verified=None, rows=None, total=0):
    """Only the verified day supplied by the job can opt out of name filtering."""
    report = [] if rows is None else rows
    names = {"second"}
    inputs = [(dict(name="second", path=verified), True)] if verified else []
    for spec, trusted in inputs+[(item, False) for item in sources]:
        name, path = spec["name"], Path(spec["path"])
        dest = out/name
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name) or path.resolve() != path
                or path == Path("/") or (not trusted and name in names) or dest.exists()
                or any(p == path or path in p.parents or p in path.parents for p in (cloud.HOME, REPO, out))
                or set(spec)-{"name", "path", "exclude", "include", "sqlite", "git", "newest", "after", "depth"}
                or type(spec.get("depth", 1)) is not int or spec.get("depth", 1) < 1
                or any(not isinstance(spec.get(k, []), list) or not all(isinstance(v, str) for v in spec.get(k, []))
                       for k in ("include","exclude"))
                or any(type(spec.get(k, False)) is not bool for k in ("sqlite","git"))
                or ("after" in spec and "newest" not in spec)
                or (spec.get("git") and spec.get("sqlite"))):
            raise Stop("source")
        names.add(name)
        row = dict(name=name, files=0, bytes=0, skipped=0)
        report.append(row)
        if not trusted and any(private_name(part) for part in path.parts):
            continue
        special = spec.get("sqlite") or spec.get("git")
        if (special or not path.is_dir()) and (spec.get("exclude") or set(spec) & {"include", "newest", "after", "depth"}):
            raise Stop("source")
        entries = [(path,Path())] if special else selected(path, spec, trusted)
        for src, relative in entries:
            target = dest/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            for attempt in range(4):
                try:
                    if spec.get("git"):
                        size = bundle(src, target)
                    elif spec.get("sqlite"):
                        size = database(src, target, MAX-total)
                    else:
                        size = copy_once(src, target, MAX-total)
                except Changed:
                    target.unlink(missing_ok=True)
                    if attempt < 3:
                        time.sleep(0.1)
                        continue
                    if special or trusted or not relative.parts and not src.exists():
                        raise Stop("source") from None
                    row["skipped"] += 1
                    break
                total += size
                if total > MAX:
                    raise Stop("large")
                row["files"] += 1
                row["bytes"] += size
                break
    if rows is None:
        check_skips(report)
    return total


def check_skips(rows, record=False):
    missed = sum(r["skipped"] for r in rows)
    if record:
        since = (cloud.read("status").get("skipped_since") or int(time.time())) if missed else 0
        cloud.update(skipped=missed, skipped_since=since)
    if missed > 20 or missed*100 > missed+sum(r["files"] for r in rows):
        raise Stop("source")


def restic(*args, cwd=ROOT):
    command = [BIN, "-r", REPO, "--password-file", cloud.HOME/"key", "--no-cache", *args]
    if subprocess.run(command, cwd=cwd, env={"PATH":"/usr/bin:/bin", "GOMAXPROCS":"1"},
                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise Stop("restic")


def inventory():
    def fail(error):
        raise Stop("disk") from error
    result = {}
    for path in (folder/name for folder, _, files in REPO.walk(on_error=fail) for name in files):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise Stop("disk")
        name = path.relative_to(REPO).as_posix()
        if name.startswith("locks/"):
            continue
        if not re.fullmatch(r"config|(?:keys|index|snapshots|data/[0-9a-f]{2})/[0-9a-f]{64}", name):
            raise Stop("disk")
        with second.reader(path) as file:
            result[name] = [path.stat().st_size, hashlib.file_digest(file, "md5").hexdigest()]
    if "config" not in result or any(not any(n.startswith(d+"/") for n in result) for d in ("keys","snapshots","index","data")):
        raise Stop("restic")
    return result


@contextmanager
def staging():
    """A private folder on the second disk. A run that was killed could not remove its own, so the next one does."""
    for old in DISK.glob(STAGING+"*"):
        if old.is_dir() and not old.is_symlink():
            with second.directory_lock(old) as held:
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue  # A run that is still going on.
                shutil.rmtree(old)
    with tempfile.TemporaryDirectory(dir=DISK, prefix=STAGING) as folder, second.directory_lock(Path(folder)) as mine:
        fcntl.flock(mine, fcntl.LOCK_EX)
        yield Path(folder)


@contextmanager
def staged(config, listing=False):
    if DISK.resolve() != DISK or not second.mounted(ROOT, DISK) or REPO.resolve() != REPO:
        raise Stop("disk")
    with second.directory_lock(DISK) as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        today = utc().date()
        days = {day: path for day, path in second.days(DISK).items() if day <= today}
        if not days or (today-max(days)).days > 2:
            raise Stop("source")
        latest = days[max(days)]
        manifest = second.manifest(latest)
        with staging() as out:
            rows = []
            size = stage(out, [], verified=latest, rows=rows)
            # Only the private copy is read from here on. Let the next daily job take the disk.
            fcntl.flock(lock, fcntl.LOCK_UN)
            stage(out, config["sources"], rows=rows, total=size)
            # Check the bytes restic will read, including the list used for recovery.
            if second.manifest(out/"second", latest.name) != manifest:
                raise Stop("source")
            second.verify(out/"second", manifest["files"], git=GIT, env=GIT_ENV)
            if listing:
                print(json.dumps(rows))
            check_skips(rows, record=not listing)
            yield out


def backup(config):
    with staged(config) as out:
        cloud.private(REPO)
        if not any(REPO.iterdir()):
            if cloud.read("mirror"):
                raise Stop("disk")
            restic("init")
        restic("backup", ".", "--host", cloud.SLUG, cwd=out)
    # Written down first: a power cut during the prune must not leave files in Drive that nobody can explain.
    mirror = cloud.read("mirror")
    before = mirror["before"] = mirror.get("before", {}) | inventory()
    cloud.save("mirror", mirror)
    restic("forget", "--prune", "--group-by", "host", "--keep-daily", "14",
           "--keep-weekly", "8", "--keep-monthly", "12")
    after = inventory()
    del mirror["before"]
    dropped = mirror.setdefault("dropped", {})
    for name in before.keys()-after.keys():
        if name in mirror.get("owned", {}):
            dropped[name] = [mirror["owned"][name], *before[name]]
    cloud.save("mirror", mirror)
    if time.time()-cloud.read("status").get("checked", 0) >= 7*86400:
        restic("check", "--read-data")
        cloud.update(checked=int(time.time()))
    return after


API = "https://www.googleapis.com/drive/v3/"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,size,md5Checksum"
FOLDER = "application/vnd.google-apps.folder"
FIELDS = "id,name,mimeType,size,md5Checksum,appProperties,parents,trashed"


def utc():
    return datetime.now(timezone.utc)


def removals(mirror, remote, local):
    for path, record in local.items():
        if remote.get(path, [])[1:] != record:
            raise Stop("verify")
    remove = [name for name, record in mirror.get("dropped", {}).items()
              if name not in local and remote.get(name) == record and mirror["owned"].get(name) == record[0]]
    if len(remove)*3 > len(remote):
        raise Stop("delete")
    # A crash during local prune can leave a snapshot or index we cannot
    # account for. Do not remove packs it might still reference.
    if any(n.startswith(("snapshots/", "index/")) for n in remote.keys()-local.keys()-set(remove)):
        raise Stop("verify")
    # Drop snapshots before indexes, and indexes before their data packs.
    return sorted(remove, reverse=True)


def identifier(value):
    if not re.fullmatch("[a-zA-Z0-9_-]+", value):
        raise Stop("verify")
    return value


class Drive:
    def __init__(self, epoch, rate):
        self.epoch = epoch
        self.rate = int(rate*1_000_000)
        if self.rate <= 0:
            raise Stop("settings")
        self.token = None
        self.available = None
        self.mirror = cloud.read("mirror")
        self.tag = self.mirror.setdefault("tag", os.urandom(16).hex())
        self.folders = {}
        self.owned = self.mirror.setdefault("owned", {})

    def guard(self):
        s = cloud.read("status")
        if s.get("epoch") != self.epoch or not s.get("connected") or not s.get("confirmed") or s.get("paused"):
            raise Stop("paused")

    def send(self, method, url, body=None, headers=None, charge=0, file_size=0):
        def before():
            self.guard()
            if charge:
                time.sleep(charge/self.rate)
                if self.available is not None:
                    # Drive can charge the whole file when the last chunk arrives.
                    self.quota()
                    if file_size > self.available:
                        raise Stop("free")
                self.budget(charge, True)
                self.guard()
        for _ in range(2):
            if not self.token:
                self.token = cloud.refresh(self.epoch)
            result = cloud.request(method, url, body, {"Authorization":"Bearer "+self.token, **(headers or {})}, before)
            if result[0] == 403:
                if b"storageQuotaExceeded" in result[2]:
                    raise Stop("free")
                if b"accessNotConfigured" in result[2] or b"SERVICE_DISABLED" in result[2]:
                    raise Stop("api")
                if b"insufficientFilePermissions" in result[2]:
                    raise Stop("verify")
            if result[0] != 401:
                return result
            self.token = None
        raise Stop("google")

    def api(self, path, data=None, **query):
        code, _, body = self.send("POST" if data else "GET", API+path+"?"+urlencode(query),
                                  json.dumps(data).encode() if data else None, {"Content-Type":"application/json"})
        if code == 404 and path.startswith("files/"):
            raise Stop("verify")
        if code != 200:
            raise Stop("google")
        return json.loads(body)

    def quota(self):
        quota = self.api("about", fields="storageQuota")["storageQuota"]
        usage, limit = int(quota["usage"]), int(quota["limit"])
        cloud.update(expected_epoch=self.epoch, usage=usage, limit=limit)
        self.available = limit-usage-20_000_000_000
        if self.available < 0:
            raise Stop("free")

    def budget(self, amount, spend=False):
        today = utc().date().isoformat()
        counter = cloud.read("sent")
        if counter.get("day", "") > today:
            raise Stop("daily")  # Never reset the counter on a clock rollback.
        used = counter.get("bytes", 0) if counter.get("day") == today else 0
        if cloud.read("status").get("good") and used+amount > DAY:  # The first copy may go up in one run.
            raise Stop("daily")
        if spend:
            cloud.save("sent", dict(day=today, bytes=used+amount))

    def metadata(self, name, parent):
        return dict(name=name, parents=[parent], appProperties={"cloudCopy":self.tag})

    def folder(self, name, parent):
        item = self.api("files", self.metadata(name, parent) | dict(mimeType=FOLDER), fields="id")
        return identifier(item["id"])

    def scan(self, parent, prefix="", depth=0):
        if depth > 2:
            raise Stop("verify")
        page = {}
        seen, pages = set(), set()
        files = {}
        while True:
            data = self.api("files", q=f"'{parent}' in parents and trashed = false", pageSize=1000,
                            fields=f"nextPageToken,incompleteSearch,files({FIELDS})", **page)
            if data.get("incompleteSearch"):
                raise Stop("verify")
            for item in data["files"]:
                name = item["name"]
                if (item.get("trashed") or item.get("parents") != [parent]
                        or name in seen or not re.fullmatch("[a-z0-9]+", name)
                        or item.get("appProperties", {}).get("cloudCopy") != self.tag):
                    raise Stop("verify")
                seen.add(name)
                path = prefix+name
                uid = identifier(item["id"])
                if item["mimeType"] == FOLDER:
                    self.folders[path] = uid
                    files.update(self.scan(uid, path+"/", depth+1))
                else:
                    files[path] = [uid, int(item["size"]), item["md5Checksum"]]
            if not data.get("nextPageToken"):
                return files
            token = data["nextPageToken"]
            if token in pages:
                raise Stop("verify")
            pages.add(token)
            page["pageToken"] = token

    def save_sessions(self, sessions):
        with cloud.lock():
            current = cloud.read("status")
            if current and current.get("epoch") != self.epoch:
                raise Stop("paused")
            cloud.save("sessions", sessions)

    def upload(self, path, parent, record):
        size, md5 = record
        sessions = cloud.read("sessions")
        key = [parent, size, md5]
        saved = sessions.get(path, {})
        probe = saved.get("key") == key
        if probe:
            url = saved["url"]
        else:
            meta = self.metadata(Path(path).name, parent)
            code, headers, _ = self.send("POST", UPLOAD, json.dumps(meta).encode(),
                                        {"Content-Type":"application/json", "X-Upload-Content-Length":str(size),
                                         "X-Upload-Content-Type":"application/octet-stream"})
            if code != 200:
                raise Stop("google")
            url = headers["Location"]
            sessions[path] = dict(key=key, url=url)
            self.save_sessions(sessions)
        offset = tries = 0
        with second.reader(REPO/path) as file:
            while True:
                file.seek(offset)
                block = b"" if probe else file.read(min(CHUNK, size-offset))
                end = offset+len(block)
                span = "*" if probe else f"{offset}-{end-1}"
                try:
                    code, headers, data = self.send("PUT", url, block, {"Content-Range":f"bytes {span}/{size}",
                                                                       "Content-Type":"application/octet-stream"}, charge=len(block), file_size=size)
                except Stop as error:
                    # A short fault of the line or at Google must not end the day. Ask how far it got, then go on from there.
                    if str(error) != "google" or tries == 6:
                        raise
                    tries += 1
                    time.sleep(2**tries)
                    probe = True
                    continue
                if code == 308:
                    match = re.fullmatch("bytes=0-([0-9]+)", headers.get("Range", ""))
                    next_byte = int(match[1])+1 if match else 0
                    if next_byte >= size or (not probe and not offset < next_byte <= end):
                        raise Stop("verify")
                    if not probe:
                        tries = 0
                    offset, probe = next_byte, False
                    continue
                if code in (404, 410):
                    del sessions[path]
                    self.save_sessions(sessions)
                if code not in (200, 201):
                    raise Stop("google")
                item = json.loads(data)
                if [int(item["size"]), item["md5Checksum"]] != record:
                    raise Stop("verify")
                uid = identifier(item["id"])
                self.owned[path] = uid
                cloud.save("mirror", self.mirror)
                del sessions[path]
                self.save_sessions(sessions)
                return uid

    def check_root(self, root):
        item = self.api("files/"+root, fields=FIELDS)
        if item.get("trashed") or item["mimeType"] != FOLDER or item.get("appProperties", {}).get("cloudCopy") != self.tag:
            raise Stop("verify")

    def sync(self, local):
        # The local prune runs after the first quota check opened this Drive.
        self.mirror["dropped"] = cloud.read("mirror").get("dropped", {})
        self.mirror.pop("before", None)
        if "root" not in self.mirror:
            self.mirror["root"] = self.folder(cloud.SLUG+"-cloud", "root")
            cloud.save("mirror", self.mirror)
        root = identifier(self.mirror["root"])
        self.check_root(root)
        self.folders[""] = root
        remote = self.scan(root)
        for name in local.keys() & remote.keys():
            if remote[name][1:] != local[name]:
                raise Stop("verify")
        missing = local.keys()-remote.keys()
        # A completed PUT may have lost its reply. Keep only resumable work.
        sessions = cloud.read("sessions")
        # A listing alone cannot prove ownership. Ask the saved session for its final ID.
        for name in sessions.keys() & remote.keys():
            uid, size, digest = remote[name]
            saved = sessions[name]
            parent = self.folders.get(name.rpartition("/")[0])
            if (not name.startswith(("data/", "index/", "snapshots/")) or self.owned.get(name) == uid
                    or saved["key"] != [parent, size, digest]):
                continue
            code, _, data = self.send("PUT", saved["url"], b"", {"Content-Range":f"bytes */{size}"})
            if code not in (200, 201, 404, 410, 308):
                raise Stop("google")
            if code in (200, 201) and json.loads(data)["id"] == uid:
                self.owned[name] = uid
                if name not in local:
                    self.mirror["dropped"][name] = remote[name]
                cloud.save("mirror", self.mirror)
        if sessions.keys()-missing:
            self.save_sessions({name: sessions[name] for name in sessions.keys() & missing})
        # Charge each PUT in send so a backlog can drain over several UTC days.
        needed = sum(local[name][0] for name in missing)
        if sum(record[1] for record in remote.values()) + needed > MAX:
            raise Stop("large_history" if sum(v[0] for v in local.values()) <= MAX else "large")
        if self.available is not None and needed > self.available:
            raise Stop("free")
        for name in sorted(missing, key=lambda n:(2 if n.startswith("snapshots/") else int(n.startswith("index/")), n)):
            self.budget(min(CHUNK, local[name][0]))
            parent = ""
            for part in name.split("/")[:-1]:
                folder = (parent+"/"+part).lstrip("/")
                if folder not in self.folders:
                    self.folders[folder] = self.folder(part, self.folders[parent])
                parent = folder
            self.upload(name, self.folders[parent], local[name])
        remote = self.scan(root)
        remove = removals(self.mirror, remote, local)
        # A DELETE may also have finished before the job stopped.
        absent = self.mirror.get("dropped", {}).keys()-remote.keys()-local.keys()
        for name in absent:
            uid = self.mirror["dropped"].pop(name)[0]
            if self.owned.get(name) == uid:
                del self.owned[name]
        if absent:
            cloud.save("mirror", self.mirror)
        # Everything once after the first upload, then a thirtieth a day. A missed day is caught up.
        today, status = utc().date().toordinal(), cloud.read("status")
        last = status.get("sample") if status.get("good") else None
        due = {day % 30 for day in range(max(today-30, last if isinstance(last, int) and last <= today else 0)+1, today+1)}
        for name in sorted(n for n in local if zlib.crc32(n.encode()) % 30 in due):
            uid, size, digest = remote[name]
            code, _, data = self.send("GET", API+"files/"+uid+"?alt=media")
            if code != 200 or len(data) != size or hashlib.md5(data).hexdigest() != digest:
                raise Stop("verify")
        if self.available is not None and missing and not remove:
            self.quota()
        # A long read can overlap a move or a trip to Trash.
        self.check_root(root)
        if self.scan(root) != remote:
            raise Stop("verify")
        for name in remove:
            uid, size, digest = remote[name]
            current = self.api("files/"+uid, fields=FIELDS)
            parent, _, base = name.rpartition("/")
            if (current.get("trashed") or current["parents"] != [self.folders[parent]] or current["name"] != base
                    or current["appProperties"].get("cloudCopy") != self.tag
                    or [int(current["size"]), current["md5Checksum"]] != [size, digest]):
                raise Stop("verify")
            if self.send("DELETE", API+"files/"+uid)[0] != 204:
                raise Stop("google")
            del self.owned[name], self.mirror["dropped"][name]
            cloud.save("mirror", self.mirror)
        if remove:
            if self.available is not None:
                self.quota()
            self.check_root(root)
            if self.scan(root) != {n:remote[n] for n in remote.keys()-set(remove)}:
                raise Stop("verify")
        self.guard()
        cloud.update(expected_epoch=self.epoch, good=int(time.time()), sample=today,
                     size=sum(v[0] for v in local.values()), error="")


def run():
    os.umask(0o077)
    epoch = cloud.read("status").get("epoch")
    s = cloud.status()
    if not s["enabled"] or s["paused"]:
        return 0
    try:
        with cloud.lock("job", blocking=False):
            if not s["connected"]:
                raise Stop("login")
            if not s["confirmed"]:
                raise Stop("key")
            if not (cloud.HOME/"key").is_file():
                raise Stop("restore_key")
            try:
                cloud.recovery_key()
            except Stop:
                raise Stop("restore_key") from None
            config = json.loads((ROOT/"config/cloud.json").read_text())
            drive = Drive(epoch, config.get("mb_per_second", 5))
            drive.quota()
            local = backup(config)
            drive.quota()
            drive.sync(local)
            return 0
    except BlockingIOError:
        return 1
    except Stop as error:
        reason = str(error) if str(error) in cloud.ERRORS else "settings"
    except (second.Stop, sqlite3.Error) as exc:
        reason = "full" if disk_full(exc) else "source"
    except OSError as exc:
        reason = "full" if disk_full(exc) else "disk"
    except Exception:
        reason = "settings"
    if reason != "paused":
        try:
            cloud.update(expected_epoch=epoch, error=reason)
        except Stop as error:
            if str(error) != "paused":
                raise
    return 1


def main(args):
    if not args:
        return run()
    if args != ["--list"]:
        return 2
    with staged(json.loads((ROOT/"config/cloud.json").read_text()), listing=True):
        return 0


if __name__ == "__main__":
    try:
        result = main(sys.argv[1:])
    except Exception:
        result = 1
    raise SystemExit(result)
