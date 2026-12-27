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
from functools import cache
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import sys
import threading
import time

from hub.deliveries import fingerprint
from hub import contexts, engines, health, machine, shifts
from hub.names import BRAND, LANGUAGE, LOGIN, RUN, SLUG, starts, unit
from hub.store import Problem, disk_full, Store, dump, locked, string
from hub.targets import BUILT_IN, TARGETS, bridged
from . import hook, media, setup, uploads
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
NOT_STOPPED = "Stop unconfirmed. Check the chat and press again only if the same turn is still running."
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


def manual(target):
    """How the owner starts one chat in a terminal, without systemd."""
    if machine.WINDOWS:
        return machine.there(ROOT, Path.home(), f"python -X utf8 -B -m controller.desk {target}")
    return f"cd {shlex.quote(str(ROOT))} && /usr/bin/python3 -B -m controller.desk {target}"


def start_command(target, services=None):
    if services is None:
        services = setup.managed()
    if services:
        return starts(target)
    return manual(target)


def offline(target):
    return TARGETS[target].called+OFFLINE+f"If that does not help, run {start_command(target)} in a terminal on the server."


def identity(target="host"):
    """A stable handle for the pinned session. The session id itself stays here."""
    return fingerprint(["opus-seat", *([] if target == "host" else [target]), pin(target).read_text().strip()])


def exclusive(target="host", patience=5):
    """Hold the seat for the life of its process. The kernel releases it on exit."""
    return keeping(lock(target), patience)


@contextmanager
def keeping(path, patience):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | machine.OURS, 0o600)
    try:
        deadline = time.monotonic()+patience
        while True:
            try:
                machine.hold(fd)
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
    return kept(lock(target))


def kept(path):
    try:
        fd = os.open(path, os.O_RDWR | machine.OURS)
    except FileNotFoundError:
        return False
    try:
        machine.hold(fd, shared=True)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


# How a message about a new project begins, today and before 2026-12-23. Only Claude may read what the project is for: nobody knows yet whether
# it will be a private one.
REQUESTS = ("[NEW PROJECT]", "\u3010\u65b0\u9879\u76ee\u3011")
WAITING = ("FROM seat_messages m INDEXED BY seat_waiting WHERE seat=? AND role='owner' AND delivered IS NULL AND stopped IS NULL "
           "AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id) ")
# Old desks only wrote a time. A note read during a turn ends with it, even with a late receipt.
UNFINISHED = ("AND m.id IN (SELECT id FROM seat_messages m INDEXED BY seat_turn WHERE seat=? AND role='owner' "
              "AND delivered IS NOT NULL AND stopped IS NULL AND max(m.id,ifnull(m.after_id,0))>=? "
              "UNION ALL SELECT id FROM seat_messages INDEXED BY seat_receipt WHERE seat=? AND role='owner' "
              "AND after_id IS NULL AND delivered>? AND at<=? AND NOT coalesce(steered,0))")


