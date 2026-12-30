"""One handover at a time. Only the desk holding the seat lock changes its pin."""
import json
import re
import time
import uuid

from hub import contexts, health, notes, shifts
from hub.store import require
from hub.targets import HUB, TARGETS
from . import hook, seat, setup

KEY = "renew/"
GAP = 6*3600


class Change(Exception):
    """Leave the old desk normally before starting the next one."""


def quota_pending(db, target, sid, waiting, duty):
    owner, last, shift, session = waiting
    # Older hooks may omit the session. Never carry work across a confirmed switch.
    began = 0 if session or not sid else read(db, target+"/"+sid).get("began", 0)
    return ((not session or session == sid) and duty["id"] == shift and duty["holder"] == "claude"
            and duty["state"] == "on" and duty["told"]
            # Codex forecasts are display-only. Any new chat input, reply or Stop still cancels.
            and db.execute("SELECT max(id) FROM seat_messages WHERE seat=? AND NOT "
                           "(role='agent' AND author IS 'hub' AND final=0 AND coalesce(ref,'') GLOB 'quota/codex/*/*')",
                           (target,)).fetchone()[0] == last
            and db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND id=? AND at>=? AND delivered IS NOT NULL "
                           "AND stopped IS NULL", (target, owner, began)).fetchone())


def quiet(db, target, *, strict=False, codex=False):
    if strict:
        able = db.execute("SELECT value FROM cache WHERE name=?", (shifts.ABLE+target,)).fetchone()
        if able and json.loads(able[0]) == shifts.WINDOW:
            raise SystemExit("This chat has a window of its own. Session unchanged. Check the window when idle.")
    duty = shifts.current(db, target)
    if duty["holder"] != ("codex" if codex else "claude") or duty["state"] != "on":
        if strict:
            raise SystemExit("Renewal on hold. Session unchanged. Wait until its controller is on duty with no switch in progress.")
        return False
    if not codex and shifts.SETTINGS["resume_after_quota"]:
        row = db.execute("SELECT value FROM cache WHERE name=?", (hook.QUOTA+target,)).fetchone()
        if row and (waiting := json.loads(row[0])) and quota_pending(db, target, pinned(target), waiting, duty):
            return False
    live = db.execute("SELECT at,value FROM cache WHERE name=?", ("context/live/"+target,)).fetchone()
    return (live and -30 <= time.time()-live[0] < contexts.FRESH and json.loads(live[1]).get("busy") is False
            and not db.execute("SELECT 1 FROM helpers WHERE seat=? AND ended IS NULL", (target,)).fetchone()
            and not db.execute("SELECT 1 "+seat.PENDING+notes.UNDER_WAY+"AND (note_next IS NULL OR note_next<=?) LIMIT 1",
                               (target, time.time()-notes.UNSURE, time.time())).fetchone())


def read(db, target):
    row = db.execute("SELECT value FROM cache WHERE name=?", (KEY+target,)).fetchone()
    return json.loads(row[0]) if row else {}


def save(db, target, state):
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (KEY+target, time.time(), json.dumps(state)))


def scope(db, target):
    """Keep Claude's pin and its pending handover separate from each Codex shift."""
    duty = shifts.current(db, target)
    if duty["holder"] == "codex":
        return f"codex/{target}/{duty['id']}"
    return target


def session(db, target):
    chat = TARGETS.get(target) if isinstance(target, str) else None
    require(chat and chat.ready and not chat.ai)
    duty = shifts.current(db, target)
    if duty["holder"] == "codex":
        require(duty["thread"] and shifts.full(target, duty))
        return duty["thread"]
    return pinned(target)


def current(db, target):
    duty = shifts.current(db, target)
    if duty["state"] == "on" and duty["told"]:
        if duty["holder"] == "claude" or duty["thread"] and shifts.full(target, duty):
            return duty["id"]


