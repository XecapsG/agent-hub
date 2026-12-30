"""Mirror one Opus terminal seat into the Hub chat, so the web page and the Claude app stay in step.

Claude Code runs this for its own hook events (https://code.claude.com/docs/en/hooks) and sends one
JSON object on stdin. It covers this seat only, writes to the Hub's SQLite file and reads no
transcript. Permission requests are always refused here: nobody may approve for the owner.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hub import machine

USERS, SHM = Path("/run/user"), Path("/dev/shm")
LAST_FINAL = "(SELECT ifnull(max(id),0) FROM seat_messages WHERE seat=? AND role='agent' AND final=1)"
MARK = "[WEB PAGE] "
MARKS = (MARK.strip(),)
PEER = "[HUB] Note "  # Begins a note of another controller, see hub/notes.py. It is typed without the owner's mark.
SEAL = "[OWNER] "  # Begins the owner's words from another chat, see hub/seal.py.
QUEUED = (*MARKS, PEER, SEAL)
ENTERING = "delivery/entering/"
HOLDS = "delivery/holds/"
TYPED = "shift/typed/"  # Then the id of a seat.
LIMIT = 20000
BROKEN = "This turn did not finish."  # Begins the note of a turn that ended with an error.
# Never put provider diagnostics into chat. The prefix is also used at handover.
INCOMPLETE = "This turn did not finish. Progress may be incomplete. Check the chat. Do not resend."
LIMIT_REACHED = "This turn did not finish. Quota used up. Progress may be incomplete. Check the reset time. Do not resend."
SIGNED_OUT = "This turn did not finish. Sign-in expired. Progress may be incomplete. Check the account sign-in."
# How Claude Code names an error of its service. It has tried again for some minutes before it says so.
BROKEN_DOWN = ("server_error", "overloaded")
EVENTS = ("UserPromptSubmit", "MessageDisplay", "Stop", "StopFailure", "Interrupt", "PermissionRequest", "SessionStart", "PreCompact")
# Events about helpers, with the tool they are limited to. Claude Code does not wait for these.
HELPERS = {"SubagentStart": "", "SubagentStop": "", "PostToolUse": "Agent"}
IDENT = re.compile(r"[A-Za-z0-9_-]{1,64}")
# Turns Claude Code starts by itself. The owner did not type these.
# A timer that the controller set for itself begins with these words. It is never the owner's message.
# Claude Code sets a line in capitals above what a finished task or a timer says.
AUTOMATIC = re.compile(r"\s*(\[Own timer\b|\[SYSTEM NOTIFICATION - |\[SCHEDULED TASK - |<(task-notification|agent-message|cross-session-message|system-reminder|"
                       r"teammate-message|local-command|command-))")
# Notes typed by the Hub, never the owner.
CONTINUE = "[HUB] Your quota is back. Go on with the work that was cut off."
QUOTA = "quota/wait/"
NOTE = "[HUB] Shift {}: "
NOTED = re.compile(r"\s*\[HUB\] Shift \d+: ")
# A long text typed by controller/terminal.py arrives as a paste, in a tag.
PASTED = re.compile(r'\s*<pasted_content(?: id="[\w-]*")?>\s*')
REFUSED = {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {
    "behavior": "deny", "message": "Nobody can answer a permission prompt in this seat. Do not retry or work "
                                   "around it. Go on with the rest and tell the owner what was refused."}}}


def reference(event, text):
    """The same answer arrives through two events, in either order. Give both one key."""
    words = " ".join(text.split())
    return hashlib.sha256((str(event.get("prompt_id"))+"\0"+words).encode()).hexdigest()[:32]


def fitting(text, limit=LIMIT):
    mark = "\n(cut here, the text was too long)"
    # Keep the old cut point for matching stored replies unless the translation needs more room.
    return text if len(text) <= limit else text[:limit-max(20, len(mark))]+mark


def failed(text, note):
    """Keep the failure even when the progress report fills the whole message."""
    return fitting(text, LIMIT-len(note)-2)+"\n\n"+note if text else note


def add(db, target, role, text, now, final, ref=None, author="claude"):
    text = fitting(text)
    # Right after an update a hook may meet a database without the column for the author. The event then waits in store().
    db.execute("INSERT OR IGNORE INTO seat_messages(seat,role,text,at,final,delivered,ref,author) VALUES(?,?,?,?,?,?,?,?)",
               (target, role, text, now, int(final), now if role == "owner" else None, ref, None if role == "owner" else author))


def uptime():
    return machine.up()


def on_path():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)


def busy(db, target, value, now, up=None, live=True):
    """Whether a turn runs, and since when. An event that is stored late must not undo a newer one."""
    if not live:
        reset = db.execute("SELECT json_extract(value,'$.reset'),json_extract(value,'$.reset_up') FROM cache WHERE name=?",
                           ("context/live/"+target,)).fetchone()
        if reset and (up < reset[1] if up is not None and reset[1] is not None else now < (reset[0] or 0)):
            return
    if up is not None:
        db.execute(f"UPDATE cache SET at={'?' if live else 'max(at,?)'},value=json_set(value,'$.busy',json(?),'$.turned',?,'$.turned_up',?) WHERE name=? "
                   "AND coalesce(json_extract(value,'$.turned_up'),0)<=?",
                   (now, json.dumps(value), now, up, "context/live/"+target, up))
        return
    db.execute("UPDATE cache SET at=max(at,?),value=json_set(value,'$.busy',json(?),'$.turned',?) WHERE name=? "
               "AND (? OR json_extract(value,'$.turned_up') IS NULL) AND coalesce(json_extract(value,'$.turned'),0)<=?",
               (now, json.dumps(value), now, "context/live/"+target, live, now))


def arrived(db, target, ended, now, up=None, live=True):
    """Page messages typed before this event that the conversation now has. See Log.submitted in seat.py.

    What was typed into a waiting window began a turn at once, so it was there from that moment, also when only the end of the
    turn tells it. What was typed into a running turn is known to be there only now."""
    which = "steered IS NOT NULL" if ended else "steered=0"
    if up is not None:
        # Enter can still be waiting for the box to clear. Remember the event for that delayed mark.
        field = "$.ended_up" if ended else "$.answered_up"
        db.execute("UPDATE cache SET value=json_set(value,?,?) WHERE name=? AND coalesce(json_extract(value,?),0)<? "
                   "AND EXISTS(SELECT 1 FROM seat_messages WHERE seat=? AND role='owner' AND delivered IS NULL AND stopped IS NULL AND handed IS NOT NULL AND steered IS NULL)",
                   (field, up, "context/live/"+target, field, up, target))
        db.execute(f"UPDATE seat_messages SET delivered=CASE steered WHEN 0 THEN handed ELSE ? END WHERE seat=? AND role='owner' AND stopped IS NULL AND delivered IS NULL AND {which} "
                   "AND CASE WHEN handed_up IS NOT NULL THEN handed_up<=? ELSE handed<=? END", (now, target, up, now))
        return
    db.execute(f"UPDATE seat_messages SET delivered=CASE steered WHEN 0 THEN handed ELSE ? END WHERE seat=? AND role='owner' AND stopped IS NULL AND delivered IS NULL AND {which} "
               "AND (? OR handed_up IS NULL) AND handed<=?", (now, target, live, now))


def receipt(db, target, number, now):
    db.execute(f"UPDATE seat_messages SET delivered=?,after_id={LAST_FINAL} WHERE seat=? AND id=? AND role='owner' "
               "AND handed IS NOT NULL AND delivered IS NULL AND stopped IS NULL", (now, target, target, number))


def paste_id(value):
    return hashlib.sha256(value.strip().encode()).hexdigest()


def submitted(db, target, text, now, up):
    """An exact window echo can identify a claim interrupted between Enter and the submission mark."""
    row = db.execute("SELECT value,at FROM cache WHERE name=?", (ENTERING+target,)).fetchone()
    if not row:
        return
    number, stamp, *entered = json.loads(row[0])
    # Compare claim, Enter and echo on the same clock. Old windows kept only wall time.
    if entered and up is not None:
        clock, sent, seen = "handed_up", entered[0], up
    else:
        clock, sent, seen = "handed", row[1], now
    if seen < sent:
        return
    plain = re.sub(r'</pasted_content(?: id="[\w-]*")?>\s*$', "", text) if PASTED.match(text) else text
    plain = PASTED.sub("", plain, count=1)
    if paste_id(plain) != stamp:
        return
    db.execute("DELETE FROM cache WHERE name=?", (ENTERING+target,))
    if plain.lstrip().startswith(PEER):
        # The exact echo can arrive before the window clears and outlive its desk.
        from hub import notes
        row = db.execute(f"SELECT author,ref,handed FROM seat_messages WHERE seat=? AND id=? AND {clock}<=?",
                         (target, number, sent)).fetchone()
        if row and notes.incoming({"author": row[0], "ref": row[1]}):
            handle(db, target, {"hook_event_name": "NoteReceived", "id": number, "handed": row[2]}, now)
            return
    db.execute(f"UPDATE seat_messages SET steered=0,handed_up=? WHERE id=? AND seat=? AND {clock}<=? "
               "AND steered IS NULL AND delivered IS NULL AND stopped IS NULL", (up, number, target, sent))


def began(db, target, text, rest, now):
    """Page messages that waited until the last turn had ended, at `rest`, and begin this one. That turn never had them."""
    said, mark = " ".join(text.split()), "(?:"+"|".join(re.escape(m.strip()) for m in QUEUED)+")"
    # The time of that end went through JSON, which rounds it.
    recent = "SELECT id,text FROM seat_messages INDEXED BY seat_steered WHERE seat=? AND role='owner' AND steered=1 AND stopped IS NULL AND delivered "
    for ident, words in db.execute(recent+"IS NULL UNION ALL "+recent+">=?", (target, target, rest-.01)).fetchall():
        # What controller/terminal.py typed: the mark, the words, then maybe pictures or a note. Several may come as one text.
        lead = mark+"?" if words.startswith((PEER, SEAL)) else mark
        if re.search(lead+" ?"+re.escape(" ".join(words.split()))+rf"( ?Pictures:| \(System note| ?{mark}| ?</|$)", said):
            db.execute(f"UPDATE seat_messages SET steered=0,delivered=?,after_id={LAST_FINAL} WHERE id=?", (now, target, ident))


def expect(db, target, shift, at, steered=False, up=None):
    """The note about the return of Claude goes into its window, `at` this time once it was entered. told() says when it is there."""
    up = uptime() if at is not None and up is None else up
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (TYPED+target, at or 0, json.dumps({"shift": shift, "at": at, "up": up, "steered": steered})))
    # The turn may have ended before this was stored.
    ended = at and db.execute("SELECT json_extract(value,'$.turned'),json_extract(value,'$.turned_up') FROM cache WHERE name=? AND NOT json_extract(value,'$.busy') "
                              "AND CASE WHEN json_extract(value,'$.turned_up') IS NOT NULL THEN json_extract(value,'$.turned_up')>? ELSE json_extract(value,'$.turned')>? END",
                              ("context/live/"+target, up, at)).fetchone()
    if ended:
        told(db, target, ended[0], True, ended[1], live=False)


def told(db, target, now, ended, up=None, live=True):
    """The session answers, so it has the note. One that was typed into a running turn is confirmed only by the end of a turn."""
    row = db.execute("SELECT value FROM cache WHERE name=?", (TYPED+target,)).fetchone()
    note = json.loads(row[0]) if row else None
    if note and note.get("up") is not None and up is None and not live:
        return  # A kept event from before the clock change cannot confirm this note.
    after = note and note["at"] and (note["up"] <= up if note.get("up") is not None and up is not None else note["at"] <= now)
    if after and (ended or not note["steered"]):
        db.execute("UPDATE shifts SET told=?,began=?,state='on' WHERE id=? AND seat=? AND told IS NULL", (now, now, note["shift"], target))
        db.execute("DELETE FROM cache WHERE name=?", (TYPED+target,))


# The rows of one window in seat_parts. Its id stands before the id of the message, because a seat that still runs older code knows no other column.
OWN = "substr(message,1,length(?))=?"


def own(target):
    return (target+"/",)*2


def cut(db, target, now):
    """The window was closed in the middle of a message. What had come of it goes to the page, or it would be lost there."""
    rows = db.execute(f"SELECT message,position,text,at FROM seat_parts WHERE {OWN} ORDER BY message,position", own(target)).fetchall()
    found = {}
    for ident, position, text, at in rows:
        said = found.setdefault(ident, [])
        if position == len(said):
            said.append((text, at))
    for ident, said in sorted(found.items(), key=lambda item: item[1][-1][1] if item[1] else 0):
        if text := "".join(t for t, _ in said).strip():
            add(db, target, "agent", text, said[-1][1], False, "cut/"+ident.removeprefix(target+"/"))
    db.execute(f"DELETE FROM seat_parts WHERE {OWN}", own(target))


def piece(db, target, event, now):
    """Collect streamed lines. Return the whole message once every part is here."""
    key, position = event.get("message_id"), event.get("index")
    if isinstance(position, str) and position.isdecimal() and len(position) <= 19:
        position = int(position)
    if not isinstance(key, str) or not key or type(position) is not int or not 0 <= position < 2**63:
        return None
    ident = target+"/"+key
    # Only this window's restart or handover can discard incomplete parts.
    db.execute("INSERT OR IGNORE INTO seat_parts VALUES(?,?,?,?,?)",
               (ident, position, str(event.get("delta") or ""), int(event.get("final") is True), now))
    rows = db.execute("SELECT position,text,last FROM seat_parts WHERE message=? ORDER BY position", (ident,)).fetchall()
    if not rows[-1][2] or [r[0] for r in rows] != list(range(len(rows))):
        return ""
    db.execute("DELETE FROM seat_parts WHERE message=?", (ident,))
    return "".join(r[1] for r in rows).strip()


def valid(ident):
    return isinstance(ident, str) and IDENT.fullmatch(ident)


def helper(ident, kind=None, title=None, **more):
    """One helper as it is stored. The title is the short description that the controller gave its call."""
    line = " ".join(title.split())[:120] if isinstance(title, str) else ""
    return {"id": ident, "kind": kind if isinstance(kind, str) else "", "title": line, **more}


def alive(event):
    """The helpers that a session names as running, or None when it says nothing about them."""
    rows = event.get("background_tasks")
    return [helper(r["id"], r.get("agent_type"), r.get("description")) for r in rows if isinstance(r, dict)
            and r.get("type") == "subagent" and valid(r.get("id"))] if isinstance(rows, list) else None


def short(event):
    """Without what helpers were told or answered, and without commands. An event may wait in a file until it is stored."""
    name, ident = event.get("hook_event_name"), event.get("agent_id")
    if name == "Stop":
        left = [r for key in ("background_tasks", "session_crons") if isinstance(event.get(key), list) for r in event[key]
                if not (isinstance(r, dict) and r.get("type") == "subagent")]
        return {**{k: v for k, v in event.items() if k not in ("background_tasks", "session_crons")}, "helpers": alive(event), "tasks": len(left)}
    if name in ("StopFailure", "Interrupt"):
        # A busy database may spool this event. Keep only the fields handle() needs.
        from hub import shifts
        kept = {k: event[k] for k in ("hook_event_name", "session_id", "agent_id") if k in event}
        if isinstance(code := event.get("error"), str) and (code in shifts.REFUSALS or code in BROKEN_DOWN):
            kept["error"] = code
        return kept
    if not isinstance(name, str):
        return {}
    if name not in HELPERS:
        return event
    if name == "PostToolUse":
        told, got = event.get("tool_input"), event.get("tool_response")
        if not isinstance(told, dict):
            told = {}
        ident = got.get("agentId") if isinstance(got, dict) else None
        changed = [helper(ident, told.get("subagent_type"), told.get("description"), run=got.get("status") == "async_launched")] if ident else []
    else:
        changed = [helper(ident, event.get("agent_type"), run=name == "SubagentStart", again=True)]
    return {"hook_event_name": "Helpers", "changed": [h for h in changed if valid(h["id"])],
            "named": alive(event) if name == "SubagentStop" else None}


def helpers(db, target, now, changed=(), named=None, live=None):
    """Keep who helps this session. `live` is everyone who runs. `named` only adds missing titles."""
    try:
        # Events older than the last full list can fill a blank title but cannot change who runs.
        key = "helpers/live/"+target
        if db.execute("SELECT 1 FROM cache WHERE name=? AND at>?", (key, now)).fetchone():
            named = (*changed, *(named or ()), *(live or ()))
            live, changed = None, ()
        elif live is not None:
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,'null')", (key, now))
        for h in live or ():
            begin(db, target, h, now)
            if h["title"]:
                db.execute("UPDATE helpers SET title=? WHERE seat=? AND ident=? AND started<=? AND ended IS NULL",
                           (h["title"], target, h["id"], now))
        if live is not None:
            ids = [h["id"] for h in live]
            db.execute(f"UPDATE helpers SET ended=? WHERE seat=? AND ended IS NULL AND started<=? AND ident NOT IN ({','.join('?'*len(ids))})", (now, target, now, *ids))
            db.execute("DELETE FROM helpers WHERE ended<?", (now-30*86400,))
        for h in changed:
            if h["run"]:
                begin(db, target, h, now, h.get("again"))
            else:
                # Claude Code also reports internal agents here. They never began, so there is no row.
                db.execute("UPDATE helpers SET ended=? WHERE seat=? AND ident=? AND ended IS NULL AND started<=?", (now, target, h["id"], now))
        for h in (*changed, *(named or ())):
            db.execute("UPDATE helpers SET title=? WHERE seat=? AND ident=? AND title='' AND started<=?", (h["title"], target, h["id"], now))
    except sqlite3.OperationalError as exc:
        # After an update hooks run the new code before any process has added the table. Messages must not wait for that.
        if "no such table" not in str(exc):
            raise


def begin(db, target, h, now, again=True):
    """A helper runs. One that was finished and is asked again starts anew."""
    db.execute("INSERT OR IGNORE INTO helpers(seat,ident,kind,title,started) VALUES(?,?,?,?,?)", (target, h["id"], h["kind"], h["title"], now))
    if again:
        db.execute("UPDATE helpers SET started=?,ended=NULL,title=? WHERE seat=? AND ident=? AND ended<=?",
                   (now, h["title"], target, h["id"], now))


def refusal(db, now, note, live):
    """A queued event from one chat must not undo newer account news from another."""
    db.execute("INSERT INTO cache VALUES('claude/refused',?,?) ON CONFLICT(name) DO UPDATE "
               "SET at=excluded.at,value=excluded.value WHERE ? OR cache.at<=excluded.at", (now, json.dumps(note), live))


def remember(db, target, now, session):
    """Only a turn with a new owner message can ask once. The Hub's own follow-up cannot ask again."""
    from hub import shifts
    if not shifts.SETTINGS["resume_after_quota"]:
        return
    last = db.execute("SELECT id FROM seat_messages WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 2",
                      (target,)).fetchall()
    owner = db.execute("SELECT id,author,stopped,at FROM seat_messages WHERE seat=? AND role='owner' ORDER BY id DESC LIMIT 1",
                       (target,)).fetchone()
    previous = last[1][0] if len(last) > 1 else 0
    if not last or not owner or owner[1] == "hub" or owner[2] or owner[3] > now or not previous < owner[0] < last[0][0]:
        return
    shift = db.execute("SELECT max(id) FROM shifts WHERE seat=?", (target,)).fetchone()[0] or 0
    # Count open time from the first reading after this failure.
    db.execute("UPDATE cache SET value='null' WHERE name='usage/claude-open' AND at<=?", (now,))
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
               (QUOTA+target, now, json.dumps([owner[0], last[0][0], shift, session])))


