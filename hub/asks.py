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

`said` holds the owner's words before the page put them into English. The page shows them, and so does `hub todo read`. The
message to the chat has only the English.
"""
from collections import Counter
from datetime import datetime
import json
import math
import re
import time

from . import alignment, deliveries, reports
from .collaboration import board, cards, root_for
from .config import english
from .extras import extra
from .names import room
from .readonly import file_state
from .store import Problem, dump, require, string
from .system import project_time
from .targets import HUB, TARGETS, shown, workspaces

HOLD, OPEN, BATCH, RECENT, NOTES = 20, 20, 10, 30, 20


def limits(language):
    return room(120, language), room(40, language), room(300, language), room(200, language)


WHY = room(300)
WORDS = 16000  # An answer may be a whole report. The page has the same number.
RUN, RUNS = 1000, 5  # Commands that the owner copies into a terminal. The Hub only shows them.
COMMAND_WORD = r"\b(?:commands|command(?! +(?:key|palette)\b| *\+ *(?:(?:shift|option|control) *\+ *)*[a-z0-9]\b))\b"
COMMAND = re.compile(COMMAND_WORD + r"|\bsudo\b|\bin (?:a|the|your) terminal\b|\u547d\u4ee4|\u7ec8\u7aef", re.I)
# A reason can describe past commands. Catch direct instructions to the owner.
INSTRUCTION = re.compile(r"(?:^|[\u3002\uff01\uff1f\uff1a]\s*)\u8bf7(?:\u4f60)?(?:\u5728\u7ec8\u7aef(?:\u4e2d)?)?"
                         r"(?:\u6267\u884c|\u8fd0\u884c)(?:\u4ee5\u4e0b|\u4e0b\u9762|\u8fd9)?\u7684?"
                         r"(?:[1-5\u4e00\u4e8c\u4e09\u56db\u4e94][\u6761\u884c\u4e2a])?\u547d\u4ee4|"
                         r"\bsudo\b|(?:^|[.!?]\s+)(?:please\s+)?run (?:the |these )?"
                         r"(?:(?:[1-5]|one|two|three|four|five) )?" + COMMAND_WORD, re.I | re.M)
WAITING = "decided IS NULL AND withdrawn IS NULL"
DROPPED = 0  # The choice Never mind of a board decision. Options count from 1.
CHAT = "chat"  # In place of the owner's login: the controller noted an answer from the chat.
HELD = f"decided IS NOT NULL AND message IS NULL AND decider!='{CHAT}'"


def workspace(seat):
    """Also for a closed project or bridged session, whose answered questions stay in the list."""
    target = TARGETS.get(seat)
    if target:
        return target.parent or seat
    if TARGETS.store is not None:
        with TARGETS.store.db() as db:
            row = db.execute("SELECT parent FROM bridges WHERE id=?", (seat,)).fetchone()
        if row:
            return row["parent"]
    return seat


def written(value):
    """A chat answer or explanation as the controller types it: some paragraphs."""
    return line(value, WHY*2, "the explanation", True, breaks=True)


def line(value, limit, name, required=False, breaks=False):
    value = string(value, 20000).replace("\r\n", "\n").replace("\r", "\n").strip()
    require(value or not required, f"Please write {name}.")
    require(len(value) <= limit and (breaks or "\n" not in value),
            f"{name[0].upper()+name[1:]}: at most {limit} characters"+("." if breaks else ", in one line."))
    require(all(c.isprintable() or breaks and c in "\n\t" for c in value))
    return value


def typed(value, name, required=False):
    """What the owner wrote on the page, which shows these sentences in its own language."""
    value = string(value, 20000).replace("\r\n", "\n").replace("\r", "\n").strip()
    require(value or not required, f"Please write {name}.")
    require(len(value) <= WORDS, f"{name}: at most {WORDS} characters.")
    require(all(c.isprintable() or c in "\n\t" for c in value))
    return value


def deadline(value, now):
    """Server time, as `date` prints it. Passing it changes nothing but the label on the page."""
    if not value:
        return None
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M")
        at = local.timestamp()
        if local.replace(fold=1).timestamp() != at:  # A skipped or repeated hour in server time.
            raise ValueError
    except (ValueError, OSError, OverflowError):
        raise Problem(400, "Write the deadline like 2026-12-24 18:00, in server time. Avoid skipped or repeated hours.") from None
    require(now < at <= now+90*86400, "The deadline has to lie ahead, by at most 90 days.")
    return at


# Only flag requests to use something, not a proposal to build it or a history of past work.
SHELL = re.compile(r"\b(?:paste|type)\b.{0,45}\bterminal\b|\b(?:run|execute) (?:this |the |that )?(?:script\b|line\b|snippet\b|" + COMMAND_WORD + r")|"
                   r"(?:\u8fd0\u884c|\u6267\u884c)(?:\u8fd9\u4e2a|\u8fd9\u6bb5|\u4ee5\u4e0b)?\u811a\u672c", re.I)
LOOK = re.compile(r"\b(?:in|from|see) (?:the )?report #?\d+\b|"
                  r"(?<!should I )(?<!should we )(?<!can I )(?<!let me )\b(?:open|visit|read|check|review|edit|change|go to|look at|see|download)\b.{0,45}"
                  r"\b(?:page|file|settings?|report|link|dashboard)\b|"
                  r"(?:\u6253\u5f00|\u67e5\u770b|\u8bbf\u95ee|\u770b\u770b|\u770b\u4e00\u4e0b|\u9605\u8bfb|\u8bfb|\u7f16\u8f91|\u6539\u4e00\u4e0b|\u4fee\u6539|\u4e0b\u8f7d).{0,18}(?:\u9875\u9762|\u7f51\u9875|\u6587\u4ef6|\u8bbe\u7f6e|\u62a5\u544a|\u6c47\u62a5|\u94fe\u63a5)", re.I)
ADDRESS = re.compile(r"https://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?=[:/?#\s.,!?\u3002\uff1f\uff0c]|$)|"
                     r"(?<![\w/])#settings(?:/cloud)?(?![\w/-])|(?:^|[\s(`]|[\u4e00-\u9fa5])(?:~?/|[A-Za-z]:\\)[\w.-]+")
REFERENCE = re.compile(r"as above|see (?:above|below|chat|the (?:chat|report))|same as before|"
                       r"\u540c\u4e0a|\u89c1\u4e0a\u6587|\u89c1\u4e0b\u6587|\u89c1\u804a\u5929|\u89c1\u62a5\u544a", re.I)
LABEL = re.compile(r"(?:option |plan )?[a-e1-5]|the (?:first|second|third) one|"
                   r"\u65b9\u6848[\u4e00\u4e8c\u4e09\u56db\u4e94\u7532\u4e59\u4e19]", re.I)
DUE = re.compile(r"(?:\b(?:by|before|until|deadline)\b|\u622a\u6b62\u5230?|\u6700\u665a)[:\uff1a ]*(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)|"
                 r"(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)\s*\u524d", re.I)


def check_card(question, options, details, runs, now, pictures=()):
    text = "\n".join((question, *options, *details))
    if not runs and SHELL.search(text):
        raise Problem(400, "Include the whole line with --run or confirm with --complete if nothing needs typing.")
    if not runs and LOOK.search(text) and not ADDRESS.search(text):
        raise Problem(400, "Give the full address or file path in --why, or use --complete if it is already clear.")
    labels_only = (options and not pictures and not details[0] and all(LABEL.fullmatch(o) for o in options)
                   and not all(re.search(r"\b"+re.escape(o)+r"\b", question, re.I) for o in options))
    if labels_only or any(REFERENCE.fullmatch(option) for option in options):
        raise Problem(400, "Name each choice here or use --complete if the question explains it.")
    plain = re.sub(r"https://\S+", "", question)
    if re.search(r"[?\uff1f]\s*[^?\uff1f\s].*[?\uff1f]|\band (?:should|can|will|do) (?:we|you|I)\b|\u5417[\uff0c,]\u8fd8.*\u5417", plain, re.I):
        raise Problem(400, "Ask one question at a time or use --complete for a single choice.")
    for match in DUE.finditer(text):
        stamp = match[1] or match[2]
        try:
            end = datetime.fromisoformat(stamp if " " in stamp else stamp+" 23:59:59").timestamp()
        except (ValueError, OSError, OverflowError):
            continue
        require(end > now, "Update the past deadline or use --complete for a date in the past that still matters.")


def mark_chat(db, number, now):
    """Only owner messages after this opening of the question can answer it."""
    last = db.execute("SELECT coalesce(max(id),0) FROM seat_messages").fetchone()[0]
    db.execute("INSERT INTO cache VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET at=excluded.at,value=excluded.value",
               (f"ask-after/{number}", now, last))


def add(store, cfg, actor, seat, question, options=(), recommend=None, why="", tasks=(), pictures=(), until="", meanwhile="",
        waits="", costs="", public=False, runs=(), *, complete=False, machine=""):
    require(seat in TARGETS)
    now = time.time()
    space = workspace(seat)
    heading, option_size, reason, detail = limits(extra(space).language)
    question, why = line(question, heading, "the question", True), line(why, reason, "the reason", breaks=True)
    meanwhile, waits = line(meanwhile, detail, "what happens without an answer"), line(waits, detail, "what it holds up")
    costs = line(costs, option_size, "the cost")
    options = [line(option, option_size, "the option", True) for option in options]
    require(not options or 2 <= len(options) <= 5 and len(set(options)) == len(options), "Give 2 to 5 different options, or none.")
    require(recommend is None or type(recommend) is int and 1 <= recommend <= len(options), "--recommend is the number of an option, counted from 1.")
    require(isinstance(runs, (list, tuple)) and len(runs) <= RUNS, f"Give at most {RUNS} commands.")
    runs = [line(run, RUN, "the command", True) for run in runs]
    machine = line(machine, 48, "the computer")
    require(bool(runs) == bool(machine), "Give --on COMPUTER with --run to show where to type the command.")
    # The owner had to look for a command that a card only spoke of.
    require(runs or not COMMAND.search("\n".join((question, *options))) and not INSTRUCTION.search("\n".join((why, waits, meanwhile))),
            "Name the computer with --on COMPUTER and put each command on the card with --run 'WHOLE LINE' so the owner can copy it.")
    if complete is not True:
        check_card(question, options, (why, waits, meanwhile), runs, now, pictures)
    until = deadline(until, now)
    named = alignment.named(store, cfg, space, tasks)
    files = reports.gather(cfg, space, pictures)
    with store.db(True) as db:
        waiting = db.execute(f"SELECT id,question FROM asks WHERE seat=? AND board IS NULL AND {WAITING}", (seat,)).fetchall()
        same = next((row["id"] for row in waiting if row["question"] == question), None)
        if same:
            raise Problem(409, f"This question is already waiting for the owner as number {same}. It was not sent again.")
        if len(waiting) >= OPEN:
            raise Problem(409, f"{OPEN} questions are already waiting for the owner. Combine or withdraw some first.")
        number = db.execute("INSERT INTO asks(seat,question,options,recommend,why,meanwhile,waits,costs,public,tasks,until,at,actor,runs,machine) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (seat, question, dump(options), recommend, why, meanwhile, waits, costs,
                                                                 int(public), dump(named), until, now, actor, dump(runs), machine)).lastrowid
        mark_chat(db, number, now)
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
        # A retry cannot reuse words from before the owner reopened the question.
        # Use message order across clock changes, and the undo time for older databases.
        floor = db.execute("SELECT value FROM cache WHERE name=?", (f"ask-after/{number}",)).fetchone()
        if floor:
            after, value = "id>?", int(floor[0])
        else:
            since = db.execute("SELECT at FROM cache WHERE name=?", (f"ask-undo/{number}",)).fetchone()
            after, value = "at>?", since[0] if since else row["at"]
        # What the Hub itself put into the chat for the owner says nothing about this question.
        if not db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND role='owner' AND author IS NULL AND stopped IS NULL "
                          f"AND {after} AND id NOT IN (SELECT message FROM asks "
                          "WHERE message IS NOT NULL UNION SELECT message FROM ask_notes WHERE message IS NOT NULL)",
                          (seat, value)).fetchone():
            raise Problem(409, "The owner has not said anything in this chat since the question, and nobody else may answer it.")
        db.execute("UPDATE asks SET words=?,decided=?,decider=? WHERE id=?", (words, time.time(), CHAT, number))
        db.execute("DELETE FROM ask_later WHERE entry=?", (str(number),))
    return {"answered": number}


def chosen(row, *, terminal=False):
    if row["choice"] == DROPPED:
        return english("Never mind") if terminal else "Never mind"
    return json.loads(row["options"])[row["choice"]-1] if row["choice"] else ""


def reached(row):
    """Where an answer is: held here, in the chat's queue, or handed to the session. Or it came from the chat."""
    if row["stopped"] is not None:
        return "stopped"
    return "chat" if row["decider"] == CHAT else "held" if row["message"] is None else "queued" if row["delivered"] is None else "delivered"


