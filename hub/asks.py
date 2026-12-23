"""Everything the owner is asked, open questions as well as choices, in one place.

A controller or agent asks once with `bin/hub ask` and goes on with the rest. The owner answers on the page
whenever it suits, one question at a time or many together. Decisions that a project's board carries are listed
below the asked ones.

The owner can also put an entry off, or ask something back. Both leave it open. A question back goes to the asking chat,
and the controller adds its explanation to the entry.

Only /controller/decide records an answer, after the same checks as an owner message. An answer waits HOLD
seconds, so the owner can take it back, and until the asking chat runs. Then one transaction puts it into that
chat's queue and notes the message number, so it enters the queue once, whatever restarts in between. Nothing
here writes to a board or approves a permission request, and no answer never counts as a yes.

What the owner already said in the chat needs no delivery: the controller closes the entry with those words, the page shows
them as the controller's note, and the owner can put the entry back.
"""
from collections import Counter
from datetime import datetime
import json
import re
import time

from . import alignment, deliveries, reports
from .collaboration import board, cards
from .store import Problem, dump, require, string
from .system import timestamp
from .targets import HUB, TARGETS, shown, workspaces
from .words import upper

HOLD, OPEN, BATCH, RECENT, NOTES = 20, 20, 10, 30, 20
QUESTION, OPTION, WHY, LINE, WORDS = 120, 40, 300, 200, 16000  # An answer may be a whole report. The page has the same number.
RUN, RUNS = 1000, 5  # Commands that the owner copies into a terminal. The Hub only shows them.
WAITING = "decided IS NULL AND withdrawn IS NULL"
DROPPED = 0  # The choice Never mind of a board decision. Options count from 1.
CHAT = "chat"  # In place of the owner's login: the controller noted an answer from the chat.
HELD = f"decided IS NOT NULL AND message IS NULL AND decider!='{CHAT}'"


def workspace(seat):
    """Also for a closed project, whose answered questions stay in the list."""
    target = TARGETS.get(seat)
    return target and target.parent or seat


def written(value):
    """A chat answer or explanation as the controller types it: some paragraphs."""
    return line(value, WHY*2, "the explanation", True, breaks=True)


def line(value, limit, name, required=False, breaks=False):
    value = string(value, 20000).strip()
    require(value or not required, f"Please write {name}.")
    require(len(value) <= limit and all(c.isprintable() or breaks and c == "\n" for c in value),
            f"{upper(name)}: at most {limit} characters{'.' if breaks else ', in one line.'}")
    return value


def deadline(value, now):
    """Server time, as `date` prints it. Passing it changes nothing but the label on the page."""
    if not value:
        return None
    try:
        at = datetime.strptime(value, "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        raise Problem(400, "Write the deadline like 2026-12-24 18:00, in server time.") from None
    require(now < at <= now+90*86400, "The deadline has to lie ahead, by at most 90 days.")
    return at


def add(store, cfg, actor, seat, question, options=(), recommend=None, why="", tasks=(), pictures=(), until="", meanwhile="",
        waits="", costs="", public=False, runs=()):
    require(seat in TARGETS)
    now = time.time()
    question, why = line(question, QUESTION, "the question", True), line(why, WHY, "the reason", breaks=True)
    meanwhile, waits = line(meanwhile, LINE, "what happens without an answer"), line(waits, LINE, "what it holds up")
    costs = line(costs, OPTION, "the cost")
    options = [line(option, OPTION, "the option", True) for option in options]
    require(not options or 2 <= len(options) <= 5 and len(set(options)) == len(options), "Give 2 to 5 different options, or none.")
    require(recommend is None or type(recommend) is int and 1 <= recommend <= len(options), "--recommend is the number of an option, counted from 1.")
    require(len(runs) <= RUNS, f"Give at most {RUNS} commands.")
    runs = [line(run, RUN, "the command", True) for run in runs]
    until = deadline(until, now)
    named = alignment.named(store, cfg, workspace(seat), tasks)
    files = reports.gather(cfg, workspace(seat), pictures)
    with store.db(True) as db:
        waiting = db.execute(f"SELECT id,question FROM asks WHERE seat=? AND board IS NULL AND {WAITING}", (seat,)).fetchall()
        same = next((row["id"] for row in waiting if row["question"] == question), None)
        if same:
            raise Problem(409, f"This question is already waiting for the owner as number {same}. It was not sent again.")
        if len(waiting) >= OPEN:
            raise Problem(409, f"{OPEN} questions are already waiting for the owner. Combine or withdraw some first.")
        number = db.execute("INSERT INTO asks(seat,question,options,recommend,why,meanwhile,waits,costs,public,tasks,until,at,actor,runs) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (seat, question, dump(options), recommend, why, meanwhile, waits, costs,
                                                                 int(public), dump(named), until, now, actor, dump(runs))).lastrowid
        reports.keep(db, "ask_pictures", number, files)
    return {"id": number, "waiting": len(waiting)+1}


