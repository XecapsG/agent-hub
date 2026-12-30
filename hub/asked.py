"""How a task that the owner gave is handled: its plan, the step it is at, roughly when, and what came of it.

Every single request in a message of the owner is one task, see todos.py. For each of them, and for a task of a project's own board that is linked
to a message, the controller keeps here two to six short steps with who does each, and a rough time in its own words. The times are estimates. When
one has passed, the page says so and the controller is told once. A message that nobody has sorted is named to the controller once, when its turn
is over. Only when that brought nothing the page Tasks shows it, see unheard(). The same notes name what hub/moving.py finds: a task that waits for
the owner although no question is open, and two tasks that look like the same one.
"""
from datetime import datetime, timedelta
import json
import re
import time
import uuid
from zoneinfo import ZoneInfo

from .names import SETTINGS, room
from .store import OWNED, Problem, dump, require, string
from .targets import HUB, TARGETS, workspace, workspaces
from .work import plain

FEW, MOST = 2, 6  # Steps of a plan.
STEP, ROUGH, RESULT = room(40), room(30), room(110)
WAIT = 120  # Seconds that a rough time may be over before it counts.
SINCE, TOLD, REF, GONE = "tasks/since", "tasks/told/", "note/tasks/", "task-drop/"
OWNER_SAID = "The owner no longer needs this."  # The page has its own words for it.
HEARD = 5  # Messages for which the page of a project shows what came of them.
PATIENCE, MOVING = 3600, 6  # Seconds until a message counts as forgotten although no note was possible, and tasks in work that one project shows.
# A question in one short sentence that asks for no work: its answer in the chat is all it wanted.
QUESTION = re.compile(r"[?]$|^(?:what|how|when|why|who|where|which|is|are|did|does|do|has|have|was|were)\b", re.I)
REQUEST = re.compile(r"\b(?:please|can you|could you|would you|why not|make|fix|add|change|remove|build|show me)\b", re.I)
CLOCK = re.compile(r"(?:(today|tomorrow|tonight|\d{4}-\d\d-\d\d) )?(\d{1,2})(?::(\d\d))?(?: ?([ap])\.?m\.?)?", re.I)
DAYS = {"today": 0, "tonight": 0, "tomorrow": 1}
UNSORTED = f"""SELECT id,at,text,said,delivered FROM seat_messages INDEXED BY seat_voice_at WHERE seat=? AND role='owner' AND {OWNED} AND stopped IS NULL AND at>=?
 AND id NOT IN (SELECT message FROM task_origins WHERE space=? AND message IS NOT NULL)
 AND id NOT IN (SELECT message FROM todo_log WHERE message IS NOT NULL)
 AND id NOT IN (SELECT message FROM asks WHERE message IS NOT NULL)
 AND id NOT IN (SELECT message FROM ask_notes WHERE message IS NOT NULL) ORDER BY id"""


# ---- rough times

def zone():
    name = (SETTINGS["morning"] or {}).get("zone")
    return ZoneInfo(name) if name else None


