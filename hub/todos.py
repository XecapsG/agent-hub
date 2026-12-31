"""What a controller has taken on: every single request of the owner is one task here, for the host and for every project.

The controller writes it with `bin/hub todo` while it works, so nothing depends on what it remembers. Which message a task
came from is kept by alignment.py. The log keeps every change, and which messages needed no task or belong to an earlier one.
The plan of a task, its rough time and its result are in asked.py.

A project has its own board as well. The pages show both together, see board() in collaboration.py. So that the numbers never meet, a task of
the host is T12 and a task of a project's list here is H12. A task of the project's own board only needs the link to its message.
"""
from contextlib import contextmanager
import json
import re
import time

from . import asked, people, seal
from .names import room
from .store import OWNED, Problem, dump, require, string
from .targets import TARGETS
from .work import plain

STATES = {"todo": "To do", "doing": "In progress", "waiting": "Waiting for you", "parked": "Parked", "done": "Done", "dropped": "Dropped"}
SAID = {"todo": "to do", "doing": "in progress", "waiting": "waits for the owner", "parked": "parked", "done": "done", "dropped": "dropped"}  # For an AI. The page has the words above.
VERBS = {"start": "doing", "wait": "waiting", "park": "parked", "done": "done", "drop": "dropped", "note": None}
OPEN, CLOSED = ("doing", "waiting", "todo", "parked"), ("done", "dropped")  # In the order in which they are read.
ALIVE = "state IN ('doing','waiting','todo','parked')"
# How the task pages, made for project boards, name the same things.
BOARD = {"todo": "queued", "doing": "active", "waiting": "blocked", "parked": "paused", "done": "done", "dropped": "done"}
KINDS = {"todo": "assign", "doing": "start", "waiting": "blocked", "parked": "pause", "done": "done", "dropped": "drop", "": "progress"}
TITLE, WHO, NOTE, MANY = room(60), 40, room(500), 40
MESSAGES = 10  # So many messages the list names with their tasks. --all names each.
CALLED = "Title before: "  # In the log, in front of the title that a task had.
CAME = "Result before: "  # In front of the result and the link that a task had, as JSON.
RESTS = ("done", "dropped", "parked")  # Only `start` goes on with such a task. A late step does not.
WORK = "state!=''"  # A note, another name or another person is no sign of work. A task that begins, waits or ends is.
ITSELF = {"host", "controller", "controller", "the controller"}  # Names under which the controller has put itself down.
IDENT, GONE = re.compile("T[1-9][0-9]*"), " (dropped)"
OWN = re.compile("H[1-9][0-9]*")
# An answer to a question of a controller belongs to that question. It is on the page Decisions.
UNSORTED = f"""SELECT id,at FROM seat_messages WHERE seat='host' AND role='owner' AND {OWNED} AND stopped IS NULL
 AND id NOT IN (SELECT message FROM task_origins WHERE space='host' AND message IS NOT NULL)
 AND id NOT IN (SELECT message FROM todo_log WHERE message IS NOT NULL)
 AND id NOT IN (SELECT message FROM asks WHERE message IS NOT NULL)
 AND id NOT IN (SELECT message FROM ask_notes WHERE message IS NOT NULL) ORDER BY id"""


def name(number, space="host"):
    return ("T" if space == "host" else "H")+str(number)


def own(space, uid):
    """The number of a task of this list, or None for one of the project's own board."""
    return int(uid[1:]) if isinstance(uid, str) and len(uid) <= 18 and (IDENT if space == "host" else OWN).fullmatch(uid) else None


def line(value, size, what):
    """Only what the page can show in full."""
    value = string(value, 1000).strip()
    require(plain(value, size) == value, f"Invalid {what}. Task unchanged. Use one line of at most {size} characters without paths, addresses or backquotes.")
    return value


def numbers(idents, space="host"):
    found = [re.fullmatch(r"[%s]?([1-9][0-9]{0,14})" % ("Tt" if space == "host" else "Hh"), str(i)) for i in idents]
    require(found and all(found) and len(found) <= MANY, f"Invalid task list. Nothing changed. Use up to {MANY} IDs like {name(12, space)}."+(
        "" if space == "host" else " Move a task of your own board on that board."))
    return list(dict.fromkeys(int(m[1]) for m in found))


