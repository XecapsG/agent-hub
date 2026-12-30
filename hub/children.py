"""Recover Codex helper activity for controller processes that are already running.

Only parent/child IDs, validated settings, turn times and last activity times are used.
An open parent-child relation allows future work. Only an active recent turn counts.
"""
import json
import sqlite3
import time

from . import health, shifts
from .readonly import read_rows
from .store import dump

KEY = "codex-children/"
FRESH = 10
LIMIT = 512
COLUMNS = {"thread_spawn_edges":{"parent_thread_id","child_thread_id","status"},
           "threads":{"id","model","reasoning_effort","updated_at","archived"}}


def family(home, parent, now):
    path = home/".codex/state_5.sqlite"
    query = """SELECT e.child_thread_id,e.status,t.model,t.reasoning_effort,t.updated_at
               FROM thread_spawn_edges e JOIN threads t ON t.id=e.child_thread_id
               WHERE e.parent_thread_id=? AND t.archived=0 AND t.updated_at>?
               ORDER BY t.updated_at DESC LIMIT ?"""
    try:
        rows = read_rows(path, query, (parent, int(now-health.KEEP), LIMIT+1), COLUMNS)
    except sqlite3.OperationalError as exc:
        if "no such table: thread_spawn_edges" not in str(exc):
            raise
        rows = []
    if rows:
        return rows, "relations"
    # Earlier clients wrote the parent into structured session metadata. No title, first
    # message, transcript or tool arguments may enter this query or the resulting records.
    source = read_rows(path, """SELECT id,source,model,reasoning_effort,updated_at FROM threads
                        WHERE archived=0 AND updated_at>? AND source>='{"sub' AND source<'{"suc'
                        ORDER BY updated_at DESC LIMIT ?""", (int(now-health.KEEP), LIMIT+1),
                       {"threads":COLUMNS["threads"] | {"source"}})
    for ident, encoded, model, effort, updated in source:
        if not isinstance(encoded,str) or len(encoded)>4096:
            continue
        try:
            obj = json.loads(encoded)
            group = obj.get("subagent") or obj.get("subAgent")
            if group["thread_spawn"]["parent_thread_id"] == parent:
                rows.append((ident,"open",model,effort,updated))
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
            continue
    return rows, "sessions"


def observe(home, parent, now):
    from . import crew
    rows, source = family(home, parent, now)
    result = {}
    candidates = {ident: (status, model, effort, updated) for ident,status,model,effort,updated in rows
                  if isinstance(ident,str) and crew.THREAD.fullmatch(ident) and ident != parent
                  and status in ("open","closed") and health.number(updated) is not None and updated<=now+30}
    if candidates:
        history = home/".codex/thread_history_1.sqlite"
        marks = ",".join("?"*len(candidates))
        # Only the newest turn of each helper is evidence. Earlier abandoned turns stay ignored.
        turns = read_rows(history, f"""SELECT thread_id,started_at,completed_at FROM thread_turns AS t
                          WHERE thread_id IN ({marks}) AND rollout_ordinal=(SELECT max(rollout_ordinal)
                          FROM thread_turns WHERE thread_id=t.thread_id)""", tuple(candidates), health.NUMBERS)
        running = {}
        signs = dict(read_rows(history, f"""SELECT thread_id,max(created_at_ms) FROM thread_items
                               WHERE thread_id IN ({marks}) GROUP BY thread_id""",tuple(candidates),health.NUMBERS))
        for ident, start, end in turns:
            if health.number(start) is None or not 0 < start <= now+30:
                continue
            status, model, effort, updated = candidates[ident]
            last = signs.get(ident)
            sign = max(start, updated, last/1000 if type(last) is int else 0)
            if sign > now+30 or end is not None and (health.number(end) is None or not start <= end <= now+30):
                continue
            if end is None and (status != "open" or now-sign >= health.OLD):
                continue
            key = health.reference("codex",ident)
            result[key] = dict(start=start, end=end, sign=sign, model=health.codex_model(model),
                               effort=effort if effort in crew.EFFORTS else None)
            if end is None:
                running[ident] = result[key]
        # Its whole conversation, not only this turn: time worked and compactions, from the same numbers as for every other session.
        for ident, counts in health.history(home, list(running)).items():
            worked, busy = counts["worked"], counts["busy"]
            running[ident]["worn"] = dict(worked=None if worked is None or busy is None else worked+max(0, now-busy),
                                          compactions=len(counts["cuts"]), since=counts["since"])
    return dict(source=source, linked=len(candidates), items=result)