def rough(words, now=None):
    """What the controller expects: a time of day, a day, or words such as "after the merge", which no clock can judge."""
    words, now = string(words, 200).strip(), time.time() if now is None else now
    words = re.sub(r"^(?:about|around|at|by) ", "", words, flags=re.I)
    if not words:
        return None
    here = datetime.fromtimestamp(now, zone())
    late = "This time has passed. Give a later one."
    if span := re.fullmatch(r"in (\d{1,3}) ?(min(?:ute)?s?|h(?:ours?)?|days?)", words, re.I):
        return {"at": now+int(span[1])*{"m": 60, "h": 3600, "d": 86400}[span[2][0].lower()]}
    if words.lower() in DAYS:
        day = here+timedelta(days=DAYS[words.lower()])
        return {"at": day.replace(hour=23, minute=59, second=0, microsecond=0).timestamp(), "day": words.lower()}
    match = CLOCK.fullmatch(words)
    if match and (match[3] or match[4]):
        day, hour, minute, half = match[1], int(match[2]), int(match[3] or 0), (match[4] or "").lower()
        require(minute < 60 and (1 <= hour <= 12 if half else hour < 24), "Give a time such as 7:30 PM or 19:30.")
        hour = hour % 12+12*(half == "p") if half else hour
        if day and day.lower() not in DAYS:
            try:
                date = datetime.fromisoformat(day)
            except ValueError:
                raise Problem(400, "Give a date such as 2027-01-31 9:00.") from None
            at = here.replace(year=date.year, month=date.month, day=date.day, hour=hour, minute=minute, second=0, microsecond=0)
        else:
            at = (here+timedelta(days=DAYS[(day or "today").lower()])).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if not day and at.timestamp() <= now:
                at += timedelta(days=1)  # "1 AM" in the evening means the coming night. "7 PM" at eight does not.
                require(at.timestamp()-now < 12*3600, late)
        require(at.timestamp() > now, late)
        return {"at": at.timestamp()}
    from .todos import line
    return {"words": line(words, ROUGH, "A rough time")}


def spoken(guess):
    """For the controller. The page writes the time for the owner's own clock."""
    if not guess or "words" in guess or "day" in guess:
        return (guess or {}).get("words") or (guess or {}).get("day") or ""
    at = datetime.fromtimestamp(guess["at"], zone())
    return "about "+at.strftime("%-I:%M %p" if at.date() == datetime.now(zone()).date() else "%Y-%m-%d %-I:%M %p")


def guess(plan, begun):
    """The estimate that counts now: when it begins, or when it is done."""
    return (None if begun else plan["starts"]) or plan["ends"]


def late(plan, begun, now):
    found = guess(plan, begun)
    return bool(found and found.get("at") and now-found["at"] > WAIT)


# ---- what the controller writes

def opened(row):
    return {**{k: json.loads(row[k]) if row[k] else None for k in ("steps", "starts", "ends", "link")}, "step": row["step"], "result": row["result"],
            "runs": row["runs"], "at": row["at"], "stepped": row["stepped"], "effort": row["effort"], "effortTold": row["effort"] == row["effort_known"]}


def plans(db, space):
    return {row["task"]: opened(row) for row in db.execute("SELECT * FROM task_plans WHERE space=?", (space,))}


def known(store, cfg, space, uid):
    """The id as it is stored, and whether the task stands on the list of the Hub."""
    from . import alignment, todos
    prefix = todos.name("", space)
    uid = prefix+uid if re.fullmatch("[1-9][0-9]{0,14}", uid) else prefix+uid[1:] if uid[:1] == prefix.lower() else uid
    if (number := todos.own(space, uid)) is None:
        require(space != "host", "Ids look like T12.")
        alignment.named(store, cfg, space, [uid])
        return uid, False
    with store.db() as db:
        require(db.execute("SELECT 1 FROM todos WHERE id=? AND space=?", (number, space)).fetchone(), "There are no such tasks: "+uid)
    return uid, True


def keep(db, actor, space, uid, now, **changed):
    db.execute("INSERT OR IGNORE INTO task_plans(space,task,at,actor) VALUES(?,?,?,?)", (space, uid, now, actor))
    changed.update(at=now, actor=actor)
    db.execute(f"UPDATE task_plans SET {','.join(k+'=?' for k in changed)} WHERE space=? AND task=?", (*changed.values(), space, uid))


def steps(texts):
    from .todos import WHO, line
    require(FEW <= len(texts) <= MOST, f"A plan has {FEW} to {MOST} short steps. Write each as \"step | who\".")
    found = []
    for text in texts:
        step, _, who = string(text, 1000).partition("|")
        step = line(step, STEP, "A step")
        require(step, "Give each step a few words.")
        found.append({"text": step, "who": line(who, WHO, "The name")})
    return found