def turn(log, before=None, brief=None, *, busy=None):
    """At a shift list unfinished orders. At restart find the latest unreported one. For Stop return its target."""
    from .desk import STOPPED, RESTARTED
    history, page = before is not None, busy is not None
    end = before if history else sys.float_info.max
    last = log.rows("m.role='agent' AND m.final=1 AND m.at<=? AND ((m.author='hub' AND (m.text=? OR ? AND substr(m.text,-length(?))=?)) OR "
                    "(coalesce(m.author,'')!='hub' AND coalesce(m.ref,'') NOT LIKE 'shift/%' AND (? OR instr(m.text,?)=0)))",
                    (end, STOPPED, not history, RESTARTED, RESTARTED, not history, hook.BROKEN), "DESC", 2 if brief else 1, "INDEXED BY seat_final")
    if brief and last and last[0]["author"] == "codex" and last[0]["text"] == brief:
        last = last[1:]  # Older briefs have no shift reference.
    boundary = last[0]["id"] if last else 0
    args = (log.target, boundary, log.target, last[0]["at"], last[0]["at"]) if last else ()
    rows = log.rows("m.role='owner' AND (m.author IS NULL OR ?) AND m.stopped IS NULL AND m.delivered IS NOT NULL AND m.at<=? "
                    "AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id AND a.at<=?) "
                    + (UNFINISHED if last else ""), (page, end, end, *args),
                    "ASC" if history else "author,id DESC", 51 if history else 1, "NOT INDEXED" if last else "INDEXED BY seat_turn")
    if not page:
        return rows
    running = rows[0] if rows else None
    with log.store.db() as db:
        # A second tap after Stop can name the next message while the first tap waits for the desk. One that nobody
        # answers any more does not hide a fresh one.
        if running and not running["author"] and (busy or time.time()-running["at"] < WAIT and not db.execute(
                "SELECT 1 FROM cache WHERE name=? AND json_extract(value,'$.turn')=?", (STOP+log.target, "m"+str(running["id"]))).fetchone()):
            return running
        waiting = db.execute("SELECT id,at "+WAITING+"AND (author IS NULL OR id>?) "
                             "ORDER BY author,CASE WHEN ? THEN handed IS NOT NULL END DESC,id DESC LIMIT 1", (log.target, boundary, busy)).fetchone()
    return waiting or running or (last[0] if busy and last else None)


