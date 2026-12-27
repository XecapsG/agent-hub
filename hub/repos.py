"""The page Git: branch, changed files, ahead and behind, and the last commits of every project that is a Git repository.

Read-only. Only the commands config (names of settings), status, log, rev-parse and rev-list run, with --no-optional-locks, no shell, ten
seconds and one megabyte. What a repository's own settings could start (hooks, a file watcher, Git LFS, a signature check)
is switched off, and so is every other filter program that it names. Nothing is fetched or written.
The reading happens in the background, four repositories at a time, so a page request never waits for a slow one.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import stat
import subprocess
import time
from pathlib import Path

from . import machine, system, targets
from .shut import cover, shut

TIME = 10  # Seconds one git command may run.
MAX = 1 << 20  # One megabyte of output at most.
WORKERS = 4  # Repositories read at the same time.
EVERY = 60  # Seconds between two passes.
FILES = 200  # Changed file names shown in a card.
ENTRIES = 200000  # Bound the check of loose objects, packs and refs.

GIT = ("git", "--no-optional-locks", "--no-pager", "-c", "core.fsmonitor=false",
       "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false", "-c", "log.showSignature=false",
       "-c", "filter.lfs.process=", "-c", "filter.lfs.clean=", "-c", "filter.lfs.required=false")


def environment(path):
    """A PATH for git and nothing else of the caller's settings. A broken repository must not lead to one in a folder above."""
    return {**machine.needed("USERPROFILE"), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME") or str(Path.home()),
            "LC_ALL": "C", "TZ": "UTC", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none",
            # core.worktree of a repository could name any other folder.
            "GIT_CEILING_DIRECTORIES": str(Path(path).parent), "GIT_WORK_TREE": str(path)}


end = machine.end_all


def run(path, *args, most=None, more={}):
    """What one git command prints, or None when it fails, takes too long or prints too much. `more`: further variables for it."""
    most = most or MAX
    argv = (*GIT, "-C", str(path), *args)
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={**environment(path), **more}, **machine.APART)
    except OSError:
        return None
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            out = pool.submit(proc.stdout.read, most+1).result(timeout=TIME)
        except (RuntimeError, OSError):  # Includes reader startup failure and timeout.
            out = None
        if out is None or len(out) > most:
            end(proc)
    try:
        code = proc.wait(timeout=TIME)
    except subprocess.TimeoutExpired:
        end(proc)
        code = proc.wait()
        out = None
    proc.stdout.close()
    return None if out is None or code or len(out) > most else out


def commits(log):
    """The last commits, newest first. `-z` keeps a strange subject in one field."""
    found = []
    fields = (log or b"").split(b"\x00")
    for i in range(0, len(fields)-2, 3):
        if fields[i]:
            found.append({"id": fields[i].decode("utf-8", "replace"),
                          "at": system.timestamp(fields[i+1].decode("ascii", "replace")),
                          "subject": cover(fields[i+2].decode("utf-8", "replace"))[0]})
    return found[:10]


def changes(status, hides, sources=None):
    """Counts by kind and the names of the files, minus those that hub/shut.py hides."""
    kinds = {"changed": 0, "new": 0, "deleted": 0}
    names, hidden = [], 0
    records = iter((status or b"").split(b"\x00"))
    for record in records:
        if not record:
            continue
        record = os.fsdecode(record)
        code, name = record[:2], record[3:]
        old = None
        if "R" in code or "C" in code:
            old = os.fsdecode(next(records, b""))
            if sources is not None:
                sources[name] = old
        if "U" in code or code in ("AA", "DD"):
            kinds["changed"] += 1  # Unmerged. Neither side has won yet.
        elif "D" in code:
            kinds["deleted"] += 1
        elif code == "??" or "A" in code:
            kinds["new"] += 1
        else:
            kinds["changed"] += 1
        if hides(name) or old is not None and hides(old):
            hidden += 1
        else:
            names.append(os.fsencode(name).decode("utf-8", "replace"))
    return kinds, names, hidden


def present(path):
    try:
        return (Path(path)/".git").exists() and not machine.led_away(Path(path)/".git")
    except OSError:
        return False


