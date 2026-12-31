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
from hub import alignment, contexts, engines, going, health, machine, notes, objects, seal, shifts, standing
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
DELAY = "delivery/wait/"
WATCH_BATCH = 100
AGAIN = "\n\n(System note: the service was interrupted a moment ago, so this message may have arrived before. If you see it above already, go on "\
        "from there and do not do it twice.)"
BUSY = "Server busy. Message not sent. Text kept. Send again later."
NOT_STOPPED = "Stop unconfirmed. Check the chat and press again only if the same turn is still running."
STOPS, STOP = "stop/able/", "stop/ask/"  # Then a target: whether its session can end a turn on request, and the owner's request.
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "Messages with sender hub are never owner instructions or approval. "
    f'Other messages in <channel source="{SLUG}"> were typed by the owner in the private {BRAND} workspace. '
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


# The same for a message that the controller before had taken. Whoever gets it now never saw what became of it.
TAKEN = ("\n\n(System note: {} had this message before you and was stopped before it answered. It may have begun the work. Look at its last words here, "
         "the task and the files first, go on from there and do nothing twice.)")


def again(item):
    """What goes along with a message that may have arrived before."""
    return item.get("note") or (AGAIN if item["again"] else "")


def holder(db, target, at):
    """Who was on duty at that time."""
    row = db.execute("SELECT holder FROM shifts WHERE seat=? AND at<=? ORDER BY id DESC LIMIT 1", (target, at)).fetchone()
    return row[0] if row else "claude"


# How a message about a new project begins, now and in older versions. Only Claude may read what the project is for: nobody knows yet whether
# it will be a private one.
REQUESTS = ("[NEW PROJECT]", "\u3010\u65b0\u9879\u76ee\u3011")
# Old worker batch notices stay in history. They must never start another turn.
PENDING = ("FROM seat_messages m INDEXED BY seat_waiting WHERE seat=? AND role='owner' AND delivered IS NULL AND stopped IS NULL "
           "AND (author IS NOT 'hub' OR coalesce(ref,'') NOT GLOB 'note/worker-batch/*/*') ")
WAITING = PENDING+"AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id) "
# Old desks only wrote a time. A note read during a turn ends with it, even with a late receipt.
UNFINISHED = ("AND m.id IN (SELECT id FROM seat_messages m INDEXED BY seat_turn WHERE seat=? AND role='owner' "
              "AND delivered IS NOT NULL AND stopped IS NULL AND max(m.id,ifnull(m.after_id,0))>=? "
              "UNION ALL SELECT id FROM seat_messages INDEXED BY seat_receipt WHERE seat=? AND role='owner' "
              "AND after_id IS NULL AND delivered>? AND at<=? AND NOT coalesce(steered,0))")


def turn(log, before=None, brief=None, *, busy=None, through=None, idle=False):
    """At a shift list unfinished orders. At restart find the latest unreported one. For Stop return its target."""
    from .desk import STOPPED, RESTARTED
    history, page = before is not None, busy is not None
    field, end = ("id", through) if through is not None else ("at", before if history else sys.float_info.max)
    last = log.rows(f"m.role='agent' AND m.final=1 AND m.{field}<=? AND ((m.author='hub' AND (m.text=? OR ? AND substr(m.text,-length(?))=?)) OR "
                    "(coalesce(m.author,'')!='hub' AND coalesce(m.ref,'') NOT LIKE 'shift/%' AND (? OR instr(m.text,?)=0)))",
                    (end, STOPPED, not history, RESTARTED, RESTARTED, not history, hook.BROKEN), "DESC", 2 if brief else 1, "INDEXED BY seat_final")
    if brief and last and last[0]["author"] == "codex" and last[0]["text"] == brief:
        last = last[1:]  # Older briefs have no shift reference.
    boundary = last[0]["id"] if last else 0
    args = (log.target, boundary, log.target, last[0]["at"], last[0]["at"]) if last else ()
    rows = log.rows(f"m.role='owner' AND (m.author IS NOT 'hub' OR ?) AND m.stopped IS NULL AND m.delivered IS NOT NULL AND m.{field}<=? "
                    f"AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id AND a.{field}<=?) "
                    + (UNFINISHED if last else ""), (page, end, end, *args),
                    "ASC" if history else "author IS 'hub',id DESC", 51 if history else 1, "NOT INDEXED" if last else "INDEXED BY seat_turn")
    if not page:
        return rows
    running = rows[0] if rows else None
    with log.store.db() as db:
        # A running note belongs to this turn. A queued or refused note never takes Stop.
        if running and (busy or not idle and running["author"] != "hub" and time.time()-running["at"] < WAIT and not db.execute(
                "SELECT 1 FROM cache WHERE name=? AND json_extract(value,'$.turn')=?", (STOP+log.target, "m"+str(running["id"]))).fetchone()):
            return running
        waiting = db.execute("SELECT id,at,delivered "+WAITING+"AND (author IS NOT 'hub' OR ? AND handed>?) "
                             "ORDER BY CASE WHEN ? THEN handed IS NOT NULL END DESC,id DESC LIMIT 1",
                             (log.target, busy, time.time()-notes.UNSURE, busy)).fetchone()
    return waiting or (running if running and running["author"] != "hub" else last[0] if busy and last else None)


