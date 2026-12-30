"""Picture reviews a project publishes for the owner to compare.

The project writes artifacts/compare/index.json, newest set first, and one manifest.json per set. The Hub only
reads them. A picture is addressed by its row and column, so a browser never names a path. Its bytes must match
the manifest's hash.
"""
import base64
from datetime import datetime
import hashlib
import re
import sqlite3
import threading
import time

from . import thumbnails
from .collaboration import root_for
from .store import Problem, require
from .readonly import read_json
from .targets import ROWS

BASE = "artifacts/compare"
SPACES = tuple(ident for ident, row in ROWS.items() if row.get("pictures"))
IDENT = re.compile(r"[a-z0-9-]{1,40}")
KINDS = {"image/png", "image/jpeg", "image/webp"}
slots = threading.Semaphore(4)


def line(value, size=60):
    value = value if isinstance(value, str) else ""
    return "".join(c if c.isprintable() else " " for c in value).strip()[:size]


def moment(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def sets(cfg, space):
    if space not in SPACES:
        return []
    try:
        rows = read_json(root_for(cfg, space)/BASE/"index.json")["sets"]
        return [{"id": row["id"], "title": line(row.get("title")) or row["id"], "at": moment(row.get("at"))}
                for row in rows[:50] if isinstance(row, dict) and isinstance(row.get("id"), str) and IDENT.fullmatch(row["id"])]
    except (OSError, ValueError, KeyError, TypeError, RecursionError, Problem):
        return []


def manifest(cfg, space, ident):
    require(space in SPACES and IDENT.fullmatch(ident))
    try:
        data = read_json(root_for(cfg, space)/BASE/ident/"manifest.json")
        columns, rows, cells = data["columns"][:8], data["rows"][:12], data["cells"]
        if not columns or not rows or any(not isinstance(c, dict) for c in columns) or not isinstance(cells, list):
            raise ValueError()
    except FileNotFoundError:
        raise Problem(404, "Picture set not ready. Nothing shown. Open it later.") from None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise Problem(503, "Picture list unreadable. Nothing shown. Ask the controller to check the list.") from None
    return data, columns, rows, cells


def cell(cells, row, column):
    try:
        item = cells[row][column]
    except (IndexError, TypeError, KeyError):
        return None
    return item if isinstance(item, dict) and isinstance(item.get("path"), str) else None


def review(cfg, space, ident):
    data, columns, rows, cells = manifest(cfg, space, ident)
    size = lambda value: value if type(value) is int and 0 < value < 100000 else None
    return {"id": ident, "title": line(data.get("title")) or ident, "at": moment(data.get("at")),
            "note": line(data.get("note"), 400), "rows": [line(r) for r in rows],
            "columns": [{k: line(c.get(k)) for k in ("label", "author", "version")} for c in columns],
            "cells": [[(item := cell(cells, r, c)) and {"width": size(item.get("width")), "height": size(item.get("height")),
                                                        "tag": line(item.get("sha256"), 12)}
                       for c in range(len(columns))] for r in range(len(rows))]}


def image(store, cfg, space, ident, row, column, small, tag=None):
    from controller import media
    item = cell(manifest(cfg, space, ident)[3], row, column)
    root = root_for(cfg, space)
    path = media.relative(item["path"], root) if item else None
    if not path or path.parts[0] != "artifacts":
        raise Problem(404, "Picture missing. Nothing shown. Refresh the picture list.")
    if tag is not None and tag != line(item.get("sha256"), 12):
        raise Problem(409, "The picture does not match its list, so it is not shown. Please ask the project’s controller to check.")
    name = "picture/v1/"+str(item.get("sha256"))
    if small:
        _, kept = store.cache(name)
        if kept:
            return "image/png", base64.b64decode(kept)
    try:
        kind, data = media.local_file(root, path)
    except (OSError, ValueError):
        raise Problem(404, "Picture moved or over 8 MB. No preview shown. Ask the controller to check the original.") from None
    if kind not in KINDS or hashlib.sha256(data).hexdigest() != item.get("sha256"):
        raise Problem(409, "The picture does not match its list, so it is not shown. Please ask the project’s controller to check.")
    if not small:
        return kind, data
    try:
        with slots:
            preview = thumbnails.encode(data)
    except (OSError, ValueError, thumbnails.subprocess.SubprocessError):
        return kind, data
    try:
        store.cache_put(name, time.time(), base64.b64encode(preview).decode())
    except sqlite3.OperationalError:
        pass  # A busy or full cache need not hide the preview we already made.
    return "image/png", preview


def summary(store, cfg, actor, space):
    """The newest set for the sidebar, whether this owner has opened it, and whether they put it away in the host."""
    newest = next(iter(sets(cfg, space)), None)
    if not newest:
        return None
    _, seen = store.cache(f"picture/seen/{space}/{actor}")
    _, away = store.cache(f"picture/away/{space}/{actor}")
    return {**newest, "fresh": seen != newest["id"], "away": away == newest["id"]}


def route(store, cfg, actor, method, path, body):
    match = re.fullmatch(r"/api/pictures/([a-z0-9-]{1,24})(?:/([a-z0-9-]{1,40}))?", path)
    if not match or match[1] not in SPACES:
        raise Problem(404, "Page not found. Nothing opened. Check the link on the home page.")
    space, ident = match.groups()
    if method == "GET":
        return review(cfg, space, ident) if ident else {"sets": sets(cfg, space)}
    require(method == "POST" and ident and body in ({"seen": True}, {"away": True}, {"away": False}))
    if any(item["id"] == ident for item in sets(cfg, space)[:1]):
        # Only this set is put away. The next one shows up again, and the project's own list always keeps the entry.
        name, value = ("seen", ident) if "seen" in body else ("away", ident if body["away"] else None)
        store.cache_put(f"picture/{name}/{space}/{actor}", time.time(), value)
    return {}
