"""Owner web chat for the Opus sessions: one pinned session for each controller and each agent.

The Hub stores an owner message in its own SQLite file. The seat's own process hands it to
the live session once and stores what the controller answers. All seats run unattended through
controller/desk.py. The channel process below is the fallback for a host seat in a terminal:
it needs a confirmation at every start and stores answers from the `reply` tool only.
No transcript is read, no port is opened and no second session is created.
https://code.claude.com/docs/en/channels-reference
"""
import base64
from contextlib import contextmanager
import fcntl
from functools import cache
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time

from hub.deliveries import fingerprint
from hub import contexts, engines, health, shifts
from hub.names import BRAND, LANGUAGE, LOGIN, RUN, SLUG, unit
from hub.store import Problem, Store, locked, string
from hub.targets import BUILT_IN, TARGETS, bridged
from . import media, uploads
from .targets import STUDIOS

ROOT = Path(__file__).resolve().parent.parent
PINS = {"host": ROOT/".work/opus-handoff/verified", **{key: ROOT/".work/seats"/key/"session" for key in BUILT_IN if key != "host"}}
LOCKS = RUN
INBOX = ROOT/".work/seat"
OFFLINE = " is starting or has stopped. Wait half a minute and try again. "
WAIT = 1800
AGAIN = "\n\n(System note: the service was interrupted a moment ago, so this message may have arrived before. If you see it above already, go on "\
        "from there and do not do it twice.)"
BUSY = "The server is busy and this was not sent. Your text is still here. Just send again."
NOT_STOPPED = "It is not confirmed that it stopped. Look at the chat, and press again if it still works."
STOPS, STOP = "stop/able/", "stop/ask/"  # Then a target: whether its session can end a turn on request, and the owner's request.
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    f'Messages in <channel source="{SLUG}"> were typed by the owner in the private {BRAND} workspace. '
    f"The Hub checked the owner's {LOGIN} and the page origin before storing them. "
    "The owner reads only what you send with the `reply` tool, so answer every message there, in "
    f"{LANGUAGE}, and pass its message_id as reply_to. Use final=false for a short progress note while you keep working. "
    "Read files listed in the images attribute. The usual limits on publishing, deletion, spending and "
    "administrator steps still apply.")
REPLY = {"name": "reply", "description": f"Show a message to the owner in the {BRAND} workspace chat.",
         "inputSchema": {"type": "object", "required": ["text"], "additionalProperties": False, "properties": {
             "text": {"type": "string", "description": "Markdown text, at most 20000 characters."},
             "reply_to": {"type": "string", "description": "message_id of the owner message being answered."},
             "final": {"type": "boolean", "description": "False for a progress note. Defaults to true."}}}}


@cache
def hub_store():
    store = Store(ROOT/"data/hub.sqlite3")
    TARGETS.attach(store)
    return store


def own_store(target):
    """The same database for the process of one seat. It can write only while it is on duty."""
    store = shifts.Seated(ROOT/"data/hub.sqlite3", target)
    TARGETS.attach(store)
    return store


def pin(target):
    """The file that names the one session of this target."""
    return PINS[target] if target in BUILT_IN else ROOT/".work/seats"/target/"session"


def seated(target):
    """A project with a Codex controller moves to its Claude seat once that seat has a pinned session. The rest were never run by Codex."""
    return target != "host" and target in TARGETS and (target not in STUDIOS or PINS[target].is_file())


def lock(target):
    return LOCKS/("seat.lock" if target == "host" else f"seat-{target}.lock")


def root(target):
    return ROOT if target == "host" else TARGETS[target].folder


def shelf(target):
    """Files linked in an answer are looked up here. An agent shows files of the workspace it belongs to."""
    return root(TARGETS[target].parent or target)


def offline(target):
    return TARGETS[target].called+OFFLINE+f"If that does not help, run systemctl --user enable --now {unit(target).removesuffix('.service')} in a terminal on the server."


def identity(target="host"):
    """A stable handle for the pinned session. The session id itself stays here."""
    return fingerprint(["opus-seat", *([] if target == "host" else [target]), pin(target).read_text().strip()])