def withdraw(store, seat, number):
    with store.db(True) as db:
        if not db.execute(f"UPDATE asks SET withdrawn=? WHERE id=? AND seat=? AND board IS NULL AND {WAITING}",
                          (time.time(), number, seat)).rowcount:
            row = db.execute("SELECT decided FROM asks WHERE id=? AND seat=?", (number, seat)).fetchone()
            raise Problem(409, "The owner has already answered. The answer will arrive in the chat." if row and row["decided"] else "No open question has this number.")
    return {"withdrawn": number}


def explain(store, actor, seat, number, text):
    """Add the controller's explanation to an open question."""
    text = written(text)
    with store.db(True) as db:
        row = db.execute(f"SELECT question FROM asks WHERE id=? AND seat=? AND board IS NULL AND {WAITING}", (number, seat)).fetchone()
        if not row:
            raise Problem(409, "No open question has this number.")
        old = [r["text"] for r in db.execute("SELECT text FROM ask_notes WHERE entry=? AND owner=0", (str(number),))]
        if text in old or len(old) >= NOTES:
            raise Problem(409, "This explanation was already added." if text in old else f"A question can have at most {NOTES} explanations.")
        db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,at,actor) VALUES(?,?,0,?,?,?,?)",
                   (str(number), seat, row["question"], text, time.time(), actor))
    return {"explained": number}


def answered(store, seat, number, words):
    """The owner answered in the chat. Close the entry with those words and send nothing."""
    words = written(words)
    with store.db(True) as db:
        row = db.execute(f"SELECT at FROM asks WHERE id=? AND seat=? AND board IS NULL AND {WAITING}", (number, seat)).fetchone()
        if not row:
            raise Problem(409, "No open question has this number. The owner may have answered on the page: see --list.")
        # What the Hub itself put into the chat for the owner says nothing about this question.
        if not db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND role='owner' AND author IS NULL AND at>? AND id NOT IN (SELECT message FROM asks "
                          "WHERE message IS NOT NULL UNION SELECT message FROM ask_notes WHERE message IS NOT NULL)",
                          (seat, row["at"])).fetchone():
            raise Problem(409, "The owner has not said anything in this chat since the question, and nobody else may answer it.")
        db.execute("UPDATE asks SET words=?,decided=?,decider=? WHERE id=?", (words, time.time(), CHAT, number))
        db.execute("DELETE FROM ask_later WHERE entry=?", (str(number),))
    return {"answered": number}


def chosen(row):
    if row["choice"] == DROPPED:
        return "Never mind"
    return json.loads(row["options"])[row["choice"]-1] if row["choice"] else ""


def reached(row):
    """Where an answer is: held here, in the chat's queue, or handed to the session. Or it came from the chat."""
    return "chat" if row["decider"] == CHAT else "held" if row["message"] is None else "queued" if row["delivered"] is None else "delivered"


ANSWERED = """SELECT a.*,coalesce(m.delivered,m.handed) AS delivered FROM asks a LEFT JOIN seat_messages m ON m.id=a.message
              WHERE a.decided IS NOT NULL {} ORDER BY a.decided DESC,a.id DESC LIMIT ?"""


def listing(store, seat):
    """For the asking controller. Answers also arrive in its chat."""
    now, clock = time.time(), lambda at: at and time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
    with store.db() as db:
        waiting = db.execute(f"SELECT * FROM asks WHERE seat=? AND board IS NULL AND {WAITING} ORDER BY id", (seat,)).fetchall()
        later, notes = asides(db)
        settled = db.execute(ANSWERED.format("AND a.seat=?"), (seat, 10)).fetchall()
    return {"waiting": [{"id": r["id"], "question": r["question"], "asked": clock(r["at"]), "until": clock(r["until"]),
                         "overdue": bool(r["until"] and r["until"] < now), "later": str(r["id"]) in later,
                         "notes": [{**note, "at": clock(note["at"])} for note in notes.get(str(r["id"]), ())]} for r in waiting],
            # An answer the owner can still take back is not an answer yet.
            "answered": [{"id": r["id"], "question": r["question"], "choice": chosen(r), "words": r["words"], "at": clock(r["decided"])}
                         for r in settled if reached(r) != "held"]}