def said(db, message, space="host"):
    """The number of this message in this chat. One that was passed on also has the number that it got where the owner said it."""
    found = seal.number_here(db, space, message)
    require(found, f"No owner message {message} in {TARGETS[space].title}. Nothing linked. Check the message number.")
    return found


def single(db, space, title):
    old = db.execute(f"SELECT id FROM todos WHERE title=? AND +space=? AND {ALIVE}", (title, space)).fetchone()
    require(not old, f"Task already on the list. Nothing changed. Check {name(old['id'], space) if old else ''}.")


def standing(db, space, titles):
    """The open tasks that these titles would double."""
    return sorted((r for t in titles for r in db.execute(f"SELECT id,title,state FROM todos WHERE title=? AND +space=? AND {ALIVE}", (t, space))), key=lambda r: r["id"])


def parts(db, space, message):
    """What was understood of one message, in the order in which it was entered: its tasks, each with every title that it ever had, and the
    words about what asks for no work. The log knows both, so a part stays the same one after a new title."""
    from . import alignment
    found = [{"id": uid, "titles": [], "place": (1, n)} for n, uid in enumerate(alignment.references(db, space, [message]).get(message, ()))]
    made = {r[0] for r in db.execute("SELECT task FROM task_origins WHERE space=? AND message=?", (space, message))}
    for part in found:
        if number := own(space, part["id"]):
            row = db.execute("SELECT title,state FROM todos WHERE id=?", (number,)).fetchone()
            log = db.execute("SELECT id,message,note FROM todo_log WHERE todo=? ORDER BY id", (number,)).fetchall()
            part.update(titles=[row["title"], *(r["note"].removeprefix(CALLED) for r in log if r["note"].startswith(CALLED))], state=row["state"],
                        place=(0, next((r["id"] for r in log if part["id"] in made or r["message"] == message), 0)))
    found += [{"nothing": r["note"], "place": (0, r["id"])} for r in db.execute(
        "SELECT id,note FROM todo_log WHERE message=? AND todo IS NULL AND note!='' ORDER BY id", (message,))]
    return sorted(found, key=lambda part: part["place"])


def needless(db, messages):
    """What the controller wrote about the parts of these messages that ask for no work."""
    found = {}
    for r in db.execute("SELECT message,note FROM todo_log WHERE todo IS NULL AND note!='' AND actor!='owner' AND message IN (SELECT value FROM json_each(?)) ORDER BY id",
                        (json.dumps(list(messages)),)):
        if r["note"] not in found.setdefault(r["message"], []):
            found[r["message"]].append(r["note"])
    return found


def again(items, old):
    """A list for a message that has tasks already. What is there keeps its task, also under a title that it had before. Only the rest is new.
    A list that is as long as the first one may say a request in other words. Then it is refused, or the request would become two tasks."""
    alike = lambda title: "".join(re.findall(r"\w+", title.casefold())) or title
    tasks = [part for part in old if "id" in part]
    named = {one["known"] for one in items if "known" in one}
    for one in items:
        if "title" in one and (part := next((p for p in tasks if p["id"] not in named and alike(one["title"]) in map(alike, p["titles"])), None)):
            named.add(part["id"])
            one["again"] = part
    mine = [(n, one) for n, one in enumerate(items, 1) if "nothing" not in one]
    if len(mine) < len(tasks) or not any(one.get("again") or one.get("known") in {p["id"] for p in tasks} for n, one in mine):
        return []
    return [f"Number {n}: at this place the message has {part['id']}, {part['titles'][0]}. Write {part['id']} if this is the same in other words. If it is new, name {part['id']} as well."
            for (n, one), part in zip(mine, tasks) if "title" in one and "again" not in one and part["titles"] and part["id"] not in named]


