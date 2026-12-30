"""One table of context sizes. Launchers, the page and the CLI share its defaults.

Claude uses the size for compaction. bin/codex-window sets the Codex window
to that size and targets 85% for compaction. A size never grants work or duty.
"""
from contextlib import contextmanager
import re
import sqlite3
import sys
import time

from .store import Problem, require
from .targets import TARGETS, agent, bridged, shown

ROLES = ("manager", "worker", "reviewer")
# Claude Code accepts 100K to 1M. Codex publishes 872K for the current models. Below 200K a session is compacted too often.
LIMITS = {"claude": (200000, 1000000), "codex": (200000, 872000)}
FRESH = 90


def default(space, role, provider):
    if role == "manager":
        return 400000 if (space, provider) == ("host", "codex") else 500000
    return 400000 if provider == "claude" else 272000


def offered(space, role, provider):
    """An agent has one Claude session of its own, kept as `manager`, and no staff."""
    return (space in TARGETS and not bridged(space) and role in ROLES and provider in LIMITS and
            (not agent(space) or (role, provider) == ("manager", "claude")))


def check(space, role, provider):
    require(all(isinstance(v, str) for v in (space, role, provider)) and offered(space, role, provider),
            "Role or model missing. Settings unchanged. Check the role and model.")


def parse(text):
    """Accept 500000, 500k or 1m. `default` clears the saved value."""
    if text == "default":
        return None
    match = re.fullmatch(r"([0-9]{1,7})([kKmM]?)", str(text))
    require(match, "Invalid size. Settings unchanged. Check context help.")
    return int(match[1])*{"": 1, "k": 1000, "m": 1000000}[match[2].lower()]


def chosen(store, space, role, provider):
    """The owner's saved value, or None while the default applies."""
    check(space, role, provider)
    with store.db() as db:
        row = db.execute("SELECT size FROM context_sizes WHERE space=? AND role=? AND provider=?",
                         (space, role, provider)).fetchone()
    return row["size"] if row else None


def size(store, space, role, provider):
    return chosen(store, space, role, provider) or default(space, role, provider)


def save(store, actor, space, role, provider, value):
    check(space, role, provider)
    low, high = LIMITS[provider]
    require(value is None or type(value) is int and low <= value <= high,
            f"Size out of range. Settings unchanged. Choose {low//1000}K to {high//1000}K.")
    with store.db(True) as db:
        if value is None:
            db.execute("DELETE FROM context_sizes WHERE space=? AND role=? AND provider=?", (space, role, provider))
        else:
            db.execute("INSERT OR REPLACE INTO context_sizes VALUES(?,?,?,?,?,?)",
                       (space, role, provider, value, time.time(), actor))
    return listing(store)


@contextmanager
def heartbeat():
    """These numbers are only shown. A busy or full database must not end the session that reports them."""
    try:
        yield
    except sqlite3.OperationalError as exc:
        print("heartbeat skipped:", exc.sqlite_errorname, file=sys.stderr, flush=True)


def reset_time(now=None):
    """Keep a window reset separate from the end of a turn, which can prove delivery."""
    return (now, None) if now is not None else (time.time(), time.clock_gettime(time.CLOCK_BOOTTIME))


def observe(store, space, used, applied, busy=None, now=None, *, reset=None, last_input=None, tasks=0):
    """Numbers a live controller seat reported about itself. No text, no session id. `tasks`: commands it left running, see hub/going.py."""
    if space not in TARGETS or any(v is not None and (type(v) is not int or v < 0) for v in (used, applied, last_input, tasks)):
        raise Problem(400, "invalid observation")
    with heartbeat():
        value = {"used": used, "size": applied, "busy": busy}
        if last_input is not None:
            value["last_input"] = last_input
        if tasks:
            value["tasks"] = tasks
        if busy is False:
            value["reset"], value["reset_up"] = reset or reset_time(now)
        store.cache_put("context/live/"+space, now or time.time(), value)
        return True
    return False


def touch(store, space, now=None):
    """The seat process is still there. Keep the numbers the session reported."""
    with heartbeat(), store.db(True) as db:
        db.execute("UPDATE cache SET at=? WHERE name=?", (now or time.time(), "context/live/"+space))


def idle(store, space):
    with store.db(True) as db:
        db.execute("UPDATE cache SET value=json_remove(json_set(value,'$.busy',json('false'),'$.reset',?,'$.reset_up',?),"
                   "'$.turned_up','$.ended_up','$.answered_up') WHERE name=?", (*reset_time(), "context/live/"+space))


def live(store, space, now=None):
    at, value = store.cache("context/live/"+space)
    return {**value, "at": at, "fresh": -30 <= (now or time.time())-at <= FRESH, "until": at+FRESH} if value else None


def listing(store):
    with store.db() as db:
        saved = {(r["space"], r["role"], r["provider"]): r for r in db.execute("SELECT * FROM context_sizes")}
    rows, spaces = [], [t.id for t in shown() if not t.ai]
    for space in spaces:
        for role in ROLES:
            for provider, (low, high) in LIMITS.items():
                if role == "manager" and provider != "claude" or not offered(space, role, provider):
                    continue
                row, base = saved.get((space, role, provider)), default(space, role, provider)
                rows.append({"space": space, "role": role, "provider": provider, "default": base, "min": low,
                             "max": high, "size": row["size"] if row else base, "changed": row["at"] if row else None})
    return {"items": rows, "live": {space: live(store, space) for space in spaces}}