def asides(db):
    """Entries the owner put off, and what was said about each entry, both by the name of the entry."""
    notes = {}
    for row in db.execute("SELECT entry,owner,text,at FROM ask_notes ORDER BY id"):
        notes.setdefault(row["entry"], []).append({"owner": bool(row["owner"]), "text": row["text"], "at": row["at"]})
    return {row["entry"] for row in db.execute("SELECT entry FROM ask_later")}, notes


def naming(db, space):
    """For each task of a workspace the question that names it: an open one first, then one that was put off, then the last answer."""
    later, chats = {r["entry"] for r in db.execute("SELECT entry FROM ask_later")}, {t.id for t in shown()}
    found, order = {}, ("open", "later", "answered")
    for row in db.execute("SELECT id,seat,question,tasks,decided FROM asks WHERE board IS NULL AND withdrawn IS NULL AND tasks!='[]' "
                          "ORDER BY waits='',decided DESC,id"):
        if workspace(row["seat"]) != space or row["decided"] is None and row["seat"] not in chats:
            continue
        state = "answered" if row["decided"] else "later" if str(row["id"]) in later else "open"
        for task in json.loads(row["tasks"]):
            old = found.get(task["id"])
            if not old or (order.index(state), -(row["decided"] or 0)) < (order.index(old["state"]), -(old["decided"] or 0)):
                found[task["id"]] = {"state": state, "id": row["id"], "question": row["question"], "decided": row["decided"]}
    return found


def boards(store, cfg, now):
    """Open decisions on the boards, without those the owner has answered. Also the workspaces that cannot be read."""
    found, read, unread = {}, [], []
    for space in workspaces():
        if space == "host":
            continue
        try:
            for task, card in cards(board(store, cfg, space), space, now):
                question = deliveries.decision(task)
                if question:
                    raw = task.get("pending_decision_json", task.get("pendingDecision"))
                    asked = timestamp(raw.get("at", raw.get("askedAt"))) if isinstance(raw, dict) else None
                    key = deliveries.fingerprint([space, card["id"], raw])
                    found[key] = {"key": key, "space": space, "seat": space, "question": question, "asked": asked,
                                  "changed": card["at"], "tasks": [{"id": card["id"], "title": card["title"]}]}
            read.append(space)
        except Problem:
            unread.append(space)
    with store.db() as db:
        handled = {r["board"]: r["seat"] for r in db.execute("SELECT board,seat FROM asks WHERE board IS NOT NULL AND cleared IS NULL")}
        later = {r["entry"]: r["seat"] for r in db.execute("SELECT entry,seat FROM ask_later WHERE length(entry)=64")}
    # Once the project has cleared a decision, the same words can come up again as a new one. A closed project clears nothing.
    gone = [key for key, space in {**handled, **later}.items() if key not in found and space in read]
    if gone:
        with store.db(True) as db:
            db.executemany("UPDATE asks SET cleared=? WHERE board=? AND cleared IS NULL", [(now, key) for key in gone])
            db.executemany("DELETE FROM ask_later WHERE entry=?", [(key,) for key in gone])
    return sorted((item for key, item in found.items() if key not in handled), key=lambda i: -(i["asked"] or i["changed"])), unread


def waits(store, cfg):
    """Open decisions by workspace. What the owner put off does not count."""
    page = overview(store, cfg)
    return Counter(item["space"] for item in page["asked"]+page["boards"] if not item["later"])


def waiting(store, cfg):
    """For the number at the top."""
    return sum(waits(store, cfg).values())


def overview(store, cfg):
    found, unread = boards(store, cfg, time.time())
    # The questions of a closed project wait until it opens again. Nobody there could use an answer.
    chats = {t.id: t.parent or t.id for t in shown()}
    with store.db() as db:
        later, notes = asides(db)
        rows = [r for r in db.execute(f"SELECT * FROM asks WHERE board IS NULL AND {WAITING} ORDER BY waits='',id") if r["seat"] in chats]
        asked = [{**{k: r[k] for k in ("id", "seat", "question", "recommend", "why", "meanwhile", "waits", "costs", "until", "at")},
                  "public": bool(r["public"]), "space": chats[r["seat"]], "options": json.loads(r["options"]), "runs": json.loads(r["runs"]),
                  "tasks": json.loads(r["tasks"]), "pictures": reports.shown(db, "ask_pictures", r["id"]),
                  "later": str(r["id"]) in later, "notes": notes.get(str(r["id"]), [])} for r in rows]
        decided = [{**{k: r[k] for k in ("id", "seat", "question", "words", "decided", "delivered")}, "space": workspace(r["seat"]),
                    "choice": chosen(r), "state": reached(r)} for r in db.execute(ANSWERED.format(""), (RECENT,))]
    return {"asked": asked, "boards": [{**item, "later": item["key"] in later, "notes": notes.get(item["key"], [])} for item in found], "unread": unread, "decided": decided, "hold": HOLD}