def plan(store, cfg, actor, space, uid, texts=(), by=None, begin=None, now=None, runs=None):
    """`bin/hub todo plan`. What is left out stays as it was. `runs`: the program that does it, by its name in hub/moving.py."""
    from . import moving
    now = time.time() if now is None else now
    require(texts or by is not None or begin is not None or runs is not None, "Give the steps, --by, --begin or --runs.")
    uid, own = known(store, cfg, space, uid)
    changed = {**({"steps": dump(steps(texts))} if texts else {}), **({"runs": moving.known(runs)} if runs is not None else {})}
    for key, words in (("ends", by), ("starts", begin)):
        if words is not None:
            changed[key] = dump(found) if (found := rough(words, now)) else ""
    with store.db(True) as db:
        keep(db, actor, space, uid, now, **changed)
        db.execute("UPDATE task_plans SET step=min(step,json_array_length(steps)) WHERE space=? AND task=?", (space, uid))
        if own and db.execute("SELECT 1 FROM todos WHERE id=? AND state='doing'", (int(uid[1:]),)).fetchone():
            db.execute("UPDATE task_plans SET step=1 WHERE space=? AND task=? AND step=0 AND steps!='[]'", (space, uid))
        return {"id": uid, **told(plans(db, space)[uid], "queued")}


def step(store, cfg, actor, space, uid, number, now=None):
    """`bin/hub todo step`. A task that waits to begin has begun with it."""
    from . import todos
    now = time.time() if now is None else now
    uid, own = known(store, cfg, space, uid)
    with store.db() as db:
        found = plans(db, space).get(uid)
    require(found and found["steps"], f"{uid} has no plan yet. Enter it with `todo plan {uid} \"step | who\" \"step | who\" --by \"7:30 PM\"`.")
    require(1 <= number <= len(found["steps"]), f"The plan of {uid} has {len(found['steps'])} steps. When all are done: `todo done {uid} --result \"...\"`.")
    if own:
        with store.db() as db:
            state = db.execute("SELECT state FROM todos WHERE id=?", (int(uid[1:]),)).fetchone()[0]
        if state != "doing":
            todos.change(store, actor, "start", [uid], space=space, step=True)
    with store.db(True) as db:
        # Another step is a sign of work. The same one again is not, and no new estimate either.
        keep(db, actor, space, uid, now, step=number, **({"stepped": now} if number != found["step"] else {}))
        return {"id": uid, **told(plans(db, space)[uid], "active")}


def outcome(cfg, space, result, link):
    """--result and --link of `bin/hub todo done`, checked before anything is written. What was not given stays as it was."""
    from .reports import target
    from .todos import line
    if result is None and link is None:
        return None
    return {**({} if result is None else {"result": line(result, RESULT, "The result")}),
            **({} if link is None else {"link": dump(target(cfg, space, link)) if link else ""})}


def moved(db, actor, space, idents, verb, now, result):
    """What another state means for the plan, in the same transaction. The tasks that keep a result of their own, since one for several would
    replace it. A result that is replaced goes into the log."""
    from .todos import CAME, own
    kept, had = [], {r["task"]: r for r in db.execute("SELECT task,result,link FROM task_plans WHERE space=?", (space,))} if result else {}
    for uid in idents if result else ():
        old = {k: had[uid][k] if uid in had else "" for k in ("result", "link")}
        new = {k: v for k, v in result.items() if v != old[k]}
        if any(old[k] for k in new):
            if len(idents) > 1:
                kept.append(uid)
                continue
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'','',?,?,?)", (own(space, uid), CAME+dump(old), now, actor))
        if new:
            keep(db, actor, space, uid, now, **new)
    if verb == "start":
        db.executemany("UPDATE task_plans SET step=1,at=?,stepped=? WHERE space=? AND task=? AND step=0 AND steps!='[]'", [(now, now, space, uid) for uid in idents])
    return kept


def run(store, cfg, actor, args, space):
    if args.verb == "step":
        return step(store, cfg, actor, space, args.id, args.number)
    return plan(store, cfg, actor, space, args.id, args.steps, args.by, args.begin, runs=args.runs)