def refresh(hub, home, now=None):
    """Reconcile only positive evidence, never clear a missing reading or another provider."""
    now = time.time() if now is None else now
    with hub.db() as db:
        seats = db.execute("""SELECT seat,id,thread FROM shifts WHERE holder='codex' AND state='on'
                              AND thread IS NOT NULL AND thread<>''
                              AND id IN (SELECT max(id) FROM shifts GROUP BY seat)""").fetchall()
    for seat, shift, parent in seats:
        if seat not in shifts.TARGETS or not isinstance(parent,str) or not parent:
            continue
        try:
            observed = observe(home, parent, now)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            continue
        with hub.db(True) as db:
            row = shifts.current(db,seat)
            if row["id"] != shift or row["thread"] != parent or row["state"] != "on":
                continue
            recent = db.execute("SELECT at FROM cache WHERE name IN (?,?) ORDER BY at DESC LIMIT 1",
                                (KEY+seat, "helpers/live/"+seat)).fetchone()
            if recent and recent[0] > now:
                continue
            stamp = max(row["began"] or row["at"],row["at"])
            accepted = {}
            for ref,item in observed["items"].items():
                start, end = item["start"], item["end"]
                if start < stamp-30:
                    continue
                old = db.execute("SELECT started,ended,kind FROM helpers WHERE seat=? AND ident=?", (seat,ref)).fetchone()
                if not old:
                    db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES(?,?,'codex',?,?,?)",
                               (seat,ref,"Codex "+ref[:6],start,end))
                elif old["kind"] != "codex" or old["started"] > now+30:
                    continue
                elif (old["ended"] is not None and (start < old["ended"] or start <= old["started"])) or \
                        (end is not None and end < old["started"]):
                    # A replay rounded to whole seconds cannot undo a more recent
                    # start or completion from the controller. Keep the count in
                    # sync without attributing the old turn's model to a new one.
                    if (start, end) != (old["started"], old["ended"]):
                        item = dict(start=old["started"], end=old["ended"], sign=old["ended"] or old["started"],
                                    model=None, effort=None)
                elif end is not None or start > old["started"] or start < old["started"]-2:
                    # The word of the controller can come seconds after the turn has begun. It is the same open turn.
                    db.execute("UPDATE helpers SET started=?,ended=? WHERE seat=? AND ident=?",(start,end,seat,ref))
                accepted[ref] = item
            db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES(?,?,?)",
                       (KEY+seat,now,dump({**observed,"items":accepted,"shift":shift})))


def status(hub, seat, duty):
    at, info = hub.cache(KEY+seat)
    if not info or info.get("shift") != duty["id"] or duty["holder"] != "codex":
        return None
    now = time.time()
    if at is None or not 0 <= now-at < FRESH:
        return None
    rows = info["items"]
    if (info["linked"] and not rows) or any(i["end"] is None and not -30 <= now-i["sign"] < health.OLD for i in rows.values()):
        return None
    # A stop from the controller takes effect even before the next history read.
    with hub.db() as db:
        live = {r[0] for r in db.execute("SELECT ident FROM helpers WHERE seat=? AND kind='codex' AND ended IS NULL", (seat,))}
    return {"at":at,"linked":info["linked"],"recorded":len(rows),
            "active":sum(ref in live and i["end"] is None for ref,i in rows.items())}
