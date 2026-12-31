"""Sessions that a project runs itself and only connects here, such as a reviewer with another AI.

The Hub starts nothing for them. It reads reply files and pictures they name. The project fetches the owner's messages and brings the
answers with `bin/hub session`, and the page shows the chat like that of any other agent. docs/session-bridge.md tells a
project how to use it.

A project may close its chat and open it again. A chat that the owner took out of the left list stays out until the owner puts it back:
`closed_by` tells the two apart. The Hub stops no program, it only says that one still runs.

An owner message counts as arrived once `say --to` has named it. Until then `next` gives the same one again, so a crash
of the project's loop loses nothing.
"""
import json
from pathlib import Path
import sqlite3
import sys
import time
import uuid

from hub import bridge_engine, contexts, machine, reports
from hub.deliveries import fingerprint
from hub.store import Problem, require, string
from hub.targets import ABOUT, AIS, HUB, IDENT, RESERVED, TARGETS, bridged, plain_name, title_name, workspace
from . import bridge_change, media, seat, uploads

STATES = ("idle", "busy", "offline")
SILENT, BEAT, PATIENCE, LENGTH = 600, 30, 3600, 20000
NOTHING = 3  # Exit code when no message came.
REMOVED = 4  # Exit code when the owner took the chat out of the list. Only the owner brings it back.
REFUSED = "The owner removed this chat. Nothing was done. Only the owner can bring it back. Stop its program and open no other chat for it."
BUSY = "Server busy. Nothing saved. Try again later."


def find(store, ident):
    with store.db() as db:
        row = db.execute("SELECT * FROM bridges WHERE id=? AND closed IS NULL", (ident,)).fetchone()
    if not row or not bridged(ident):
        raise Problem(404, "Session missing or closed. Nothing sent. Check the chat registration.")
    return row


def link(row, now=None):
    """How the session is, and when it last gave a sign. Silence is never taken for a connection."""
    now, at = now or time.time(), row["sign"]
    fresh = at is not None and -30 <= now-at <= SILENT
    return {"link": row["state"] if row["state"] == "offline" or fresh and row["state"] in STATES else "unknown", "linkAt": at}


def there(store, target):
    """Whether an answer of the owner may go into this chat now."""
    if not bridged(target):
        return seat.alive(target)
    return link(find(store, target))["link"] in ("idle", "busy")


def sign(store, ident, opened):
    """The session was heard. One that had said goodbye is back."""
    with contexts.heartbeat(), store.db(True) as db:
        db.execute("UPDATE bridges SET sign=?,state=CASE state WHEN 'offline' THEN 'idle' ELSE state END WHERE id=? AND closed IS NULL AND opened=?",
                   (time.time(), ident, opened))


# ---- the page

class Log(seat.Log):
    """The chat of a connected session. It takes messages at any time and says whether somebody is there to read them."""
    opened = None

    def row(self):
        row = find(self.store, self.target)
        if self.opened is not None and self.opened != row["opened"]:
            raise Problem(409, self.gone())
        self.opened = row["opened"]
        return row

    def check_session(self):
        # Store.db reuses this transaction for the nested read.
        self.row()

    def state(self):
        now, asked = link(self.row()), super().state()
        # An answer to one message leaves the next one waiting.
        if now["link"] == "busy" or now["link"] == "idle" and (asked["state"] == "active" or self.open()):
            return {**asked, "state": "active", "activeTurn": asked["activeTurn"] or "m0", **now}
        return {"state": "idle", "activeTurn": None, "turnStartedAt": None, **now}

    def more(self):
        with self.store.db() as db:
            row = self.row()
            s = bridge_change.read(db, row)
            options = bridge_engine.view(bridge_engine.read(db,row))
            return {"bridgeEngine": options, "bridgeChange": bridge_change.snapshot(db, row, s),
                    "newSince": int(s["began"]*1000) if s.get("began") else None}

    def can_claim(self, db):
        # A poll begun before the handover must not take a message for its successor.
        state = bridge_change.read(db, self.row())
        return state["phase"] != "starting" and state.get("began") == getattr(self, "generation", None)

    def holds(self, ident):
        try:
            return identity(self.row()) == ident
        except Problem:
            return False

    def gone(self):
        return "Session hidden or reconnected. Nothing changed. Reload the chat."


