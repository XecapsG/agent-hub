"""What the host controller has taken on. The projects have their own boards, the host keeps this list in its database.

The controller writes it with `bin/hub todo` while it works, so nothing depends on what it remembers. Which message a task
came from is kept by alignment.py. The log keeps every change, and which messages needed no task or belong to an earlier one.
"""
from contextlib import contextmanager
import json
import re
import time

from . import alignment, helpers
from .names import room
from .store import require, string
from .targets import BUILT_IN
from .work import plain

STATES = {"todo": "To do", "doing": "In progress", "waiting": "Waiting for you", "done": "Done", "dropped": "Dropped"}
SAID = {"todo": "to do", "doing": "in progress", "waiting": "waits for the owner", "done": "done", "dropped": "dropped"}  # For an AI. The page has the words above.
VERBS = {"start": "doing", "wait": "waiting", "done": "done", "drop": "dropped", "note": None}
OPEN, CLOSED = ("doing", "waiting", "todo"), ("done", "dropped")  # In the order in which they are read.
# How the task pages, made for project boards, name the same things.
BOARD = {"todo": "queued", "doing": "active", "waiting": "blocked", "done": "done", "dropped": "done"}
KINDS = {"todo": "assign", "doing": "start", "waiting": "blocked", "done": "done", "dropped": "drop", "": "progress"}
TITLE, WHO, NOTE, MANY = room(60), 40, room(500), 40
ITSELF = {"host", "controller", "controller", "the controller"}  # Names under which the controller has put itself down.
IDENT, GONE = re.compile("T[1-9][0-9]*"), " (dropped)"
UNSORTED = """SELECT id,at FROM seat_messages WHERE seat='host' AND role='owner' AND author IS NULL AND stopped IS NULL
 AND id NOT IN (SELECT message FROM task_origins WHERE space='host' AND message IS NOT NULL)
 AND id NOT IN (SELECT message FROM todo_log WHERE message IS NOT NULL) ORDER BY id"""


def name(number):
    return "T"+str(number)


def line(value, size, what):
    """Only what the page can show in full."""
    value = string(value, 1000).strip()
    require(plain(value, size) == value, f"{what} is one line of at most {size} characters, without paths, addresses or backquotes.")
    return value


def numbers(idents):
    found = [re.fullmatch(r"[Tt]?([1-9][0-9]{0,14})", str(i)) for i in idents]
    require(found and all(found) and len(found) <= MANY, f"Ids look like T12, at most {MANY} at a time.")
    return list(dict.fromkeys(int(m[1]) for m in found))


def said(db, message):
    require(db.execute("SELECT 1 FROM seat_messages WHERE id=? AND seat='host' AND role='owner' AND author IS NULL", (message,)).fetchone(),
            f"The chat of {BUILT_IN['host'].title} has no message {message} from the owner.")


def add(store, actor, titles, message=None, who="", note=""):
    """One or more tasks, all from the same message. Message 0 means that no message asked for them."""
    titles = [line(t, TITLE, "The title") for t in titles]
    require(titles and all(titles) and len(titles) <= MANY and len(set(titles)) == len(titles), "Give each task a title of its own.")
    who, note, now = line(who, WHO, "The name"), string(note, NOTE).strip(), time.time()
    with store.db(True) as db:
        for title in titles:
            old = db.execute("SELECT id FROM todos WHERE title=? AND state IN ('doing','waiting','todo')", (title,)).fetchone()
            require(not old, f"This is already on the list: {name(old['id']) if old else ''} {title}")
        made = []
        for title in titles:
            number = db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'todo',?,?,?,?,?)",
                                (title, who, note, now, now, actor)).lastrowid
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'todo',?,?,?,?)", (number, who, note, now, actor))
            made.append({"id": name(number), "title": title})
        if message is not None:
            alignment.place(db, actor, "host", message, [t["id"] for t in made], now)
    return made


def asked(db, idents):
    """The owner must be able to see what to do. Refuse to wait for them without an open question that names the task."""
    from . import asks  # It reads project boards, and those read this list.
    known = asks.naming(db, "host")
    later = [i for i in idents if known.get(i, {}).get("state") == "later"]
    require(not later, f"The owner put off the question about {', '.join(later)}. Do not ask again: note it with `todo note` and go on with the rest.")
    silent = [i for i in idents if known.get(i, {}).get("state") != "open"]
    require(not silent, f"No open question mentions {', '.join(silent)}. Say what the owner should do before you mark it as waiting: "
            f'bin/hub ask host --question "..." --why "..." --task {" ".join(silent)}')


