"""Read one change from the Git page. Only marks from this process cross back from the page."""
import difflib
import os
from pathlib import Path
import re
import threading
import time

from . import closed, files, machine, repos, system, targets
from .shut import KEY, MARK, cover, shut

SLOTS = threading.BoundedSemaphore(repos.WORKERS)
SKIP = re.compile(r"^(?:dist|build|out|target|vendor|node_modules|generated|__pycache__|coverage|\.next|.*\.lock|package-lock.json|pnpm-lock.yaml)$"
                  r"|\.(?:min|generated|bundle)\.|\.(?:map|bin|pdf|png|jpe?g|webp|gif|zip|gz|tar|exe|dll|so|o|pyc|woff2?|mp[34]|mov|class)$")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
LOGIN = re.compile(r"""(?i)\b(?:\w*(?:password|passwd|secret|token)|api[_-]?key|authorization|credential|pwd)\b['"]?\s*[:=]""")
OID = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")


def allowed(name):
    return (name and not name.endswith("/") and "\ufffd" not in name and not CONTROL.search(name.replace("\n", ""))
            and not any(SKIP.search(part) for part in closed.plain(name)))


def listing(store, cfg):
    data = repos.view(store)
    rows = []
    for row in data["rows"]:
        if row.get("error"):
            rows.append(row)
            continue
        name = row["name"]
        rules = shut(Path(cfg["project_root"])/name) if row["files"] else None
        names = [f for f in row["files"] if rules and allowed(f) and not rules.hides(f)]
        row = dict(row, files=names, hidden=row["hidden"]+len(row["files"])-len(names))
        # Older caches and the offline demo have only short ids. Keep their labels inert.
        if row["commits"] and not all(OID.fullmatch(c["id"]) for c in row["commits"]):
            rows.append(row)
            continue
        commits = [dict(c, mark=files.mark("commit", name, c["id"])) for c in row["commits"]]
        head = commits[0]["id"] if commits else ""
        rows.append(dict(row, commits=commits, marks=[files.mark("working", name, head, f) for f in names]))
    return dict(data, rows=rows)


def git(path, *args):
    data = repos.run(path, *args, more={"GIT_NO_REPLACE_OBJECTS": "1"})
    if data is None:
        raise ValueError
    return data


def history(path, commit, rules, key, selected):
    # Compare merges to their first parent. Keep both names of a rename for the privacy check.
    ids = git(path, "rev-list", "--parents", "-1", commit).decode().split()
    if not ids or ids[0] != commit or not all(map(OID.fullmatch, ids)):
        raise ValueError
    parent = ids[1] if len(ids) > 1 else ""
    revisions = (parent, commit) if parent else ("--root", commit)
    raw = git(path, "diff-tree", "-r", "-M", "--no-ext-diff", "--no-textconv", "--no-commit-id",
              "--name-status", "-z", *revisions, "--")
    items = iter(raw.split(b"\0"))
    names, marks, hidden, more = [], [], 0, 0
    for code in items:
        if not code:
            break
        old = next(items).decode()
        name = next(items).decode() if code.startswith((b"R", b"C")) else old
        if not all(allowed(f) and not rules.hides(f) for f in (old, name)):
            hidden += 1
            continue
        if len(names) >= repos.FILES:
            more += 1
            continue
        mark = files.mark(key, old, name)
        if mark == selected:
            return patch(blob(path, parent, old), blob(path, commit, name))
        names.append(name)
        marks.append(mark)
    if selected:
        raise ValueError
    return dict(files=names, marks=marks, hidden=hidden, more=more)


def blob(path, revision, name):
    if not revision:
        return b""
    entry = git(path, "ls-tree", "-z", revision, "--", ":(literal)"+name)
    if not entry:
        return b""
    meta, _, found = entry.partition(b"\t")
    mode, kind, oid = meta.decode().split()
    if found != name.encode()+b"\0" or mode not in ("100644", "100755") or kind != "blob" or not OID.fullmatch(oid):
        raise ValueError
    return git(path, "cat-file", "blob", oid)


def working(path, root, name, head, rules):
    sources = {}
    fresh = repos.read(path, time.time(), sources)
    old = sources.get(name, name)
    if (not fresh or name not in fresh.get("files", ()) or (fresh["last"] or {}).get("id", "") != head
            or not allowed(old) or rules.hides(old) or rules.hides(name)):
        raise ValueError
    before = blob(path, head, old)
    try:
        with files.opened(path, Path(name), repos.MAX, expected=root) as file:
            after = file.read(repos.MAX+1)
    except FileNotFoundError:
        after = b""
    return patch(before, after)


def detail(store, cfg, key, selected):
    failed = {"state": "unavailable"}
    if not SLOTS.acquire(False):
        return failed
    try:
        for row in listing(store, cfg)["rows"]:
            commit = next((c["id"] for c in row.get("commits", ()) if c.get("mark") == key), None)
            if not commit and (selected or key not in row.get("marks", ())):
                continue
            name = row["name"]
            path = next(p["path"] for p in system.discover(cfg) if p["name"] == name)
            root = machine.tree(os.lstat(path))
            rules = shut(path)
            if not rules or targets.private(name) or not repos.present(path) or not repos.own(path):
                return failed
            if commit:
                result = history(path, commit, rules, key, selected)
            else:
                result = working(path, root, row["files"][row["marks"].index(key)], (row["last"] or {}).get("id", ""), rules)
            if (machine.tree(os.lstat(path)) == root and repos.present(path) and repos.own(path)
                    and not targets.private(name)):
                return result
    except (OSError, ValueError, StopIteration):
        pass
    finally:
        SLOTS.release()
    return failed


def lines(data):
    text = data.decode()
    if (len(data) > repos.MAX or re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", text) or KEY.search(text)
            or re.search(r"(?i)@generated|auto[- ]?generated|generated (?:by |.*do not edit)", text[:2048])):
        raise ValueError
    parts = text.split("\n")
    return [line+"\n" for line in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def patch(before, after):
    diff = difflib.unified_diff(lines(before), lines(after), "before", "after")
    kept, size, left, omitted = [], 0, 0, 0
    for line in diff:
        safe = line[:1]+MARK if LOGIN.search(line) else cover(line.removesuffix("\n"))[0]
        safe = CONTROL.sub(lambda m: f"U+{ord(m[0]):04X}", safe)
        if not line.endswith("\n"):
            safe += " ⏎∅"
        length = len(safe.encode())+1
        if left or len(kept) == 400 or size+length > 100000:
            left += 1
            omitted += length
        else:
            kept.append(safe+"\n")
            size += length
    return dict(text="".join(kept), left=left, bytes=omitted)