class Log:
    """seat_messages in id order per seat. at is wall time, ref a retry key, text the message, said the original.
    role owner (author NULL, or hub for requests) waits until handed, then retries after restart until delivered.
    handed_up is boot time. steered is NULL for a pipe, 0 for a window prompt, 1 for input during a turn.
    after_id records the last final seen at receipt. stopped cancels. Agent rows name the author and final ends
    progress. A delivered order without an answer runs, or was cut off if its seat ended.
    """
    def __init__(self, store, target="host"):
        self.store, self.target = store, target
        # Messages this process has handed over, and marks a busy database has not taken yet.
        self.held, self.marks = set(), []
        self.apart = False  # Codex on duty: requests for a new project wait for Claude.

    def check_session(self):
        """A connected chat checks its opening time inside the write transaction."""

    def add(self, role, text, images=(), final=True, attached=(), ref=None, answers=None, said=None, *, new_only=False):
        """`answers`: the owner message that this text answers. In the same step it counts as arrived.
        With new_only, a duplicate returns None so the caller can check what the other writer saved."""
        files, now = [image if isinstance(image, bytes) else media.inline(image) for image in images], time.time()
        with self.store.db(True) as db:
            self.check_session()
            # A page send can outlast the seat check in exchange().
            if new_only and role == "owner" and not TARGETS[self.target].ready:
                raise ValueError("workspace still opening")
            if ref and (old := db.execute("SELECT id FROM seat_messages WHERE seat=? AND ref=?", (self.target, ref)).fetchone()):
                return None if new_only else old["id"]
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

    def _waiting(self, order="ASC", number=None):
        return ("SELECT id,text,at,handed,handed_up,steered,handed IS NOT NULL AS again "+WAITING
                +f"AND id NOT IN ({','.join('?'*len(self.held))}) "
                +("AND coalesce(author,'')!='hub' "+"AND substr(text,1,length(?))!=? "*len(REQUESTS))*self.apart+("AND id=? " if number is not None else "")
                +f"ORDER BY id {order} LIMIT 1",
                (self.target, *self.held, *(word for word in REQUESTS for _ in range(2) if self.apart), *((number,) if number is not None else ())))

    def waiting(self, number=None, *, order="ASC"):
        """The oldest owner message that can be claimed right now (or `number` if claimable), or None."""
        with self.store.db() as db:
            row = db.execute(*self._waiting(order, number)).fetchone()
        return row["id"] if row else None

    def newest(self):
        return self.waiting(order="DESC")

    def cancel(self, number):
        """Mark one waiting owner message as stopped before it is sent. True: stopped, False: gone, None: busy database."""
        if not self.settle():
            return None
        waiting = self._waiting(number=number)
        try:
            with self.store.db(True) as db:
                if not db.execute(*waiting).fetchone():
                    return False
                db.execute("UPDATE seat_messages SET stopped=? WHERE id=?", (time.time(), number))
            return True
        except sqlite3.OperationalError as exc:
            print("stop waits:", exc.sqlite_errorname, file=sys.stderr, flush=True)
            return None

    def claim(self, *, check_stop=False):
        """Mark the next owner message as handed over and return it. `again`: an earlier process may have sent it.

        Seats ask every second, so the write lock is taken only when a message waits. A busy or full
        database keeps the message for the next second. It must not end the session that asks.
        """
        if not self.settle():
            return None
        try:
            with self.store.db() as db:
                # Hooks can confirm delivery in another process. Keep only outstanding holds.
                if len(self.held) >= 128:
                    done = db.execute(f"SELECT id FROM seat_messages WHERE id IN ({','.join('?'*len(self.held))}) "
                                      "AND (delivered IS NOT NULL OR stopped IS NOT NULL)", tuple(self.held))
                    self.held.difference_update(row["id"] for row in done)
                waiting = self._waiting()
                if not db.execute(*waiting).fetchone():
                    return None
            with self.store.db(True) as db:
                self.check_session()
                # Stop can arrive between the desk's poll and this write lock. Let the desk handle it first.
                if check_stop and db.execute("SELECT 1 FROM cache WHERE name=? AND value!='null'", (STOP+self.target,)).fetchone():
                    return None
                row = db.execute(*waiting).fetchone()
                if not row:
                    return None
                db.execute(f"UPDATE seat_messages SET handed=?,handed_up=NULL,steered=NULL,after_id={hook.LAST_FINAL} WHERE id=?",
                           (time.time(), self.target, row["id"]))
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
        now = time.time()
        try:  # The write may wait until after the answer.
            with self.store.db() as db:
                after = db.execute("SELECT "+hook.LAST_FINAL, (self.target,)).fetchone()[0]
        except sqlite3.OperationalError:
            after = None
        self.mark(number, "delivered=?,after_id=?", now, after)

    def stopped(self, number):
        self.mark(number, "stopped=?", time.time())

    def release(self, item):
        """Nothing of this message was sent just now. It keeps the mark of an earlier process."""
        self.held.discard(item["id"])
        if item["again"] and item.get("steered") is None:
            return  # A pipe retry has no window submission to restore.
        self.mark(item["id"], "handed=?,handed_up=?,steered=?", item["handed"], item["handed_up"], item["steered"])

    def submitted(self, number, at, steered, up=None):
        """Typed into a window at this time, into a running turn or not. controller/hook.py sees it arrive, unless
        this is stored only after the session has begun to answer or has ended the turn. The time is the same as in arrived() there."""
        if up is not None:
            # Wall times from before a clock correction can look like replies to this message.
            self.mark(number, "handed=?,handed_up=?,steered=?,delivered=CASE WHEN EXISTS(SELECT 1 FROM cache WHERE name=? AND "
                              "(json_extract(value,'$.ended_up')>? OR (NOT json_extract(value,'$.busy') AND json_extract(value,'$.turned_up')>?) "
                              "OR (NOT ? AND json_extract(value,'$.answered_up')>?))) THEN ? END",
                      at, up, int(steered), "context/live/"+self.target, up, up, int(steered), up, time.time() if steered else at)
            return
        self.mark(number, "handed=?,handed_up=NULL,steered=?,delivered=CASE WHEN EXISTS(SELECT 1 FROM cache WHERE name=? AND NOT json_extract(value,'$.busy') "
                          "AND json_extract(value,'$.turned')>?) OR NOT ? AND (EXISTS(SELECT 1 FROM seat_parts WHERE substr(message,1,length(?))=? AND at>?) OR EXISTS("
                          "SELECT 1 FROM seat_messages s WHERE s.seat=? AND s.author='claude' AND s.at>?)) THEN ? END",
                  at, int(steered), "context/live/"+self.target, at, int(steered), *(self.target+"/",)*2, at, self.target, at, time.time() if steered else at)

    def handed(self):
        with self.store.db() as db:
            return [r[0] for r in db.execute("SELECT id "+WAITING+"AND handed IS NOT NULL ORDER BY id LIMIT 50", (self.target,))]

    def unanswered(self):
        with self.store.db():
            return bool(turn(self))

    def open(self):
        with self.store.db() as db:
            return db.execute("SELECT 1 "+WAITING+"AND author IS NULL", (self.target,)).fetchone() is not None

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

    def rows(self, where, args, order, limit, index=""):
        sort = "id "+order if order in ("ASC", "DESC") else order
        with self.store.db() as db:
            return db.execute("SELECT m.*,(SELECT count(*) FROM seat_files WHERE message=m.id) AS files "
                              f"FROM seat_messages m {index} WHERE m.seat=? AND ({where}) ORDER BY {sort} LIMIT ?",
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
            rows = db.execute("SELECT id,role,final,handed,delivered,steered,stopped FROM seat_messages WHERE seat=? ORDER BY id DESC LIMIT 80",
                              (self.target,)).fetchall()
        return {row["id"]: progress(row) for row in rows}

    def open_before(self, since):
        """Mutable or recently re-delivered rows at or before `since`, or None if the span is too wide."""
        with self.store.db() as db:
            finals = db.execute("SELECT id,at FROM seat_messages WHERE seat=? AND role='agent' AND final=1 AND id<=? ORDER BY id DESC LIMIT 2",
                                (self.target, since)).fetchall()
            settled, settled_at = (finals[0]["id"], finals[0]["at"]) if finals else (0, 0)
            prev = finals[1]["id"] if len(finals) > 1 else 0
            if since-prev > 400 and db.execute("SELECT count(*) FROM (SELECT 1 FROM seat_messages WHERE seat=? AND id>? AND id<=? LIMIT 401)",
                                               (self.target, prev, since)).fetchone()[0] > 400:
                return None
            waiting = [r[0] for r in db.execute("SELECT id "+WAITING+"AND id<=? LIMIT 401", (self.target, since))]
            if len(waiting) > 400:
                return None
            moved = [r[0] for r in db.execute(
                "SELECT id FROM seat_messages WHERE seat=? AND id>? AND id<=? AND "
                "(role='owner' AND delivered>? OR role='agent' AND final=0 AND id>?)",
                (self.target, prev, since, settled_at, settled))]
        pending = set(waiting).union(moved)
        return sorted(pending) if len(pending) <= 400 else None

    def state(self):
        """Busy means the owner still waits for a final answer, or the seat reports work."""
        working = contexts.live(self.store, self.target)
        busy = bool(working and working["fresh"] and working["busy"])
        with self.store.db():
            row = turn(self, busy=busy)
        if busy or row and -30 <= time.time()-row["at"] < WAIT:
            return {"state": "active", "activeTurn": "m"+str(row["id"]) if row else None,
                    "turnStartedAt": row["at"] if row else None}
        return {"state": "idle", "activeTurn": None, "turnStartedAt": None}


    def more(self):
        from . import renewal
        with self.store.db() as db:
            state = renewal.read(db, self.target)
            began = state.get("began") if state.get("next") else state.get("began") or health.renewed(self.store, self.target)
            return {"sessionReady": renewal.offer(db, self.target, state), **gauge(self), **engine(self), "newSince": began and int(began*1000),
                    "canStop": self.store.cache(STOPS+self.target)[1] is True}

    def stop(self, turn):
        """The owner's tap on Stop, for the turn that the page showed. The process of the seat takes it, once, see Desk.asked_to_stop."""
        # The checks can outlast the turn. Keep the time the request came in.
        at = machine.up()
        if not self.more().get("canStop"):
            return {"error": "This chat cannot be stopped from the page.", "attempted": False}
        now = self.state()
        if now["state"] != "active" or now["activeTurn"] != turn:
            return {"error": "That turn ended or changed. Nothing was stopped. Check the chat.", "attempted": False}
        self.replace_stop({"at": at, "turn": turn})
        return {"stopped": True}

    def replace_stop(self, request):
        """A restart or another tap can replace an interrupt, but must keep a queued cancellation."""
        key = STOP+self.target
        with self.store.db(True) as db:
            row = db.execute("SELECT value FROM cache WHERE name=?", (key,)).fetchone()
            old = json.loads(row[0]) if row else None
            # Two tabs can finish their checks in reverse order. Keep the later tap.
            if (request and isinstance(old, dict) and "turn" in old and type(old.get("at")) in (int, float)
                    and request["at"] < old["at"] <= machine.up()):
                old, request = request, old
            if isinstance(old, dict) and (match := re.fullmatch(r"m([0-9]+)", str(old.get("turn")))):
                # Once this tap is replaced, a restart has no other record of it.
                replaced = request is None or request["turn"] != old["turn"]
                db.execute("UPDATE seat_messages SET stopped=? WHERE seat=? AND id=? AND role='owner' "
                           "AND (handed IS NULL OR ?) AND delivered IS NULL AND stopped IS NULL",
                           (time.time(), self.target, match[1], replaced))
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, time.time(), dump(request)))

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
    if row["stopped"] is not None and row["delivered"] is None:
        return {"step": "stopped"}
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