# Keep stopped answers in the owner's history, out of instructions to controllers.
STOPPED = "EXISTS (SELECT 1 FROM seat_messages s WHERE s.id=a.message AND s.stopped IS NOT NULL AND s.delivered IS NULL)"
SETTLED = f"(a.message IS NOT NULL OR a.decider='{CHAT}') AND NOT {STOPPED}"
ANSWERED = """SELECT a.*,CASE WHEN m.delivered IS NULL THEN m.stopped END AS stopped,
                     CASE WHEN m.stopped IS NULL THEN coalesce(m.delivered,m.handed) ELSE m.delivered END AS delivered
              FROM asks a LEFT JOIN seat_messages m ON m.id=a.message
              WHERE a.decided IS NOT NULL {} ORDER BY a.decided DESC,a.id DESC LIMIT ?"""


def listing(store, seat):
    """For the asking controller. Answers also arrive in its chat."""
    now, clock = time.time(), lambda at: at and time.strftime("%Y-%m-%d %H:%M%z", time.localtime(at))
    with store.db() as db:
        waiting = db.execute(f"SELECT * FROM asks WHERE seat=? AND board IS NULL AND {WAITING} ORDER BY id", (seat,)).fetchall()
        later, notes = asides(db, waiting)
        settled = db.execute(ANSWERED.format(f"AND a.seat=? AND {SETTLED}"), (seat, 10)).fetchall()
    return {"waiting": [{"id": r["id"], "question": r["question"], "asked": clock(r["at"]), "until": clock(r["until"]),
                         "overdue": bool(r["until"] and r["until"] < now), "later": str(r["id"]) in later,
                         "notes": [{"owner": note["owner"], "text": note["text"], "at": clock(note["at"])} for note in notes.get(str(r["id"]), ())]} for r in waiting],
            # An answer the owner can still take back is not an answer yet.
            "answered": [{"id": r["id"], "question": r["question"], "choice": chosen(r, terminal=True), "words": r["words"], "at": clock(r["decided"])}
                         for r in settled]}