def present(plan):
    """The step at which a task stands, or its first one, and who does it. For a new controller."""
    if not plan or not plan["steps"]:
        return ""
    step = plan["steps"][max(0, plan["step"]-1)]
    return (f"step {plan['step']} of {len(plan['steps'])}: " if plan["step"] else f"first of {len(plan['steps'])} steps: ")+" | ".join(filter(None, (step["text"], step["who"])))


def told(plan, state, now=None):
    """The plan in `bin/hub todo list`."""
    if not plan or state in ("done", "dropped"):
        return {}
    begun = state not in ("todo", "queued")
    found = {"step": f"{plan['step']} of {len(plan['steps'])}: {plan['steps'][plan['step']-1]['text']}" if plan["step"] else f"{len(plan['steps'])} planned" if plan["steps"] else "",
             "begins": "" if begun else spoken(plan["starts"]), "done": spoken(plan["ends"]), "runs": plan["runs"],
             "effort": plan.get("effort") and plan["effort"]+", chosen by the owner",
             "late": "Give a new rough time" if late(plan, begun, now or time.time()) else ""}
    return {k: v for k, v in found.items() if v}


# ---- what the page shows

def since(db):
    """Older messages were sorted, or not, before the page asked for it. Only later ones count as not arranged yet."""
    row = db.execute("SELECT value FROM cache WHERE name=?", (SINCE,)).fetchone()
    return json.loads(row[0]) if row else float("inf")


def begin(store):
    if store.cache(SINCE)[1] is None:
        store.cache_put(SINCE, time.time(), time.time())


def unsorted(db, space):
    return db.execute(UNSORTED, (space, since(db), space)).fetchall()


def words(store, space, row, size=None):
    """The owner's own words, without the list of files below them."""
    from controller.seat import Log
    from .alignment import words as goal
    text = row["said"] or goal(Log(store, space).words(row["id"], row["text"])[0])
    return text if size is None else (short := " ".join(text.split()))[:size]+("…" if len(short) > size else "")


def facts(db, space):
    """For every task of a workspace: its plan, the message it came from, and the newest report on it."""
    found = {}
    for row in db.execute("SELECT id,title,tasks FROM reports WHERE space=? AND tasks!='[]' ORDER BY id", (space,)):
        found.update({task["id"]: {"id": row["id"], "title": row["title"]} for task in json.loads(row["tasks"])})
    gone = {row[0].split("/")[1] for row in db.execute("SELECT ref FROM seat_messages WHERE seat=? AND ref GLOB ?", (space, GONE+"*"))}
    origins = {row["task"]: row["message"] for row in db.execute("SELECT task,message FROM task_origins WHERE space=? AND message IS NOT NULL", (space,))}
    return plans(db, space), origins, {uid: {"report": found.get(uid), "gone": uid in gone} for uid in {*found, *gone}}


def shown(row, plan, origin, more, space):
    """What a row of the page Tasks says about a task beyond its state."""
    from . import todos
    item, more = {}, more or {}
    if origin:
        item["from"] = origin
    elif space != "host" and not todos.own(space, row["id"]):
        item["board"] = True  # A ticket that the project made for itself.
    if row["state"] == "done":
        if origin:
            item["said"] = (plan or {}).get("result") or row["said"]
            if ways := links(plan, more, space, row["id"]):
                item["links"] = ways
        return item
    if todos.own(space, row["id"]):
        item["listed"] = True  # Its controller plans it here. A task of a project's own board may have its plan there.
    elif more.get("gone"):
        item["leaving"] = True
    if plan:
        if plan["steps"]:
            item.update(steps=len(plan["steps"]), step=plan["step"], doing=plan["steps"][max(0, plan["step"]-1)]["text"])
        item.update({key: plan[key] for key in ("starts", "ends", "effort") if plan[key]})
    return item


def links(plan, more, space, uid):
    """The ways to a result: the one that the controller named, and the newest report on the task."""
    named = [plan["link"]] if plan and plan["link"] else []
    report = more.get("report")
    return named+([{"name": "", "kind": "page", "to": f"briefing/reports/{space}/{report['id']}", "who": ""}] if report else [])


