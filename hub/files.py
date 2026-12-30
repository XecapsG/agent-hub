"""The page Files: the files of the configured projects that are Git repositories, and one file at a time. Read-only.

- The browser never sends a path or a name. It sends two marks that this process made from its own lists: one of the project, one of the file.
- A list holds what `git ls-files` names, so nothing that Git ignores, and never what hub/shut.py hides. Projects in `claude_only` show nothing.
- A file is opened anew for every request, folder by folder without following a link, and what was opened is checked, not its name.
- Lists live in the memory of this process. The database and its copies never hold them, and neither does a log.
"""
import codecs
from contextlib import contextmanager
import hmac
import os
from pathlib import Path
import secrets
import stat
import threading
import time

from . import repos, system, targets
from .markdown import render
from .shut import KEY, cover, shut
from .store import Problem

FRESH = 10  # Seconds after which a request has the list read again, or ten times as long as reading it took.
OLD = 60  # No file is opened by an older list: Git may ignore it by now.
PATIENCE = .4  # Seconds a request waits for that. Later ones bring it.
LIMIT = 20000  # Names of one project.
NAMES_MAX = 8 << 20  # Bytes of names from Git.
TEXT_MAX = 512 << 10
PICTURE_MAX = 12 << 20
DRAWN_MAX, LINE_MAX = 128 << 10, 2000  # Longer Markdown shows as text: a made-up line could keep the drawing busy for minutes.
SALT = secrets.token_bytes(16)  # New for each process, so nobody can work out a mark.


