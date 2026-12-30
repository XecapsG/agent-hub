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

from .collaboration import board, cards, task_order
from .config import english
from .names import room
from . import seal
from .store import OWNED, Problem, require, string
from .system import project_time
from .targets import workspace
from .work import PRIVATE

PAGE, UNDERSTOOD, TASKS, LABEL = 10, room(200), 40, room(60)


def listed(store, cfg, space, now, selected=None):
    """Every task of a project. For the host these are its plan pages and the controller's own list."""
    found = []
    for task, card in cards(board(store, cfg, space, selected=selected, history=False), space, now):
        created = project_time(task.get("createdAt")) if space != "host" else None
        found.append({**{k: card[k] for k in ("id", "title", "owner", "state", "at")}, "created": created,
                      "held": bool(task.get("hold") or task.get("paused") or task.get("onHold"))})
    return found


def label(value):
    """Without a board, work is named by a short plain line."""
    require(isinstance(value, str) and 0 < len(value) <= LABEL and value == value.strip() and value.isprintable()
            and not PRIVATE.search(value), f"Give an id from bin/hub todo list, or describe the work in one line of at most {LABEL} characters, without paths or addresses.")
    return {"id": value, "title": value}


def named(store, cfg, space, idents):
    idents = list(idents)
    require(all(isinstance(i, str) for i in idents))
    idents = list(dict.fromkeys(idents))
    require(len(idents) <= TASKS, f"Name at most {TASKS} tasks at a time.")
    if not idents:
        return []
    known = {t["id"]: {"id": t["id"], "title": t["title"]} for t in listed(store, cfg, space, time.time(), selected=idents)}
    if space == "host":
        return [known.get(i) or label(i) for i in idents]
    missing = [str(i)[:40] for i in idents if i not in known]
    require(not missing, "Not on the task board. Nothing linked. Check bin/hub todo list.")
    return [known[i] for i in idents]


def words(text):
    """The dispatch form wraps the owner's goal in fixed instructions. Show the goal."""
    try:
        packet = json.loads(text.rsplit("\n", 1)[-1])
        goal = packet["goal"] if packet["action"] == "create" else None
    except (ValueError, KeyError, TypeError, RecursionError):
        goal = None
    return f"Assigned task: {goal}" if isinstance(goal, str) else text


def thread(store, space, task, card):
    """Only stored links, for the owner's page. Never guess an origin from the time."""
    from controller.seat import Log
    from . import asks, todos
    uid = card["id"]
    number = todos.own(space, uid)
    with todos.snapshot(store) as db:
        items = asks.for_task(db, space, task, card)
        for r in db.execute("""SELECT id,title,summary,at FROM reports WHERE space=? AND tasks!='[]'
                            AND EXISTS (SELECT 1 FROM json_each(tasks) WHERE json_extract(value,'$.id')=?)""", (space, uid)):
            items.append({"kind": "report", "id": r["id"], "text": r["title"], "at": r["at"],
                          "summary": r["summary"] if len(r["summary"]) <= 220 else r["summary"][:219]+"…"})
        origin = db.execute("SELECT message FROM task_origins WHERE space=? AND task=?", (space, uid)).fetchone()
        first = origin and origin[0]
        log = Log(store, space)
        for r in db.execute(f"""SELECT id,text,said,at FROM seat_messages WHERE seat=? AND role='owner' AND {OWNED}
                            AND id IN (SELECT ? UNION SELECT message FROM todo_log WHERE todo=? AND message IS NOT NULL)""",
                            (space, first, number)):
            text = r["said"] or words(log.words(r["id"], r["text"])[0])
            items.append({"kind": "origin" if r["id"] == first else "message", "id": r["id"], "at": r["at"], "text": text})
    return sorted(items, key=lambda i: (-i["at"], i["kind"], -i["id"] if isinstance(i["id"], int) else 0))


def references(db, space, messages):
    """Task ids for a page of the chat. A note can link the original message a second time."""
    if not messages:
        return {}
    from . import todos
    ids = json.dumps(messages)
    rows = db.execute("""SELECT message,task FROM task_origins WHERE space=? AND message IN (SELECT value FROM json_each(?))
                        UNION SELECT message,?||todo FROM todo_log WHERE todo IS NOT NULL
                        AND message IN (SELECT value FROM json_each(?)) ORDER BY 1,2""", (space, ids, todos.name("", space), ids))
    valid = r"T?[1-9][0-9]{0,17}" if space == "host" else r"[a-zA-Z0-9_-]{1,30}"
    links = {}
    for message, ident in rows:
        if re.fullmatch(valid, ident):
            links.setdefault(message, []).append(ident)
    # In the order in which they were made. T9 comes before T10.
    return {message: sorted(found, key=lambda ident: (len(ident), ident)) for message, found in links.items()}