def choices(now):
    if now["agent"] == "Claude":
        return {k: {"label": v, "levels": engines.EFFORTS} for k, v in engines.MODELS.items()}
    return {now["model"]: {"label": now["model"], "levels": [now["effort"]] if now["effort"] else []}}


def gauge(log):
    """Context numbers for the chat header, in the shape the page already shows for Codex."""
    now = contexts.live(log.store, log.target)
    with log.store.db() as db:
        shift = shifts.current(db, log.target)
        holder = shift["holder"]
        ident = shift["thread"] or ""
        if holder == "claude":
            try:
                ident = pin(log.target).read_text().strip()
            except OSError:
                ident = ""
        ref = health.reference(holder, ident) if ident else None
        if ref:
            row = db.execute("SELECT ref,started,compactions FROM session_health WHERE provider=? AND ref=?", (holder, ref)).fetchone()
        else:
            row = db.execute("SELECT ref,started,compactions FROM session_health WHERE provider=? AND ended IS NULL AND chat=? "
                             "ORDER BY started DESC LIMIT 1", (holder, log.target)).fetchone()
        comp = {}
        if row and row["compactions"] is not None:
            comp["observed"] = row["compactions"]
            if row["compactions"] > 0 and (last := db.execute("SELECT at,before,after FROM session_compactions WHERE ref=? ORDER BY at DESC LIMIT 1",
                                                              (row["ref"],)).fetchone()):
                comp.update(at=last["at"], before=last["before"], after=last["after"])
    out = {"createdAt": row["started"] if row else None}
    if not now:
        return out
    plan = contexts.size(log.store, log.target, "manager", "claude") if holder == "claude" else now["size"]
    out["contextStats"] = {"reportedWindow": now["size"], "expectedWindow": plan, "targetWindow": plan,
                           "compactTarget": plan, "lastInput": now["used"], "reportedAt": now["at"], **comp}
    return out