def asides(db, waiting, boards=()):
    """Entries the owner put off, and what was said about each entry, both by the name of the entry."""
    notes = {}
    entries = [str(r["id"]) for r in waiting] + [item["key"] for item in boards]
    for row in db.execute("SELECT entry,owner,text,at,said FROM ask_notes "
                          "WHERE entry IN (SELECT value FROM json_each(?)) ORDER BY id", (dump(entries),)):
        notes.setdefault(row["entry"], []).append({"owner": bool(row["owner"]), "text": row["text"], "at": row["at"],
                                                     **({"said": row["said"]} if row["said"] else {})})
    return {row["entry"] for row in db.execute("SELECT entry FROM ask_later")}, notes


def naming(db, space=None, later=None):
    """For each task of a workspace the question that names it: an open one first, then one that was put off, then the last answer."""
    if later is None:
        later = {r["entry"] for r in db.execute("SELECT entry FROM ask_later")}
    chats, found, order = {t.id: t.parent or t.id for t in shown()}, {}, ("open", "later", "answered")
    for row in db.execute(f"SELECT a.id,seat,question,tasks,decided,b.parent,{STOPPED} AS stopped FROM asks a "
                          "LEFT JOIN bridges b ON b.id=a.seat "
                          "WHERE board IS NULL AND withdrawn IS NULL AND tasks!='[]' "
                          "ORDER BY waits='',decided DESC,a.id"):
        place = chats.get(row["seat"]) or row["parent"] or row["seat"]
        if (space is not None and place != space) or (row["decided"] is None and row["seat"] not in chats):
            continue
        state = "answered" if row["decided"] else "later" if str(row["id"]) in later else "open"
        target = found if space is not None else found.setdefault(place, {})
        for task in json.loads(row["tasks"]):
            old = target.get(task["id"])
            if not old or (order.index(state), -(row["decided"] or 0)) < (order.index(old["state"]), -(old["decided"] or 0)):
                target[task["id"]] = {"state": state, "id": row["id"], "seat": row["seat"], "question": row["question"], "decided": row["decided"]}
                if row["stopped"]:
                    target[task["id"]]["stopped"] = True
    return found