# One request of a message as `todo add` takes it. Three kinds: a new task, the ID of one that exists, or "nothing: words" for what asks for no work.
SHAPE = "Title | who | step ; step | time"
NOTHING = re.compile(r"nothing(?:\s*[:\uff1a]\s*(.*))?", re.I)
LIKE = re.compile(r"[A-Z][A-Z0-9_-]*[0-9][A-Z0-9_-]*")  # One word that looks like the ID of a task. As a title it is most likely a slip.
TIMED = re.compile(r"(?:(?:about|by|at|today|tonight|tomorrow) ?)*(?:\d{1,2}(?::\d\d)? ?[ap]\.?m\.?|\d{1,2}:\d\d)|in \d+ ?(?:m|h|d)\w*|today|tonight|tomorrow", re.I)


def item(text, space, ids, now):
    text = string(text, 2000).strip()
    if found := NOTHING.fullmatch(text):
        return {"nothing": line(found[1] or "", NOTE, "note")}
    title, *more = [part.strip() for part in text.split("|")]
    known = title.upper() if own(space, title.upper()) else title
    if known in ids:
        require(not any(more), f"{known} exists, so give only its ID here and change it with `todo plan {known}`.")
        return {"known": known}
    require(not LIKE.fullmatch(title), f"There is no task {title[:30]}.")
    require(title and plain(title, TITLE) == title, f"A title is one line of at most {TITLE} characters without paths, addresses or backquotes. This one has {len(title)}.")
    require(len(more) <= 3, f"Too many parts. Write {SHAPE}.")
    who, steps, by = (*more, "", "", "")[:3]
    require(plain(who, WHO) == who, f"A name has at most {WHO} characters.")
    require(not TIMED.fullmatch(who) and not TIMED.fullmatch(steps), f"The time comes last: {SHAPE}. A part can stay empty.")
    steps = [part.strip() for part in re.split("[;\uff1b]", steps) if part.strip()]
    require(len(steps) <= asked.MOST and all(plain(part, asked.STEP) == part for part in steps), f"Give at most {asked.MOST} steps of at most {asked.STEP} characters.")
    return {"title": title, "who": who, "steps": [{"text": part, "who": ""} for part in steps], "ends": asked.rough(by, now)}


def there(store, cfg, space, texts):
    """The IDs among these items that name a task of this list or of the project's own board."""
    words = {t.strip().split("|")[0].strip() for t in texts if isinstance(t, str)}
    mine = {w.upper(): n for w in words if (n := own(space, w.upper()))}
    with store.db() as db:
        found = {name(r["id"], space) for r in db.execute("SELECT id FROM todos WHERE +space=? AND id IN (SELECT value FROM json_each(?))", (space, json.dumps(list(mine.values()))))}
    words = {w for w in words if re.fullmatch("[A-Za-z0-9_-]{1,30}", w)}-mine.keys()
    if space != "host" and cfg and words:
        from . import alignment
        try:
            found |= {t["id"] for t in alignment.listed(store, cfg, space, time.time(), selected=sorted(words))} & words
        except Problem:
            if any(LIKE.fullmatch(w) for w in words):
                raise
    return found