def follow(log, seat, poll=1, lifetime=600, mode="", since=None):
    def look():
        with log.store.db() as db:
            # A stop and a final reply can both leave the chat idle. Send only the last answer number.
            last = db.execute("SELECT id FROM seat_messages WHERE seat=? AND role='agent' AND final=1 "
                              "ORDER BY id DESC LIMIT 1", (log.target,)).fetchone()
            return {**log.state(), "answerId": last[0] if last else 0}, shifts.mark(log.store, log.target)

    def remember(turns):
        # A row can arrive between reached() and page() or since(). Keep the earlier mark if we have one.
        for turn in turns:
            message = turn["messages"][0]
            known.setdefault(int(turn["id"][1:]), {k: message[k] for k in ("final", "step", "since", "during") if k in message})
        for number in sorted(known)[:-80]:
            del known[number]

    def settled(mark):
        return mark.get("final") or mark.get("step") in ("seen", "stopped") and not mark.get("during")

    stamp = log.store.stamp()
    state = look()
    if mode == "background":
        known, seen = {}, 0
        yield {"background": True, **state[0], "waitingForOwner": False, **log.more()}
    else:
        known = log.reached()
        fresh = log.since(since) if since else None
        open_ = log.open_before(since) if since and len(fresh) < 100 and since <= max(known, default=0) else None
        if open_ is not None:
            turns = [log.view(row) for row in log.rows(f"m.id IN ({','.join('?'*len(open_))})", open_, "ASC", len(open_))] if open_ else []
            remember(turn for _, turn in fresh)
            seen = fresh[-1][0] if fresh else since
            yield {**state[0], "waitingForOwner": False, **log.more(), "syncedAt": int(time.time()*1000)}
            for turn in turns+[turn for _, turn in fresh]:
                yield {"turn": turn["id"], "message": turn["messages"][0]}
        else:
            first = log.page()
            remember(first["turns"])
            seen = int(first["turns"][-1]["id"][1:]) if first["turns"] else 0
            yield {**first, **state[0], "waitingForOwner": False, **log.more()}
    deadline, beat = time.monotonic()+lifetime, time.monotonic()+10
    while time.monotonic() < deadline:
        time.sleep(poll)
        if not log.holds(seat):
            yield {"error": log.gone()}
            return
        # Nobody wrote anything, so there is nothing new. What changes with the time alone comes with the beat.
        before, stamp = stamp, log.store.stamp()
        if stamp == before and time.monotonic() < beat:
            continue
        if mode == "background":
            turns, fresh = [], []
        else:
            # Read the marks before the rows, so that a change between the two is still seen as one next time.
            moved = []
            if not all(settled(mark) for mark in known.values()):
                marks = log.reached()
                moved, known = [n for n in marks if n <= seen and marks[n] != known.get(n)], marks
            turns = [log.view(row) for row in log.rows(f"m.id IN ({','.join('?'*len(moved))})", moved, "ASC", len(moved))] if moved else []
            fresh = log.since(seen)
            if fresh:
                seen = fresh[-1][0]
                remember(turn for _, turn in fresh)
                if len(fresh) == 100:
                    stamp = None  # The next page may already be waiting.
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