@contextmanager
def exclusive(target="host", patience=5):
    """Hold the seat for the life of its process. The kernel releases it on exit."""
    path = lock(target)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic()+patience
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                # A status probe holds the lock for an instant. Another channel keeps it.
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def alive(target="host"):
    try:
        fd = os.open(lock(target), os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


# How a message about a new project begins, today and before 2026-12-23. Only Claude may read what the project is for: nobody knows yet whether
# it will be a private one.
REQUESTS = ("[NEW PROJECT]", "\u3010\u65b0\u9879\u76ee\u3011")


class Log:
    """One chat. An owner message has two marks on its way to the session.

    `handed` is stored before anything is sent, `delivered` once the session has it in its conversation. A process
    that ends in between leaves a handed message, and the next one hands it over again and says so (AGAIN).
    """
    def __init__(self, store, target="host"):
        self.store, self.target = store, target
        # Messages this process has handed over, and marks a busy database has not taken yet.
        self.held, self.marks = set(), []
        self.apart = False  # Codex on duty: requests for a new project wait for Claude.

    def add(self, role, text, images=(), final=True, attached=(), ref=None, answers=None, said=None):
        """`answers`: the owner message that this text answers. In the same step it counts as arrived."""
        files, now = [image if isinstance(image, bytes) else media.inline(image) for image in images], time.time()
        with self.store.db(True) as db:
            if ref and (old := db.execute("SELECT id FROM seat_messages WHERE seat=? AND ref=?", (self.target, ref)).fetchone()):
                return old["id"]
            number = db.execute("INSERT INTO seat_messages(seat,role,text,at,final,ref,said) VALUES(?,?,?,?,?,?,?)",
                                (self.target, role, text, now, int(final), ref, said)).lastrowid
            db.executemany("INSERT INTO seat_files VALUES(?,?,?)",
                           [(number, i, data) for i, data in enumerate(files)])
            for i, ident in enumerate(attached):
                if db.execute("UPDATE uploads SET message=?,position=? WHERE id=? AND seat=? AND message IS NULL",
                              (number, i, ident, self.target)).rowcount != 1:
                    raise ValueError("attachment already used")
            if answers:
                db.execute("UPDATE seat_messages SET handed=coalesce(handed,?),delivered=? WHERE id=? AND seat=? AND role='owner' "
                           "AND delivered IS NULL", (now, now, answers, self.target))
        return number

    def repeated(self, request, text, images=(), files=()):
        """The answer for a message that an earlier try with this number has stored, if any."""
        rows = self.rows("m.ref=?", ("send/"+request,), "ASC", 1)
        if not rows:
            return None
        if (not isinstance(images, (list, tuple)) or len(images) > 4 or not all(isinstance(i, (bytes, str)) for i in images)
                or not isinstance(files, (list, tuple)) or len(files) > uploads.COUNT or not all(isinstance(i, str) for i in files)):
            raise ValueError("invalid attachments")
        number = rows[0]["id"]
        want = [image if isinstance(image, bytes) else media.inline(image) for image in images]
        with self.store.db() as db:
            kept_images = [r["data"] for r in db.execute("SELECT data FROM seat_files WHERE message=? ORDER BY position", (number,))]
            kept_files = [(r["sha256"], r["name"]) for r in uploads.of(db, number)]
            found = {r["id"]: (r["sha256"], r["name"]) for r in db.execute(
                f"SELECT id,sha256,name FROM uploads WHERE seat=? AND (message IS NULL OR message=?) AND id IN ({','.join('?'*len(files))})",
                (self.target, number, *files))} if files else {}
            same_text = self.words(number, rows[0]["text"])[0] == text.strip()
        if not same_text or kept_images != want or kept_files != [found.get(ident) for ident in files]:
            return {"error": "The first version had already been sent, and the changed one was not. Look at the chat, then press again to send the changed one.", "already": True}
        return {"accepted": True, "turn": "m"+str(number), "steered": False}

    def claim(self):
        """Mark the next owner message as handed over and return it. `again`: an earlier process may have sent it.

        Seats ask every second, so the write lock is taken only when a message waits. A busy or full
        database keeps the message for the next second. It must not end the session that asks.
        """
        if not self.settle():
            return None
        waiting = ("SELECT id,text,at,handed IS NOT NULL AS again FROM seat_messages WHERE seat=? AND role='owner' "
                   f"AND delivered IS NULL AND id NOT IN ({','.join('?'*len(self.held))}) "
                   +"AND substr(text,1,length(?))!=? "*len(REQUESTS)*self.apart+"ORDER BY id LIMIT 1",
                   (self.target, *self.held, *(word for word in REQUESTS for _ in range(2) if self.apart)))
        try:
            with self.store.db() as db:
                if not db.execute(*waiting).fetchone():
                    return None
            with self.store.db(True) as db:
                row = db.execute(*waiting).fetchone()
                if not row:
                    return None
                db.execute("UPDATE seat_messages SET handed=?,steered=NULL WHERE id=?", (time.time(), row["id"]))
                files = db.execute("SELECT position,data FROM seat_files WHERE message=? ORDER BY position", (row["id"],))
                item = {**dict(row), "files": [tuple(f) for f in files]}
            self.held.add(item["id"])
            return item
        except sqlite3.OperationalError as exc:
            print("message waits:", exc.sqlite_errorname, file=sys.stderr, flush=True)
            return None

    def mark(self, number, change, *values):
        """Store how far a message got. A busy or full database gets the mark later, before the next message."""
        self.marks.append((f"UPDATE seat_messages SET {change} WHERE id=?", (*values, number)))
        return self.settle()

    def settle(self):
        try:
            if self.marks:
                with self.store.db(True) as db:
                    for mark in self.marks:
                        db.execute(*mark)
                self.marks.clear()
            return True
        except sqlite3.OperationalError as exc:
            print("marks wait:", exc.sqlite_errorname, file=sys.stderr, flush=True)
            return False

    def arrived(self, number):
        self.mark(number, "delivered=?", time.time())

    def release(self, item):
        """Nothing of this message was sent just now. It keeps the mark of an earlier process."""
        self.held.discard(item["id"])
        if not item["again"]:
            self.mark(item["id"], "handed=NULL")

    def submitted(self, number, at, steered):
        """Typed into a window at this time, into a running turn or not. controller/hook.py sees it arrive, unless
        this is stored only after the session has begun to answer or has ended the turn. The time is the same as in arrived() there."""
        self.mark(number, "handed=?,steered=?,delivered=CASE WHEN EXISTS(SELECT 1 FROM cache WHERE name=? AND NOT json_extract(value,'$.busy') "
                          "AND json_extract(value,'$.turned')>?) OR NOT ? AND (EXISTS(SELECT 1 FROM seat_parts WHERE substr(message,1,length(?))=? AND at>?) OR EXISTS("
                          "SELECT 1 FROM seat_messages s WHERE s.seat=? AND s.author='claude' AND s.at>?)) THEN ? END",
                  at, int(steered), "context/live/"+self.target, at, int(steered), *(self.target+"/",)*2, at, self.target, at, time.time() if steered else at)

    def handed(self):
        """Messages an earlier process has handed over without hearing that they arrived."""
        return [r["id"] for r in self.rows("m.role='owner' AND m.handed IS NOT NULL AND m.delivered IS NULL", (), "ASC", 50)]

    def open(self):
        """Whether a message has not arrived yet. It goes out by itself, so nobody has to ask for it."""
        with self.store.db() as db:
            return db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND role='owner' AND delivered IS NULL",
                              (self.target,)).fetchone() is not None

    def image(self, number, position):
        with self.store.db() as db:
            row = db.execute("SELECT f.data FROM seat_files f JOIN seat_messages m ON m.id=f.message "
                             "WHERE f.message=? AND f.position=? AND m.seat=?", (number, position, self.target)).fetchone()
        return row["data"] if row else None

    def heads(self, number):
        """The beginning of each picture of a message, enough to tell how large it is."""
        with self.store.db() as db:
            return [row[0] for row in db.execute("SELECT substr(data,1,?) FROM seat_files WHERE message=? ORDER BY position", (media.HEAD, number))]

    def words(self, number, text):
        """An owner message without the list of paths below it, and the files of that list."""
        if head := next((head for head in uploads.HEADS if head in text), None):
            with self.store.db() as db:
                attached = uploads.of(db, number)
            if attached:
                return text[:text.rindex(head)].rstrip(), attached
        return text, []

    def view(self, row):
        number = row["id"]
        # The paths are for the controller. The owner sees the file names.
        text, attached = self.words(number, row["text"]) if row["role"] == "owner" else (row["text"], [])
        message = {"id": str(number), "role": row["role"], "text": text, "at": int(row["at"]*1000), **progress(row)}
        if row["said"]:
            message["said"] = row["said"]
        if row["role"] == "owner" and row["author"]:
            message["by"] = row["author"]
        if row["role"] == "agent" and not bridged(self.target):
            message["by"] = row["author"] or "claude"
            if (row["ref"] or "").startswith("shift/"):
                # Tells of a change of duty. It answers nobody.
                message["duty"] = True
        files = [media.measured({"name": "Picture", "image": True}, head) for head in self.heads(number)] if row["files"] else []
        if row["role"] == "agent":
            files += [media.described(info, path, shelf(self.target)) for info, path in linked(self.target, row)]
            for n, info in enumerate(files):
                if mark := info.pop("mark", None):
                    info["src"] = f"/plays/{self.target}/{number}/{n}/{mark}"
        files += [uploads.shown(self.store, item) for item in attached]
        if files:
            message["files"] = files
        return {"id": "m"+str(number), "messages": [message]}

    def rows(self, where, args, order, limit):
        with self.store.db() as db:
            return db.execute("SELECT m.*,(SELECT count(*) FROM seat_files WHERE message=m.id) AS files "
                              f"FROM seat_messages m WHERE m.seat=? AND ({where}) ORDER BY id {order} LIMIT ?",
                              (self.target, *args, limit)).fetchall()

    def page(self, before=None, size=30, most=400):
        """The latest `size` messages and answers, with the notes between them. Starts right after an answer, so that
        the page has whole pieces of work, unless one of them is longer than `most` rows."""
        before = before or 1 << 62
        talk = "SELECT id FROM seat_messages WHERE seat=? AND id<? AND "
        with self.store.db() as db:
            spare = db.execute(talk+"(role='owner' OR final=1) ORDER BY id DESC LIMIT 1 OFFSET ?", (self.target, before, size)).fetchone()
            start = spare and db.execute(talk+"role='agent' AND final=1 ORDER BY id DESC LIMIT 1", (self.target, spare["id"]+1)).fetchone()
        rows = self.rows("m.id>? AND m.id<?", (start["id"] if start else 0, before), "DESC", most+1)
        turns = [self.view(row) for row in reversed(rows[:most])]
        return {"turns": turns, "cursor": str(rows[:most][-1]["id"]) if start or len(rows) > most else None,
                "questionDrafts": [], "syncedAt": int(time.time()*1000)}

    def since(self, number):
        return [(row["id"], self.view(row)) for row in self.rows("m.id>?", (number,), "ASC", 100)]

    def reached(self):
        """How far the latest messages got, by number. Read every second for an open page."""
        with self.store.db() as db:
            rows = db.execute("SELECT id,role,final,handed,delivered,steered FROM seat_messages WHERE seat=? ORDER BY id DESC LIMIT 80",
                              (self.target,)).fetchall()
        return {row["id"]: progress(row) for row in rows}

    def state(self):
        """Busy means the owner still waits for a final answer, or the seat reports work."""
        rows = self.rows("m.role='owner' OR m.final=1", (), "DESC", 1)
        working = contexts.live(self.store, self.target)
        if (working and working["fresh"] and working["busy"] or
                rows and rows[0]["role"] == "owner" and time.time()-rows[0]["at"] < WAIT):
            return {"state": "active", "activeTurn": "m"+str(rows[0]["id"]) if rows else None,
                    "turnStartedAt": rows[0]["at"] if rows else None}
        return {"state": "idle", "activeTurn": None, "turnStartedAt": None}


    def more(self):
        began = health.renewed(self.store, self.target)
        return {**gauge(self), **engine(self), "newSince": began and int(began*1000),
                "canStop": self.store.cache(STOPS+self.target)[1] is True}

    def stop(self, turn):
        """The owner's tap on Stop, for the turn that the page showed. The process of the seat takes it, once, see Desk.asked_to_stop."""
        if not self.more().get("canStop"):
            return {"error": "This chat cannot be stopped from the page.", "attempted": False}
        now = self.state()
        if now["state"] != "active" or now["activeTurn"] != turn:
            return {"error": "That answer has ended or changed, so nothing was stopped. Please look at the chat.", "attempted": False}
        self.store.cache_put(STOP+self.target, time.time(), time.clock_gettime(time.CLOCK_BOOTTIME))
        return {"stopped": True}

    def holds(self, seat):
        """Whether the same session still answers here."""
        return identity(self.target) == seat and alive(self.target)

    def gone(self):
        return offline(self.target)