known = {}  # Board file: its state on disk and the decisions in it.


def pending(store, cfg, space):
    """The decisions on one board. Every open page asks four times a minute, so a board is read again only after its file changed."""
    path = root_for(cfg, space)/extra(space).board
    state, seen = file_state(path), known.get(path)
    if not seen or seen[0] != state:
        rows = []
        for task, card in cards(board(store, cfg, space), space, math.inf):
            if question := deliveries.decision(task):
                raw = task.get("pending_decision_json", task.get("pendingDecision"))
                asked = project_time(raw.get("at", raw.get("askedAt"))) if isinstance(raw, dict) else None
                rows.append({"key": deliveries.fingerprint([space, card["id"], raw]), "space": space, "seat": space, "question": question,
                             "asked": asked, "changed": card["at"], "tasks": [{"id": card["id"], "title": card["title"]}]})
        seen = known[path] = state, rows
    return seen[1]


def boards(store, cfg, now):
    """Open decisions on the boards, without those the owner has answered. Also the workspaces that cannot be read."""
    # A slow board read cannot retire answers saved while it ran.
    with store.db() as db:
        handled = {r["board"]: r for r in db.execute("SELECT id,board,seat FROM asks WHERE board IS NOT NULL AND cleared IS NULL")}
        later = {r["entry"]: r for r in db.execute("SELECT entry,seat,at FROM ask_later WHERE length(entry)=64")}
    found, read, unread = {}, [], []
    for space in workspaces():
        if space == "host":
            continue
        try:
            # A clock jump hides future cards but does not clear their answers or reminders.
            found.update((item["key"], dict(item)) for item in pending(store, cfg, space))
            read.append(space)
        except (Problem, OSError):
            unread.append(space)
    # Once the project has cleared a decision, the same words can come up again as a new one. A closed project clears nothing.
    gone = [key for key, row in {**handled, **later}.items() if key not in found and row["seat"] in read]
    if gone:
        with store.db(True) as db:
            for key in gone:
                # Only retire the answer or reminder this poll actually saw.
                cleared = key in handled and db.execute("UPDATE asks SET cleared=? WHERE id=? AND cleared IS NULL",
                                                       (now, handled[key]["id"])).rowcount
                removed = key in later and db.execute("DELETE FROM ask_later WHERE entry=? AND at=?", (key, later[key]["at"])).rowcount
                if cleared or removed:
                    advance_revision(db, key, now)
    return sorted((item for key, item in found.items() if key not in handled and item["changed"] <= now+30), key=lambda i: -(i["asked"] or i["changed"])), unread