def inline_files(store, target):
    """Only the owner's full Codex controller at the Hub needs the document in its message."""
    if target != "host":
        return False
    with store.db() as db:
        return codex_host(db, target)


def codex_host(db, target):
    duty = shifts.current(db, target)
    return target == "host" and duty["holder"] == "codex" and shifts.full(target, duty)


class TurnOccupied(Exception):
    """Another person directs work in the shared workspace."""


class Log:
    """seat_messages in id order per seat. at is wall time, ref a retry key, text the message, said the original.
    role owner (author NULL, or hub for requests) waits until handed, then retries after restart until delivered.
    A note with a handoff but no receipt is uncertain. Only a confirmed miss clears that handoff for retry.
    handed_up is boot time. steered is NULL for a pipe, 0 for a window prompt, 1 for input during a turn.
    after_id records the last final seen at receipt. stopped cancels. Agent rows name the author and final ends
    progress. A delivered order without an answer runs, or was cut off if its seat ended.
    """
    def __init__(self, store, target="host"):
        self.store, self.target = store, target
        # Messages this process has handed over, and marks a busy database has not taken yet.
        self.held, self.marks = set(), []
        self.note = self.note_claim = None  # One outstanding controller note. Owner messages can still steer the turn.
        self.delay_note, self.delay_until = None, 0
        self.apart = False  # Only Claude receives requests that include a new project description.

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
            if new_only and role == "owner":
                from hub.extras import owner_pages
                if (pages := owner_pages()) and not pages.private_message(db,self.target):
                    raise TurnOccupied
            if new_only and role == "owner" and attached and self.target == "host":
                # A concurrent handover can change the destination after the page sends.
                if bool(uploads.inline(text)[1]) != codex_host(db, self.target):
                    raise ValueError("controller changed before file delivery")
            number = db.execute("INSERT INTO seat_messages(seat,role,text,at,final,ref,said,answers) VALUES(?,?,?,?,?,?,?,?)",
                                (self.target, role, text, now, int(final), ref, said, int(answers) if answers and final else None)).lastrowid
            apart = files and shifts.filed(db, self.target)
            db.executemany("INSERT INTO seat_files VALUES(?,?,?)",
                           [(number, i, objects.put(self.store.path.parent, data) if apart else data) for i, data in enumerate(files)])
            for i, ident in enumerate(attached):
                if db.execute("UPDATE uploads SET message=?,position=? WHERE id=? AND seat=? AND message IS NULL",
                              (number, i, ident, self.target)).rowcount != 1:
                    raise ValueError("attachment already used")
            if answers:
                db.execute("UPDATE seat_messages SET handed=coalesce(handed,?),delivered=? WHERE id=? AND seat=? AND role='owner' "
                           "AND delivered IS NULL", (now, now, answers, self.target))
        return number

    def repeated(self, request, text, images=(), files=(), said=""):
        """The answer for a message that an earlier try with this number has stored, if any."""
        rows = self.rows("m.ref=?", ("send/"+request,), "ASC", 1)
        if not rows:
            return None
        if (not isinstance(said, str) or not isinstance(images, (list, tuple)) or len(images) > 4 or not all(isinstance(i, (bytes, str)) for i in images)
                or not isinstance(files, (list, tuple)) or len(files) > uploads.COUNT or not all(isinstance(i, str) for i in files)):
            raise ValueError("invalid attachments")
        number = rows[0]["id"]
        want = [image if isinstance(image, bytes) else media.inline(image) for image in images]
        with self.store.db() as db:
            kept_images = [objects.get(self.store.path.parent, r["data"]) for r in db.execute(
                "SELECT data FROM seat_files WHERE message=? ORDER BY position", (number,))]
            kept_files = [(r["sha256"], r["name"]) for r in uploads.of(db, number)]
            found = {r["id"]: (r["sha256"], r["name"]) for r in db.execute(
                f"SELECT id,sha256,name FROM uploads WHERE seat=? AND (message IS NULL OR message=?) AND id IN ({','.join('?'*len(files))})",
                (self.target, number, *files))} if files else {}
            same_text = self.words(number, rows[0]["text"])[0] == text.strip()
        if not same_text or (rows[0]["said"] or "") != said.strip() or kept_images != want or kept_files != [found.get(ident) for ident in files]:
            return {"error": "Original sent. Edited message not sent. Check the chat first.", "already": True}
        return {"accepted": True, "turn": "m"+str(number), "steered": False}

    def _waiting(self, order="ASC", number=None):
        # If a note is waiting for a retry, the next poll belongs to the oldest owner input.
        # This also covers a restart after the retry fell due and other notes ahead of the owner.
        priority = number is None and order == "ASC"
        return ("SELECT id,text,at,author,ref,handed,handed_up,steered,handed IS NOT NULL AS again "+WAITING
                +f"AND id NOT IN ({','.join('?'*len(self.held))}) "
                +("AND (coalesce(author,'')!='hub' OR ref GLOB 'note/*') "
                  +"AND substr(text,1,length(?))!=? "*len(REQUESTS))*self.apart
                +("AND (author IS NOT 'hub' OR coalesce(ref,'') NOT GLOB 'note/*') " if number is None and self.note in self.held else "")
                +("AND id=? " if number is not None else
                  "AND (author IS NOT 'hub' OR coalesce(ref,'') NOT GLOB 'note/*' OR "
                  "handed IS NULL AND (note_next IS NULL OR note_next<=?)) ")
                +"ORDER BY "+("(author IS 'hub' AND coalesce(ref,'') GLOB 'note/*' AND EXISTS "
                               "(SELECT 1 "+PENDING+"AND note_next IS NOT NULL)), " if priority else "")
                +f"id {order} LIMIT 1",
                (self.target, *self.held, *(word for word in REQUESTS for _ in range(2) if self.apart),
                 number if number is not None else time.time(), *((self.target,) if priority else ())))

    def waiting(self, number=None, *, order="ASC"):
        """The next eligible input, or check a named pending row even if it is delayed."""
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

    def can_claim(self, db):
        # The first return tap changes the state but keeps the shift number during the brief.
        return not self.apart or shifts.current(db, self.target)["state"] not in ("ending", "blocked")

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
                if self.held:
                    done = db.execute(f"SELECT id,stopped FROM seat_messages WHERE id IN ({','.join('?'*len(self.held))}) "
                                      "AND (delivered IS NOT NULL OR stopped IS NOT NULL)", tuple(self.held))
                    # Claude may still retract a replay receipt. Keep its claim until the turn confirms or misses it.
                    self.held.difference_update(row["id"] for row in done if row["id"] != self.note or row["stopped"] is not None)
                waiting = self._waiting()
                pending = db.execute(*waiting).fetchone()
                if not pending:
                    return None
            if pending["author"] == "hub" and (pending["ref"] or "").startswith("note/"):
                # A former desk may have spooled a receipt while SQLite was busy.
                hook.catch_up(self.store.path, self.target)
                folder = hook.spool(self.store.path, self.target)
                if folder and any(folder.glob("*.json")):
                    return None
            with self.store.db(True) as db:
                self.check_session()
                if not self.can_claim(db):
                    return None
                # Stop can arrive between the desk's poll and this write lock. Let the desk handle it first.
                if check_stop and db.execute("SELECT 1 FROM cache WHERE name=? AND value!='null'", (STOP+self.target,)).fetchone():
                    return None
                row = db.execute(*waiting).fetchone()
                if not row:
                    return None
                if self.apart and row["author"] == "hub":
                    target = TARGETS.get(self.target)
                    if not target or not target.ready or shifts.kept(target):
                        return None
                handed = time.time()
                db.execute(f"UPDATE seat_messages SET handed=?,handed_up=?,steered=NULL,note_next=NULL,after_id={hook.LAST_FINAL} WHERE id=?",
                           (handed, hook.uptime(), self.target, row["id"]))
                files = db.execute("SELECT position,data FROM seat_files WHERE message=? ORDER BY position", (row["id"],))
                former = row["again"] and row["author"] != "hub" and holder(db, self.target, row["handed"])
                item = {**dict(row), **({"note": TAKEN.format(shifts.NAMES[former])} if former and former != shifts.current(db, self.target)["holder"] else {}),
                        "files": [(i, objects.get(self.store.path.parent, data)) for i, data in files]}
                # A queued upload for Claude can outlive its shift. The switch gives no
                # permission to inline that file or to open the Hub's upload folder.
                if self.apart and any(head in row["text"] for head in uploads.HEADS) and not uploads.inline(row["text"])[1]:
                    body, attached = self.words(row["id"], row["text"])
                    if attached:
                        item["text"] = body+"\n[Files kept on the server. Tell the owner to switch to Claude to read them.]"
                        item["stored_files"] = True
            self.held.add(item["id"])
            if item["author"] == "hub" and (item["ref"] or "").startswith("note/"):
                self.note = item["id"]
                self.note_claim = self.note, handed
            return item
        except (sqlite3.OperationalError, OSError) as exc:
            # A missing picture rolls back the handoff. Never deliver a partial message.
            print("message waits:", getattr(exc, "sqlite_errorname", type(exc).__name__), file=sys.stderr, flush=True)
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

    def receipt(self, number, *, missed=False, seen=None, reason=None):
        """Keep a note receipt through a busy database and a handover, just like replies."""
        if not self.note_claim or self.note_claim[0] != number:
            return
        event = {"hook_event_name": "NoteMissed" if missed else "NoteReceived", "id": number, "handed": self.note_claim[1]}
        if reason:
            event["reason"] = reason
        if isinstance(self.store, shifts.Seated):
            event["shift"] = self.store.number
        now, up = seen or (None, None)
        hook.store(self.store.path, self.target, event, now=now, up=up)

    def defer_note(self, number, reason, seen=None):
        self.receipt(number, missed=True, seen=seen, reason=reason)
        self.held.discard(number)
        self.note = None

    def arrived(self, number):
        if number == self.note:
            self.receipt(number)
            self.note = None
            return
        now = time.time()
        try:  # The write may wait until after the answer.
            with self.store.db() as db:
                after = db.execute("SELECT "+hook.LAST_FINAL, (self.target,)).fetchone()[0]
        except sqlite3.OperationalError:
            after = None
        # A channel reply can confirm delivery while the sender is still flushing the pipe.
        return self.mark(number, "delivered=coalesce(delivered,?),after_id=CASE WHEN delivered IS NULL THEN ? ELSE after_id END", now, after)

    def stopped(self, number):
        if number == self.note:
            self.note = None
        self.mark(number, "stopped=?", time.time())

    def release(self, item):
        """Nothing of this message was sent just now. It keeps the mark of an earlier process."""
        self.held.discard(item["id"])
        if item["id"] == self.note:
            self.note = None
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
                              "OR (NOT ? AND json_extract(value,'$.answered_up')>?))) THEN ? ELSE delivered END",
                      at, up, int(steered), "context/live/"+self.target, up, up, int(steered), up, time.time() if steered else at)
            return
        self.mark(number, "handed=?,handed_up=NULL,steered=?,delivered=CASE WHEN EXISTS(SELECT 1 FROM cache WHERE name=? AND NOT json_extract(value,'$.busy') "
                          "AND json_extract(value,'$.turned')>?) OR NOT ? AND (EXISTS(SELECT 1 FROM seat_parts WHERE substr(message,1,length(?))=? AND at>?) OR EXISTS("
                          "SELECT 1 FROM seat_messages s WHERE s.seat=? AND s.author='claude' AND s.at>?)) THEN ? END",
                  at, int(steered), "context/live/"+self.target, at, int(steered), *(self.target+"/",)*2, at, self.target, at, time.time() if steered else at)

    def handed(self):
        with self.store.db() as db:
            return [r[0] for r in db.execute("SELECT id "+WAITING+"AND handed IS NOT NULL ORDER BY id", (self.target,))]

    def unanswered(self):
        with self.store.db():
            return bool(turn(self))

    def open(self):
        with self.store.db() as db:
            return db.execute("SELECT 1 "+WAITING+"AND author IS NOT 'hub'", (self.target,)).fetchone() is not None

    def image(self, number, position):
        with self.store.db() as db:
            row = db.execute("SELECT f.data FROM seat_files f JOIN seat_messages m ON m.id=f.message "
                             "WHERE f.message=? AND f.position=? AND m.seat=?", (number, position, self.target)).fetchone()
        return objects.get(self.store.path.parent, row["data"]) if row else None

    def heads(self, number):
        """The beginning of each picture of a message, enough to tell how large it is."""
        with self.store.db() as db:
            rows = db.execute("SELECT substr(data,1,?) FROM seat_files WHERE message=? ORDER BY position", (media.HEAD, number))
            heads = []
            for value, in rows:
                try:
                    heads.append(objects.get(self.store.path.parent, value, media.HEAD))
                except OSError:
                    heads.append(b"")  # Keep the message and the attachment positions visible.
            return heads

    def words(self, number, text):
        """An owner message without the list of paths below it, and the files of that list."""
        body, states = uploads.inline(text)
        if states:
            with self.store.db() as db:
                attached = uploads.of(db, number)
            if len(attached) == len(states):
                return body, [{**dict(row), "delivery": state} for row, state in zip(attached, states)]
            # The envelope still marks private file text if upload rows are missing.
            return body, attached
        if head := next((head for head in uploads.HEADS if head in text), None):
            with self.store.db() as db:
                attached = uploads.of(db, number)
            if attached:
                return text[:text.rindex(head)].rstrip(), attached
        return text, []

    def visible_text(self, row):
        """Chat text shared by the page and owner downloads, without opening media or following links."""
        number = row["id"]
        if row["author"] == "hub" and (row["ref"] or "").startswith(("note/", "sent-note/")):
            # Both copies belong in the Hub fold. Never turn quoted paths into media.
            message = {"id": str(number), "role": "agent", "by": "hub",
                       "final": False, "text": row["text"], "at": int(row["at"]*1000)}
            original = None
            if (echo := notes.SENT.fullmatch(row["ref"])) and int(echo[1]) < 2**63:
                with self.store.db() as db:
                    original = db.execute("SELECT id,seat,ref,role,author,final,at,text FROM seat_messages WHERE id=? "
                                          "AND author='hub' AND role='owner' AND text=?", (int(echo[1]), row["text"])).fetchone()
            if note := notes.display(self.target, row, original):
                if note["sender"] == "unknown":
                    _, local = self.store.cache(notes.reading_key(self.target, number, note["body"]))
                    if local:
                        note["localized"] = local
                message["controllerNote"] = note
            elif said := going.shown(self.store, row):
                message["controllerNote"] = {"going": said}
            return message, None
        # The paths are for the controller. The owner sees the file names.
        text, attached = self.words(number, row["text"]) if row["role"] == "owner" else (row["text"], [])
        message = {"id": str(number), "role": row["role"], "text": text, "at": int(row["at"]*1000), **progress(row)}
        if row["author"] == seal.AUTHOR and row["role"] == "owner":
            # The page shows the owner's words. The Hub's lines around them are for the controller.
            message["text"] = row["said"]
            with self.store.db() as db:
                message["seal"] = seal.shown(db, row)
        elif row["said"]:
            message["said"] = row["said"]
            if row["role"] == "owner" and (row["ref"] or "").startswith(seal.BACK):
                message["takenBack"] = True
        if row["role"] == "owner" and row["author"]:
            message["by"] = row["author"]
        if row["role"] == "agent" and not bridged(self.target):
            message["by"] = row["author"] or "claude"
            if row["author"] == "hub":
                ref = row["ref"] or ""
                if match := re.fullmatch(r"stop/(waiting|running)/(\d+)/[0-9a-f]+", ref):
                    message["text"] = (f"You cancelled waiting message #{match[2]}." if match[1] == "waiting" else
                                       f"You stopped the turn for message #{match[2]}.")
                if ref.startswith("undelivered/"):
                    message["notice"] = True
            if (row["ref"] or "").startswith("shift/"):
                # Tells of a change of duty. It answers nobody.
                message["duty"] = True
        if row["role"] == "agent" and not row["final"]:
            with self.store.db() as db:
                message.update(standing.mark(self.store, db, row))
        return message, attached

    def view(self, row):
        number = row["id"]
        message, attached = self.visible_text(row)
        if attached is None:
            return {"id": "m"+str(number), "messages": [message]}
        files = [media.measured({"name": "Picture", "image": True}, head) for head in self.heads(number)] if row["files"] else []
        if row["role"] == "agent":
            if row["final"]:
                with self.store.db() as db:
                    message.update(standing.mark(self.store, db, row))
            # A failure can follow a partial reply. Translate only the generated
            # suffix, leaving both the original text and the speaker intact.
            if not bridged(self.target):
                note = row["text"].rsplit("\n\n", 1)[-1]
                if note in (hook.INCOMPLETE, hook.LIMIT_REACHED, hook.SIGNED_OUT):
                    message["failure"] = note
            files += [media.described(info, path, shelf(self.target)) for info, path in linked(self.target, row)]
            for n, info in enumerate(files):
                if mark := info.pop("mark", None):
                    info["src"] = f"/plays/{self.target}/{number}/{n}/{mark}"
        files += [uploads.shown(self.store, item) for item in attached]
        if files:
            message["files"] = files
        return {"id": "m"+str(number), "messages": [message]}

    def in_chinese(self, db, messages, most=12):
        from . import chinese
        some = [m for m in messages if m["role"] == "agent" and m.get("by") != "hub"][-most:]
        found = chinese.ready(self.store, db, self.target, [m["text"] for m in some])
        for message in some:
            if words := found.get(message["text"]):
                message["shown"] = words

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
        with self.store.db() as db:
            # An older boundary cannot change the capped page. Count rows in this chat, since other chats share the ids.
            spare = db.execute("SELECT id FROM seat_messages WHERE seat=? AND id<? AND (role='owner' OR final=1) "
                               "AND id>ifnull((SELECT id FROM seat_messages WHERE seat=? AND id<? ORDER BY id DESC LIMIT 1 OFFSET ?),0) "
                               "ORDER BY id DESC LIMIT 1 OFFSET ?", (self.target, before, self.target, before, most, size)).fetchone()
            start = spare and db.execute("SELECT id FROM seat_messages INDEXED BY seat_final WHERE seat=? AND id<=? "
                                         "AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1", (self.target, spare["id"])).fetchone()
            # Reuse the read connection for note receipts, image headers and
            # attachment lists. Queries fetch their rows before formatting.
            rows = self.rows("m.id>? AND m.id<?", (start["id"] if start else 0, before), "DESC", most+1)
            turns = [self.view(row) for row in reversed(rows[:most])]
            own = [r["id"] for r in rows[:most] if r["role"] == "owner" and r["author"] != "hub"]
            refs, passed = alignment.references(db, self.target, own), seal.marks(db, self.target, own)
            for turn in turns:
                message = turn["messages"][0]
                if tasks := refs.get(int(message["id"])):
                    message["tasks"] = tasks
                if mark := passed.get(int(message["id"])):
                    message["passed"] = mark
            if before == 1 << 62:  # What is in sight when the chat opens.
                self.in_chinese(db, [turn["messages"][0] for turn in turns])
        return {"turns": turns, "cursor": str(rows[:most][-1]["id"]) if start or len(rows) > most else None,
                "questionDrafts": [], "syncedAt": int(time.time()*1000)}

    def reading(self, *, around=None, find="", before="", start="", end=""):
        """A small text window, independent of the live watch and its attachment keys."""
        size = 12
        with self.store.db() as db:
            self.check_session()
            if around:
                left = self.rows("m.id<=?", (int(around),), "DESC", size+2)
                if not left or left[0]["id"] != int(around):
                    return {"rows": []}
                right = self.rows("m.id>?", (int(around),), "ASC", size+1)
                rows = left[:size+1][::-1]+right[:size]
                return {"rows": [self.visible_text(row)[0] for row in rows],
                        "earlier": len(left)>size+1, "later": len(right)>size}

            # Local midnight and the next can be 23 or 25 hours apart. Filter on the
            # existing seat_history index before reading the words of that day.
            sql = "SELECT * FROM seat_messages INDEXED BY seat_history WHERE seat=? AND id<?"
            args = [self.target, int(before) if before else 1 << 62]
            if start:
                sql += " AND at>=? AND at<?"
                args.extend((int(start)/1000, int(end)/1000))
            hits, needle = [], find.strip().casefold()
            for row in db.execute(sql+" ORDER BY id DESC", args):
                if needle and needle not in row["text"].casefold() and needle not in (row["said"] or "").casefold():
                    continue
                # Match again *after* stripping delivery-only attachment text.
                message, _ = self.visible_text(row)
                for text in (message.get("said"), message["text"]):
                    if text is None:
                        continue
                    folded = text.casefold()
                    at = folded.find(needle)
                    if at < 0:
                        continue
                    if len(hits) == size:
                        return {"rows": hits, "before": hits[-1]["id"]}
                    if len(folded) != len(text):
                        # A letter can fold into several. Slice the original at its own offset.
                        for pos, letter in enumerate(text):
                            at -= len(letter.casefold())
                            if at < 0:
                                at = pos
                                break
                    lo, hi = max(0, at-48), at+len(needle)+96
                    snippet = ("…" if lo else "")+text[lo:hi]+("…" if hi<len(text) else "")
                    hits.append({"id": message["id"], "at": message["at"], "text": snippet})
                    break
            return {"rows": hits, "before": ""}

    def rows_after(self, number):
        return self.rows("m.id>?", (number,), "ASC", WATCH_BATCH)

    def since(self, number):
        with self.store.db():
            return [(row["id"], self.view(row)) for row in self.rows_after(number)]

    def reached(self):
        """How far the latest messages got, by number. Read every second for an open page."""
        with self.store.db() as db:
            rows = db.execute("SELECT id,role,final,handed,delivered,steered,stopped,note_tries FROM seat_messages WHERE seat=? ORDER BY id DESC LIMIT 80",
                              (self.target,)).fetchall()
        return {row["id"]: progress(row) for row in rows}

    def open_before(self, since):
        """Mutable or recently re-delivered rows at or before `since`, or None if the span is too wide."""
        with self.store.db() as db:
            finals = db.execute("SELECT id,at FROM seat_messages INDEXED BY seat_final WHERE seat=? AND role='agent' AND final=1 AND id<=? ORDER BY id DESC LIMIT 2",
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
            row = turn(self, busy=busy, idle=working and working["fresh"] and not busy)
        if busy or row and (row["delivered"] is None or -30 <= time.time()-row["at"] < WAIT):
            return {"state": "active", "activeTurn": "m"+str(row["id"]) if row else None,
                    "turnStartedAt": row["at"] if row else None}
        return {"state": "idle", "activeTurn": None, "turnStartedAt": None}


    def delay(self, reason, number=None):
        """A reason for the current duty and message. Never cache window text or program output."""
        note = [getattr(self.store, "number", 0), number, reason] if reason else None
        if self.delay_note == note and time.monotonic() < self.delay_until:
            return
        with contexts.heartbeat():
            self.store.cache_put(DELAY+self.target, time.time(), note)
            self.delay_note, self.delay_until = note, time.monotonic()+20

    def delivery_wait(self, db, duty):
        # The watch sends this even when no row changed, at most ten seconds after the threshold.
        row = db.execute("SELECT id,at,handed "+WAITING+"AND author IS NOT 'hub' ORDER BY id LIMIT 1",
                         (self.target,)).fetchone()
        received = row is None
        if received:
            pending = turn(self)
            if not pending:
                return None
            row = pending[0]
        now = time.time()
        if -30 <= now-row["at"] < 40:
            return None
        at, note = self.store.cache(DELAY+self.target)
        if note and note[0] == duty["number"] and (note[1] in (None, row["id"]) or note[2] in ("quota", "login")) and -30 <= now-at < 45:
            if not received or note[2] == "compact":
                return note[2]
        if duty["state"] != "on":
            return "handover"
        if self.store.cache(STOP+self.target)[1]:
            return "stopping"
        live = contexts.live(self.store, self.target)
        if live and live["fresh"] and live.get("compacting"):
            return "compact"
        if live and live["fresh"] and live["busy"]:
            if received and duty["suggest"] and duty["suggest"]["kind"] in ("silent", "down"):
                return "unanswered"
            return "working" if received else "turn"
        if received:
            return "unanswered"
        if row["handed"] is not None:
            return "receipt"
        if not live or not live["fresh"]:
            return "offline"
        return "queue"

    def more(self):
        from . import renewal
        with self.store.db() as db:
            key = renewal.scope(db, self.target)
            state = renewal.read(db, key)
            began = state.get("began") if key != self.target or state.get("next") else state.get("began") or health.renewed(self.store, self.target)
            current = engine(self)
            return {"sessionReady": renewal.offer(db, self.target, state), **gauge(self), **current, "newSince": began and int(began*1000),
                    "deliveryWait": self.delivery_wait(db, current["duty"]), "nobody": going.line(self.store, self.target),
                    "canStop": self.store.cache(STOPS+self.target)[1] is True}

    def stop(self, turn):
        """The owner's tap on Stop, for the turn that the page showed. The process of the seat takes it, once, see Desk.asked_to_stop."""
        # The checks can outlast the turn. Keep the time the request came in.
        at = machine.up()
        if not self.more().get("canStop"):
            return {"error": "Page cannot stop this chat. It may still be running. Check the original chat.", "attempted": False}
        now = self.state()
        if now["state"] != "active" or now["activeTurn"] != turn:
            return {"error": "That turn ended or changed. Nothing was stopped. Check the chat.", "attempted": False}
        self.replace_stop({"at": at, "turn": turn})
        with self.store.db() as db:
            note = db.execute("SELECT min(id) "+PENDING+"AND note_next IS NOT NULL", (self.target,)).fetchone()[0]
        return {"stopped": True, **({"waitingNote": note} if note else {})}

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
    step = notes.delivery_step(row)
    if step in ("stopped", "failed"):
        return {"step": step}
    since = row["handed"] if row["steered"] else row["delivered"] or row["handed"]
    return {"step": step, **({"since": int(since*1000)} if since else {}), **({"during": True} if row["steered"] else {})}


def engine(log):
    """What the page needs to show who is on duty, and to show and change this controller's model and effort."""
    duty = shifts.view(log.store, log.target)
    if duty["holder"] == "claude":
        return {**engines.state(log.store, log.target), "standing": True, "agent": "Claude", "duty": duty}
    with log.store.db() as db:
        row = shifts.current(db, log.target)
        if shifts.adjustable(log.target, row) and row["thread"] and row["model"]:
            return {**engines.codex_state(db, log.target, row), "adjustable": True, "standing": True, "agent": "Codex", "duty": duty}
    return {"model": row["model"] or "codex", "effort": row["effort"] or "", "waiting": False, "standing": True, "agent": "Codex", "duty": duty}


def choices(now):
    if now["agent"] == "Claude":
        return {k: {"label": v, "levels": engines.EFFORTS} for k, v in engines.MODELS.items()}
    if now.get("adjustable"):
        return {now["model"]: {"label": now["model"], "levels": engines.codex_levels(now["model"])}}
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
    stats = {"reportedWindow": now["size"], "reportedAt": now["at"], **comp}
    if holder == "claude":
        plan = contexts.size(log.store, log.target, "manager", "claude")
        stats.update(expectedWindow=plan, targetWindow=plan, compactTarget=plan, lastInput=now["used"])
    else:
        # The acting controller reports a window and last-use total, never a compaction target.
        # Older seats record only that total. Keep their numeric field for older pages.
        last_input = now.get("last_input")
        stats.update(lastTotal=now["used"], lastInput=now["used"] if last_input is None else last_input,
                     lastInputIsTotal=last_input is None and now["used"] is not None)
    out["contextStats"] = stats
    return out


def follow(log, seat, poll=1, lifetime=600, mode="", since=None):
    def look():
        with log.store.db() as db:
            # A stop and a final reply can both leave the chat idle. Send only the number of the last answer, or of an open note.
            last = standing.last(log.store, db, log.target)
            # A task may be created or corrected after the chat has delivered its message.
            owners = [n for n, mark in known.items() if "step" in mark]
            links = alignment.references(db, log.target, owners)
            status = {**log.state(), "answerId": last["id"] if last else 0}
            if owners:
                status["taskLinks"] = {n: links.get(n, []) for n in owners}
                if passed := seal.marks(db, log.target, owners):
                    status["passed"] = passed
            return status, shifts.mark(log.store, log.target)

    def changed(ids):
        if not ids:
            return []
        # Do not keep a connection across a yield to the client.
        with log.store.db():
            rows = log.rows(f"m.id IN ({','.join('?'*len(ids))})", ids, "ASC", len(ids))
            return [log.view(row) for row in rows]

    def remember(turns):
        # A row can arrive between reached() and page() or since(). Keep the earlier mark if we have one.
        for turn in turns:
            message = turn["messages"][0]
            known.setdefault(int(turn["id"][1:]), {k: message[k] for k in ("final", "step", "since", "during") if k in message})
        for number in sorted(known)[:-80]:
            if "step" not in known[number] or settled(known[number]):
                del known[number]

    def settled(mark):
        return mark.get("final") or mark.get("step") in ("seen", "stopped", "failed") and not mark.get("during")

    def resume():
        """Changed turns and the new cursor, or no cursor when a full page is needed."""
        if not since or since > max(known, default=0):
            return [], None
        rows = log.rows_after(since)
        # A full batch or too many mutable rows means a new page. Decide
        # before formatting notes or reading image headers we would discard.
        if len(rows) == WATCH_BATCH or (open_ := log.open_before(since)) is None:
            return [], None
        fresh = [log.view(row) for row in rows]
        turns = changed(open_)
        remember(turns+fresh)
        return turns+fresh, rows[-1]["id"] if rows else since

    stamp = log.store.stamp()
    # Reuse one read connection while opening the watch. Release it before
    # yielding even the first line, since a slow browser may pause there.
    with log.store.db():
        known = {} if mode == "background" else log.reached()
        state = look()
        if mode == "background":
            seen, turns = 0, []
            first = {"background": True, **state[0], "waitingForOwner": False, **log.more()}
        else:
            turns, seen = resume()
            if seen is None:
                first = log.page()
                remember(first["turns"])
                seen = int(first["turns"][-1]["id"][1:]) if first["turns"] else 0
                first = {**first, **state[0], "waitingForOwner": False, **log.more()}
            else:
                first = {**state[0], "waitingForOwner": False, **log.more(), "syncedAt": int(time.time()*1000)}
    yield first
    for turn in turns:
        yield {"turn": turn["id"], "message": turn["messages"][0]}
    del first, turns  # Let go of the opening page while the chat is quiet.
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
        # Read one update together. Release the connection before the first yield.
        with log.store.db():
            if mode == "background" or stamp == before:
                turns, fresh = [], []
            else:
                # Read the marks before the rows, so that a change between the two is still seen as one next time.
                moved = []
                if not all(settled(mark) for mark in known.values()):
                    marks = log.reached()
                    # A long stream of notes can push a pending owner row out of the latest 80.
                    older = [n for n, mark in known.items() if n not in marks and "step" in mark and not settled(mark)]
                    if older:
                        with log.store.db() as db:
                            rows = db.execute("SELECT id,role,final,handed,delivered,steered,stopped,note_tries FROM seat_messages "
                                              f"WHERE seat=? AND id IN ({','.join('?'*len(older))})", (log.target, *older))
                            marks.update((row["id"], progress(row)) for row in rows)
                    moved, known = [n for n in marks if n <= seen and marks[n] != known.get(n)], marks
                turns = changed(moved)
                fresh = log.since(seen)
                if fresh:
                    seen = fresh[-1][0]
                    remember(turn for _, turn in fresh)
                    if len(fresh) == WATCH_BATCH:
                        stamp = None  # The next page may already be waiting.
            latest = look()
            update = None
            if turns or fresh or latest != state or time.monotonic() >= beat:
                state, beat = latest, time.monotonic()+10
                update = {**state[0], **log.more(), "syncedAt": int(time.time()*1000)}
        for turn in turns+[turn for _, turn in fresh]:
            yield {"turn": turn["id"], "message": turn["messages"][0]}
        if update:
            yield update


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
        raise Problem(404, "File moved or changed. Nothing opened. Reload the file list.") from None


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
        if "read" in payload:
            yield log.reading(**payload["read"])
        else:
            yield log.page(int(payload["cursor"]) if payload["cursor"] else None)
    elif action == "watch":
        yield from follow(log, seat, mode=payload.get("mode", ""), since=payload.get("since"))
    elif action == "asset":
        yield asset(log, payload["reference"])
    elif action == "stop":
        result = log.stop(payload["expectedTurn"])
        yield {**result, "turn": payload["expectedTurn"]} if result.get("stopped") else result
    elif "text" in payload:
        text, request = payload["text"].strip(), payload.get("request")
        images, files = payload.get("images", []), payload.get("files", [])
        try:
            number = log.add("owner", text, images, attached=files, ref=request and "send/"+request,
                             said=payload.get("said", "").strip() or None, new_only=True)
        except TurnOccupied:
            yield {"error":"Project lead taking over. Message not sent. Check project accounts.", "attempted": False}
            return
        if number is None:
            # Another tab wrote after the gateway checked. Compare without the file list it appended.
            body, states = uploads.inline(text) if files else (text, [])
            yield log.repeated(request, body if states or not files else text.rsplit(uploads.HEAD, 1)[0], images, files, payload.get("said", ""))
            return
        yield {"accepted": True, "turn": "m"+str(number), "steered": bool(payload.get("expectedTurn"))}
    else:
        with log.store.db():
            status = {**log.state(), **log.more(), "thread": seat}
        if about is None:
            about = {"models": choices(status)}
        yield {**status, **about, "canFind": True}


def failed(exc, payload):
    """The words for a request that could not be answered. Nothing was stored."""
    action = payload.get("action")
    if "text" in payload and disk_full(exc):
        return {"error": "Message not sent. Server disk is full. Check free space.", "attempted": False}
    if locked(exc, action or ("send" if "text" in payload else "status")) and "text" in payload:
        return {"error": BUSY, "attempted": False, "locked": True}
    if action == "stop":
        return {"error": NOT_STOPPED, "attempted": False}
    return {"error": "Attachment moved or unavailable. File not opened. Check its location." if action == "asset" else "Chat history unavailable. Message not sent. Try again later.", "attempted": False}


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
            yield {"error": "Session changed. New content not loaded. Reload the chat.", "attempted": False}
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
        meta = {"message_id": str(item["id"]), "sender": item["author"] or "owner",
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
            text = string(fields.get("text"), 20000, True).strip()
            number = fields.get("reply_to")
            ref = None
            if number is not None:
                if not (isinstance(number, str) and re.fullmatch(r"[1-9][0-9]{0,18}", number)
                        and self.log.rows("m.id=? AND m.role='owner' AND m.handed IS NOT NULL AND m.stopped IS NULL", (number,), "ASC", 1)):
                    raise Problem(400, "unknown message_id")
                ref = "reply/"+fingerprint([number, text, final])
            self.log.add("agent", text, final=final, ref=ref, answers=number)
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
