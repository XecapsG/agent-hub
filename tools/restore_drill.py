#!/usr/bin/python3
"""Practise five recoveries offline. Run /usr/bin/python3 -I -B tools/restore_drill.py.

Only the Hub modules and the standalone restore program come from this checkout.
All files, Git history, settings and database rows belong to one temporary home.
"""
from contextlib import chdir, closing
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ACCESS = {"devices", "device_code", "device_home", "project_access"}
UPLOAD = "data/uploads/0123456789abcdef/notes.txt"
WALL = "data/wallpapers/own-0123456789ab-l"
FILES = {
    "config/hub.json": b'{"slug":"drill","owners":["tester"],"sign_in":"device"}',
    "private/rules": b"Ask first",
    ".work/seats/test/hold": b"hold",
    ".work/opus-handoff/verified": b"sample",
    ".work/keys/example": b"invented",
    UPLOAD: b"One attachment",
    WALL+".webp": b"large",
    WALL+"-small.webp": b"small",
    "data/client/latest.yml": b"sample installer list",
    "data/client/DRILL-Setup.exe": b"sample installer",
    "data/films/sample.webm": b"sample film",
}
UNIT = "drill-hub.service"


def check(ok, what):
    if not ok:
        raise RuntimeError(what)


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, stdin=subprocess.DEVNULL, check=True,
                          capture_output=True, text=True, timeout=10).stdout.strip()


def make_hub(root, units):
    # names reads settings and opens the database at import. Redirect both before Store loads rules.
    from hub import config
    config.ROOT, config.FOLDER = root, root/"config"
    from hub import devices
    from hub.store import Store

    root.mkdir()
    for name, data in FILES.items():
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    units.mkdir()
    (units/UNIT).write_bytes(b"page")
    (units/"other.service").write_bytes(b"unrelated")
    git(root, "init", "-q", "--template=", "-b", "master")
    for version in ("old", "saved"):
        if version == "saved":
            git(root, "switch", "-qc", "stable")
        (root/"version").write_text(version)
        git(root, "add", "version")
        git(root, "-c", "user.name=Drill", "-c", "user.email=test@example.org", "commit", "-qm", version)

    store = Store(root/"data/hub.sqlite3")
    store.save("tester", {"title": "A plan"}, key="one")
    with store.db(True) as db:
        db.execute("INSERT INTO seat_messages(id,role,text,at,final) VALUES(1,'owner','A note',1,1)")
        db.execute("INSERT INTO seat_files VALUES(1,0,?)", (b"inline",))
        db.execute("INSERT INTO uploads VALUES(?,'host','notes.txt',?,?,1,1,0)",
                   (Path(UPLOAD).parent.name, len(FILES[UPLOAD]), sha256(FILES[UPLOAD]).hexdigest()))
        db.execute("INSERT INTO wallpapers VALUES('own-0123456789ab','Sky','l',2,'[]',10,1)")
        db.execute("INSERT INTO reports(id,space,title,summary,tasks,link,at,actor,digest) "
                   "VALUES(1,'host','Report','Ready','[]','',1,'tester','sample')")
        db.execute("INSERT INTO report_pictures(report,position,name,mime,sha256,data) VALUES(1,0,'sky','image/png',?,?)",
                   (sha256(b"picture").hexdigest(), b"picture"))
        db.executescript(devices.TABLES + """
            INSERT INTO devices VALUES(1,'example','phone',1,1);
            INSERT INTO device_home VALUES(1,'sample');
            INSERT INTO device_code VALUES(1,'example','unused',1,1,0);
            CREATE TABLE project_access(space,room,member);
            INSERT INTO project_access VALUES('test',1,'member');
        """)
    return store


def records(path):
    """Compare every user table, including binary cells, without creating a missing file."""
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Database damage")
        check(not db.execute("PRAGMA foreign_key_check").fetchone(), "Broken reference")
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        return {name: db.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall() for name, in tables}


def install(source, live, expected):
    """The guide's offline steps. Keep the old database and journals together."""
    check(source.suffix == ".sqlite3" and not any(os.path.lexists(str(source)+end) for end in ("-wal", "-journal")),
          "Unfinished daily copy")
    save = Path(tempfile.mkdtemp(dir=live.parent, prefix="recovery."))
    new = save/"new"
    shutil.copyfile(source, new)
    new.chmod(0o600)
    check(records(new) == expected, "Unexpected rows or access grants")
    for end in ("", "-journal", "-wal", "-shm"):
        old = live.with_name(live.name+end)
        if old.exists():
            old.rename(save/old.name)
    new.rename(live)
    return save


