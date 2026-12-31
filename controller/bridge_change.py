"""Owner-confirmed handoffs for inboxes whose model session belongs to a project.

A bridge id names the continuing chat, not the underlying model conversation.
The project prepares and starts its successor. Only the owner can request the
start, and only the project can attest that the new runner is ready.
"""
import json
import os
import re
from pathlib import Path
import time
import uuid

from hub import files, reports
from hub.deliveries import fingerprint
from hub.shut import KEY, cover
from hub.store import Problem, dump, require
from hub.targets import bridged, workspace

HUB = Path(__file__).resolve().parents[1]/"bin/hub"
PREFIX = "bridge-change/"
WAITING = ("preparing", "ready", "confirmed")
STALE = "Handover changed. Nothing submitted. Check the original chat."


def read(db, row):
    saved = db.execute("SELECT value FROM cache WHERE name=?", (PREFIX+row["id"],)).fetchone()
    state = json.loads(saved[0]) if saved else {}
    binding = fingerprint([row[k] for k in ("id", "parent", "ai", "opened")])
    if state.get("binding") != binding:
        return dict(binding=binding, phase="idle", version=0)
    return state


def save(db, row, state, phase):
    state.update(phase=phase, version=state["version"]+1, at=time.time())
    db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES(?,?,?)",
               (PREFIX+row["id"], state["at"], dump(state)))


def version(state):
    return fingerprint([state["binding"], state["version"], state.get("request")])


def last(db, row):
    return db.execute("SELECT max(id) FROM seat_messages WHERE seat=?", (row["id"],)).fetchone()[0] or 0


def blocked(db, row, state):
    from .bridge import link
    if state["phase"] in ("ready", "confirmed") and state["through"] != last(db, row):
        return "changed"
    if db.execute("""SELECT 1 FROM seat_messages WHERE seat=? AND role='owner'
                     AND delivered IS NULL AND stopped IS NULL LIMIT 1""", (row["id"],)).fetchone():
        return "pending"
    # A progress note can acknowledge receipt before the final answer arrives.
    if db.execute("""SELECT 1 FROM seat_messages WHERE seat=? AND role='owner' AND stopped IS NULL
                     AND id>coalesce((SELECT max(id) FROM seat_messages WHERE seat=? AND role='agent' AND final=1),0)
                     LIMIT 1""", (row["id"],row["id"])).fetchone():
        return "busy"
    status = link(row)["link"]
    if status != "idle":
        return status
    return None


def snapshot(db, row, state=None):
    state = state or read(db, row)
    phase = state["phase"]
    public = {"phase": phase, "version": version(state)}
    if phase in WAITING:
        public["blocked"] = blocked(db, row, state)
    if phase in ("ready", "confirmed", "starting", "failed", "done"):
        public["summary"] = state.get("summary","")
    return public


def handover_row(db, ident):
    require(isinstance(ident, str) and bridged(ident))
    row = db.execute("SELECT * FROM bridges WHERE id=? AND closed IS NULL", (ident,)).fetchone()
    if not row:
        raise Problem(409, STALE)
    workspace(row["parent"])
    return row


def stop_note(db, state):
    if state.get("note"):
        db.execute("""UPDATE seat_messages SET stopped=? WHERE id=? AND author='hub' AND role='owner'
                      AND ref GLOB 'note/handover/*' AND delivered IS NULL AND handed IS NULL AND stopped IS NULL""",
                   (time.time(),state["note"]))


def notify(db, row, state, start=False):
    # Only fixed commands and validated ids. Never copy a transcript or an owner's draft to the parent.
    name, request = row["id"], state["request"]
    command = f"{HUB} session handover {name}"
    if start:
        text = (f"The owner confirmed the new session for {name} in its own chat. "
                f"First run {command} begin --request {request}. Only a successful begin authorizes this one switch. "
                "If it fails, do not switch. Wait for idle, preserve the old session and stop only the old inbox reader. "
                "Start a fresh model conversation using the prepared handover, same chat id, same permissions and holds. "
                "Verify it is a different conversation, has read the handover and is the only reader. "
                f"Report idle with {HUB} session state {name} idle, then {command} done --request {request}. "
                "If startup fails, restore the old reader before reporting failure.")
    else:
        text = (f"The owner requests handover preparation for project chat {name}. DO NOT switch or stop anything. "
                "Let current work finish, then save a handover in this project with goals, progress, files, next steps, "
                "running jobs, holds and sign-offs. Verify the current chat is idle and the handover is up to date. "
                f"Use {command} ready --request {request} --file RELATIVE.md --summary 'Short description for the owner'. "
                "Wait for the owner's separate start confirmation in that chat.")
    text = (f"[HUB] {text} Check {command} status before acting. Ignore superseded or cancelled requests. "
            f"If unable to proceed use {command} failed --request {request} --summary 'Reason for the owner'. "
            "No new permissions or project approvals are granted.")
    state["note"] = db.execute("""INSERT INTO seat_messages(seat,role,author,final,text,at,ref)
        VALUES(?,'owner','hub',0,?,?,?)""", (row["parent"],text,time.time(),f"note/handover/{request}/{int(start)}")).lastrowid