def identity(row):
    return fingerprint(["bridge", row["id"], row["opened"]])


def exchange(payload, store=None):
    """The same private events as for a seat."""
    action, target = payload.get("action"), payload["target"]
    try:
        log = Log(store or seat.hub_store(), target)
        row = log.row()
        if (action or "text" in payload) and payload.get("thread") != identity(row):
            yield {"error": log.gone(), "attempted": False}
            return
        yield from seat.serve(log, identity(row), payload, {"agent": AIS[row["ai"]], "models": {}})
    except Problem as problem:
        yield {"error": str(problem), "attempted": False}
    except (OSError, ValueError, KeyError, IndexError, sqlite3.Error) as exc:
        yield seat.failed(exc, payload)


# ---- the project's side

def open_session(store, actor, parent, ident, title, ai, about=""):
    workspace(parent)
    title, about = title.strip(), about.strip()
    require(IDENT.fullmatch(ident) and ident not in RESERVED, "Invalid chat name. Not registered. Use up to 24 lowercase letters, digits or hyphens, avoiding page names.")
    require(title_name(title), "Name not saved. Use one line of at most 16 characters without quotes or special symbols.")
    require(not about or plain_name(about, ABOUT), f"Description not saved. Use one line of at most {ABOUT} characters.")
    require(ai in AIS, f"Unknown assistant. Chat not opened. Choose --ai from {', '.join(AIS)}.")
    require(title.casefold() not in {t.title.casefold() for t in TARGETS.values() if t.id != ident}, "Chat name taken. No new chat opened. Choose another name.")
    now = time.time()
    with store.db(True) as db:
        old = db.execute("SELECT * FROM bridges WHERE id=?", (ident,)).fetchone()
        require(not db.execute("SELECT 1 FROM projects WHERE id=?", (ident,)).fetchone() and (not old or old["parent"] == parent),
                "Another chat already uses this id. Nothing registered. Choose another id.")
        if old and old["closed"] is None and old["ai"] != ai:
            bridge_change.allow_change(db, old)
        if old and old["closed"] is not None and old["closed_by"] == "owner":
            raise Problem(410, REFUSED)
        # Opening a closed one again starts it anew, with its old messages. An open one goes on.
        db.execute("""INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES(?,?,?,?,?,'offline',?,?,?)
                      ON CONFLICT(id) DO UPDATE SET title=excluded.title,about=excluded.about,ai=excluded.ai,changed=excluded.changed,
                      actor=excluded.actor,opened=CASE WHEN closed IS NULL THEN opened ELSE excluded.opened END,
                      state=CASE WHEN closed IS NULL THEN state ELSE 'offline' END,closed=NULL,closed_by=''""",
                   (ident, parent, title, about, ai, now, now, actor))
    return {"id": ident, "chat": "chat/"+ident, **link(find(store, ident))}


def close(store, ident):
    find(store, ident)
    with store.db(True) as db:
        bridge_change.allow_change(db, find(store, ident))
        db.execute("UPDATE bridges SET closed=?,closed_by='project',changed=?,state='offline' WHERE id=?", (time.time(), time.time(), ident))
    return {"id": ident, "closed": True}


def refused(store, args):
    """Whether the owner took this chat out of the list. Its program asked just now, so it still runs, until it says goodbye."""
    def out(db):
        return db.execute("SELECT parent,state FROM bridges WHERE id=? AND closed IS NOT NULL AND closed_by='owner'", (args.id,)).fetchone()

    with store.db() as db:
        row = out(db)
    if not row or args.verb == "open" and args.parent != row["parent"]:
        return False
    if args.verb in ("open", "next", "say", "state", "close"):
        with store.db(True) as db:
            if row := out(db):
                state = args.state if args.verb == "state" else "offline" if args.verb == "close" else "idle" if row["state"] == "offline" else row["state"]
                db.execute("UPDATE bridges SET sign=?,state=? WHERE id=?", (time.time(), state, args.id))
    return True


# ---- the owner takes a chat out of the left list, or puts it back