def add(store, actor, titles, message=None, who="", note="", space="host", cfg=None):
    """Every request of one message in one go, all or nothing. Each is a new task, one that exists, or nothing, see item(). The same list may
    come again, see again(). Message 0 means that no message asked for them."""
    require(titles and len(titles) <= MANY, f"Nothing added. Give 1 to {MANY} titles.")
    who, note, now, ids = line(who, WHO, "The name"), string(note, NOTE).strip(), time.time(), there(store, cfg, space, titles)
    # Every fault at once, by the place of its item, so that one more try is enough.
    items, wrong = [], []
    for n, text in enumerate(titles, 1):
        try:
            one = item(text, space, ids, now)
            same = next((k for k, old in enumerate(items, 1) if old and any(one.get(key) and one.get(key) == old.get(key) for key in ("title", "known"))), None)
            require(not same, f"The same as number {same}. Duplicate task titles are not possible.")
        except Problem as exc:
            wrong.append(f"Number {n}: {exc}")
            one = None
        items.append(one)
    require(not wrong, "Nothing added. "+" ".join(wrong))
    require(message or all("title" in one for one in items), "Nothing added. Give --from MESSAGE to link a task that exists, or to say that a message needs none.")
    with store.db(True) as db:
        old = []
        if message:
            message = said(db, message, space)
            old = parts(db, space, message)
            wrong = again(items, old)
            require(not wrong, "Nothing added. "+" ".join(wrong))
        new = {one["title"]: n for n, one in enumerate(items, 1) if "title" in one and "again" not in one}
        twice = [f"number {new[r['title']]} is {name(r['id'], space)}, {SAID[r['state']]}" for r in standing(db, space, list(new))]
        require(not twice, f"Nothing added. Already on the list: {'; '.join(twice)}. Give the ID in place of the title. Only `todo start ID` opens a finished one again.")
        made = [{"id": one["again"]["id"], "title": one["again"]["titles"][0], "already": SAID[one["again"]["state"]]} if "again" in one else
                enter(db, actor, space, one, who, note, now) if "title" in one else
                {"nothing": one["nothing"]} if "nothing" in one and any(one["nothing"] == part.get("nothing") for part in old) else
                tie(db, actor, space, one, message, now) for one in items]
        if message is not None and new:
            from . import alignment
            alignment.place(db, actor, space, message, [t["id"] for t in made if "title" in t and "already" not in t], now)
    return made


def enter(db, actor, space, one, who, note, now):
    who = one["who"] or who
    number = db.execute("INSERT INTO todos(space,title,state,who,note,at,changed,actor) VALUES(?,?,'todo',?,?,?,?,?)",
                        (space, one["title"], who, note, now, now, actor)).lastrowid
    db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'todo',?,?,?,?)", (number, who, note, now, actor))
    if one["steps"] or one["ends"]:
        asked.keep(db, actor, space, name(number, space), now, steps=dump(one["steps"]), ends=dump(one["ends"]) if one["ends"] else "")
    plan = {"steps": one["steps"], "step": 0, "starts": None, "ends": one["ends"], "runs": ""}
    return {"id": name(number, space), "title": one["title"], **({"who": one["who"]} if one["who"] else {}), **asked.told(plan, "todo", now)}


def tie(db, actor, space, one, message, now):
    """A part of the message that brings no new task: it belongs to one that exists, or asks for nothing."""
    from . import alignment
    uid, state = one.get("known"), "on the board"
    if number := own(space, uid):
        state = SAID[db.execute("SELECT state FROM todos WHERE id=?", (number,)).fetchone()[0]]
        if uid not in alignment.references(db, space, [message]).get(message, ()):
            db.execute("UPDATE todos SET changed=? WHERE id=?", (now, number))
            db.execute("INSERT INTO todo_log(todo,message,state,who,note,at,actor) VALUES(?,?,'','','',?,?)", (number, message, now, actor))
    elif uid:
        # The board of a project has one place for a message. The one before stays sorted.
        db.execute("INSERT INTO todo_log(message,state,who,note,at,actor) SELECT message,'','','',?,? FROM task_origins WHERE space=? AND task=? AND message!=?",
                   (now, actor, space, uid, message))
        alignment.place(db, actor, space, message, [uid], now)
    else:
        db.execute("INSERT INTO todo_log(message,state,who,note,at,actor) VALUES(?,'','',?,?,?)", (message, one["nothing"], now, actor))
        return {"nothing": one["nothing"]}
    return {"id": uid, "linked": state}


def asking(db, idents, space="host"):
    """The owner must be able to see what to do. Refuse to wait for them without an open question that names the task."""
    from . import asks  # It reads project boards, and those read this list.
    known = asks.naming(db, space)
    require(not any(known.get(i, {}).get("state") == "resolved" for i in idents),
            "The owner marked this resolved. Check the question first. This is not an answer.")
    later = [i for i in idents if known.get(i, {}).get("state") == "later"]
    require(not later, f"The owner put off the question about {', '.join(later)}. Do not ask again: note it with `todo note` and go on with the rest.")
    silent = [i for i in idents if known.get(i, {}).get("state") != "open"]
    if silent:
        raise Problem(400, f"No open question mentions {silent[0]}. Tasks unchanged. For a decision only, use "
                      f'bin/hub ask {space} --question "..." --kind KIND --task {silent[0]}.')