def view(store, space, rows, now, day=None):
    """What the page Tasks says about one project: how many tasks are in which of the five words, those in work, and forgotten messages."""
    from .moving import LANES
    # What a project noted for itself counts while somebody is on it, or when it has a question. The rest of its board is only a number.
    count = [t for t in rows if not t.get("board") or t["lane"] in ("now", "yours")]
    count = [t for t in count if t["lane"] != "done" or t["group"] == "done" and t["at"] >= (now-86400 if day is None else day)]
    # First what the owner asked for, the newest message first. Nothing in this order changes while somebody works.
    moves = sorted((t for t in rows if t["lane"] == "now"), key=lambda t: ("from" not in t, -t.get("from", 0), len(t["id"]), t["id"]))
    return {"lanes": {lane: sum(t["lane"] == lane for t in count) for lane in LANES}, "tasks": moves[:MOVING],
            "board": sum(t["lane"] in ("next", "parked") for t in rows if t.get("board")),
            "unsorted": [{"id": r["id"], "at": r["at"], "text": words(store, space, r, 160)} for r in unheard(store, space, now)]}


def heard(store, space, rows):
    """The owner's newest messages that brought tasks, each with everything that belongs to it. The owner sees at once what is missing there."""
    from . import alignment, todos
    ids = sorted({t["from"] for t in rows if t.get("from")}, reverse=True)[:HEARD]
    with store.db() as db:
        found = db.execute("SELECT id,at,text,said FROM seat_messages WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id DESC", (dump(ids),)).fetchall()
        tasks, rest = alignment.references(db, space, ids), todos.needless(db, ids)
    return [{"id": r["id"], "at": r["at"], "text": words(store, space, r, 400), "tasks": tasks.get(r["id"], []), "nothing": rest.get(r["id"], [])} for r in found]


def unheard(store, space, now):
    """Messages that the controller had the chance to sort and did not: a note named them, and the turn after it is over as well. A plain
    question is answered in the chat. Without a note, since none was possible, they count after PATIENCE while nobody works on an answer."""
    from . import contexts, going
    found = []
    with store.db() as db:
        rows = unsorted(db, space)
        if not rows:
            return []
        notes = named(db, space)["sort"]
        given = {r["id"]: r["delivered"] for r in db.execute("SELECT id,delivered FROM seat_messages WHERE id IN (SELECT value FROM json_each(?))", (dump(list(notes.values())),))}
        last = db.execute(f"SELECT max(at) FROM seat_messages WHERE {going.CONTROLLER} AND final=1", (space, now)).fetchone()[0] or 0
    live = contexts.live(store, space, now)
    works = bool(live and live["fresh"] and live["busy"])
    for row in rows:
        note = notes.get(str(row["id"]))
        told_, since = given.get(note), max(row["at"], row["delivered"] or 0)
        if not (told_ and last > told_ or not works and now-max(told_ or 0, since) > PATIENCE):
            continue
        if row["delivered"] and last > row["delivered"] and only_asks(words(store, space, row)):
            continue
        found.append(row)
    return found


def only_asks(text):
    text = " ".join(text.split())
    return len(text) <= 60 and bool(QUESTION.search(text)) and not REQUEST.search(text)