def progress(row):
    """What is known about one row. `final` tells an answer from a note. `step` is how far an owner message got, `since`
    when the session could know it, and `during` that a turn was running then. That turn confirms it only at its end."""
    if row["role"] == "agent":
        return {"final": bool(row["final"])}
    since = row["handed"] if row["steered"] else row["delivered"] or row["handed"]
    step = "seen" if row["delivered"] else "sent" if row["handed"] else "stored"
    return {"step": step, **({"since": int(since*1000)} if since else {}), **({"during": True} if row["steered"] else {})}


def engine(log):
    """What the page needs to show who is on duty, and to show and change this controller's model and effort."""
    duty = shifts.view(log.store, log.target)
    if duty["holder"] == "claude":
        return {**engines.state(log.store, log.target), "standing": True, "agent": "Claude", "duty": duty}
    with log.store.db() as db:
        row = shifts.current(db, log.target)
    # Codex runs with the owner's own settings, so there is nothing to choose here.
    return {"model": row["model"] or "codex", "effort": row["effort"] or "", "waiting": False, "standing": True, "agent": "Codex", "duty": duty}


def choices(log, now):
    if now["agent"] == "Claude":
        return {k: {"label": v, "levels": engines.EFFORTS} for k, v in engines.MODELS.items()}
    return {now["model"]: {"label": now["model"], "levels": [now["effort"]] if now["effort"] else []}}