def direct(db, later):
    """Open questions from visible chats, grouped by their workspace."""
    chats = {t.id: t.parent or t.id for t in shown()}
    rows = db.execute(f"SELECT id,seat,question FROM asks INDEXED BY asks_pending WHERE board IS NULL AND {WAITING} ORDER BY id")
    return [(chats[r["seat"]], r) for r in rows if r["seat"] in chats and str(r["id"]) not in later]


def outstanding(store, cfg):
    page = overview(store, cfg)
    return [item for item in page["asked"]+page["boards"] if not item["later"]]


def waits(store, cfg):
    """Open decisions by workspace. What the owner put off does not count."""
    return Counter(item["space"] for item in outstanding(store, cfg))


def waiting(store, cfg):
    """For the number at the top."""
    return sum(waits(store, cfg).values())


def advance_revision(db, entry, now):
    db.execute("INSERT INTO cache VALUES(?,?,'1') ON CONFLICT(name) DO UPDATE SET at=excluded.at,value=cache.value+1",
               (f"ask-undo/{entry}", now))


def revision(db, entry):
    """An undo or a cleared board entry starts a new revision for the same question."""
    row = db.execute("SELECT value FROM cache WHERE name=?", (f"ask-undo/{entry}",)).fetchone()
    return int(row[0]) if row else 0