def detail(store, cfg, space, task, card, now):
    """One task as its page shows it: the plan, the other tasks of the same message, and the result. `moving`: as the row in Tasks says it."""
    from . import efforts, overview, todos
    uid = card["id"]
    with store.db() as db:
        plans_, origins, more = facts(db, space)
        message = origins.get(uid)
        others = sorted((other for other, source in origins.items() if message and source == message and other != uid), key=lambda i: (len(i), i))
        numbers = [todos.own(space, other) for other in others]
        titles = {r["id"]: r for r in db.execute("SELECT id,title,state FROM todos WHERE space=? AND id IN (SELECT value FROM json_each(?))", (space, dump(numbers)))}
        row = db.execute("SELECT * FROM todos WHERE id=? AND space=?", (todos.own(space, uid), space)).fetchone()
        gone = db.execute("SELECT 1 FROM todo_log WHERE todo=? AND state='dropped' AND note=? ORDER BY id DESC LIMIT 1", (row["id"], OWNER_SAID)).fetchone() if row else None
        noted = lambda mark: [r["note"].removeprefix(mark) for r in db.execute("SELECT note FROM todo_log WHERE todo=? AND note GLOB ? ORDER BY id DESC", (row["id"], mark+"*"))] if row else []
        before, came = noted(todos.CALLED), [json.loads(note)["result"] for note in noted(todos.CAME)]
    plan, about = plans_.get(uid), more.get(uid) or {}
    listed = [titles.get(number) for number in numbers]
    found = {"message": message, "list": bool(row), "state": row["state"] if row else card["state"], "since": (row["started"] or row["at"]) if row else None,
             "others": [{"id": other, "title": known["title"] if known else other, "state": known["state"] if known else ""} for other, known in zip(others, listed)],
             "result": (plan or {}).get("result") or plain(task.get("summary"), room(120)) if card["state"] == "done" else "",
             "links": links(plan, about, space, uid) if card["state"] == "done" else [], "leaving": not row and bool(about.get("gone")) and card["state"] != "done",
             "said": bool(gone and row["state"] == "dropped"), "before": before, "came": [text for text in came if text]}
    if plan:
        found["plan"] = {key: plan[key] for key in ("steps", "step", "starts", "ends", "at")}
    if card["state"] != "done":
        found.update(effort=(plan or {}).get("effort", ""), effortTold=(plan or {}).get("effortTold", True), levels=efforts.offer(card.get("owner")))
    row = {} if card["state"] == "done" else next((t for t in overview.listed(store, cfg, space, now=now).get("tasks", ()) if t["id"] == uid), {})
    found["moving"] = {key: row[key] for key in ("group", "lane", "why", "waits", "note", "ask", "asker", "runs", "seen", "at") if key in row}
    return found


def file(store, cfg, space, uid):
    """The file behind the link of a finished task, as it is now."""
    from .reports import file as read
    workspace(space)
    with store.db() as db:
        row = db.execute("SELECT link FROM task_plans WHERE space=? AND task=?", (space, uid)).fetchone()
    return read(cfg, json.loads(row["link"]) if row and row["link"] else {})


# ---- the owner's tap

def drop(store, cfg, space, uid=None, message=None):
    """The owner no longer needs a task, or a message that nobody has sorted. Its chat hears it as the owner's word."""
    from controller.seat import Log, TurnOccupied
    from . import alignment, todos
    workspace(space)
    require((uid is None) != (message is None) and (type(message) is int or isinstance(uid, str)))
    number = title = None
    with store.db() as db:
        if message is not None:
            todos.said(db, message, space)
            if not any(r["id"] == message for r in unsorted(db, space)):
                raise Problem(409, "This message is arranged already. Please refresh.")
        elif (number := todos.own(space, uid)) is not None:
            row = db.execute("SELECT title,state FROM todos WHERE id=? AND space=?", (number, space)).fetchone()
            if not row or row["state"] in todos.CLOSED:
                raise Problem(409, "This task has ended already. Please refresh.")
            title = row["title"]
    if message is not None:
        text = f"[MESSAGE {message}] The owner says: this message is no longer needed. Stop work that came from it and keep what exists. Nothing has to be entered for it."
        said = f"My message (number {message}) is no longer needed."
    else:
        title = title or alignment.named(store, cfg, space, [uid])[0]["title"]
        text = (f"[TASK {uid}] {title}\nThe owner says: this is no longer needed. Stop the work on it, keep what exists and tell its helper. "
                +("It is marked as dropped already." if number else "Close it on your board."))
        said = f"Task “{uid} · {title}” is no longer needed."
    try:
        sent = Log(store, space).add("owner", text, ref=GONE+(uid or "message")+"/"+uuid.uuid4().hex, said=said, new_only=True)
    except TurnOccupied:
        raise Problem(409, "The controller is taking over, so this cannot be sent now. Try again soon.") from None
    with store.db(True) as db:
        now = time.time()
        if number:
            db.execute("UPDATE todos SET state='dropped',note=?,changed=? WHERE id=?", (OWNER_SAID, now, number))
        for todo, which in ((number, sent), *(((None, message),) if message else ())):
            db.execute("INSERT INTO todo_log(todo,message,state,who,note,at,actor) VALUES(?,?,?,'',?,?,'owner')",
                       (todo, which, "dropped" if number else "", OWNER_SAID if number else "", now))
    return {"dropped": uid or message}