def gauge(log):
    """Context numbers for the chat header, in the shape the page already shows for Codex."""
    now = contexts.live(log.store, log.target)
    if not now:
        return {}
    with log.store.db() as db:
        claude = shifts.current(db, log.target)["holder"] == "claude"
    plan = contexts.size(log.store, log.target, "manager", "claude") if claude else now["size"]
    return {"contextStats": {"reportedWindow": now["size"], "expectedWindow": plan, "targetWindow": plan,
                             "compactTarget": plan, "lastInput": now["used"], "reportedAt": now["at"]}}


def follow(log, seat, poll=1, lifetime=600):
    def look():
        return log.state(), shifts.mark(log.store, log.target)
    known, first, state = log.reached(), log.page(), look()
    seen = int(first["turns"][-1]["id"][1:]) if first["turns"] else 0
    yield {**first, **state[0], "waitingForOwner": False, **log.more()}
    deadline, beat, stamp = time.monotonic()+lifetime, time.monotonic()+10, None
    while time.monotonic() < deadline:
        time.sleep(poll)
        if not log.holds(seat):
            yield {"error": log.gone()}
            return
        # Nobody wrote anything, so there is nothing new. What changes with the time alone comes with the beat.
        before, stamp = stamp, log.store.stamp()
        if stamp == before and time.monotonic() < beat:
            continue
        # Read the marks before the rows, so that a change between the two is still seen as one next time.
        marks = log.reached()
        moved, known = [n for n in marks if n <= seen and marks[n] != known.get(n)], marks
        turns = [log.view(row) for row in log.rows(f"m.id IN ({','.join('?'*len(moved))})", moved, "ASC", len(moved))] if moved else []
        fresh = log.since(seen)
        if fresh:
            seen = fresh[-1][0]
        for turn in turns+[turn for _, turn in fresh]:
            yield {"turn": turn["id"], "message": turn["messages"][0]}
        latest = look()
        if turns or fresh or latest != state or time.monotonic() >= beat:
            state, beat = latest, time.monotonic()+10
            yield {**state[0], **log.more(), "syncedAt": int(time.time()*1000)}