@contextmanager
def directory(path, *, parent=None):
    """Keep one folder open for relative writes and their cleanup."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def tree(info):
    return f"{info.st_dev}/{info.st_ino}"


def opened(root, path, limit=None, *, expected=None):
    """Open one regular file below root. Every folder on the way is opened without following a link, and so is the file."""
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise ValueError("file unavailable")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        if expected is not None and tree(os.fstat(fd)) != expected:
            raise ValueError("project moved")
        for part in path.parts[:-1]:
            nxt = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        file_fd = os.open(path.name, flags | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    # A folder opens as well, and os.fdopen would raise for it and leave it open.
    try:
        st = os.fstat(file_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or limit is not None and st.st_size > limit:
            raise ValueError("file unavailable")
    except BaseException:
        os.close(file_fd)
        raise
    return os.fdopen(file_fd, "rb")


class Kept:
    """What a look at the disk found, with its time. A look runs beside the requests, one at a time for each key."""
    def __init__(self):
        self.rows, self.took, self.busy, self.lock = {}, {}, {}, threading.Lock()

    def get(self, key, look, old=None, patience=None):
        """The time, the value and whether a newer one is on its way. `old`: seconds after which it has to be read again."""
        with self.lock:
            at, _ = self.rows.get(key, (None, None))
            old = max(FRESH, 10*self.took.get(key, 0)) if old is None else old
            done = self.busy.get(key)
            if not done and (at is None or not 0 <= time.time()-at < old):
                done = threading.Event()
                threading.Thread(target=self.look, args=(key, look, done), daemon=True).start()
                self.busy[key] = done  # The worker takes this lock before it can finish.
        if done:
            done.wait(PATIENCE if patience is None else patience)
        with self.lock:
            return *self.rows.get(key, (None, None)), key in self.busy

    def look(self, key, look, done):
        value, begun = {"state": "error"}, time.monotonic()
        try:
            value = look()
        except Exception as exc:  # The log names the kind, never a file.
            print("look failed:", type(exc).__name__, flush=True)
        finally:
            with self.lock:
                self.rows[key], self.took[key] = (time.time(), value), time.monotonic()-begun
                del self.busy[key]
            done.set()


kept = Kept()


def mark(*parts, size=24):
    return hmac.digest(SALT, "\0".join(parts).encode("utf-8", "surrogateescape"), "sha256").hex()[:size]


def projects(cfg):
    """The projects that the settings or a workspace name, never just any folder beside them."""
    homes = {t.folder.name: t for t in targets.shown() if t.kind == "controller"}
    return [{"key": mark(p["name"], size=12), "name": p["name"], "path": p["path"],
             "title": homes[p["name"]].title if p["name"] in homes and p["title"] == p["name"] else p["title"],
             "space": homes[p["name"]].id if p["name"] in homes else targets.MORE.get(p["name"], ""), "private": targets.private(p["name"])}
            for p in system.discover(cfg) if p["name"] in cfg["projects"] or p["name"] in homes]


def project(cfg, key):
    row = next((p for p in projects(cfg) if p["key"] == key), None)
    if not row:
        raise Problem(404, "Project missing. Nothing opened. Check the project list.")
    return row


def names(row):
    """The list of one project."""
    if row["private"]:
        return {"state": "private"}
    if not repos.present(row["path"]):
        return {"state": "none"}
    root = tree(os.lstat(row["path"]))
    own = repos.own(row["path"])
    if not own:
        return {"state": "error" if own is None else "foreign"}
    rules = shut(row["path"])
    if rules is None:
        return {"state": "broken"}
    out = repos.run(row["path"], "ls-files", "-z", "--cached", "--others", "--exclude-standard", most=NAMES_MAX)
    if out is None or not repos.own(row["path"]):  # The folder may have changed during the read.
        return {"state": "error"}
    # Python's own way of keeping a name that is not UTF-8, so that the file still opens. A repository inside of this one ends with a slash.
    every = sorted({os.fsdecode(name) for name in out.split(b"\0") if name and not name.endswith(b"/")})
    shown, seen = [], 0
    for path in every:
        if len(shown) == LIMIT:
            break
        seen += 1
        if not rules.hides(path):
            shown.append(path)
    return {"state": "open", "tree": root, "files": {mark(row["name"], root, path): path for path in shown}, "more": len(every)-seen, "hidden": seen-len(shown)}


def listing(cfg):
    return {"projects": [{"key": p["key"], "title": p["title"], "folder": p["name"], "space": p["space"],
                          "state": "private" if p["private"] else "open" if repos.present(p["path"]) else "none"} for p in projects(cfg)]}


def view(store, cfg, key):
    """The names of one project, from the last look, and its line of the page Git."""
    row = project(cfg, key)
    if row["private"]:
        return {"key": key, "at": None, "reading": False, "state": "private", "files": [], "git": None}
    at, found, reading = kept.get(key, lambda: names(row))
    found = dict(found or {"state": "reading"})
    if root := found.pop("tree", None):
        try:
            if tree(os.lstat(row["path"])) != root:
                found = {"state": "error"}
        except OSError:
            found = {"state": "error"}
    git = next((r for r in repos.view(store)["rows"] if r["name"] == row["name"] and not r.get("error")), None)
    return {"key": key, "at": at, "reading": reading, **found,
            "files": [{"id": ident, "path": path} for ident, path in found.get("files", {}).items()],
            "git": {k: git[k] for k in ("at", "branch", "detached", "empty", "changed", "new", "deleted", "ahead", "behind")} if git else None}


def chosen(cfg, key, ident):
    """The open file behind two marks and its path. The rules are asked again: they may have changed since the list was made."""
    row, path = project(cfg, key), None
    if not row["private"] and key in kept.rows:
        at, found, _ = kept.get(key, lambda: names(row), OLD, 3*repos.TIME)
        if 0 <= time.time()-at < OLD:
            path = found.get("files", {}).get(ident)
    rules = shut(row["path"]) if path is not None else None
    if rules is None or rules.hides(path):
        raise Problem(404, "File no longer listed. Nothing opened. Reload the file list.")
    try:
        # The cached list identifies the name, but Git may have stopped listing it.
        root = row["path"]
        if tree(os.lstat(root)) != found.get("tree") or not repos.own(root):
            raise ValueError("project changed")
        current = repos.run(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ":(literal)"+path)
        if current != os.fsencode(path)+b"\0":
            raise ValueError("no longer listed")
        return opened(root, Path(path), expected=found["tree"]), path
    except (OSError, ValueError):
        raise Problem(404, "File unreadable or moved. No preview shown. Reload the file list.") from None


def raster(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def mime(head):
    """The Files page also accepts GIF, which chat images exclude."""
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return raster(head)


def content(cfg, key, ident):
    """One file for the page. A picture is only named here, picture() brings it."""
    file, path = chosen(cfg, key, ident)
    with file:
        info, data = os.fstat(file.fileno()), file.read(TEXT_MAX+1)
    facts = {"path": path, "size": info.st_size, "at": info.st_mtime, "cut": len(data) > TEXT_MAX}
    if mime(data):
        return {**facts, "kind": "picture" if info.st_size <= PICTURE_MAX else "large"}
    data = data[:TEXT_MAX]
    try:
        # The cut may go through a sign. Only then may the end be unfinished.
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=not facts["cut"])
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        return {**facts, "kind": "other"}
    if KEY.search(text):
        return {**facts, "kind": "secret"}
    text, facts["covered"] = cover(text, facts["cut"])
    if Path(path).suffix.lower() in (".md", ".markdown") and len(data) <= DRAWN_MAX and all(len(line) <= LINE_MAX for line in text.splitlines()):
        return {**facts, "kind": "markdown", "html": render(text)}
    return {**facts, "kind": "text", "text": text}


def picture(cfg, key, ident):
    file, _ = chosen(cfg, key, ident)
    try:
        kind = mime(file.read(12))
        if not kind or os.fstat(file.fileno()).st_size > PICTURE_MAX:
            raise Problem(404, "File unreadable or moved. No preview shown. Reload the file list.")
        return file, kind
    except BaseException:
        file.close()
        raise
