"""An optional settings contract for a chat managed by its project.

Only the program running the agent offers models and levels and acknowledges
the active settings. The page chooses from that offer. The preference belongs
to this registration, and survives a confirmed model-session handover.
"""
import json
import re
import time
import uuid

from .store import Problem, dump, require
from .targets import bridged

KEY = "bridge-engine/"
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}")
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")


def registration(db, ident):
    require(isinstance(ident,str) and bridged(ident), "Connected chat missing. Nothing changed. Check the chat list.")
    row = db.execute("SELECT * FROM bridges WHERE id=? AND closed IS NULL", (ident,)).fetchone()
    require(row, "Connected chat missing. Nothing changed. Check the chat list.")
    return row


def read(db, row):
    found = db.execute("SELECT value FROM cache WHERE name=?", (KEY+row["id"],)).fetchone()
    if found:
        data = json.loads(found[0])
        if data["binding"] == [row["opened"],row["parent"],row["ai"]]:
            return data
    return None


def open_chats(db, now):
    """The chats that a project runs itself and has open, by project: {parent: [chat]}. They stand in the left list whatever number of helpers is
    set. A sign older than ten minutes tells nothing about the present, only `offline` stays."""
    found = {}
    for row in db.execute("SELECT * FROM bridges WHERE closed IS NULL ORDER BY opened,id"):
        heard = row["sign"] is not None and -30 <= now-row["sign"] < 600
        model, effort = (read(db, row) or {}).get("applied") or (None, None)
        found.setdefault(row["parent"], []).append({"id": row["id"], "name": row["title"], "ai": row["ai"], "model": model, "effort": effort,
                                                    "state": row["state"] if row["state"] == "offline" or heard and row["state"] in ("busy", "idle") else "unknown"})
    return found


def removed_chats(db, now):
    """The chats that the owner took out of the left list, the last one first, by project. `runs`: its program gave a sign in the last ten minutes
    and did not say goodbye."""
    found = {}
    for row in db.execute("SELECT * FROM bridges WHERE closed IS NOT NULL AND closed_by='owner' ORDER BY closed DESC,id"):
        found.setdefault(row["parent"], []).append({"id": row["id"], "name": row["title"], "ai": row["ai"], "at": row["closed"],
                                                    "runs": row["state"] != "offline" and row["sign"] is not None and -30 <= now-row["sign"] < 600})
    return found


def write(db, row, data, *, new=False):
    if new:
        data["revision"] = uuid.uuid4().hex
    db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES(?,?,?)",
               (KEY+row["id"],time.time(),dump(data)))


def view(data):
    if not data:
        return None
    model, effort = data["wanted"]
    return {"model":model, "effort":effort, "revision":data["revision"],
            "waiting":data["applied"] != data["wanted"], "applied":data["applied"],
            "models":{m:{"label":m, "levels":choices} for m,choices in data["offers"].items()}}


def settings(store, ident, offers=None, model=None, effort=None, applied=None):
    """Read desired values, declare actual capabilities or confirm one revision."""
    changing = offers is not None or applied is not None
    with store.db(changing) as db:
        row = registration(db,ident)
        data = read(db,row)
        if not changing:
            require(model is None and effort is None, "Use --offer or --applied with --model and --effort")
            return view(data) or {"supported":False}
        require(model and effort and not (offers and applied), "Incomplete selection. Nothing saved. Supply one operation, --model and --effort.")
        actual = [model,effort]
        if offers is not None:
            from . import engines
            require(0 < len(offers) <= 12 and applied is None)
            table = {}
            for item in offers:
                name, _, values = item.partition("=")
                levels = values.split(",")
                require(MODEL.fullmatch(name) and name not in table and name not in ("constructor","prototype"),
                        "Use a distinct model ID for each offer")
                permitted = LEVELS
                if row["ai"] == "codex":
                    permitted = engines.codex_levels(name)
                elif row["ai"] == "claude":
                    require(name in engines.MODELS, "Unsupported Claude model. Settings unchanged. Choose a model offered for this chat.")
                    permitted = engines.EFFORTS
                require(len(levels) == len(set(levels)) and set(levels) <= set(permitted),
                        "Use --offer MODEL=low,medium,high with the levels the agent supports")
                table[name] = levels
            require(effort in table.get(model,()), "Report the model and level actually running")
            if data and data["offers"] == table and data["applied"] == actual:
                return view(data)
            wanted = data["wanted"] if data else actual
            if wanted[1] not in table.get(wanted[0],()):
                wanted = actual
            data = dict(binding=[row["opened"],row["parent"],row["ai"]], offers=table,
                        applied=actual, wanted=wanted)
            write(db,row,data,new=True)
        else:
            if not data or data["revision"] != applied or data["wanted"] != actual:
                raise Problem(409,"Settings changed. Nothing applied. Read the current selection again.")
            if data["applied"] != actual:
                data["applied"] = actual
                write(db,row,data)
        return view(data)


def choose(store, actor, ident, model, effort, seen):
    with store.db(True) as db:
        row = registration(db,ident)
        data = read(db,row)
        require(data, "Controller missing or managed elsewhere. No settings changed. Check the workspace.")
        if seen != data["revision"]:
            raise Problem(409,"A newer version exists. Edits unconfirmed. Copy your changes before checking the new version.")
        require(isinstance(model,str) and effort in data["offers"].get(model,()), "Model or effort invalid. Nothing saved. Choose again from the project list.")
        if data["wanted"] != [model,effort]:
            data.update(wanted=[model,effort], actor=actor)
            # A previous request may already be in flight, even if the new
            # selection matches the last confirmed one. Require a fresh receipt.
            data["applied"] = None
            write(db,row,data,new=True)
        return view(data)


def successor(db, row):
    data = read(db,row)
    if data:
        data["applied"] = None
        write(db,row,data,new=True)