def linked(target, row):
    """The files that an answer links, in the order in which the page counts them."""
    return list(media.sources({"type": "agentMessage", "text": row["text"]}, shelf(target), play=True))[:24]


def played(store, target, number, position, mark):
    """An open sound or film of one answer and its type. The answer says which file it is, and the database is closed before
    anybody reads it. Every reason against it sounds the same."""
    try:
        row, = Log(store, target).rows("m.id=? AND m.role='agent'", (number,), "ASC", 1)
        info, path = linked(target, row)[position-row["files"]] if position >= row["files"] else ({}, None)
        if not info.get("play"):
            raise ValueError("nothing to play")
        file, kind, now = media.played(shelf(target), path)
        if now != mark:
            file.close()
            raise ValueError("file has changed")
        return file, kind
    except (KeyError, IndexError, ValueError, OSError):
        raise Problem(404, "This file is gone or has changed. Please refresh the page and try again.") from None


def asset(log, reference):
    turn, ident, index = reference
    if turn != "m"+ident or not ident.isdigit():
        raise ValueError("unknown attachment")
    data = log.image(int(ident), index)
    if data is not None:
        return {"mime": media.mime(data), "content": base64.b64encode(data).decode()}
    row = log.rows("m.id=?", (int(ident),), "ASC", 1)[0]
    if row["role"] == "owner":
        with log.store.db() as db:
            item = uploads.of(db, row["id"])[index-row["files"]]
        try:
            kind, data = uploads.content(log.store, item)
        except Problem as problem:
            return {"error": str(problem)}
        return {"mime": kind, "content": base64.b64encode(data).decode()}
    _, path = linked(log.target, row)[index-row["files"]]
    kind, data = media.local_file(shelf(log.target), path)
    return {"mime": kind, "content": base64.b64encode(data).decode()}