def change(store, actor, verb, idents, note=None, who=None, message=None, space="host", result=None, title=None, step=False):
    """Move tasks to another state, or only add to them. A message named here belongs to these tasks and needs no new one. `title`: a better
    name for one task. The log keeps the one before. `step`: only a step of the plan is entered, and that opens nothing that rests."""
    state, now = VERBS[verb], time.time()
    note = None if note is None else string(note, NOTE).strip()
    who = None if who is None else line(who, WHO, "The name")
    title = None if title is None else line(title, TITLE, "The title")
    require(state or note is not None or who is not None or message or title, "Give --note, --who, --from or --title.")
    require(state != "parked" or note, "Say in --note why it is put aside. The owner reads it.")
    found = numbers(idents, space)
    require(not title or len(found) == 1, "Give a title to one task at a time.")
    with store.db(True) as db:
        if message:
            message = said(db, message, space)
        rows = {r["id"]: r for r in db.execute(f"SELECT * FROM todos WHERE space=? AND id IN ({','.join('?'*len(found))})", (space, *found))}
        missing = [name(n, space) for n in found if n not in rows]
        require(not missing, "There are no such tasks. Nothing changed. Check bin/hub todo list.")
        for uid, row in ((name(n, space), rows[n]) for n in found if step):
            require(row["state"] not in RESTS, f"{uid} is {SAID[row['state']]}. Step unchanged. To open it again: `todo start {uid}`.")
            if row["state"] == "waiting":
                from . import asks
                open_ = asks.naming(db, space).get(uid, {})
                require(open_.get("state") not in ("open", "later"), f"{uid} waits for the owner's answer to question {open_.get('id')}. Step unchanged. "
                        f"For work that does not depend on it: `todo start {uid}`. The question stays open.")
        if state == "waiting":
            asking(db, [name(n, space) for n in found], space)
        if title and title != rows[found[0]]["title"]:
            single(db, space, title)
            db.execute("UPDATE todos SET title=? WHERE id=?", (title, found[0]))
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'','',?,?,?)", (found[0], CALLED+rows[found[0]]["title"], now, actor))
        for number in found:
            old = rows[number]
            after = state or old["state"]
            db.execute("UPDATE todos SET state=?,who=?,note=?,started=?,changed=? WHERE id=?",
                       (after, old["who"] if who is None else who, old["note"] if note is None else note,
                        now if after == "doing" != old["state"] else old["started"], now, number))
            if state or note is not None or who is not None or message:
                db.execute("INSERT INTO todo_log(todo,message,state,who,note,at,actor) VALUES(?,?,?,?,?,?,?)",
                           (number, message or None, state or "", who or "", note or "", now, actor))
        kept = asked.moved(db, actor, space, [name(n, space) for n in found], verb, now, result)
    return [{"id": name(n, space), "title": title or rows[n]["title"], "state": SAID[state or rows[n]["state"]],
             **({"result": f"Kept the one it has. To replace it: `todo done {name(n, space)} --result \"...\"`."} if name(n, space) in kept else {})} for n in found]


def nothing(store, actor, spans, space="host"):
    """These messages need no task. A span such as 3-12 covers those in it that are not sorted yet."""
    pairs = [re.fullmatch(r"([1-9][0-9]{0,14})(?:-([1-9][0-9]{0,14}))?", s) for s in spans]
    require(pairs and all(pairs), "No messages marked. Use numbers like 12 or a range like 3-12.")
    now = time.time()
    with store.db(True) as db:
        open_ = [r["id"] for r in (db.execute(UNSORTED) if space == "host" else asked.unsorted(db, space))]
        chosen = set()
        for pair in pairs:
            first, last = int(pair[1]), int(pair[2] or pair[1])
            if not pair[2]:
                first = last = said(db, first, space)
            chosen.update(n for n in open_ if first <= n <= last)
        db.executemany("INSERT INTO todo_log(message,state,who,note,at,actor) VALUES(?,'','','',?,?)",
                       [(n, now, actor) for n in sorted(chosen)])
    return {"nothing": sorted(chosen), "unsorted": len(open_)-len(chosen)}