# ---- one line to the controller

def able(space, holder):
    """A Codex controller needs a valid project policy to reach the list."""
    from .closed import closed
    return holder == "claude" or closed(space) is not None


def passed(store, cfg, space, now):
    """Tasks whose rough time is over and that are not done."""
    from . import overview
    with store.db() as db:
        found = {uid: plan for uid, plan in plans(db, space).items() if late(plan, False, now) or late(plan, True, now)}
    if not found:
        return []
    try:
        rows = {row["id"]: row for row in overview.read(store, cfg, space)[0]}
    except Problem:
        return []
    return [[uid, rows[uid]["title"], spoken(at := guess(plan, begun)), at["at"]] for uid, plan in found.items()
            if uid in rows and rows[uid]["state"] != "done" and not rows[uid]["held"] and late(plan, begun := rows[uid]["state"] != "queued", now)]


def puzzles(store, cfg, space, now):
    """What the page cannot say by itself: [id, title, what it was about] of tasks that wait for the owner without a question, and pairs of
    tasks that look like one."""
    from . import moving, overview
    rows = [t for t in overview.listed(store, cfg, space, now=now).get("tasks", ()) if t["lane"] != "done" and t.get("why") != "needless"]
    return {"ask": [[t["id"], t["title"] or t["id"], f"{t.get('step', 0)} {t['title']}"] for t in rows if t.get("why") == "ask"],
            "same": moving.twice(tuple((t["id"], t["title"], t.get("from")) for t in rows))}


def named(db, space):
    """What a note has named already, each with the number of the note. One that was taken back before it arrived does not count."""
    row = db.execute("SELECT value FROM cache WHERE name=?", (TOLD+space,)).fetchone()
    kept = {"sort": {}, "late": {}, "ask": {}, "same": {}, **(json.loads(row[0]) if row else {})}
    note = lambda one: one[1] if isinstance(one, list) else one
    numbers = [note(one) for part in kept.values() for one in part.values()]
    back = {r[0] for r in db.execute("SELECT id FROM seat_messages WHERE id IN (SELECT value FROM json_each(?)) AND stopped IS NOT NULL AND delivered IS NULL", (dump(numbers),))}
    return {kind: {key: one for key, one in part.items() if note(one) not in back} for kind, part in kept.items()}


def still(db, space, found):
    """The part of `found` that is open at this moment and that no note has named."""
    known, open_, all_ = named(db, space), {r["id"] for r in unsorted(db, space)}, plans(db, space)
    times = {uid: [(plan[key] or {}).get("at") for key in ("starts", "ends")] for uid, plan in all_.items()}
    return {"sort": [n for n in found["sort"] if n in open_ and str(n) not in known["sort"]],
            "late": [row for row in found["late"] if row[3] in times.get(row[0], ()) and known["late"].get(row[0], (None,))[0] != row[3]],
            "ask": [row for row in found.get("ask", ()) if known["ask"].get(row[0], (None,))[0] != row[2]],
            "same": [row for row in found.get("same", ()) if row[0]+" "+row[2] not in known["same"]]}


