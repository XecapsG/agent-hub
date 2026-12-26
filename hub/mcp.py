"""The page MCP tools: which MCP servers each project has. Names and kinds, nothing else.

It knows two things. What a Claude chat of the Hub reports: Claude Code names its servers and their tools when a turn begins, and
controller/desk.py hands the names to heard(). And the names in the file .mcp.json that a project brings along. No settings file of a
person or a program is opened, because logins lie in them, and no transcript. Nothing is started or changed: `claude mcp list` would
start every server and print its address, so the page shows the commands for a terminal.
"""
import json
from pathlib import Path
import re
from shlex import quote

from . import targets
from .files import kept, opened, projects
from .shut import START

FILE_MAX = 256 << 10
KINDS = ("stdio", "http", "sse", "ws")
STATES = ("connected", "failed", "needs-auth", "pending", "disabled")
SEEN = re.compile(r"[\w .:/+()-]{1,80}")
# An address, a key, a long run of letters and digits, also with a few dashes in it.
SECRET = re.compile(rf"://|{START}|(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{{20,}}|(?=[\w-]*[A-Za-z])(?=(?:[\w-]*?[0-9]){{4}})[\w-]{{20,}}", re.A)


def clean(name):
    """A name as it may be shown."""
    return name if isinstance(name, str) and SEEN.fullmatch(name) and not SECRET.search(name) else "?"


def lines(value):
    return value if isinstance(value, list) else []


def kind(row):
    named = row.get("type")
    return named if isinstance(named, str) and named in KINDS else "stdio" if isinstance(row.get("command"), str) else "http" if isinstance(row.get("url"), str) else ""


def brought(path):
    """The servers in the .mcp.json of a project, or None when it cannot be read. Everything else in it is dropped here."""
    try:
        with opened(path, Path(".mcp.json"), FILE_MAX) as file:
            rows = json.loads(file.read(FILE_MAX+1))["mcpServers"]
        return [{"name": clean(name), "kind": kind(row)} for name, row in sorted(rows.items()) if isinstance(row, dict)]
    except FileNotFoundError:
        return []
    except Exception:  # Whatever a project writes there, the page of the others stays whole.
        return None


def look(cfg):
    return {p["key"]: brought(p["path"]) for p in projects(cfg) if not p["private"]}


def heard(store, seat, event, now):
    """The first line of a turn of Claude Code. Of a project that only Claude may read nothing is kept."""
    target = targets.TARGETS.get(seat)
    if not target or targets.private(target.folder.name) or not {seat, target.parent}.isdisjoint(targets.SETTINGS["claude_only"]):
        return
    tools = [name for name in lines(event.get("tools")) if isinstance(name, str) and name.startswith("mcp__")]
    rows = []
    for row in lines(event.get("mcp_servers")):
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        start = "mcp__"+re.sub("[^a-zA-Z0-9_-]", "_", row["name"])+"__"
        rows.append({"name": clean(row["name"]), "state": row.get("status") if row.get("status") in STATES else "",
                     "tools": sorted(clean(name.removeprefix(start)) for name in tools if name.startswith(start))})
    at, before = store.cache("mcp/"+seat)
    # Every turn says it again.
    if before != rows or not 0 <= now-at < 300:
        store.cache_put("mcp/"+seat, now, rows)


def running(store, space, path):
    """The Claude chats of the Hub for this project that have said it."""
    found = []
    shown = targets.shown()
    workspace = targets.TARGETS.get(space)
    if not workspace or str(workspace.folder) != path:
        return found
    for target in shown:
        if space in (target.id, target.parent) and not target.ai:
            at, rows = store.cache("mcp/"+target.id)
            if rows is not None:
                found.append({"title": target.title, "controller": target.kind == "controller", "at": at, "servers": rows})
    return found


def commands(cfg, path):
    home = Path(cfg.get("home") or Path.home())
    folder = "~/"+quote(str(Path(path).relative_to(home))) if Path(path).is_relative_to(home) else quote(path)
    return {"claude": [f"cd {folder} && claude mcp list", f"cd {folder} && claude mcp add NAME -- PROGRAM", f"cd {folder} && claude mcp remove NAME"],
            "codex": ["codex mcp list", "codex mcp add NAME -- PROGRAM", "codex mcp remove NAME"]}


def view(store, cfg):
    at, found, reading = kept.get("mcp", lambda: look(cfg))
    listed = []
    for p in projects(cfg):
        shown = {} if p["private"] else {"servers": (found or {}).get(p["key"]), "running": running(store, p["space"], p["path"]), "commands": commands(cfg, p["path"])}
        listed.append({"key": p["key"], "title": p["title"], "space": p["space"], "private": p["private"], **shown})
    return {"at": at, "reading": reading, "projects": listed}