def left_open(db, ident):
    """What the owner should know before: how many own messages have no answer yet, and how many questions of this chat are open."""
    waiting = db.execute("""SELECT count(*) FROM seat_messages m WHERE seat=? AND role='owner' AND author IS NOT 'hub' AND stopped IS NULL
                            AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id)
                            AND (delivered IS NULL OR id>coalesce((SELECT max(id) FROM seat_messages WHERE seat=? AND role='agent' AND final=1),0))""",
                         (ident, ident)).fetchone()[0]
    return {"waiting": waiting, "asks": db.execute("SELECT count(*) FROM asks WHERE seat=? AND board IS NULL AND decided IS NULL AND withdrawn IS NULL",
                                                    (ident,)).fetchone()[0]}


def inform(db, row, text):
    """A note to the controller of the project. The newer one takes the place of one that nobody has read yet."""
    now, ref = time.time(), f"note/chat/{row['id']}/"
    db.execute("""UPDATE seat_messages SET stopped=? WHERE seat=? AND role='owner' AND author='hub' AND substr(ref,1,length(?))=?
                  AND delivered IS NULL AND handed IS NULL AND stopped IS NULL""", (now, row["parent"], ref, ref))
    db.execute("INSERT INTO seat_messages(seat,role,author,final,text,at,ref) VALUES(?,'owner','hub',0,?,?,?)",
               (row["parent"], "[HUB] "+text, now, ref+uuid.uuid4().hex))


def owner(store, body):
    """Only the page asks this. Twice the same, also from two devices, is once. The row keeps its state and its last sign, which tell whether the
    program still runs. `opened` stays as well, so the chat goes on where it was: its messages, its model and an open page."""
    require(set(body) == {"target", "op"} and isinstance(body["target"], str) and body["op"] in ("look", "remove", "back"))
    ident, op, now = body["target"], body["op"], time.time()
    with store.db(op != "look") as db:
        row = db.execute("SELECT * FROM bridges WHERE id=?", (ident,)).fetchone()
        if not row:
            raise Problem(404, "Chat missing. Nothing changed. Reload the page.")
        workspace(row["parent"])
        if op == "look":
            here = link(row, now)["link"]
            return {"id": ident, "link": here, **left_open(db, ident)}
        out = row["closed"] is not None and row["closed_by"] == "owner"
        if op == "remove" and not out:
            if row["closed"] is None:
                bridge_change.leave(db, row)
            db.execute("UPDATE bridges SET closed=?,closed_by='owner',changed=? WHERE id=?", (now, now, ident))
            inform(db, row, f"The owner removed the chat {ident} from the left list. `{HUB} session` now answers exit code {REMOVED} for it. "
                            "Let its running work reach a safe point, then stop its program. The Hub stops nothing. Do not open it under another id.")
        elif op == "back" and row["closed"] is not None:
            require(out, "The project closed this chat itself. Nothing changed. Ask its controller to open it.")
            # Nobody knows whether its program is still there. Its next sign says so.
            db.execute("UPDATE bridges SET closed=NULL,closed_by='',state='offline',changed=? WHERE id=?", (now, ident))
            inform(db, row, f"The owner brought the chat {ident} back to the left list. Start its program again if it no longer runs. "
                            "Messages without an answer come again with `session next`.")
        return {"id": ident, "parent": row["parent"], "fixed": bridge_engine.open_chats(db, now).get(row["parent"], []),
                "removed": bridge_engine.removed_chats(db, now).get(row["parent"], [])}


def tell(store, ident, state):
    require(state in STATES)
    find(store, ident)
    with store.db(True) as db:
        current = bridge_change.read(db, find(store, ident))
        if current["phase"] == "starting":
            current["reportedIdle"] = state == "idle"
            db.execute("UPDATE cache SET value=? WHERE name=?", (json.dumps(current),bridge_change.PREFIX+ident))
        db.execute("UPDATE bridges SET state=?,sign=?,changed=? WHERE id=?", (state, time.time(), time.time(), ident))
    return {"id": ident, **link(find(store, ident))}


def hand(log, item):
    """The message as the project gets it, with every file as a path. The owner's words stay as they are: whether it may
    have been fetched before stands beside them."""
    text, attached = log.words(item["id"], item["text"])
    files = []
    for position, data in item["files"]:
        seat.INBOX.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = seat.INBOX/f"{log.target}-{item['id']}-{position}.{media.mime(data).split('/')[1]}"
        path.write_bytes(data)
        machine.owner_only(path)
        files.append(str(path))
    files += [str(uploads.path(log.store, row)) for row in attached]
    with log.store.db() as db:
        engine = bridge_engine.view(bridge_engine.read(db,log.row()))
    settings = {"settings":{k:engine[k] for k in ("model","effort","revision","waiting")}} if engine else {}
    return {**settings, "id": item["id"], "at": item["at"], "text": text, "files": files, "again": bool(item["again"]),
            "note": seat.AGAIN.strip() if item["again"] else ""}