def linked(store, cfg, space, now, page=None):
    """Tasks by message id. None collects the tasks that no message explains."""
    from . import todos
    sent = {}
    if space == "host" and page is not None:
        # A later note can point to a task whose first message is on another page.
        ids = json.dumps([item["id"] for item in page])
        with todos.snapshot(store) as db:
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
            later = db.execute("SELECT DISTINCT message,todo FROM todo_log WHERE message IS NOT NULL AND todo IS NOT NULL").fetchall()
            # Look up only the times the board needs, newest id first when two messages share a time.
            for task in tasks:
                at = task["created"]
                if space != "host" and at and at not in sent and task["id"] not in fixed:
                    row = db.execute("SELECT id FROM seat_messages INDEXED BY seat_voice_at WHERE seat=? AND role='owner' AND "+OWNED+" "
                                     "AND at<=? ORDER BY at DESC,id DESC LIMIT 1", (space, at)).fetchone()
                    sent[at] = row and row["id"]
    placed, plans = defaultdict(list), {}
    if space == "host":
        plans = {t["id"]: t for t in tasks}
        tasks = [plans.get(i) or {"id": i, "title": i, "created": None} for i in fixed]
    for task in tasks:
        task["confirmed"] = task["id"] in fixed
        placed[fixed.get(task["id"], sent.get(task["created"]))].append(task)
    known = {t["id"]: t for t in tasks}
    for row in later:
        tid = todos.name(row["todo"], space)
        task = known.get(tid) or (plans.get(tid) and {**plans[tid], "confirmed": True})
        if task and task not in placed[row["message"]]:
            placed[row["message"]].append(task)
    return placed


def messages(store, space, before, size):
    from controller.seat import Log
    from .todos import needless
    log = Log(store, space)
    rows = log.rows(f"m.role='owner' AND {OWNED} AND m.id<?", (before or 1 << 62,), "DESC", size+1)
    with store.db() as db:
        ids = [row["id"] for row in rows[:size]]
        rest = needless(db, ids)
        notes = {r["message"]: r["understood"] for r in db.execute(f"SELECT message,understood FROM message_notes WHERE message IN ({','.join('?'*len(ids))})", ids)}
    items = []
    for row in rows[:size]:
        shown = log.view(row)["messages"][0]
        items.append({"id": row["id"], "at": row["at"], "text": words(shown["text"]), "said": shown.get("said", ""),
                      "files": len(shown.get("files", ())), "understood": notes.get(row["id"], ""), "nothing": rest.get(row["id"], [])})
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
    return {"tasks": sorted(rest, key=task_order)}


def place(db, actor, space, message, idents, now):
    """Store which message led to these tasks. Message 0 means that no message did."""
    if message and not (message := seal.number_here(db, space, message)):
        raise Problem(404, f"This project has no such message from the owner. Run bin/hub align {space} to see the numbers.")
    db.executemany("INSERT OR REPLACE INTO task_origins VALUES(?,?,?,?,?)", [(space, i, message or None, now, actor) for i in idents])
    return message


def align(store, cfg, actor, space, message, idents=(), understood=None):
    """Record which message led to these tasks. Message 0 means that no message did."""
    workspace(space)
    require(type(message) is int and message >= 0)
    require(idents or message and understood is not None, "Give --task, or --understood for one message.")
    require(message or understood is None, "No source message. Nothing marked. Leave out --understood.")
    if understood is not None:
        understood = string(understood, 2000).strip()
        require(len(understood) <= UNDERSTOOD and understood.isprintable(), f"Note not saved. Write --understood as one sentence of at most {UNDERSTOOD} characters.")
    tasks, now = named(store, cfg, space, idents), time.time()
    with store.db(True) as db:
        message = place(db, actor, space, message, [t["id"] for t in tasks], now)
        if understood is not None:
            db.execute("INSERT OR REPLACE INTO message_notes VALUES(?,?,?,?)", (message, understood, now, actor))
        confirmed = [r["task"] for r in db.execute("SELECT task FROM task_origins WHERE space=? AND message=? ORDER BY at,task",
                                                    (space, message))]
    return {"message": message, "confirmed": confirmed or [t["id"] for t in tasks]}


def recent(store, cfg, space):
    """What a controller needs to pick a message number."""
    workspace(space)
    return [{"id": m["id"], "at": time.strftime("%Y-%m-%d %H:%M%z", time.localtime(m["at"])), "text": english(" ".join(m["text"].split()))[:room(40)],
             "tasks": [t["id"] for t in m["tasks"]]} for m in view(store, cfg, space)["messages"]]


def route(store, cfg, method, path):
    match = re.fullmatch(r"/api/alignment/([a-z0-9-]{1,24})(?:/(others)|/before/([1-9][0-9]{0,17}))?", path)
    if not match or method != "GET":
        raise Problem(404, "Page not found. Nothing opened. Check the link on the home page.")
    workspace(match[1])
    if match[2]:
        return others(store, cfg, match[1])
    return view(store, cfg, match[1], int(match[3] or 0))