def handle(db, target, event, now=None, ref=None, up=None):
    """Store one event. `ref` names an event that was kept, so that storing it twice changes nothing."""
    # A supplied event time without a boot clock is historical. Never date it at replay.
    live, name = ref is None, event.get("hook_event_name")
    if now is None:
        now = time.time()
        if up is None and live:
            up = uptime()
    if event.get("agent_id") and name != "PermissionRequest":
        return None
    if name in ("PreCompact", "SessionStart", "Stop", "StopFailure", "Interrupt"):
        # A compaction blocks input but says nothing about receipt of a pending message.
        db.execute("UPDATE cache SET value=json_set(value,'$.compacting',json(?),'$.compact_at',?) "
                   "WHERE name=? AND coalesce(json_extract(value,'$.compact_at'),0)<=? "
                   "AND coalesce(json_extract(value,'$.reset'),0)<=?",
                   (json.dumps(name == "PreCompact"), now, "context/live/"+target, now, now))
    if name == "UserPromptSubmit":
        text = str(event.get("prompt") or "")
        typed = PASTED.sub("", text, count=1)
        if event.get("prompt_id") and text.strip() and not typed.lstrip().startswith(QUEUED):
            # The app may report the same prompt live and again from the spool.
            ref = "prompt/"+hashlib.sha256((str(event["prompt_id"])+"\0"+text).encode()).hexdigest()
            if db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND ref=?", (target, ref)).fetchone():
                return None
        rest = db.execute("SELECT json_extract(value,'$.turned') FROM cache WHERE name=? AND NOT json_extract(value,'$.busy')",
                          ("context/live/"+target,)).fetchone()
        busy(db, target, True, now, up, live)
        if NOTED.match(typed) or typed.strip() == CONTINUE:
            return None
        if typed.lstrip().startswith(QUEUED):
            submitted(db, target, text, now, up)
            # Quoted page marks in a controller note cannot acknowledge owner input.
            if rest and rest[0] and not typed.lstrip().startswith(PEER):
                began(db, target, text, rest[0], now)
        elif text.strip() and not AUTOMATIC.match(text):
            add(db, target, "owner", text.strip(), now, True, ref)
    elif name == "DeliveryHold":
        # Store only duty, message numbers and reason codes. This survives a missed heartbeat.
        shift = event.get("shift", 0)
        if shift == (db.execute("SELECT max(id) FROM shifts WHERE seat=?", (target,)).fetchone()[0] or 0):
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                       (HOLDS+target, now, json.dumps([shift, event["holds"]])))
    elif name == "Receipt":
        receipt(db, target, event["number"], now)
    elif name == "NoteMissed" and event.get("reason"):
        from hub import notes
        notes.missed(db, target, event["id"], event["handed"], event["reason"], now)
    elif name in ("NoteReceived", "NoteMissed"):
        # No body in the spool. A late event cannot change a later attempt or undo Stop.
        where = ("WHERE seat=? AND id=? AND role='owner' AND author='hub' AND ref GLOB 'note/*' "
                 "AND stopped IS NULL AND ")
        # Old spools have only a wall time. Match new receipts to the exact claim even if the clock moved.
        where += "handed=?" if "handed" in event else "handed<=?"
        args = target, event["id"], event.get("handed", now)
        if name == "NoteMissed":
            db.execute("UPDATE seat_messages SET delivered=NULL "+where, args)
        else:
            db.execute(f"UPDATE seat_messages SET delivered=?,after_id={LAST_FINAL} "+where+" AND delivered IS NULL",
                       (now, target, *args))
    elif name == "Said":
        # controller/desk.py: what a session without a window said, and later that it was the answer.
        if event.get("text"):
            for number in event.get("received", ()):
                receipt(db, target, number, now)
            add(db, target, "agent", event["text"], now, False, event["ref"], event.get("author", "claude"))
        if event["final"]:
            db.execute("UPDATE seat_messages SET final=1 WHERE seat=? AND ref=?", (target, event["ref"]))
            if event.get("quota"):
                remember(db, target, now, event.get("session_id"))
    elif name == "MessageDisplay":
        text = piece(db, target, event, now)
        if text is None:
            return
        # The session answers. It has the message that started this turn. One typed meanwhile may still wait.
        arrived(db, target, False, now, up, live)
        told(db, target, now, False, up, live)
        if text:
            add(db, target, "agent", text, now, False, reference(event, text))
    elif name == "Stop":
        text = str(event.get("last_assistant_message") or "").strip()
        if text:
            ref = reference(event, text)
            add(db, target, "agent", text, now, True, ref)
            db.execute("UPDATE seat_messages SET final=1 WHERE seat=? AND ref=?", (target, ref))
        arrived(db, target, True, now, up, live)
        told(db, target, now, True, up, live)
        busy(db, target, False, now, up, live)
        # What it left running or has set a timer for. The Hub does not wake it meanwhile, see hub/going.py.
        db.execute("UPDATE cache SET value=json_set(value,'$.tasks',?) WHERE name=? AND NOT json_extract(value,'$.busy')", (event.get("tasks", 0), "context/live/"+target))
        helpers(db, target, now, live=event.get("helpers"))
        # A finished turn ends an earlier refusal of the account. See suggestion() in hub/shifts.py.
        refusal(db, now, None, live)
        db.execute("UPDATE cache SET at=?,value='null' WHERE name=? AND at<=? AND value!='null'", (now, "claude/gone/"+target, now))
    elif name == "Helpers":
        helpers(db, target, now, event.get("changed") or (), event.get("named"), event.get("live"))
    elif name in ("StopFailure", "Interrupt"):
        error = event.get("error")
        note = LIMIT_REACHED if error == "rate_limit" else SIGNED_OUT if error == "authentication_failed" else INCOMPLETE
        add(db, target, "agent", note if name == "StopFailure" else "Stopped.", now, True, ref)
        if name == "StopFailure":
            from hub import shifts
            if why := shifts.REFUSALS.get(str(event.get("error"))):
                refusal(db, now, {"why": why, "reset": None}, live)
            elif error in BROKEN_DOWN:
                db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (shifts.GONE+target, now, json.dumps({"why": "down", "since": now, "by": "claude"})))
        arrived(db, target, True, now, up, live)
        told(db, target, now, True, up, live)
        busy(db, target, False, now, up, live)
        if name == "StopFailure" and event.get("error") == "rate_limit":
            remember(db, target, now, event.get("session_id"))
    elif name == "Cut":
        cut(db, target, now)
    elif name == "SessionStart" and event.get("source") in ("startup", "resume"):
        on_path()
        from controller import startup
        startup.confirm(db, target, "claude-window", event.get("session_id"), now)
    elif name == "SessionStart" and event.get("source") == "compact":
        # The context was compacted. The status line has just told how much it held.
        from hub.health import compacted
        used = db.execute("SELECT json_extract(value,'$.used') FROM cache WHERE name=?", ("context/live/"+target,)).fetchone()
        compacted(db, str(event["session_id"]), used and used[0], now=now)
    elif name == "PermissionRequest":
        return REFUSED
    return None


