"""The owner's own words next to the tasks that followed them.

Built on read, without a model. A task belongs to the newest owner message that was sent before the
project's board created the task. That link is by time only. A controller can correct it with
`bin/hub align`, and only this correction is stored. Messages come from the Hub's own chat log, the
boards through the read-only collectors. No agent transcript is read.
"""
from collections import defaultdict
import json
import re
import time

from .collaboration import STATES, board, cards
from .config import english
from .names import room
from .store import Problem, require, string
from .system import timestamp
from .targets import workspace
from .work import PRIVATE

PAGE, UNDERSTOOD, TASKS, LABEL = 10, room(200), 40, room(60)


def listed(store, cfg, space, now, selected=None):
    """Every task of a project. For the host these are its plan pages and the controller's own list."""
    found = []
    for task, card in cards(board(store, cfg, space, selected=selected, history=False), space, now):
        created = timestamp(task.get("createdAt")) if space != "host" else None
        found.append({**{k: card[k] for k in ("id", "title", "owner", "state", "at")}, "created": created,
                      "held": bool(task.get("hold") or task.get("paused") or task.get("onHold"))})
    return found


def label(value):
    """Without a board, work is named by a short plain line."""
    require(isinstance(value, str) and 0 < len(value) <= LABEL and value == value.strip() and value.isprintable()
            and not PRIVATE.search(value), f"Give an id from bin/hub todo list, or describe the work in one line of at most {LABEL} characters, without paths or addresses.")
    return {"id": value, "title": value}


def named(store, cfg, space, idents):
    idents = list(dict.fromkeys(idents))
    require(len(idents) <= TASKS, f"Name at most {TASKS} tasks at a time.")
    if not idents:
        return []
    known = {t["id"]: {"id": t["id"], "title": t["title"]} for t in listed(store, cfg, space, time.time())}
    if space == "host":
        return [known.get(i) or label(i) for i in idents]
    missing = [str(i)[:40] for i in idents if i not in known]
    require(not missing, "Not on the task board: "+", ".join(missing[:5]))
    return [known[i] for i in idents]


def words(text):
    """The dispatch form wraps the owner's goal in fixed instructions. Show the goal."""
    try:
        packet = json.loads(text.rsplit("\n", 1)[-1])
        goal = packet["goal"] if packet["action"] == "create" else None
    except (ValueError, KeyError, TypeError, RecursionError):
        goal = None
    return f"Assigned task: {goal}" if isinstance(goal, str) else text


def linked(store, cfg, space, now, page=None):
    """Tasks by message id. None collects the tasks that no message explains."""
    sent = {}
    if space == "host" and page is not None:
        from .todos import snapshot
        # A later note can point to a task whose first message is on another page.
        ids = json.dumps([item["id"] for item in page])
        with snapshot(store) as db:
            later = db.execute("""SELECT DISTINCT message,todo FROM todo_log
                WHERE message IN (SELECT value FROM json_each(?)) AND todo IS NOT NULL""", (ids,)).fetchall()
            fixed = dict(db.execute("""SELECT task,message FROM task_origins WHERE space='host' AND message IS NULL
                UNION ALL SELECT task,message FROM task_origins WHERE space='host'
                AND message IN (SELECT value FROM json_each(?))""", (ids,)))
            # Keep confirmed labels even when a card has a future timestamp.
            notes = [f"T{r['todo']}" for r in later]
            fixed.update(db.execute("""SELECT task,message FROM task_origins WHERE space='host'
                AND task IN (SELECT value FROM json_each(?))""", (json.dumps(notes),)))
            selected = set(fixed) | set(notes)
            tasks = listed(store, cfg, space, now, selected)
    else:
        tasks = listed(store, cfg, space, now)
        with store.db() as db:
            fixed = {r["task"]: r["message"] for r in db.execute("SELECT task,message FROM task_origins WHERE space=?", (space,))}
            later = db.execute("SELECT DISTINCT message,todo FROM todo_log WHERE message IS NOT NULL AND todo IS NOT NULL").fetchall() if space == "host" else ()
            # Look up only the times the board needs, newest id first when two messages share a time.
            for task in tasks:
                at = task["created"]
                if space != "host" and at and at not in sent and task["id"] not in fixed:
                    row = db.execute("SELECT id FROM seat_messages WHERE seat=? AND role='owner' AND author IS NULL "
                                     "AND at<=? ORDER BY at DESC,id DESC LIMIT 1", (space, at)).fetchone()
                    sent[at] = row and row["id"]
    placed = defaultdict(list)
    if space == "host":
        plans = {t["id"]: t for t in tasks}
        tasks = [plans.get(i) or {"id": i, "title": i, "created": None} for i in fixed]
    for task in tasks:
        task["confirmed"] = task["id"] in fixed
        placed[fixed.get(task["id"], sent.get(task["created"]))].append(task)
    known = {t["id"]: t for t in tasks}
    for row in later:
        tid = f"T{row['todo']}"
        task = known.get(tid) or (plans.get(tid) and {**plans[tid], "confirmed": True})
        if task and task not in placed[row["message"]]:
            placed[row["message"]].append(task)
    return placed