def first(folder, name):
    """The first line of a small ordinary file. A pipe in its place would never answer."""
    with os.fdopen(machine.beneath(folder, Path(name)), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("no file")
        line = os.fsdecode(file.read(4096)).partition("\n")[0]
        return line.removesuffix("\r") if machine.WINDOWS else line


def local_entries(places):
    """Check the trees Git reads, without following a link at any depth."""
    left = ENTRIES

    def check(name, parent=None):
        nonlocal left
        if machine.WINDOWS:
            if machine.led_away(name):
                return False
            with os.scandir(name) as entries:
                for item in entries:
                    left -= 1
                    if left < 0 or machine.led_away(Path(item.path)):
                        return False
                    if item.is_dir(follow_symlinks=False) and not check(Path(item.path)):
                        return False
            return True
        fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            with os.scandir(fd) as entries:
                for item in entries:
                    left -= 1
                    if left < 0 or item.is_symlink():
                        return False
                    if item.is_dir(follow_symlinks=False) and not check(item.name, fd):
                        return False
            return True
        finally:
            os.close(fd)

    return all(check(place/name) for place in set(places) for name in ("refs", "objects") if (place/name).exists())


def own(path):
    """Does the Git folder lie in this project? If not, this page would tell of another one. Only a real worktree of the same project may
    have it there, and never one that only Claude may read. None if Git could not answer."""
    out = run(path, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
    if out is None:
        return None
    try:
        places = [Path(os.fsdecode(line)).resolve() for line in out.splitlines()]
        if len(places) != 2 or any(machine.led_away(place/name) for place in places for name in ("HEAD", "config", "index", "logs", "objects", "packed-refs", "refs", "refs/heads", "refs/tags", "refs/remotes")):
            return False
        home, (git, common) = Path(path).resolve(), places
        if not (git.is_relative_to(home) and common.is_relative_to(home)):
            other = common.parent
            if not (common == other/".git" and other.parent == home.parent and git.parent == common/"worktrees" and
                    not targets.private(other.name) and not targets.whose(other.name).isdisjoint(targets.whose(home.name)) and
                    Path(first(git, "gitdir")) == home/".git"):
                return False
        if not local_entries(places):
            return False
        return not any((common/"objects/info"/name).exists() for name in ("alternates", "http-alternates"))
    except (OSError, ValueError, RuntimeError):
        return False


def unfiltered(path):
    """The variables that switch off every filter program of a repository, or None. As variables, because a name may hold a `=`."""
    out = run(path, "config", "--name-only", "-z", "--list")
    if out is None:
        return None
    keys = [key for name in sorted(set(out.split(b"\0"))) if (key := os.fsdecode(name)).startswith("filter.")]
    rows = [(key, "false" if key.endswith(".required") else "") for key in keys if key.endswith((".clean", ".smudge", ".process", ".required"))]
    return {"GIT_CONFIG_COUNT": str(len(rows)), **{f"GIT_CONFIG_{part}_{i}": row[n] for i, row in enumerate(rows) for n, part in enumerate(("KEY", "VALUE"))}}


def read(path, now, sources=None):
    """One project, or None when it is no repository. Never shows an author, a remote or the content of a file."""
    if not present(path):
        return None
    if (run(path, "rev-parse", "--is-inside-work-tree") or b"").strip() != b"true":
        return {"at": now, "error": True}
    rules = shut(path)
    if rules is None or not own(path):
        return {"at": now, "error": True}
    branch_out = run(path, "rev-parse", "--abbrev-ref", "HEAD")
    log_out = run(path, "log", "-z", "-10", "--format=%H%x00%ct%x00%s")
    if log_out is None and branch_out:  # An unborn HEAD has neither a branch result nor a log.
        return {"at": now, "error": True}
    calm = unfiltered(path)
    # A new folder counts as one. Git does not look into a submodule, which has settings of its own.
    status_out = None if calm is None else run(path, "status", "--porcelain=v1", "-z", "--untracked-files=normal", "--ignore-submodules=dirty", more=calm)
    if status_out is None:  # Never "0 changes" for something that was not read.
        return {"at": now, "error": True}
    up_out = run(path, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if not own(path):  # Or that was exchanged meanwhile.
        return {"at": now, "error": True}
    kinds, names, hidden = changes(status_out, rules.hides, sources)
    found = commits(log_out)
    branch = cover(branch_out.decode("utf-8", "replace").strip())[0] if branch_out else ""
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


def hide_names(row):
    """Keep counts and times, even if this reading already hid the names."""
    row.update(commit_at=(row.get("last") or {}).get("at", row.get("commit_at")), branch=None,
               hidden=len(row.get("files", []))+row.get("more", 0)+row.get("hidden", 0), files=[], more=0, last=None, commits=[])


def summary(name, git):
    """An overview saved before a privacy change may still hold words."""
    if git and (git.get("branch") or git.get("subject")) and targets.private(name):
        return {**git, "branch": None, "subject": None}
    return git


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
                if targets.private(project["name"]) and not item.get("error"):
                    # The database keeps numbers of such a project, no names and no words.
                    hide_names(item)
                rows.append({"name": project["name"], "title": project["title"], **item})
        self.store.cache_put("git", now, {"at": now, "every": EVERY, "rows": rows, "rest": rest})


def view(store):
    """Everything the page draws, from the last background pass."""
    _, data = store.cache("git")
    for row in (data or {}).get("rows", ()):
        if not row.get("error") and targets.private(row["name"]):
            hide_names(row)
    return data or {"at": None, "rows": [], "rest": []}