def clock(at):
    return time.strftime("%Y-%m-%d %H:%M%z", time.localtime(at)) if at else None


@contextmanager
def snapshot(store):
    """Read tasks, messages and their links at the same point in time."""
    with store.db() as db:
        started = not db.in_transaction
        if started:
            db.execute("BEGIN")
        try:
            yield db
        finally:
            if started:
                db.rollback()


def understood(db, space, messages, everything=False):
    """For the controller: how many tasks each message brought, and which. A request that is missing shows at once."""
    from . import alignment
    ids = sorted({n for n in messages if n}, reverse=True)
    shown = ids if everything else ids[:MESSAGES]
    tasks, rest = alignment.references(db, space, shown), needless(db, shown)
    return {"messages": [{"id": n, "tasks": f"{len(tasks.get(n, ()))}: {' '.join(tasks.get(n, ()))}", **({"nothing": rest[n]} if n in rest else {})} for n in shown],
            **({"olderMessages": len(ids)-len(shown)} if len(ids) > len(shown) else {})}


def listing(store, everything=False, *, details=True):
    """For the controller. First the messages that are neither a task nor marked as nothing to do: number and time only."""
    with snapshot(store) as db:
        counts = people.latest(db).get("host")
        unsorted = db.execute(UNSORTED).fetchall()
        where = "" if everything else "AND "+ALIVE
        rows = db.execute(f"""SELECT * FROM todos LEFT JOIN (SELECT task,message FROM task_origins WHERE space='host')
                              ON task='T'||todos.id WHERE +todos.space='host' {where} ORDER BY todos.id""").fetchall()
        closed = (sum(r["state"] in CLOSED for r in rows) if everything else
                  db.execute("SELECT (SELECT count(*) FROM todos)-(SELECT count(*) FROM todos WHERE space<'host' OR space>'host')").fetchone()[0] - len(rows))
        plans = asked.plans(db, "host")
        running = db.execute("SELECT * FROM helpers WHERE seat='host' AND ended IS NULL ORDER BY started").fetchall()
        heard = understood(db, "host", [r["message"] for r in rows], everything)
        known = {}
        if any(r["state"] == "waiting" for r in rows):
            from . import asks
            known = asks.naming(db, "host")
    # What the page tells the owner about a task that waits for them. Without a question it tells them nothing to do.
    asking = {"resolved": "Question #{}, marked resolved without an answer. Review it before taking any action",
              "open": "Question #{}", "later": "Question #{}, put off by the owner", "answered": "Question #{}, answered by the owner. Wait for the answer in the chat before acting",
              None: "No linked card. Decide routine work within scope. Use bin/hub ask host --list to check for an owner decision."}

    def ask(row):
        found = known.get(name(row["id"]), {"state": None, "id": ""})
        if row["state"] == "waiting" and found.get("stopped"):
            return f"Question #{found['id']}, the owner stopped delivery. Do not act on this answer."
        return asking[found["state"]].format(found["id"]) if row["state"] == "waiting" else ""
    order = OPEN+CLOSED
    shown = sorted(rows, key=lambda r: (order.index(r["state"]), r["id"]))
    return {"unsorted": [{"id": r["id"], "at": clock(r["at"])} for r in unsorted], **heard,
            "tasks": [{k: v for k, v in {"id": name(r["id"]), "title": r["title"], "state": SAID[r["state"]], "who": r["who"],
                                          "since": clock(r["changed"]) if details else None, "from": r["message"], "note": r["note"], "ask": ask(r),
                                          **asked.told(plans.get(name(r["id"])), r["state"])}.items() if v}
                      for r in shown],
            "closed": closed,
            "people": counts, "agents": [{"id": r["ident"], "name": r["name"], "title": r["title"], "since": clock(r["started"])} for r in running]}