def messages(store, space, before, size):
    from controller.seat import Log
    log = Log(store, space)
    rows = log.rows("m.role='owner' AND m.author IS NULL AND m.id<?", (before or 1 << 62,), "DESC", size+1)
    with store.db() as db:
        ids = [row["id"] for row in rows[:size]]
        notes = {r["message"]: r["understood"] for r in db.execute(f"SELECT message,understood FROM message_notes WHERE message IN ({','.join('?'*len(ids))})", ids)}
    items = []
    for row in rows[:size]:
        shown = log.view(row)["messages"][0]
        items.append({"id": row["id"], "at": row["at"], "text": words(shown["text"]), "said": shown.get("said", ""),
                      "files": len(shown.get("files", ())), "understood": notes.get(row["id"], "")})
    return items, items[-1]["id"] if len(rows) > size else None


def view(store, cfg, space, before=None, size=PAGE, now=None):
    now = now or time.time()
    items, more = messages(store, space, before, size)
    try:
        placed, problem = linked(store, cfg, space, now, items), ""
    except Problem as exc:
        # The owner's words stay readable while a board cannot be read.
        placed, problem = {}, str(exc)
    for item in items:
        item["tasks"] = sorted(placed.get(item["id"], ()), key=lambda t: t["created"] or 0)
    rest = placed.get(None, ())
    return {"space": space, "at": now, "problem": problem, "messages": items, "next": more,
            "others": {"total": len(rest), "open": sum(t.get("state") != "done" for t in rest)}}


def others(store, cfg, space):
    rest = linked(store, cfg, space, time.time(), ()).get(None, [])
    order = {state: i for i, state in enumerate(STATES)}
    return {"tasks": sorted(rest, key=lambda t: (order.get(t.get("state"), 0), -(t.get("at") or 0)))}


def place(db, actor, space, message, idents, now):
    """Store which message led to these tasks. Message 0 means that no message did."""
    if message and not db.execute("SELECT 1 FROM seat_messages WHERE id=? AND seat=? AND role='owner' AND author IS NULL", (message, space)).fetchone():
        raise Problem(404, f"This project has no such message from the owner. Run bin/hub align {space} to see the numbers.")
    db.executemany("INSERT OR REPLACE INTO task_origins VALUES(?,?,?,?,?)", [(space, i, message or None, now, actor) for i in idents])


def align(store, cfg, actor, space, message, idents=(), understood=None):
    """Record which message led to these tasks. Message 0 means that no message did."""
    workspace(space)
    require(type(message) is int and message >= 0)
    require(idents or message and understood is not None, "Give --task, or --understood for one message.")
    require(message or understood is None, "Work that no message asked for cannot have --understood.")
    if understood is not None:
        understood = string(understood, 2000).strip()
        require(len(understood) <= UNDERSTOOD and understood.isprintable(), f"--understood is one sentence of at most {UNDERSTOOD} characters.")
    tasks, now = named(store, cfg, space, idents), time.time()
    with store.db(True) as db:
        place(db, actor, space, message, [t["id"] for t in tasks], now)
        if understood is not None:
            db.execute("INSERT OR REPLACE INTO message_notes VALUES(?,?,?,?)", (message, understood, now, actor))
        confirmed = [r["task"] for r in db.execute("SELECT task FROM task_origins WHERE space=? AND message=? ORDER BY at,task",
                                                    (space, message))]
    return {"message": message, "confirmed": confirmed or [t["id"] for t in tasks]}


def recent(store, cfg, space):
    """What a controller needs to pick a message number."""
    workspace(space)
    return [{"id": m["id"], "at": time.strftime("%m-%d %H:%M", time.localtime(m["at"])), "text": english(" ".join(m["text"].split()))[:room(40)],
             "tasks": [t["id"] for t in m["tasks"]]} for m in view(store, cfg, space)["messages"]]


def route(store, cfg, method, path):
    match = re.fullmatch(r"/api/alignment/([a-z0-9-]{1,24})(?:/(others)|/before/([1-9][0-9]{0,17}))?", path)
    if not match or method != "GET":
        raise Problem(404, "There is nothing at this address")
    workspace(match[1])
    if match[2]:
        return others(store, cfg, match[1])
    return view(store, cfg, match[1], int(match[3] or 0))
