"""Which versions of the Hub have run well, for the way back when a new one fails.

A version counts once its service has run for a while from committed files. That says nothing about how the page looks, so
Ask before you leave a version that answers.
"""
import hashlib
import os
import re
import sys
from pathlib import Path
import subprocess
import time

PROVEN, KEEP = 900, 20


def committed(root):
    """The commit whose files are loaded, or None when some of them were changed or this is no repository."""
    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=20, check=True).stdout.strip()
    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != Path(root).resolve() or git("status", "--porcelain", "--untracked-files=no"):
            return None
        return git("rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None


class Proof:
    def __init__(self, root):
        # Read now: later the files on disk may be newer than what this process runs.
        self.file, self.commit, self.began = Path(root)/".work/good-versions", committed(root), time.monotonic()

    def step(self):
        """Note this version once, newest last."""
        if not self.commit or time.monotonic()-self.began < PROVEN:
            return
        try:
            rows = self.file.read_text().splitlines()
        except FileNotFoundError:
            rows = []
        rows = [row for row in rows if row.split(" ")[0] != self.commit][-(KEEP-1):]
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_text("\n".join([*rows, f"{self.commit} {time.time():.0f}"])+"\n")
        part.replace(self.file)
        self.commit = None


# Only the Python files loaded by this seat. A page edit cannot change them.
ROOT = Path(__file__).resolve().parents[1]


def fingerprint(path, started=None):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        value = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        # A replacement between import and this reading cannot prove a match.
        info = path.stat()  # On Windows the first of the two is the time of creation.
        return None if started and max(info.st_ctime, info.st_mtime) > started else value
    except OSError:
        return None


def loaded(started, files):
    for module in sys.modules.copy().values():
        path = getattr(module, "__file__", None)
        if isinstance(path, (str, Path)) and Path(path).is_relative_to(ROOT):
            name = Path(path).relative_to(ROOT).as_posix()
            if source(name) and name not in files:
                files[name] = fingerprint(Path(path), started)
    return {"pid": os.getpid(), "files": files}


class Program:
    """Keep the first reading across duty changes, including modules imported during a turn."""
    def __init__(self, started):
        self.started = self.before = started
        self.modules, self.saved, self.files = -1, -1, {}

    def record(self, store, target):
        before, self.before = self.before, time.time()
        if self.modules != len(sys.modules):
            self.modules = len(sys.modules)
            self.note = loaded(before, self.files)
        if self.saved != len(self.files):
            store.cache_put("program/"+target, self.started, self.note)
            self.saved = len(self.files)


def source(name):
    return re.fullmatch(r"(hub|controller|private)/\w+\.py", name)


def compare(store, running):
    from .names import unit
    from .targets import ROWS, TARGETS
    result, disk = {}, {}
    for chat in TARGETS:
        if unit(chat) not in running:
            continue
        pid, since = running[unit(chat)]
        at, note = store.cache("program/"+chat)
        if not note or note["pid"] != pid or since and at < since:
            result[chat] = {"state": "older than this check", "started": since}
            continue
        files = note["files"]
        for name in files:
            if source(name) and name not in disk:
                disk[name] = fingerprint(ROOT/name)
        changed = [name for name, old in files.items() if old and old != disk.get(name)]
        count = len(changed)
        state = "older" if count else "same" if files and all(files.values()) else "unknown"
        result[chat] = {"state": state, "started": since or at, "changed": count}
        if changed:
            # Keep every difference for the CLI. Only suggest a restart for the seat or its project.
            space = ROWS.get(chat, {}).get("parent") or chat
            code = ROWS.get(space, {}).get("code", "")
            if not any(name.startswith("controller/") or name == f"private/{code}.py" for name in changed):
                result[chat]["shared_only"] = True
    return result


def programs(store, now):
    at, rows = store.cache("programs")
    return rows if at and -30 <= now-at < 120 else {}