def private_folder(folder):
    try:
        info = folder.lstat()
        return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
                and os.access(folder, os.R_OK | os.W_OK | os.X_OK))
    except OSError:
        return False


def spool(path, target, create=False):
    """Files in memory, private to this user. They work with a full disk and outlive the process, not a reboot."""
    on_path()
    try:
        from hub.names import SLUG
    except ValueError:
        SLUG = "hub"  # The settings are broken. Keep the words all the same.
    database = hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:12]
    if machine.WINDOWS:
        return machine.passing()/(SLUG+"-unsaid")/database/target
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    runtime = Path(xdg) if xdg else USERS/str(os.getuid())
    spare = SHM/f"{SLUG}-unsaid-{os.getuid()}"
    # Keep draining the same queue if a login creates the normal folder later.
    if private_folder(spare) and (spare/database/target).is_dir():
        return spare/database/target
    if runtime.is_absolute():
        normal = runtime/(SLUG+"-unsaid")/database/target
        if private_folder(runtime):
            return normal
        if xdg and private_folder(runtime.parent) and not runtime.exists() and not runtime.is_symlink():
            if not create:
                return normal
            try:
                runtime.mkdir(mode=0o700, exist_ok=True)
            except OSError:
                pass
            if private_folder(runtime):
                return normal
    if create:
        spare.mkdir(mode=0o700, exist_ok=True)
        if not private_folder(spare):
            raise PermissionError("unsafe hook folder")
        return spare/database/target
    return None


