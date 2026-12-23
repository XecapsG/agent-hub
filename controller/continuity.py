"""Reconnect an approved controller after idle unloading, without starting a turn."""
from contextlib import closing
from pathlib import Path
import sqlite3
import time

from hub.readonly import read_rows
from .context_stats import DB, digest
from .windows import TARGETS, resume_params
from .targets import STUDIOS, matches, resolve

DB_STATE = Path.home()/".codex/state_5.sqlite"
PREFIX = "controller/approved-reconnect/"


def register(store, target, thread):
    """Local controller operation after handover checks. Never exposed over HTTP."""
    if target not in TARGETS or not thread:
        raise ValueError("invalid role or controller")
    store.cache_put(PREFIX + target, time.time(), digest(thread))


def approved(target, path=DB):
    if target not in TARGETS:
        return None
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.1)) as db:
        row = db.execute("SELECT json_extract(value,'$') FROM cache WHERE name=?", (PREFIX+target,)).fetchone()
    return row[0] if row else None


def reconnect(client, target, host, root, read_pin=approved):
    pin = read_pin(target)
    if not pin or (target == "host" and (not host or digest(host) != pin)):
        return
    result = client.call("thread/loaded/list", {"limit":100})
    if any(digest(key) == pin for key in result["data"]):
        return pin
    if result.get("nextCursor"):
        raise ValueError("incomplete controller list")
    if target == "host":
        key = host
    else:
        project, _ = STUDIOS[target]
        roots = read_rows(DB_STATE, "SELECT id FROM threads WHERE cwd=? AND archived=0 "
                          "AND source NOT LIKE '%subagent%'", (str(project),))
        candidates = [k for k, in roots if digest(k) == pin]
        if len(candidates) != 1:
            raise ValueError("controller not registered")
        key = candidates[0]
        visible = {}
        resolve(client, target, visible)
        if visible:
            raise ValueError("another manager is loaded")

    def valid(meta):
        if meta.get("id") != key or meta.get("parentThreadId") or meta.get("archived") or meta.get("ephemeral"):
            return False
        return meta.get("cwd") == str(root) if target == "host" else matches(meta, target)

    meta = client.call("thread/read", {"threadId":key, "includeTurns":False})["thread"]
    if not valid(meta) or meta.get("status",{}).get("type") != "notLoaded":
        return pin
    resumed = client.call("thread/resume", resume_params(key, target, "manager"))
    if not valid(resumed["thread"]):
        raise ValueError("binding changed")
    return pin