def take(store, ident, wait=0, pause=time.sleep):
    """The owner's next message, or None when none came in time."""
    require(0 <= wait <= PATIENCE, f"Invalid wait. Nothing read. Set --wait to 0 through {PATIENCE} seconds.")
    log, end, beat = Log(store, ident), time.monotonic()+wait, 0
    with store.db() as db:
        log.generation = bridge_change.read(db, log.row()).get("began")
    while True:
        if time.monotonic() >= beat:
            sign(store, ident, log.opened)
            log.row()
            beat = time.monotonic()+BEAT
        item = log.claim()
        if item:
            try:
                return hand(log, item)
            except OSError:
                log.release(item)
                raise
        if time.monotonic() >= end:
            return None
        with store.db() as db:
            if bridge_change.read(db,log.row()).get("began") != log.generation:
                return None
        pause(1)


def say(store, cfg, ident, text, pictures=(), final=True, to=None, key=""):
    """Store one answer or note. Whoever gets an id back can rely on it: the text is in the database."""
    log = Log(store, ident)
    row = log.row()
    text = string(text, 10*LENGTH, True).strip()
    require(len(text) <= LENGTH, f"Text too long. Nothing was saved. Shorten it to at most {LENGTH} characters.")
    require(not key or plain_name(key, 100), "Invalid retry key. Nothing was saved. Use one line of at most 100 characters for --key.")

    def repeated(old):
        require(old["text"] == text, "This --key was already used for a different text. This one was not saved. Check the first message.")
        return {"id": old["id"], "pictures": old["files"], "already": True}

    ref = "say/"+key if key else None
    if ref and (old := log.rows("m.ref=?", (ref,), "ASC", 1)):
        return repeated(old[0])
    require(to is None or log.rows("m.id=? AND m.role='owner'", (to,), "ASC", 1), "No such owner message here. Nothing was saved. Check the --to number.")
    files = reports.load(cfg, row["parent"], pictures)
    number = log.add("agent", text, [f["data"] for f in files], final=final, ref=ref, answers=to, new_only=True)
    if number is None:
        return repeated(log.rows("m.ref=?", (ref,), "ASC", 1)[0])
    sign(store, ident, log.opened)
    return {"id": number, "pictures": len(files), "already": False}


def written(store, cfg, ident, name):
    """The text of an answer: standard input, or a file named like a picture, absolute or relative to the project folder."""
    try:
        if name == "-":
            return sys.stdin.read(10*LENGTH+1)
        row = find(store, ident)
        path = Path(name)
        with open(path if path.is_absolute() else reports.home(cfg, row["parent"])/path, encoding="utf-8") as file:
            return file.read(10*LENGTH+1)
    except UnicodeDecodeError:
        raise Problem(400, "Text unreadable. Nothing sent. Save the file as UTF-8.") from None


def run(store, cfg, actor, args):
    try:
        return act(store, cfg, actor, args)
    except Problem:
        # The chat may have been open until just now, for example while `next` waited.
        if refused(store, args):
            raise Problem(410, REFUSED, exit=REMOVED) from None
        raise
    except sqlite3.Error:
        raise Problem(503, BUSY) from None


def act(store, cfg, actor, args):
    if args.verb == "settings":
        return bridge_engine.settings(store,args.id,args.offer,args.model,args.effort,args.applied)
    if args.verb == "handover":
        return bridge_change.project(store,cfg,args.id,args.phase,args.request,args.summary,args.file)
    if args.verb == "open":
        return open_session(store, actor, args.parent, args.id, args.title, args.ai, args.about)
    if args.verb == "next":
        return take(store, args.id, args.wait)
    if args.verb == "say":
        return say(store, cfg, args.id, written(store, cfg, args.id, args.file), args.picture, not args.note, args.to, args.key)
    return tell(store, args.id, args.state) if args.verb == "state" else close(store, args.id)