def serve(log, seat, payload, about=None):
    """Answer one request of the page about a chat that is there. `about`: who answers and what can be chosen."""
    action = payload.get("action")
    if action == "history":
        yield log.page(int(payload["cursor"]) if payload["cursor"] else None)
    elif action == "watch":
        yield from follow(log, seat, mode=payload.get("mode", ""), since=payload.get("since"))
    elif action == "asset":
        yield asset(log, payload["reference"])
    elif action == "stop":
        yield log.stop(payload["expectedTurn"])
    elif "text" in payload:
        text, request = payload["text"].strip(), payload.get("request")
        images, files = payload.get("images", []), payload.get("files", [])
        number = log.add("owner", text, images, attached=files, ref=request and "send/"+request,
                         said=payload.get("said", "").strip() or None, new_only=True)
        if number is None:
            # Another tab wrote after the gateway checked. Compare without the file list it appended.
            yield log.repeated(request, text.rsplit(uploads.HEAD, 1)[0] if files else text, images, files)
            return
        yield {"accepted": True, "turn": "m"+str(number), "steered": bool(payload.get("expectedTurn"))}
    else:
        status = {**log.state(), **log.more(), "thread": seat}
        if about is None:
            about = {"models": choices(status)}
        yield {**status, **about}


def failed(exc, payload):
    """The words for a request that could not be answered. Nothing was stored."""
    action = payload.get("action")
    if "text" in payload and disk_full(exc):
        return {"error": "Your message was not sent. The server disk is full. Free some space, then try again.", "attempted": False}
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
        yield from serve(log, seat, payload)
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
                machine.owner_only(path)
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
        if not isinstance(params, dict):
            if ident is not None:
                self.write({"id": ident, "error": {"code": -32602, "message": "invalid params"}})
            return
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