def read(store, messages, space="host"):
    """The owner's own words, for a controller that no longer has them."""
    from controller.seat import Log
    from . import alignment, efforts
    log = Log(store, space)
    if not messages:
        from controller import handover
        return handover.talk(log)
    found = []
    with store.db() as db:
        set_ = efforts.chosen(db, space)
        messages = [said(db, number, space) for number in numbers(messages)]
        tasks = alignment.references(db, space, messages) if set_ else {}
        for number in messages:
            row = db.execute("SELECT id,at,text,said FROM seat_messages WHERE id=?", (number,)).fetchone()
            found.append({"id": row["id"], "at": clock(row["at"]), "text": log.words(number, row["text"])[0], **({"said": row["said"]} if row["said"] else {}),
                          **({"efforts": given} if (given := {uid: set_[uid] for uid in tasks.get(number, ()) if uid in set_}) else {})})
    return found


def open_work(store, now=None):
    """What a successor of the controller needs, for hub/briefs.py. Words that the pages would hide stay out here as well."""
    with store.db() as db:
        rows = db.execute(f"SELECT * FROM todos WHERE +space='host' AND {ALIVE} AND at<=?", ((now or time.time())+30,)).fetchall()
    rows.sort(key=lambda r: (OPEN.index(r["state"]), r["id"]))
    return {"at": max((r["changed"] for r in rows), default=None), "total": len(rows),
            "items": [{"id": name(r["id"]), "title": r["title"], "code": r["state"], "state": STATES[r["state"]], "owner": r["who"] or None,
                       "note": plain(r["note"], NOTE) or None, "at": r["changed"]} for r in rows]}


def finished(store, since):
    """How many tasks were finished after this time and still are."""
    with store.db() as db:
        return db.execute("SELECT count(*) FROM todos WHERE space='host' AND state='done' AND id IN "
                          "(SELECT todo FROM todo_log WHERE state='done' AND at>?)", (since,)).fetchone()[0]


def mark(store, space):
    """Changes with every task of this list."""
    with store.db() as db:
        return tuple(db.execute("SELECT count(*),max(changed),total(changed) FROM todos WHERE space=?", (space,)).fetchone())


def board(store, *, since=None, workers=(), selected=None, history=True, space="host"):
    """The list in the shape of a project board, for the pages that show tasks."""
    with snapshot(store) as db:
        if selected is not None:
            ids = [number for t in selected if (number := own(space, t))]
            rows = db.execute("SELECT * FROM todos WHERE space=? AND id IN (SELECT value FROM json_each(?)) ORDER BY id",
                              (space, json.dumps(ids))).fetchall()
        elif since is None:
            rows = db.execute("SELECT * FROM todos WHERE space=? ORDER BY id", (space,)).fetchall()
        else:
            # A later note can change the task time independently of its last finish.
            # Keep old open tasks and titles still needed by a running worker.
            rows = db.execute(f"""SELECT * FROM todos WHERE space=? AND id IN (
                SELECT id FROM todos WHERE {ALIVE}
                UNION ALL SELECT id FROM todos WHERE changed>?
                UNION ALL SELECT todo FROM todo_log WHERE state='done' AND at>?
                UNION ALL SELECT value FROM json_each(?)) ORDER BY id""",
                (space, since, since, json.dumps(workers))).fetchall()
        if not history:
            log = ()
        elif selected is None and since is None and space == "host":
            log = db.execute(f"SELECT todo,state,at FROM todo_log WHERE todo IS NOT NULL AND {WORK} ORDER BY id").fetchall()
        else:
            log = db.execute(f"""SELECT todo,state,at FROM todo_log WHERE todo IN
                (SELECT value FROM json_each(?)) AND {WORK} ORDER BY id""", (json.dumps([r["id"] for r in rows]),)).fetchall()
    # Nobody named means that the controller does it itself, once it has begun.
    owners = {r["id"]: "host" if r["who"].lower() in ITSELF else r["who"] or ("" if r["state"] == "todo" else "host") for r in rows}
    tasks = [{"id": name(r["id"], space), "hub": True, "title": r["title"]+(GONE if r["state"] == "dropped" else ""), "owner": owners[r["id"]],
              "state": BOARD[r["state"]], "createdAt": r["at"], "updatedAt": r["changed"], "summary": r["note"],
              "next": ": ".join(filter(None, ("Waiting for you", plain(r["note"], room(110))))) if r["state"] == "waiting" else plain(r["note"], room(110)) if r["state"] == "parked" else "",
              "waiting": r["state"] == "waiting", "dropped": r["state"] == "dropped"} for r in rows]
    return tasks, [{"taskId": name(e["todo"], space), "at": e["at"], "kind": KINDS[e["state"]], "by": owners[e["todo"]]} for e in log if e["todo"] in owners]