def rescue(day, into):
    into.mkdir()
    result = subprocess.run(["/usr/bin/python3", "-I", "-B", day/"second_copy.py", day.parent,
                             "--restore", day.name, into], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    check(result.returncode == 0 and result.stdout.startswith(b"Checked."), "Standalone restore failed")
    return into


def drill(home):
    root, disk, units = home/"hub", home/"disk", home/"units"
    store = make_hub(root, units)
    from ops import cloud_copy, second_copy

    live = store.path
    expected = records(live)
    for name in ACCESS:
        check(expected.pop(name), "Missing test grant or login")
    revision = git(root, "rev-parse", "HEAD")
    daily = store.backup()
    check(records(daily) == expected, "Daily copy differs from original after access removal")
    original = daily.read_bytes()
    # A later edit and a loose file should be absent even though they predate the disk job.
    store.save("tester", {"title": "Later edit"}, number=1, version=1)
    (root/"uncommitted").write_text("unsaved")
    daily.with_suffix(".part").write_bytes(b"incomplete")
    disk.mkdir(mode=0o700)
    # Only the second drive and its 20 GB reserve are simulated.
    with patch.object(second_copy, "room", return_value=None):
        day = second_copy.backup(root, disk, units, datetime.now(timezone.utc).date(),
                                 mounted=lambda src, dest: (src, dest) == (root, disk))
    listed = second_copy.manifest(day)
    check(set(listed["files"]) == set(FILES) | {"hub.bundle", "second_copy.py", "units/"+UNIT,
                                                "data/backups/"+daily.name}, "Unexpected disk inventory")
    stage = home/"stage"
    cloud_copy.stage(stage, [], verified=day)
    check(second_copy.manifest(stage/"second", day.name) == listed, "Cloud stage changed the list")
    print(f"Daily copy matches {len(expected)} tables. Device logins, codes and grants removed.")
    print(f"Disk day has {len(listed['files'])} files. Cloud staging only. No upload or download.")

    def compare(case):
        check(git(root, "rev-parse", "HEAD") == revision and (root/"version").read_text() == "saved", "Wrong code")
        check(records(live) == expected and live.read_bytes() == original, "Wrong database")
        check(daily.read_bytes() == original and live.stat().st_mode & 0o777 == 0o600, "Copy or permissions changed")
        for name, data in FILES.items():
            check((root/name).read_bytes() == data, "Wrong file: "+name)
        check((units/UNIT).read_bytes() == b"page", "Missing page unit")
        print("PASS", case)

    def rebuild(saved):
        git(home, "clone", "-q", saved/"hub.bundle", root)
        check(git(home, "bundle", "list-heads", saved/"hub.bundle", "HEAD") == revision+" HEAD", "Wrong bundle")
        git(root, "fsck", "--full")
        for name in ("data", "config", "private", ".work"):
            shutil.copytree(saved/name, root/name, dirs_exist_ok=True)
        check(list((saved/"units").iterdir()) == [saved/"units"/UNIT], "Wrong unit selection")
        units.mkdir()
        shutil.copy2(saved/"units"/UNIT, units)
        check(not (root/"uncommitted").exists(), "Loose file found in checkout")
        install(daily, live, expected)

    shutil.rmtree(root)
    shutil.rmtree(units)
    rebuild(rescue(day, home/"hub-rescue"))
    compare("deleted")

    with live.open("r+b") as file:
        file.truncate(len(original)//2)
    journal = live.with_name("hub.sqlite3-journal")
    journal.write_bytes(b"interrupted")
    save = install(daily, live, expected)
    check((save/live.name).read_bytes() == original[:len(original)//2] and
          (save/journal.name).read_bytes() == b"interrupted", "Lost partial write")
    compare("half written")

    with live.open("r+b") as file:
        file.write(b"broken")
    try:
        records(live)
    except sqlite3.DatabaseError:
        pass
    else:
        raise RuntimeError("Damage went undetected")
    saved = rescue(day, home/"file-rescue")
    save = install(saved/"data/backups"/daily.name, live, expected)
    check((save/live.name).read_bytes().startswith(b"broken"), "Lost damaged database")
    compare("database damaged")

    before = live.stat()
    shutil.rmtree(root/"data/uploads")
    staged = Path(tempfile.mkdtemp(dir=live.parent, prefix="recovery."))/"uploads"
    shutil.copytree(saved/"data/uploads", staged)
    check((staged/Path(UPLOAD).relative_to("data/uploads")).read_bytes() == FILES[UPLOAD], "Bad folder copy")
    staged.rename(root/"data/uploads")
    check(live.stat().st_ino == before.st_ino and live.stat().st_mtime_ns == before.st_mtime_ns, "Database replaced")
    compare("one folder missing")

    git(root, "switch", "-q", "master")
    check(git(root, "rev-parse", "HEAD") != revision and (root/"version").read_text() == "old", "Expected old code")
    # A valid database with the same counts can also be the wrong version.
    with store.db(True) as db:
        db.execute("UPDATE plans SET version=2")
    check(records(live) != expected, "Expected different database rows")
    root.rename(home/"wrong")
    units.rename(home/"old-units")
    # Stand in for the restored restic tree. No credentials, encryption or network.
    wrapped = home/"rescue-disk"/day.name
    shutil.copytree(stage/"second", wrapped)
    rebuild(rescue(wrapped, home/"drive-rescue"))
    compare("wrong version")


def main():
    if len(sys.argv) != 1:
        raise SystemExit("Usage: python3 -I -B tools/restore_drill.py")
    start = time.monotonic()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="restore-drill-") as tmp, chdir(tmp):
        home = Path(tmp).resolve()
        # Git must never find an inherited repository, config, template or remote.
        os.environ.clear()
        os.environ.update(HOME=str(home), TMPDIR=str(home), PATH="/usr/bin:/bin", LANG="C.UTF-8",
                          GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL="file",
                          GIT_CEILING_DIRECTORIES=str(home), GIT_TERMINAL_PROMPT="0")
        drill(home)
    print(f"5 recoveries checked in {time.monotonic()-start:.2f} s. Temporary files removed.")


if __name__ == "__main__":
    main()