def owner(store, actor, body):
    require(set(body)=={"target","op","version"} and isinstance(body["version"],str))
    op = body["op"]
    require(op in ("prepare","confirm","cancel"))
    with store.db(True) as db:
        row = handover_row(db,body["target"])
        s = read(db,row)
        if version(s) != body["version"]:
            raise Problem(409, STALE)
        if op == "prepare":
            require(s["phase"] in ("idle","cancelled","failed","done") or
                    s["phase"] in ("ready","confirmed") and blocked(db,row,s) == "changed", STALE)
            stop_note(db,s)
            s = dict(binding=s["binding"], version=s["version"], began=s.get("began"),
                     request=uuid.uuid4().hex, askedBy=actor, summary="")
            notify(db,row,s)
            save(db,row,s,"preparing")
        elif op == "cancel":
            require(s["phase"] in WAITING, STALE)
            stop_note(db,s)
            save(db,row,s,"cancelled")
        else:
            if s["phase"] != "ready" or blocked(db,row,s):
                raise Problem(409, STALE)
            stop_note(db,s)
            s["confirmedBy"] = actor
            notify(db,row,s,start=True)
            save(db,row,s,"confirmed")
        return snapshot(db,row,s)


def file_stamp(cfg, row, name):
    # Only the project's local command supplies a relative Markdown name. The page
    # sees neither the file nor its name. Check metadata, without reading its text.
    require(isinstance(name,str) and len(name)<=300 and re.fullmatch(r"(?:[\w-]+/)*[\w-]+[.]md", name),
            "Name a project-relative Markdown handover file with --file.")
    try:
        with files.opened(reports.home(cfg,row["parent"]),Path(name)) as handle:
            info = os.fstat(handle.fileno())
    except (ValueError,OSError):
        raise Problem(400,"Handover file unavailable. No handover started. Check the file path.") from None
    require(info.st_size>0,"The project handover file is empty. No handover started. Write the handover note.")
    return [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns]


def project(store, cfg, ident, op, request=None, summary=None, file=None):
    """No project-side verb can create a request or confirm one for the owner."""
    with store.db(op!="status") as db:
        row = handover_row(db,ident)
        s = read(db,row)
        if op != "status":
            require(request and request==s.get("request"), STALE)
            if op in ("ready","failed"):
                require(isinstance(summary,str) and 0<len(summary.strip())<=360 and summary.isprintable()
                        and not KEY.search(summary) and not cover(summary)[1], "Give one short, non-sensitive summary.")
                s["summary"] = summary.strip()
            if op=="ready":
                require(s["phase"]=="preparing", STALE)
                require(not blocked(db,row,s), "Handover paused. Chat unchanged. Wait for an idle, connected chat with no queued messages.")
                s.update(file=file, stamp=file_stamp(cfg,row,file), through=last(db,row))
                save(db,row,s,"ready")
            elif op=="begin":
                require(s["phase"]=="confirmed" and not blocked(db,row,s), STALE)
                require(s["stamp"]==file_stamp(cfg,row,s["file"]),"The handover file changed. No switch made. Prepare again.")
                s["reportedIdle"] = False
                save(db,row,s,"starting")
            elif op=="done":
                require(s["phase"]=="starting", STALE)
                from .bridge import link
                require(s.get("reportedIdle") and link(row)["link"]=="idle" and (row["sign"] or 0)>=s["at"],
                        "Successor not confirmed. No switch made. Verify the successor is idle.")
                from hub import bridge_engine
                bridge_engine.successor(db,row)
                s["began"] = time.time()
                save(db,row,s,"done")
            else:
                require(op=="failed" and s["phase"] in (*WAITING,"starting"), STALE)
                stop_note(db,s)
                save(db,row,s,"failed")
        return {**snapshot(db,row,s), "request":s.get("request"), "id":ident, "file":s.get("file")}


def leave(db, row):
    """The owner takes the chat out of the list. No handover goes on without it."""
    s = read(db,row)
    if s["phase"] in (*WAITING,"starting"):
        stop_note(db,s)
        save(db,row,s,"cancelled")


def allow_change(db, row):
    """No close or provider change while a confirmed replacement owns the queue."""
    s = read(db,row)
    require(s["phase"]!="starting", "Handover pending. Chat unchanged. Finish the handover first.")
    if s["phase"] in WAITING:
        stop_note(db,s)
        save(db,row,s,"cancelled")