def serve(log, seat, payload, about):
    """Answer one request of the page about a chat that is there. `about`: who answers and what can be chosen."""
    action = payload.get("action")
    if action == "history":
        yield log.page(int(payload["cursor"]) if payload["cursor"] else None)
    elif action == "watch":
        yield from follow(log, seat)
    elif action == "asset":
        yield asset(log, payload["reference"])
    elif action == "stop":
        yield log.stop(payload["expectedTurn"])
    elif "text" in payload:
        number = log.add("owner", payload["text"].strip(), payload.get("images", []),
                         attached=payload.get("files", []), ref=payload.get("request") and "send/"+payload["request"],
                         said=payload.get("said", "").strip() or None)
        yield {"accepted": True, "turn": "m"+str(number), "steered": bool(payload.get("expectedTurn"))}
    else:
        yield {**log.state(), **log.more(), "createdAt": None, "thread": seat, **about}


def failed(exc, payload):
    """The words for a request that could not be answered. Nothing was stored."""
    action = payload.get("action")
    if locked(exc, action or ("send" if "text" in payload else "status")) and "text" in payload:
        return {"error": BUSY, "attempted": False, "locked": True}
    if action == "stop":
        return {"error": NOT_STOPPED, "attempted": False}
    return {"error": "The attachment is not available or was moved." if action == "asset" else "The chat history is not available right now. The message was not sent.", "attempted": False}


