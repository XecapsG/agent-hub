"""The page Git: branch, changed files, ahead and behind, and the last commits of every project that is a Git repository.

Read-only. Only the four commands status, log, rev-parse and rev-list run, with --no-optional-locks, no shell, ten
seconds and one megabyte. What a repository's own settings could start (hooks, a file watcher, Git LFS, a signature check)
is switched off: Git LFS would also write into the repository. Nothing is fetched or written.
The reading happens in the background, four repositories at a time, so a page request never waits for a slow one.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import signal
import subprocess
import time
from pathlib import Path

from . import system

TIME = 10  # Seconds one git command may run.
MAX = 1 << 20  # One megabyte of output at most.
WORKERS = 4  # Repositories read at the same time.
EVERY = 60  # Seconds between two passes.
FILES = 200  # Changed file names shown in a card.

GIT = ("git", "--no-optional-locks", "--no-pager", "-c", "core.fsmonitor=false",
       "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false", "-c", "log.showSignature=false",
       "-c", "filter.lfs.process=", "-c", "filter.lfs.clean=", "-c", "filter.lfs.required=false")


def environment(path):
    """A PATH for git and nothing else of the caller's settings. A broken repository must not lead to one in a folder above."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME") or str(Path.home()),
            "LC_ALL": "C", "TZ": "UTC", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_CEILING_DIRECTORIES": str(Path(path).parent)}


def end(proc):
    """The command with everything it has started. Otherwise a child could hold the pipe open and block the reader."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run(path, *args):
    """What one git command prints, or None when it fails, takes too long or prints too much."""
    argv = (*GIT, "-C", str(path), *args)
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=environment(path), start_new_session=True)
    except OSError:
        return None
    with ThreadPoolExecutor(max_workers=1) as pool:
        reading = pool.submit(proc.stdout.read, MAX+1)
        try:
            out = reading.result(timeout=TIME)
        except (TimeoutError, OSError):
            out = b""
        if reading.running() or len(out) > MAX:
            end(proc)
    try:
        code = proc.wait(timeout=TIME)
    except subprocess.TimeoutExpired:
        end(proc)
        code = proc.wait()
    proc.stdout.close()
    return None if code or len(out) > MAX else out


def commits(log):
    """The last commits, newest first. `-z` keeps a strange subject in one field."""
    found = []
    fields = (log or b"").split(b"\x00")
    for i in range(0, len(fields)-2, 3):
        if fields[i]:
            found.append({"id": fields[i].decode("utf-8", "replace"),
                          "at": system.timestamp(fields[i+1].decode("ascii", "replace")),
                          "subject": fields[i+2].decode("utf-8", "replace")})
    return found[:10]


def changes(status):
    """Counts by kind and the names of the files, minus what looks like a secret."""
    kinds = {"changed": 0, "new": 0, "deleted": 0}
    names, hidden = [], 0
    records = iter((status or b"").split(b"\x00"))
    for record in records:
        if not record:
            continue
        record = record.decode("utf-8", "replace")
        code, name = record[:2], record[3:]
        if "R" in code or "C" in code:
            next(records, None)  # The old name of a rename or copy.
        if "D" in code:
            kinds["deleted"] += 1
        elif code == "??" or "A" in code:
            kinds["new"] += 1
        else:
            kinds["changed"] += 1
        if any(map(system.sensitive, Path(name).parts)):
            hidden += 1
        else:
            names.append(name)
    return kinds, names, hidden


def read(path, now):
    """One project, or None when it is no repository. Never shows an author, a remote or the content of a file."""
    try:
        if not (Path(path)/".git").exists():
            return None
    except OSError:
        return {"at": now, "error": True}
    if (run(path, "rev-parse", "--is-inside-work-tree") or b"").strip() != b"true":
        return {"at": now, "error": True}
    branch_out = run(path, "rev-parse", "--abbrev-ref", "HEAD")
    log_out = run(path, "log", "-z", "-10", "--format=%h%x00%ct%x00%s")
    status_out = run(path, "status", "--porcelain=v1", "-z", "--untracked-files=normal")  # A new folder counts as one.
    up_out = run(path, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if status_out is None:  # Never "0 changes" for something that was not read.
        return {"at": now, "error": True}
    kinds, names, hidden = changes(status_out)
    found = commits(log_out)
    branch = branch_out.decode("utf-8", "replace").strip() if branch_out else ""
    ahead = behind = None
    if up_out is not None:
        parts = up_out.decode("ascii", "replace").split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            ahead, behind = int(parts[0]), int(parts[1])
    return {"at": now, "branch": None if branch in ("", "HEAD") else branch,
            "detached": branch == "HEAD" and bool(found), "empty": not found,
            "changed": kinds["changed"], "new": kinds["new"], "deleted": kinds["deleted"],
            "files": names[:FILES], "more": max(0, len(names)-FILES), "hidden": hidden,
            "ahead": ahead, "behind": behind, "last": found[0] if found else None, "commits": found}


class Watch:
    """The background part. One pass every EVERY seconds, up to WORKERS repositories at a time."""
    def __init__(self, store, cfg):
        self.store, self.cfg = store, cfg

    def look(self, now=None):
        now = now or time.time()
        projects = system.discover(self.cfg)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            found = list(pool.map(read, [p["path"] for p in projects], [now]*len(projects)))
        rows, rest = [], []
        for project, item in zip(projects, found):
            if item is None:
                rest.append(project["title"])
            else:
                rows.append({"name": project["name"], "title": project["title"], **item})
        self.store.cache_put("git", now, {"at": now, "every": EVERY, "rows": rows, "rest": rest})


def view(store):
    """Everything the page draws, from the last background pass."""
    _, data = store.cache("git")
    return data or {"at": None, "rows": [], "rest": []}