def waiting(store, cfg, space, now):
    """What the next note to this controller has to name: messages that it has and that nobody sorted, rough times that are over, and puzzles()."""
    from . import shifts
    from .todos import MANY
    with store.db() as db:
        if not able(space, shifts.current(db, space)["holder"]):
            return {}
    more = {"late": passed(store, cfg, space, now), **puzzles(store, cfg, space, now)}
    with store.db() as db:
        found = still(db, space, {"sort": [r["id"] for r in unsorted(db, space) if r["delivered"]], **more})
    return {key: rows[:MANY] for key, rows in found.items()}


def lines(said):
    """The sentences of a note about these, for hub/going.py, which writes and shows all notes of this kind."""
    sort, overdue, call = said.get("sort"), said.get("late"), f"`{HUB} todo "
    if sort:
        many = len(sort) > 1
        yield (f"Not sorted yet: owner {'messages' if many else 'message'} {', '.join(map(str, sort))}. Read {'them' if many else 'it'} with {call}read {' '.join(map(str, sort))}`. "
               f"Enter every single request with {call}add \"...\" \"...\" --from {sort[0]} --who NAME`, or {call}nothing {sort[0]}` when nothing was asked.")
    if overdue:
        some = ", ".join(f"{uid} “{title}” ({at})" for uid, title, at, _ in overdue)
        yield f"Later than planned: {some}. Give a new rough time with {call}plan {overdue[0][0]} --by \"...\"`, or close what is done."
    if unasked := said.get("ask"):
        some = ", ".join(f"{uid} “{title}”" for uid, title, _ in unasked)
        yield f"Waits for the owner, but no question is open: {some}. Ask it with `{HUB} ask` and --task {unasked[0][0]}, or change the step."
    if same := said.get("same"):
        some = ", ".join(f"{a} “{one}” and {b} “{other}”" for a, one, b, other in same)
        yield f"Looks like the same task twice: {some}. Keep one and drop the other. If they differ, leave them."


def tell(db, space, said, found, now, ref):
    """Write one note, and keep what it names."""
    from . import going
    number = going.put(db, space, {**said, **{key: rows for key, rows in found.items() if rows}}, now, ref)
    known, open_ = named(db, space), {str(r["id"]) for r in unsorted(db, space)}
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (TOLD+space, now, dump(
        {"sort": {**{n: note for n, note in known["sort"].items() if n in open_}, **{str(n): number for n in found["sort"]}},
         "late": {**known["late"], **{uid: [at, number] for uid, _, _, at in found["late"]}},
         "ask": {**known["ask"], **{uid: [mark, number] for uid, _, mark in found["ask"]}},
         "same": {**known["same"], **{a+" "+b: number for a, _, b, _ in found["same"]}}})))
    return number


def ended(db, space, now):
    """When the last turn ended with words of its own. 0 while something is on its way, and after a tap on Stop."""
    from . import going
    f = going.facts(db, space, now)
    last = db.execute(f"SELECT max(at) FROM seat_messages WHERE {going.CONTROLLER} AND final=1", (space, now)).fetchone()[0] or 0
    given = db.execute("SELECT max(delivered) FROM seat_messages WHERE seat=? AND role='owner' AND delivered<=?", (space, now)).fetchone()[0] or 0
    return 0 if f["queued"] or f["change"] or f["stopped"] or f["typing"] or given > last or going.renewing(db, space) else last


def remind(store, cfg, now=None):
    """Name them to a controller whose turn is over. Where the Hub wakes it anyway in a moment, that one note names them: hub/going.py."""
    from . import going
    now = time.time() if now is None else now
    for space in workspaces():
        if not going.resting(store, space, now)[0] or not any((found := waiting(store, cfg, space, now)).values()):
            continue
        with store.db() as db:
            since = ended(db, space, now)
        if not since or going.soon(store, space, since, now):
            continue
        with store.db(True) as db:  # The other note, a message or a turn may have come meanwhile.
            if ended(db, space, now) == since and going.resting(store, space, now)[0] and any((found := still(db, space, found)).values()):
                tell(db, space, {}, found, now, REF)