def overview(store, cfg):
    found, unread = boards(store, cfg, time.time())
    # The questions of a closed project wait until it opens again. Nobody there could use an answer.
    chats = {t.id: t.parent or t.id for t in shown()}
    with store.db() as db:
        # Read revisions once, on the same snapshot as the answers.
        if not db.in_transaction:
            db.execute("BEGIN")
        revisions = {name.removeprefix("ask-undo/"): int(value) for name, value in
                     db.execute("SELECT name,value FROM cache WHERE name GLOB 'ask-undo/*'")}
        rows = [r for r in db.execute(f"SELECT * FROM asks WHERE board IS NULL AND {WAITING} ORDER BY waits='',id") if r["seat"] in chats]
        later, notes = asides(db, rows, found)
        asked = [{**{k: r[k] for k in ("id", "seat", "question", "recommend", "why", "meanwhile", "waits", "costs", "until", "at", "machine")},
                  "public": bool(r["public"]), "space": chats[r["seat"]], "options": json.loads(r["options"]), "runs": json.loads(r["runs"]),
                  "tasks": json.loads(r["tasks"]), "pictures": reports.shown(db, "ask_pictures", r["id"]),
                  "revision": revisions.get(str(r["id"]), 0), "later": str(r["id"]) in later, "notes": notes.get(str(r["id"]), [])} for r in rows]
        # An offline chat can still receive an older answer. Keep its undo button until it enters the queue.
        recent = db.execute(ANSWERED.format(""), (RECENT,)).fetchall()
        if len(recent) == RECENT:
            last = recent[-1]
            older = f"AND a.id IN (SELECT id FROM asks INDEXED BY asks_due WHERE {HELD} AND (decided,id)<(?,?))"
            recent.extend(db.execute(ANSWERED.format(older), (last["decided"], last["id"], -1)))
        decided = [{**{k: r[k] for k in ("id", "seat", "question", "words", "said", "board", "decided", "delivered")}, "space": workspace(r["seat"]),
                    "choice": chosen(r), "state": reached(r), "revision": revisions.get(r["board"] or str(r["id"]), 0)} for r in recent]
        if found:
            # A second tab could answer while boards() read the files.
            handled = {r[0] for r in db.execute("SELECT board FROM asks WHERE board IS NOT NULL AND cleared IS NULL")}
            found = [dict(i, revision=revisions.get(i["key"], 0)) for i in found if i["key"] not in handled]
    return {"asked": asked, "boards": [{**item, "later": item["key"] in later, "notes": notes.get(item["key"], [])} for item in found], "unread": unread, "decided": decided, "hold": HOLD}


def original(body):
    return string(body.get("said", ""), WORDS).strip()


def question_number(value):
    return type(value) is int and 0 < value < 2**63


def answers(value):
    require(isinstance(value, list) and 1 <= len(value) <= 40)
    for item in value:
        require(isinstance(item, dict) and set(item)-{"said", "revision"} in ({"id", "choice", "words"}, {"key", "choice", "words"}))
        require(type(item.get("revision", 0)) is int)
        require(question_number(item.get("id", 1)) and re.fullmatch("[0-9a-f]{64}", str(item.get("key", "0"*64))))
        require(item["choice"] is None or type(item["choice"]) is int)
        item["words"], item["said"] = typed(item["words"], "your note"), original(item)
        require(item["choice"] is not None or item["words"], "Pick an option or write a line.")
    return value