def exchange(payload, store=None):
    """Same private events as the Codex worker, so the gateway and page stay unchanged."""
    action, target = payload.get("action"), payload.get("target", "host")
    try:
        log = Log(store or hub_store(), target)
        if target not in STUDIOS and not pin(target).is_file():
            # Never started yet, so there is no session to name.
            yield {"error": offline(target), "attempted": False}
            return
        seat = identity(target)
        if not alive(target):
            yield {"error": offline(target), "attempted": False}
            return
        if (action or "text" in payload) and payload.get("thread") != seat:
            yield {"error": f"The session of {TARGETS[target].called} has changed. Please refresh.", "attempted": False}
            return
        # Who answers can change, so that comes with more(). The rest is asked for only when a page connects.
        about = {} if action or "text" in payload else {"models": choices(log, engine(log))}
        yield from serve(log, seat, payload, about)
    except (OSError, ValueError, KeyError, IndexError, sqlite3.Error) as exc:
        yield failed(exc, payload)


class Channel:
    """Minimal MCP stdio server: one channel capability and one reply tool."""
    def __init__(self, log, out, inbox=INBOX):
        self.log, self.out, self.inbox = log, out, inbox
        self.lock = threading.Lock()
        self.ready, self.stop = threading.Event(), threading.Event()

    def write(self, message):
        with self.lock:
            self.out.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False)+"\n")
            self.out.flush()

    def deliver(self):
        item = self.log.claim()
        if not item:
            return False
        meta = {"message_id": str(item["id"]), "sender": "owner",
                "sent_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(item["at"]))}
        try:
            paths = []
            for position, data in item["files"]:
                self.inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
                path = self.inbox/f"{item['id']}-{position}.{media.mime(data).split('/')[1]}"
                path.write_bytes(data)
                path.chmod(0o600)
                paths.append(str(path))
            if paths:
                meta["images"] = " ".join(paths)
            self.write({"method": "notifications/claude/channel",
                        "params": {"content": (item["text"] or "(picture)")+(AGAIN if item["again"] else ""), "meta": meta}})
        except OSError:
            self.log.release(item)
            raise
        self.log.arrived(item["id"])
        return True

    def pump(self, settle=5, poll=1):
        # Claude Code drops events silently until it has registered the channel.
        self.ready.wait()
        self.stop.wait(settle)
        while not self.stop.is_set():
            try:
                busy = self.deliver()
            except (OSError, sqlite3.Error):
                busy = False
            if not busy:
                self.stop.wait(poll)

    def reply(self, fields):
        try:
            if not isinstance(fields, dict) or set(fields)-{"text", "reply_to", "final"}:
                raise Problem(400, "unknown field")
            final = fields.get("final", True)
            if type(final) is not bool:
                raise Problem(400, "final must be true or false")
            self.log.add("agent", string(fields.get("text"), 20000, True).strip(), final=final)
            return {"content": [{"type": "text", "text": "shown"}]}
        except (Problem, sqlite3.Error) as exc:
            return {"isError": True, "content": [{"type": "text", "text": "not shown: "+str(exc)}]}

    def handle(self, message):
        method, ident = message.get("method"), message.get("id")
        params = message.get("params") or {}
        if method == "notifications/initialized":
            self.ready.set()
        if ident is None or not method:
            return
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in PROTOCOLS else PROTOCOLS[0],
                      "capabilities": {"experimental": {"claude/channel": {}}, "tools": {}},
                      "serverInfo": {"name": SLUG, "version": "1"}, "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [REPLY]}
        elif method == "tools/call" and params.get("name") == "reply":
            result = self.reply(params.get("arguments"))
        else:
            self.write({"id": ident, "error": {"code": -32601, "message": "not supported"}})
            return
        self.write({"id": ident, "result": result})


def main():
    channel = Channel(Log(hub_store()), sys.stdout)
    with exclusive():
        threading.Thread(target=channel.pump, daemon=True).start()
        for line in sys.stdin:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                channel.handle(message)
        channel.stop.set()


if __name__ == "__main__":
    main()