def change(store, actor, verb, idents, note=None, who=None, message=None):
    """Move tasks to another state, or only add to them. A message named here belongs to these tasks and needs no new one."""
    state, now = VERBS[verb], time.time()
    note = None if note is None else string(note, NOTE).strip()
    who = None if who is None else line(who, WHO, "The name")
    require(state or note is not None or who is not None or message, "Give --note, --who or --from.")
    found = numbers(idents)
    with store.db(True) as db:
        if message:
            said(db, message)
        rows = {r["id"]: r for r in db.execute(f"SELECT * FROM todos WHERE id IN ({','.join('?'*len(found))})", found)}
        missing = [name(n) for n in found if n not in rows]
        require(not missing, "There are no such tasks: "+", ".join(missing))
        if state == "waiting":
            asked(db, [name(n) for n in found])
        for number in found:
            old = rows[number]
            after = state or old["state"]
            db.execute("UPDATE todos SET state=?,who=?,note=?,started=?,changed=? WHERE id=?",
                       (after, old["who"] if who is None else who, old["note"] if note is None else note,
                        now if after == "doing" != old["state"] else old["started"], now, number))
            db.execute("INSERT INTO todo_log(todo,message,state,who,note,at,actor) VALUES(?,?,?,?,?,?,?)",
                       (number, message or None, state or "", who or "", note or "", now, actor))
    return [{"id": name(n), "title": rows[n]["title"], "state": SAID[state or rows[n]["state"]]} for n in found]


def nothing(store, actor, spans):
    """These messages need no task. A span such as 3-12 covers those in it that are not sorted yet."""
    pairs = [re.fullmatch(r"([1-9][0-9]{0,14})(?:-([1-9][0-9]{0,14}))?", s) for s in spans]
    require(pairs and all(pairs), "Message numbers look like 12, or 3-12 for a span.")
    now = time.time()
    with store.db(True) as db:
        open_ = [r["id"] for r in db.execute(UNSORTED)]
        chosen = set()
        for pair in pairs:
            first, last = int(pair[1]), int(pair[2] or pair[1])
            if not pair[2]:
                said(db, first)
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


def listing(store, everything=False):
    """For the controller. First the messages that are neither a task nor marked as nothing to do: number and time only."""
    with snapshot(store) as db:
        unsorted = db.execute(UNSORTED).fetchall()
        where = "" if everything else "WHERE state IN ('doing','waiting','todo')"
        rows = db.execute(f"""SELECT * FROM todos LEFT JOIN (SELECT task,message FROM task_origins WHERE space='host')
                              ON task='T'||todos.id {where} ORDER BY todos.id""").fetchall()
        closed = (sum(r["state"] in CLOSED for r in rows) if everything else
                  db.execute("SELECT count(*) FROM todos").fetchone()[0] - len(rows))
        running = db.execute("SELECT * FROM helpers WHERE seat='host' AND ended IS NULL ORDER BY started").fetchall()
        from . import asks
        known = asks.naming(db, "host") if any(r["state"] == "waiting" for r in rows) else {}
    # What the page tells the owner about a task that waits for them. Without a question it tells them nothing to do.
    asking = {"open": "Question #{}", "later": "Question #{}, put off by the owner", "answered": "Question #{}, answered by the owner. Wait for the answer in the chat before acting",
              None: "No question mentions it. Ask with bin/hub ask host --task, or decide it yourself, or close it"}

    def ask(row):
        found = known.get(name(row["id"]), {"state": None, "id": ""})
        if row["state"] == "waiting" and found.get("stopped"):
            return f"Question #{found['id']}, the owner stopped delivery. Do not act on this answer."
        return asking[found["state"]].format(found["id"]) if row["state"] == "waiting" else ""
    order = OPEN+CLOSED
    shown = sorted(rows, key=lambda r: (order.index(r["state"]), r["id"]))
    return {"unsorted": [{"id": r["id"], "at": clock(r["at"])} for r in unsorted],
            "tasks": [{k: v for k, v in {"id": name(r["id"]), "title": r["title"], "state": SAID[r["state"]], "who": r["who"],
                                          "since": clock(r["changed"]), "from": r["message"], "note": r["note"], "ask": ask(r)}.items() if v}
                      for r in shown],
            "closed": closed,
            "agents": [{"id": r["ident"], "name": r["name"], "title": r["title"], "since": clock(r["started"])} for r in running]}


