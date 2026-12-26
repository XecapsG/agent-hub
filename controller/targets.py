"""The browser can select a controller, never a path or thread."""
from pathlib import Path

from hub.readonly import read_rows
from hub.targets import BUILT_IN, CODED

# Those that a Codex controller once held. Added projects never had one.
STUDIOS = {ident: (BUILT_IN[ident].folder, BUILT_IN[ident].name) for ident in CODED}


def matches(meta, target):
    root, name = STUDIOS[target]
    return (meta.get("cwd") == str(root) and meta.get("name") == name and
            not meta.get("parentThreadId") and not meta.get("archived") and not meta.get("ephemeral"))


def loaded(client):
    params, ids, cursors = {"limit": 100}, set(), set()
    while True:
        page = client.call("thread/loaded/list", params)
        ids.update(page["data"])
        cursor = page.get("nextCursor")
        if not cursor:
            return ids
        if cursor in cursors:
            raise ValueError("repeated loaded cursor")
        cursors.add(cursor)
        params = {"limit": 100, "cursor": cursor}


def resolve(client, target, verified=None):
    root, _ = STUDIOS[target]
    ids = loaded(client)
    # Only use metadata for discovery. Never load children, history or fallback titles.
    rows = read_rows(Path.home()/".codex/state_5.sqlite",
                     "SELECT id,cwd FROM threads WHERE cwd=? AND archived=0 AND source NOT LIKE '%subagent%'", (str(root),))
    found = []
    for ident, cwd in rows:
        if cwd != str(root) or ident not in ids:
            continue
        meta = client.call("thread/read", {"threadId":ident, "includeTurns":False})["thread"]
        if meta.get("id") == ident and matches(meta, target):
            found.append(ident)
            if verified is not None:
                verified[ident] = meta
    return found[0] if len(found) == 1 else None