def answers(value):
    require(isinstance(value, list) and 1 <= len(value) <= 40)
    for item in value:
        require(isinstance(item, dict) and set(item) in ({"id", "choice", "words"}, {"key", "choice", "words"}))
        require(type(item.get("id", 1)) is int and re.fullmatch("[0-9a-f]{64}", str(item.get("key", "0"*64))))
        require(item["choice"] is None or type(item["choice"]) is int)
        item["words"] = line(item["words"], WORDS, "your note", breaks=True)
        require(item["choice"] is not None or item["words"], "Pick an option or write a line.")
    return value


def decide(store, cfg, actor, body):
    """The owner's answers from the page. One that came too late is named and does not stop the others."""
    now = time.time()
    if set(body) == {"undo"}:
        return undo(store, actor, body["undo"])
    if set(body) == {"entry", "later"}:
        return put_off(store, cfg, body["entry"], body["later"])
    if set(body) == {"entry", "question"}:
        return ask_back(store, cfg, actor, body["entry"], body["question"])
    require(set(body) == {"answers"})
    items, saved, refused = answers(body["answers"]), [], []
    found = {item["key"]: item for item in boards(store, cfg, now)[0]} if any("key" in item for item in items) else {}
    with store.db(True) as db:
        for item in items:
            given = (item["choice"], item["words"], now, actor)
            if "key" in item:
                source = found.pop(item["key"], None)
                # Two devices may answer the same one.
                if not source or db.execute("SELECT 1 FROM asks WHERE board=? AND cleared IS NULL", (item["key"],)).fetchone():
                    refused.append({"key": item["key"], "reason": "It is no longer on the task board, or it was just answered."})
                    continue
                require(item["choice"] in (None, DROPPED))
                number = db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor,board,choice,words,decided,decider) "
                                    "VALUES(?,?,'[]',?,?,'board',?,?,?,?,?)",
                                    (source["seat"], source["question"], dump(source["tasks"]), source["asked"] or source["changed"],
                                     item["key"], *given)).lastrowid
            else:
                number = item["id"]
                row = db.execute(f"SELECT options FROM asks WHERE id=? AND board IS NULL AND {WAITING}", (number,)).fetchone()
                if not row:
                    refused.append({"id": number, "reason": "This was already answered, or the controller took it back."})
                    continue
                require(item["choice"] is None or 1 <= item["choice"] <= len(json.loads(row["options"])))
                db.execute("UPDATE asks SET choice=?,words=?,decided=?,decider=? WHERE id=?", (*given, number))
            db.execute("DELETE FROM ask_later WHERE entry=?", (item.get("key", str(number)),))
            saved.append(number)
    return {"saved": saved, "refused": refused}


GONE = "This was already answered or taken back."


def on_board(store, cfg, name):
    """The chat of a board decision and what it is about. None when the entry is a question, which has a number."""
    require(type(name) is int or isinstance(name, str) and re.fullmatch("[0-9a-f]{64}", name))
    if type(name) is int:
        return None
    for item in boards(store, cfg, time.time())[0]:
        if item["key"] == name:
            return item["seat"], f"Task {item['tasks'][0]['id']}, to decide: {item['question']}"
    raise Problem(409, GONE)


def asked(db, number):
    row = db.execute(f"SELECT seat,question FROM asks WHERE id=? AND board IS NULL AND {WAITING}", (number,)).fetchone()
    if not row:
        raise Problem(409, GONE)
    return row["seat"], f"#{number} {row['question']}"


def put_off(store, cfg, name, later):
    """Decide later. No answer, and the chat hears nothing."""
    require(type(later) is bool)
    found = on_board(store, cfg, name)
    with store.db(True) as db:
        seat, _ = found or asked(db, name)
        db.execute("DELETE FROM ask_later WHERE entry=?", (str(name),))
        if later:
            db.execute("INSERT INTO ask_later VALUES(?,?,?)", (str(name), seat, time.time()))
    return {"later": later}


def ask_back(store, cfg, actor, name, text):
    """Ask first. The entry stays open and moves up again. release() sends the text."""
    text = line(text, WORDS, "your question", True, breaks=True)
    found = on_board(store, cfg, name)
    with store.db(True) as db:
        seat, about = found or asked(db, name)
        if db.execute("SELECT 1 FROM ask_notes WHERE entry=? AND owner=1 AND text=? AND message IS NULL", (str(name), text)).fetchone():
            raise Problem(409, "This is already being sent.")
        db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,at,actor) VALUES(?,?,1,?,?,?,?)",
                   (str(name), seat, about, text, time.time(), actor))
        db.execute("DELETE FROM ask_later WHERE entry=?", (str(name),))
    return {"asked": name}