def decide(store, cfg, actor, body):
    """The owner's answers from the page. One that came too late is named and does not stop the others."""
    now = time.time()
    if set(body)-{"revision"} == {"undo"}:
        require(type(body.get("revision", 0)) is int)
        return undo(store, actor, body["undo"], body.get("revision", 0))
    if set(body) == {"entry", "later"}:
        return put_off(store, cfg, body["entry"], body["later"])
    if set(body)-{"said"} == {"entry", "question"}:
        return ask_back(store, cfg, actor, body["entry"], body["question"], original(body), now)
    require(set(body) == {"answers"})
    # A tab opened before revisions existed can only speak for the first answer.
    items, saved, refused = answers(body["answers"]), [], []
    found = {item["key"]: item for item in boards(store, cfg, now)[0]} if any("key" in item for item in items) else {}
    with store.db(True) as db:
        now = time.time()  # Board reads and waiting for the write lock do not count against Undo.
        chats = {t.id for t in shown()}
        for item in items:
            entry = "key" if "key" in item else "id"
            if item.get("revision", 0) != revision(db, item[entry]):
                refused.append({entry: item[entry], "reason": CHANGED})
                continue
            given = (item["choice"], item["words"], item["said"], now, actor)
            if "key" in item:
                source = found.pop(item["key"], None)
                # Two devices may answer the same one.
                if not source or source["seat"] not in chats or db.execute("SELECT 1 FROM asks WHERE board=? AND cleared IS NULL", (item["key"],)).fetchone():
                    refused.append({"key": item["key"], "reason": "It is no longer on the task board, or it was just answered."})
                    continue
                require(item["choice"] in (None, DROPPED))
                number = db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor,board,choice,words,said,decided,decider) "
                                    "VALUES(?,?,'[]',?,?,'board',?,?,?,?,?,?)",
                                    (source["seat"], source["question"], dump(source["tasks"]), source["asked"] or source["changed"],
                                     item["key"], *given)).lastrowid
            else:
                number = item["id"]
                row = db.execute(f"SELECT seat,options FROM asks WHERE id=? AND board IS NULL AND {WAITING}", (number,)).fetchone()
                if row and row["seat"] not in chats:
                    refused.append({"id": number, "reason": CHANGED})
                    continue
                if not row:
                    refused.append({"id": number, "reason": "This was already answered, or the controller took it back."})
                    continue
                require(item["choice"] is None or 1 <= item["choice"] <= len(json.loads(row["options"])))
                db.execute("UPDATE asks SET choice=?,words=?,said=?,decided=?,decider=? WHERE id=?", (*given, number))
            db.execute("DELETE FROM ask_later WHERE entry=?", (item.get("key", str(number)),))
            saved.append(number)
        awake = time.monotonic()
        db.executemany("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                       [(f"ask-hold/{number}", now, awake) for number in saved])
    return {"saved": saved, "refused": refused}


CHANGED = "This question changed. Refresh and check it again."
GONE = "This was already answered or taken back."


def on_board(store, cfg, name):
    """The chat of a board decision and what it is about. None when the entry is a question, which has a number."""
    require(question_number(name) or isinstance(name, str) and re.fullmatch("[0-9a-f]{64}", name))
    if type(name) is int:
        return None
    for item in boards(store, cfg, time.time())[0]:
        if item["key"] == name:
            return item["seat"], f"Task {item['tasks'][0]['id']}, to decide: {item['question']}"
    raise Problem(409, GONE)


def asked(db, number, found):
    chats = {t.id for t in shown()}
    if found:
        # Check again under the write lock, just as for numbered questions.
        if found[0] not in chats or db.execute("SELECT 1 FROM asks WHERE board=? AND cleared IS NULL", (number,)).fetchone():
            raise Problem(409, GONE)
        return found
    row = db.execute(f"SELECT seat,question FROM asks WHERE id=? AND board IS NULL AND {WAITING}", (number,)).fetchone()
    if not row or row["seat"] not in chats:
        raise Problem(409, GONE)
    return row["seat"], f"#{number} {row['question']}"


def put_off(store, cfg, name, later):
    """Decide later. No answer, and the chat hears nothing."""
    require(type(later) is bool)
    found = on_board(store, cfg, name)
    with store.db(True) as db:
        seat, _ = asked(db, name, found)
        db.execute("DELETE FROM ask_later WHERE entry=?", (str(name),))
        if later:
            db.execute("INSERT INTO ask_later VALUES(?,?,?)", (str(name), seat, time.time()))
    return {"later": later}


def ask_back(store, cfg, actor, name, text, said="", now=None):
    """Ask first. The entry stays open and moves up again. release() sends the text."""
    text, now = typed(text, "your question", True), time.time() if now is None else now
    found = on_board(store, cfg, name)
    with store.db(True) as db:
        seat, about = asked(db, name, found)
        if db.execute("SELECT 1 FROM ask_notes WHERE entry=? AND owner=1 AND text=? AND said=? AND message IS NULL", (str(name), text, said)).fetchone():
            raise Problem(409, "This is already being sent.")
        # A lost reply can be retried just after release. A new note or an explanation ends the retry window.
        last = db.execute("SELECT owner,text,said,actor,at FROM ask_notes WHERE entry=? ORDER BY id DESC LIMIT 1", (str(name),)).fetchone()
        if not (last and last["owner"] and last["actor"] == actor and last["text"] == text and last["said"] == said and -HOLD <= now-last["at"] < 120):
            db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,at,actor,said) VALUES(?,?,1,?,?,?,?,?)",
                       (str(name), seat, about, text, now, actor, said))
            db.execute("DELETE FROM ask_later WHERE entry=?", (str(name),))
    return {"asked": name}