def read(store, messages):
    """The owner's own words, for a controller that no longer has them."""
    found = []
    with store.db() as db:
        for number in numbers(messages):
            said(db, number)
            row = db.execute("SELECT id,at,text,said FROM seat_messages WHERE id=?", (number,)).fetchone()
            found.append({"id": row["id"], "at": clock(row["at"]), "text": row["text"], **({"said": row["said"]} if row["said"] else {})})
    return found


def open_work(store, now=None):
    """What a successor of the controller needs, for hub/briefs.py. Words that the pages would hide stay out here as well."""
    with store.db() as db:
        rows = db.execute("SELECT * FROM todos WHERE state IN ('doing','waiting','todo') AND at<=?", ((now or time.time())+30,)).fetchall()
    rows.sort(key=lambda r: (OPEN.index(r["state"]), r["id"]))
    return {"at": max((r["changed"] for r in rows), default=None), "total": len(rows),
            "items": [{"id": name(r["id"]), "title": r["title"], "code": r["state"], "state": STATES[r["state"]], "owner": r["who"] or None,
                       "note": plain(r["note"], NOTE) or None, "at": r["changed"]} for r in rows]}


def finished(store, since):
    """How many tasks were finished after this time and still are."""
    with store.db() as db:
        return db.execute("SELECT count(*) FROM todos WHERE state='done' AND id IN "
                          "(SELECT todo FROM todo_log WHERE state='done' AND at>?)", (since,)).fetchone()[0]


def board(store, *, since=None, workers=(), selected=None, history=True):
    """The list in the shape of a project board, for the pages that show tasks."""
    with snapshot(store) as db:
        if selected is not None:
            ids = [int(t[1:]) for t in selected if len(t) <= 20 and IDENT.fullmatch(t)]
            rows = db.execute("SELECT * FROM todos WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id",
                              (json.dumps(ids),)).fetchall()
        elif since is None:
            rows = db.execute("SELECT * FROM todos ORDER BY id").fetchall()
        else:
            # A later note can change the task time independently of its last finish.
            # Keep old open tasks and titles still needed by a running worker.
            rows = db.execute("""SELECT * FROM todos WHERE id IN (
                SELECT id FROM todos WHERE state IN ('doing','waiting','todo')
                UNION ALL SELECT id FROM todos WHERE changed>?
                UNION ALL SELECT todo FROM todo_log WHERE state='done' AND at>?
                UNION ALL SELECT value FROM json_each(?)) ORDER BY id""",
                (since, since, json.dumps(workers))).fetchall()
        if not history:
            log = ()
        elif selected is None and since is None:
            log = db.execute("SELECT todo,state,at FROM todo_log WHERE todo IS NOT NULL ORDER BY id").fetchall()
        else:
            log = db.execute("""SELECT todo,state,at FROM todo_log WHERE todo IN
                (SELECT value FROM json_each(?)) ORDER BY id""", (json.dumps([r["id"] for r in rows]),)).fetchall()
    # Nobody named means that the controller does it itself, once it has begun.
    owners = {r["id"]: "host" if r["who"].lower() in ITSELF else r["who"] or ("" if r["state"] == "todo" else "host") for r in rows}
    tasks = [{"id": name(r["id"]), "title": r["title"]+(GONE if r["state"] == "dropped" else ""), "owner": owners[r["id"]],
              "state": BOARD[r["state"]], "createdAt": r["at"], "updatedAt": r["changed"], "summary": r["note"],
              "next": ": ".join(filter(None, ("Waiting for you", plain(r["note"], room(110))))) if r["state"] == "waiting" else "",
              "waiting": r["state"] == "waiting", "dropped": r["state"] == "dropped"} for r in rows]
    return tasks, [{"taskId": name(e["todo"]), "at": e["at"], "kind": KINDS[e["state"]], "by": owners[e["todo"]]} for e in log]


def run(store, actor, args):
    """`bin/hub todo ...`"""
    if args.verb == "add":
        return add(store, actor, args.titles, args.source, args.who or "", args.note or "")
    if args.verb == "nothing":
        return nothing(store, actor, args.messages)
    if args.verb == "name":
        return helpers.name(store, args.agent, line(args.name, WHO, "The name"))
    if args.verb == "read":
        return read(store, args.messages)
    if args.verb == "list":
        return listing(store, args.all)
    return change(store, actor, args.verb, args.ids, args.note, args.who, args.source)