def undo(store, actor, number):
    require(type(number) is int)
    with store.db(True) as db:
        noted = db.execute("SELECT seat,question,words FROM asks WHERE id=? AND decider=?", (number, CHAT)).fetchone()
        held = f"id=? AND ({HELD} OR decider='{CHAT}')"
        if noted:
            # The chat acted on this note, so it has to hear that the note was wrong.
            db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,at,actor) VALUES(?,?,1,?,?,?,?)",
                       (str(number), noted["seat"], f"#{number} {noted['question']}",
                        f"You noted “{noted['words']}”, but that is not my answer. This is still open.", time.time(), actor))
        if not (db.execute(f"DELETE FROM asks WHERE {held} AND board IS NOT NULL", (number,)).rowcount or
                db.execute(f"UPDATE asks SET choice=NULL,words='',decided=NULL,decider=NULL WHERE {held}", (number,)).rowcount):
            raise Problem(409, "The decision has reached the chat and cannot be undone. To change it, say so in the chat.")
    return {"undone": number}


def together(rows):
    """As many of the first answers as one message can hold. The others follow in the next one."""
    size = 0
    for n, row in enumerate(rows):
        size += len(row["words"])
        if n and size > WORDS:
            return rows[:n]
    return rows


def message(rows):
    parts = []
    for row in rows:
        tasks = ", ".join(t["id"] for t in json.loads(row["tasks"]))
        lines = [(f"Task {tasks}, to decide: " if row["board"] else f"#{row['id']} ")+row["question"]]
        if row["choice"] == DROPPED:
            lines.append("Answer: Never mind. Please clear this entry from the task board. This does not mean I agree.")
        elif row["choice"]:
            lines.append(f"Choice: {row['choice']}. {chosen(row)}")
        if row["words"]:
            lines.append(("Note: " if row["choice"] else "Answer: ")+row["words"])
        # An answer reaches no further than what the owner was shown.
        terms = [*([f"costs {row['costs']}"] if row["costs"] else []), *(["goes public on the internet"] if row["public"] else [])]
        if terms:
            lines.append(f"Stated with the question: {', '.join(terms)}")
        if tasks and not row["board"]:
            lines.append(f"Tasks: {tasks}")
        parts.append("\n".join(lines))
    return f"[Decision] {"\n\n".join(parts)}\n\nThis only answers the questions above. It approves no other spending, publishing, deleting or permissions."


def question(row):
    how = (f'Add the explanation to this entry with `{HUB} ask {row['seat']} --explain {row['entry']} "..."`. There is no need for another question.'
           if len(row["entry"]) < 64 else "Please explain it in the chat.")
    return f"[A question first] {row['about']}\nI say: {row['text']}\n\nThis is not an answer. It stays open. {how}"


def release(store, now=None):
    """Move answers whose time to undo is over into the queue of each running chat, as one owner message per chat.

    A question back goes out at once, as a message of its own."""
    from controller import bridge
    now = now or time.time()
    due, back = f"{HELD} AND decided<=?", "owner=1 AND message IS NULL"
    put = "INSERT INTO seat_messages(seat,role,text,at,final) VALUES(?,'owner',?,?,1)"
    with store.db() as db:
        seats = [r["seat"] for r in db.execute(f"SELECT seat FROM asks WHERE {due} UNION SELECT seat FROM ask_notes WHERE {back}",
                                               (now-HOLD,))]
    for target in seats:
        # Without a running session the answer stays here, and the owner can still change it.
        if target not in TARGETS or not bridge.there(store, target):
            continue
        with store.db(True) as db:
            for row in db.execute(f"SELECT * FROM ask_notes WHERE {back} AND seat=? ORDER BY id", (target,)).fetchall():
                number = db.execute(put, (target, question(row), now)).lastrowid
                db.execute("UPDATE ask_notes SET message=? WHERE id=?", (number, row["id"]))
            rows = db.execute(f"SELECT * FROM asks WHERE {due} AND seat=? ORDER BY decided,id LIMIT ?", (now-HOLD, target, BATCH)).fetchall()
            rows = together(rows)
            if rows:
                number = db.execute(put, (target, message(rows), now)).lastrowid
                db.executemany("UPDATE asks SET message=? WHERE id=?", [(number, r["id"]) for r in rows])
