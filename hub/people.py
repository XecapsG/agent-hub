"""How many work, wait, have finished and could still start, once for every place that shows it.

The cards, the lists, the button, the left list and the window for setting the agents all take these numbers, so they cannot
differ. Who works comes from crew.join(). The places come from the owner's plan, if there is one (staffing.overview()).
A place that is only reserved is no worker: it waits, or its result is ready and nobody has taken it yet.
"""
from collections import Counter
import json
import time

from . import shifts
from .store import Problem

IDLE = {"idle", "told", "unknown"}
WAITS, HELD = ("reserved", "queued", "checking", "ready"), ("completed", "failed", "unconfirmed")


def places(row, working, unknown):
    """One account: its places add up to the limit, unless more helpers work than the plan has places."""
    states = row.get("states") or {}
    done, failed, unsure = (states.get(kind, 0) for kind in HELD)
    unsure = max(unsure, unknown, unsure+states.get("working", 0)-working)
    # Without a report of its own a place waits until a helper of this account is seen at work.
    occupied = row.get("occupied", row["reserved"])
    silent = occupied-sum(states.values())-max(0, working+unsure-states.get("working", 0)-states.get("unconfirmed", 0))
    waiting = sum(states.get(kind, 0) for kind in WAITS)+max(0, silent)
    taken = max(occupied, working+waiting+done+failed+unsure)
    return {"working": working, "waiting": waiting, "done": done, "failed": failed, "unsure": unsure,
            "limit": row["limit"], "free": None if row["limit"] is None else max(0, row["limit"]-taken)}


def count(crew, plan=None, finished=0):
    """`finished`: helpers that ended in the last 24 hours. `plan`: the accounts of this project with their places."""
    people = {row["key"]: row for row in crew.get("rows") or ()}.values()
    active = [row for row in people if not row.keys() & IDLE]
    lead = any("controller" in row for row in active)
    chats = sum("chat" in row and "controller" not in row for row in active)
    def by_ai(rows):
        return Counter(row.get("ai", "") for row in rows if not row.keys() & {"controller", "chat"})
    busy, unknown = by_ai(active), by_ai(row for row in people if "unknown" in row)
    planned = (plan or {}).get("accounts", {})
    limits = [row["limit"] for row in planned.values()]
    # Helpers of an account that the plan does not name still work. It has no places.
    accounts = {name: places(planned.get(name, {"limit": None, "reserved": 0}), busy[name], unknown[name]) for name in {**planned, **busy, **unknown}}
    total = {kind: sum(row[kind] for row in accounts.values()) for kind in ("waiting", "done", "failed", "unsure")}
    known = (bool(limits) or (plan or {}).get("limit") == 0) and None not in limits
    partial = bool(total["unsure"] or any(crew.get(k) for k in ("partial", "other", "omitted", "unknown", "told")))
    return {"partial": partial, "working": len(active), "controller": lead, "chats": chats, "helpers": len(active)-lead-chats, **total, "finished": finished,
            "limit": sum(limits) if known else None, "free": sum(accounts[name]["free"] for name in planned) if known else None,
            "accounts": accounts}


def latest(db, now=None):
    """One short-lived sample for all controller readers. Absence means unknown."""
    row = db.execute("SELECT at,value FROM cache WHERE name='people'").fetchone()
    if row and 0 <= (time.time() if now is None else now)-row[0] < 10:
        return json.loads(row[1])
    return {}


def quota_waits(db, now):
    """Only a hold for this duty and an outstanding message explains a quota wait."""
    from controller import hook
    waiting = set()
    for name, value in db.execute("SELECT name,value FROM cache WHERE at<=? AND (name GLOB ? OR name GLOB ?)",
                                  (now, hook.HOLDS+"*", hook.QUOTA+"*")):
        space = name.rsplit("/", 1)[-1]
        duty = shifts.current(db, space)
        if duty["state"] != "on":
            continue
        try:
            note = json.loads(value)
            if not note:
                continue
            if name.startswith(hook.HOLDS):
                shift, holds = note
                if shift == duty["id"] and duty["holder"] == "codex" and any(
                        reason == "quota" and db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND id=? AND role='owner' "
                                                       "AND stopped IS NULL AND delivered IS NULL", (space, number)).fetchone()
                        for number, reason in holds):
                    waiting.add(space)
            elif duty["holder"] == "claude":
                from controller import renewal
                if renewal.quota_pending(db, space, renewal.pinned(space), note, duty):
                    waiting.add(space)
        except (Problem, OSError, ValueError, TypeError):
            continue
    return waiting


def reason(counts, p, questions, quota):
    if quota:
        return "quota"
    if counts["paused"] and not (counts["queued"] or counts["quiet"] or counts["yours"]):
        return "paused"
    if counts["yours"] or questions and not counts["queued"]:
        return "owner"
    if counts["quiet"]:
        return "quiet"
    if counts["queued"] or p["waiting"]:
        return "paused" if p["limit"] == 0 else "not_started"
    if counts["blocked"]:
        return "blocked"
    if counts["review"]:
        return "review"
    return "finished" if counts["done"] or p["done"] or p["finished"] else "not_started"