def undo(store, actor, number, expected=0):
    require(question_number(number))
    with store.db(True) as db:
        row = db.execute("SELECT board,cleared,decider,seat,question,words FROM asks WHERE id=?", (number,)).fetchone()
        entry = (row and row["board"]) or number
        # Each board answer has its own permanent id. Clearing it already advanced
        # the question revision, which now belongs to a possible new entry.
        cleared = row and row["board"] and row["cleared"] is not None
        if not cleared and revision(db, entry) != expected:
            raise Problem(409, CHANGED)
        held = f"id=? AND ({HELD} OR decider='{CHAT}')"
        if row and row["decider"] == CHAT:
            # The chat acted on this note, so it has to hear that the note was wrong.
            db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,at,actor) VALUES(?,?,1,?,?,?,?)",
                       (str(number), row["seat"], f"#{number} {row['question']}",
                        f"You noted “{row['words']}”, but that is not my answer. This is still open.", time.time(), actor))
        if not (db.execute(f"DELETE FROM asks WHERE {held} AND board IS NOT NULL", (number,)).rowcount or
                db.execute(f"UPDATE asks SET choice=NULL,words='',said='',decided=NULL,decider=NULL WHERE {held}", (number,)).rowcount):
            raise Problem(409, "The decision has reached the chat and cannot be undone. To change it, say so in the chat.")
        now = time.time()
        if entry == number:
            mark_chat(db, number, now)
        if not cleared:
            advance_revision(db, entry, now)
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
            lines.append("Stated with the question: "+", ".join(terms))
        if tasks and not row["board"]:
            lines.append(f"Tasks: {tasks}")
        parts.append("\n".join(lines))
    return "[DECISION] "+"\n\n".join(parts)+"\n\nThis answers only the question above. It approves no other spending, publishing, deletion or rights."


def before(rows):
    """What the owner said before it became English, as `said` of the message with these answers."""
    return "\n\n".join((f"#{row['id']} " if len(rows) > 1 else "")+row["said"] for row in rows if row["said"]) or None


def question(row):
    how = (f"Add the explanation to this entry with `{HUB} ask {row['seat']} --explain {row['entry']} \"...\"`, not as another question."
           if len(row["entry"]) < 64 else "Please explain it in the chat.")
    return f"[QUESTION BACK] {row['about']}\nThe owner asks: {row['text']}\n\nThis is not an answer. It stays open. "+how


def release(store, now=None):
    """Move answers whose time to undo is over into the queue of each running chat, as one owner message per chat.

    A question back goes out at once, as a message of its own."""
    from controller import bridge
    live = now is None
    now = now or time.time()
    # A time that lies ahead comes from a clock that was set back since. The answer does not wait until the clock is there again.
    due, back = f"{HELD} AND (decided<=? OR decided>?)", "owner=1 AND message IS NULL"
    edges = now-HOLD, now+HOLD
    put = "INSERT INTO seat_messages(seat,role,text,at,said,final) VALUES(?,'owner',?,?,?,1)"
    with store.db() as db:
        seats = [r["seat"] for r in db.execute(f"SELECT seat FROM asks INDEXED BY asks_due WHERE {due} UNION SELECT seat FROM ask_notes WHERE {back}",
                                               edges)]
    for target in seats:
        # Without a running session the answer stays here, and the owner can still change it.
        if target not in TARGETS or not bridge.there(store, target):
            continue
        with store.db(True) as db:
            # The project or guest may have closed since the live check.
            chat = TARGETS.get(target)
            if not chat or not chat.ready:
                continue
            for row in db.execute(f"SELECT * FROM ask_notes WHERE {back} AND seat=? ORDER BY id", (target,)).fetchall():
                number = db.execute(put, (target, question(row), now, row["said"] or None)).lastrowid
                db.execute("UPDATE ask_notes SET message=? WHERE id=?", (number, row["id"]))
            rows = db.execute(f"SELECT * FROM asks WHERE {due} AND seat=? ORDER BY decided,id LIMIT ?", (*edges, target, BATCH)).fetchall()
            # An explicit time simulates elapsed time. On a live poll, also require
            # HOLD awake seconds across clock changes and service restarts.
            if live and rows:
                awake = time.monotonic()
                def ready(row):
                    start = store.cache(f"ask-hold/{row['id']}")[1]
                    return start is None or awake-(start if start <= awake else 0) >= HOLD
                rows = [r for r in rows if ready(r)]
            rows = together(rows)
            if rows:
                number = db.execute(put, (target, message(rows), now, before(rows))).lastrowid
                db.executemany("UPDATE asks SET message=? WHERE id=?", [(number, r["id"]) for r in rows])