def pinned(target):
    chat = TARGETS.get(target) if isinstance(target, str) else None
    require(chat and chat.ready and not chat.ai)
    sid = seat.pin(target).read_text().strip()
    require(str(uuid.UUID(sid)) == sid)
    return sid


def handover_exists(target, file):
    try:
        root = seat.root(target).resolve()
        path = (root/file).resolve()
        return path.is_relative_to(root) and path.is_file() and path.stat().st_size > 0
    except (OSError, RuntimeError):
        return False


def ready(store, target, file, *, early=False):
    with store.db(True) as db:
        sid = session(db, target)
        state = read(db, scope(db, target))
        # An early offer still needs the owner's tap and the usual quiet period.
        if early and state.get("asked") != sid and not state.get("next"):
            state = dict(asked=sid, last=state.get("last", 0), began=state.get("began"))
        require(state.get("asked") == sid and current(db, target) is not None and not state.get("next"),
                "Handover missing. Session unchanged. Wait for the handover note in this chat.")
        require(re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.md", file), "Name a Markdown file relative to the project.")
        require(handover_exists(target, file), "No handover file. Session unchanged. Write the handover file first.")
        if state.get("file") != file or state.get("shift") != current(db, target):
            state.update(file=file, ticket=uuid.uuid4().hex, confirmed=None, shift=current(db, target))
        save(db, scope(db, target), state)
    return {"ready": True}


def offer(db, target, state):
    if state.get("ticket") and state.get("file") and not state.get("next"):
        shift = current(db, target)
        if shift is not None and (not state.get("confirmed") or state["shift"] != shift):
            return f"{shift}/{state['ticket']}"


def request(db, target, ticket):
    sid = session(db, target)
    state = read(db, scope(db, target))
    shift = current(db, target)
    require(ticket and ticket == offer(db, target, state) and state.get("asked") == sid)
    state.update(confirmed=state["ticket"], shift=shift)
    save(db, scope(db, target), state)


def plan(db, target, sid, state):
    shift = current(db, target)
    duty = shifts.current(db, target)
    if duty["holder"] == "codex" and duty["thread"] != sid:
        return
    if state.get("next") or shift is None:
        return
    if (state.get("asked") == sid and state.get("shift") == shift and state.get("file")
            and state.get("ticket") and state.get("confirmed") == state["ticket"]):
        if time.time()-state.get("last", 0) >= GAP:
            return "change"
    elif state.get("asked") != sid:
        # The Codex history collector identifies a thread by reference, without a chat name.
        if db.execute("SELECT 1 FROM session_health WHERE ref=? AND (chat=? OR provider='codex') AND compactions>=?",
                      (health.reference(duty["holder"], sid), target, health.LIMITS["fresh"]["compactions"])).fetchone():
            return "ask"


def check(desk):
    """Called between turns, before claiming a message. Check again under the writer lock."""
    codex = desk.AUTHOR == "codex"
    sid = desk.thread if codex else getattr(desk, "sid", None)
    if not sid:
        return
    store, target = desk.store, desk.target
    with store.db() as db:
        action = plan(db, target, sid, read(db, scope(db, target)))
        if not action or not quiet(db, target, codex=codex):
            desk.calm = 0
            return
    if action == "change":
        desk.calm = getattr(desk, "calm", 0)+1
        if desk.calm < 3:
            return
    note = (f"Update your handover file and workspace brief. Let helpers finish. Then run "
            f"`{HUB} session ready {target} FILE.md` with the handover file relative to your project. "
            "Keep all holds. This note approves nothing.")
    if desk.WINDOW and not desk.free_box(hook.NOTE.format(0) if action == "ask" else None, note):
        return
    with store.db(True) as db:
        state = read(db, scope(db, target))
        if plan(db, target, sid, state) != action or not quiet(db, target, codex=codex) or session(db, target) != sid:
            desk.calm = 0
            return
        if action == "ask":
            # Reserve before delivery. A crash after Enter must never send it twice.
            state = dict(asked=sid, last=state.get("last", 0), began=state.get("began"))
        else:
            state.update(old=sid, next=str(uuid.uuid4()), attempt=time.time())
        save(db, scope(db, target), state)
    if action == "change":
        raise Change
    if codex:
        desk.say_to("[HUB] "+note, f"handover-{time.time_ns()}")
    elif desk.WINDOW:
        if not desk.write(note, mark=hook.NOTE.format(0)):
            with store.db(True) as db:
                state.pop("asked")
                save(db, scope(db, target), state)
    else:
        desk.write("[HUB] "+note)
    return True


def codex_change(store, target, switching):
    """Consume the tap once. A lost start leaves the old thread and a new ticket."""
    with store.db(True) as db:
        key = scope(db, target)
        state = read(db, key)
        if key == target or not state.get("next"):
            return
        exists = handover_exists(target, state["file"])
        if (switching and exists and current(db, target) == state["shift"] and session(db, target) == state["old"]
                and quiet(db, target, codex=True)):
            return state  # Keep the button hidden while thread/start is in flight.
        state.pop("next")
        state.pop("confirmed", None)
        if exists:
            state["ticket"] = uuid.uuid4().hex
        else:
            state.pop("file")
            state.pop("ticket", None)
        save(db, key, state)


def codex_started(store, target, state, thread, model, effort):
    """Publish the new thread together with its opening file, after checking again for late messages."""
    with store.db(True) as db:
        key = scope(db, target)
        if (current(db, target) != state["shift"] or read(db, key) != state or not quiet(db, target, codex=True)
                or session(db, target) != state["old"] or not handover_exists(target, state["file"])):
            raise shifts.Relieved
        require(thread and thread != state["old"])
        db.execute("UPDATE cache SET value=? WHERE name=?", (json.dumps({"busy": True, "size": None, "used": None}),
                                                             "context/live/"+target))
        db.execute("UPDATE shifts SET thread=?,model=?,effort=? WHERE id=?", (thread, model, effort, state["shift"]))
        record = dict(last=time.time(), began=state["attempt"], previous=state["old"], active=thread, handover=state["file"])
        save(db, key, record)


def prepare(store, target, change):
    """A crash before confirmation leaves a journal. Restore the old pin before any resume."""
    with store.db(True) as db:
        state = read(db, target)
        if not state.get("next"):
            return
        pin = seat.pin(target)
        old = state["old"]
        require(pinned(target) in (old, state["next"]))
        if change and scope(db, target) == target and current(db, target) == state["shift"]:
            if not quiet(db, target):
                # An owner message arrived during shutdown. Resume and wait for the next gap.
                state.pop("next")
                save(db, target, state)
                return
            # A queued change can wait hours. The file may have moved meanwhile.
            if not handover_exists(target, state["file"]):
                for key in ("next", "confirmed", "file", "ticket"):
                    state.pop(key, None)
                save(db, target, state)
                return
            setup.write(pin.with_name("before-new-session"), old, mode=0o600)
            setup.write(pin, state["next"], mode=0o600)
            return state
        setup.write(pin, old, mode=0o600)
        state.pop("next")
        state.pop("confirmed", None)
        if state.get("ticket"):
            state["ticket"] = uuid.uuid4().hex
        save(db, target, state)


def confirm(desk):
    state = desk.opening
    require(desk.sid == state["next"] and desk.fresh)
    if desk.WINDOW:
        if not desk.until(lambda box: box == "", 60) or not desk.write(desk.welcome(), mark=hook.NOTE.format(0)):
            raise ConnectionError("Opening note not sent")
        time.sleep(8)
        desk.beat = 0
        desk.report()
    else:
        desk.wait_for_start()
        if desk.child.poll() is not None:
            raise ConnectionError("New session ended")
    with desk.store.db(True) as db:
        require(pinned(desk.target) == state["next"])
        now = time.time()
        record = dict(last=now, began=state["attempt"], previous=state["old"], active=desk.sid)
        save(db, desk.target+"/"+desk.sid, record)
        save(db, desk.target, record)
    desk.opening = None