def relieved(db, target, shift, now, up):
    """Whether somebody else was on duty already when this was said. See hub/shifts.py. Words from before still count."""
    later = db.execute("SELECT at,started_up FROM shifts WHERE seat=? AND id>? ORDER BY id LIMIT 1", (target, shift)).fetchone()
    if later and up is not None and later[1] is not None:
        return up >= later[1]
    return later is not None and now >= later[0]


def write(path, target, event, now, ref=None, patience=5, up=None):
    db = sqlite3.connect(path, timeout=patience)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if "shift" in event and relieved(db, target, event["shift"], now, up):
                print("not on duty any more, not stored", file=sys.stderr, flush=True)
                return
            handle(db, target, event, now, ref, up)
    finally:
        db.close()


def store(path, target, event, patience=5, *, now=None, up=None):
    """Store one event now, after those kept before it. A busy or full database only delays it."""
    if isinstance(event, dict) and event.get("agent_id"):
        return  # Ignore helper messages before they can enter the queue on disk.
    if isinstance(event, dict) and event.get("hook_event_name") == "NoteMissed" and event.get("reason"):
        from hub import notes
        event = dict(event, reason=notes.reason_code(event["reason"]))
    if now is None:
        now, up = time.time(), uptime() if up is None else up
    try:
        catch_up(path, target, patience)
        folder = spool(path, target)
        if folder is None or not any(folder.glob("*.json")):
            return write(path, target, event, now, patience=patience, up=up)
        reason = "others wait"
    except sqlite3.OperationalError as exc:
        reason = exc.sqlite_errorname
    folder = spool(path, target, create=True)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A clock correction must not put a final mark ahead of its text. Drain old numeric names first.
    name = f"up-{time.monotonic_ns():020d}-{os.getpid()}"
    part = folder/(name+".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with open(fd, "w") as file:
            json.dump([now, {**event, "_up": up} if isinstance(event, dict) else event], file)
        part.rename(folder/(name+".json"))
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    print("kept for later:", reason, file=sys.stderr, flush=True)


def catch_up(path, target, patience=5):
    """Store what was kept, oldest first. Two processes at once, or a crash before a file is gone, store nothing twice."""
    folder = spool(path, target)
    if folder is None:
        return
    for file in sorted(folder.glob("*.json")):
        try:
            now, event, *rest = json.loads(file.read_text())
            up = rest[0] if rest else (event.pop("_up", None) if isinstance(event, dict) else None)
            write(path, target, event, now, "kept/"+file.stem, patience, up)
        except FileNotFoundError:
            continue
        except sqlite3.OperationalError:
            return
        except (ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            print("cannot store a kept event:", type(exc).__name__, file=sys.stderr, flush=True)
            if file.exists():
                machine.replace(file, file.with_suffix(".bad"))
        else:
            file.unlink(missing_ok=True)


def main(path, target, shift=None):
    event = json.load(sys.stdin)
    if event.get("hook_event_name") == "PermissionRequest":
        # Refuse first. The answer must not depend on the database.
        print(json.dumps(REFUSED))
        return
    # The number of the shift in which this window was opened. After a change it can store nothing more.
    store(path, target, {**short(event), **({"shift": int(shift)} if shift is not None else {})})
    if event.get("hook_event_name") == "SessionStart" and event.get("source") == "compact" and not event.get("agent_id") and (text := recall(path, target, shift)):
        # Claude Code puts this into the shortened context. It starts no turn, and nothing is typed into the window.
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))


def recall(path, target, shift):
    """What a controller needs again after its context was shortened, see hub/briefs.py. Without it the session goes on all the same."""
    on_path()
    try:
        from hub import briefs, shifts
        from hub.store import Store
        from hub.targets import TARGETS
        hub = Store(Path(path))
        with hub.db() as db:
            duty = shifts.current(db, target)
        if TARGETS[target].kind != "controller" or duty["holder"] != "claude" or shift is not None and int(shift) != duty["id"]:
            return ""
        return briefs.reminder(hub, target)
    except Exception as exc:  # Whatever is wrong with the records, the window must not stop.
        print("no reminder:", type(exc).__name__, file=sys.stderr)
        return ""


if __name__ == "__main__":
    try:
        main(*sys.argv[1:4])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        # Never print message text. A failed mirror must not stop the seat.
        print("mirror failed:", type(exc).__name__, file=sys.stderr)