def project_list(store, cfg, space, everything):
    """The tasks that came from the owner's messages, on either list. The rest of the project's board is only counted, unless `everything`."""
    from . import alignment, helpers
    with snapshot(store) as db:
        try:
            placed = alignment.linked(store, cfg, space, time.time())
            warning = {}
        except Problem:
            placed, warning = {}, {"problem": "Project board unavailable."}
            origins = dict(db.execute("SELECT task,message FROM task_origins WHERE space=?", (space,)).fetchall())
            for task in board(store, history=False, space=space)[0]:  # The Hub keeps these itself.
                placed.setdefault(origins.get(task["id"]), []).append({**{key: task[key] for key in ("id", "title", "state", "owner")}, "confirmed": True})
        unsorted = [{"id": r["id"], "at": clock(r["at"])} for r in asked.unsorted(db, space)]
        counts = people.latest(db).get(space)
        live, _, _ = helpers.rows(store, space, time.time(), running=True)
        plans = asked.plans(db, space)
        origins = dict(db.execute("SELECT task,message FROM task_origins WHERE space=?", (space,)).fetchall())
    # A task stands below every message that added to it. Here it is one line, with the message it came from.
    found = {}
    for source, group in placed.items():
        for task in group:
            found.setdefault(task["id"], {**task, "from": origins.get(task["id"], source), **asked.told(plans.get(task["id"]), task["state"])})
    tasks = list(found.values())
    listed = [t for t in tasks if everything or t["state"] != "done"]
    given = [t for t in listed if everything or t["confirmed"] or own(space, t["id"])]
    with store.db() as db:
        heard = understood(db, space, [t["from"] for t in given if t["confirmed"]], everything)
    return {"unsorted": unsorted, **heard, "tasks": given, **({"othersOnBoard": len(listed)-len(given)} if len(given) < len(listed) else {}),
            "closed": sum(t["state"] == "done" for t in tasks), **warning,
            "people": counts, "agents": [{"id": r["ident"], "name": r["name"], "title": r["title"], "since": clock(r["started"])} for r in live]}


def run(store, actor, args, space="host", cfg=None):
    """`bin/hub todo ...`"""
    if args.verb == "read":
        return read(store, args.messages, space)
    if args.verb == "add":
        return add(store, actor, args.titles, args.source, args.who or "", args.note or "", space, cfg)
    if args.verb == "nothing":
        return nothing(store, actor, args.messages, space)
    if args.verb in ("plan", "step"):
        return asked.run(store, cfg, actor, args, space)
    if args.verb == "note" and args.source and space != "host" and not any(own(space, i) for i in args.ids):
        # A task of the project's own board: only the link to the owner's message is kept here.
        require(args.note is None and args.who is None and args.title is None, "This task lives on your own board. Write notes there. Here only --from links it to a message.")
        from . import alignment
        alignment.align(store, cfg, actor, space, args.source, args.ids)
        return [{"id": i, "title": "", "from": args.source} for i in args.ids]
    if args.verb == "name":
        require(space == "host", "Name a helper with the short description you give it when you open it.")
        from . import helpers
        return helpers.name(store, args.agent, line(args.name, WHO, "The name"))
    if args.verb == "list":
        return listing(store, args.all, details=args.all) if space == "host" else project_list(store, cfg, space, args.all)
    result = asked.outcome(cfg, space, args.result, args.link) if args.verb == "done" else None
    return change(store, actor, args.verb, args.ids, args.note, args.who, args.source, space, result, args.title if args.verb == "note" else None)
