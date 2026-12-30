"""Shared session instructions and startup receipts. No project instructions or chat text enter the receipts."""
import hashlib
import json
import time

from hub import contexts, shifts
from hub.names import SETTINGS
from hub.targets import TARGETS, shown

KEY, ROLE, NEWS = "session-start/", "session-role/", "note/role/"
HEAD = 8  # Words that name a paragraph of the role.


def guide(target):
    if SETTINGS.get("managed_startup"):
        raise ValueError("Managed startup needs an optional module")
    return ""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def record(store, target, instructions, method, session, resumed):
    if not instructions:
        return
    with contexts.heartbeat(), store.db(True) as db:
        now = time.time()
        item = {"shift": shifts.current(db, target)["id"], "guide": digest(instructions),
                "method": method, "session": digest(session), "resumed": resumed,
                "confirmed": now if method == "codex" else None}
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (KEY+target, now, json.dumps(item)))


def renew(store, target, method, session, role, resumed):
    """A conversation that goes on keeps the instructions it began with, in Claude Code and in Codex, until it is compacted. So it gets once, as a
    visible note of the Hub, the paragraphs that are new since then and the beginnings of those that no longer hold.

    Three things are kept apart. What the role says now is `role`. `had` is what the conversation has for certain: it began with it, or a note
    brought it. `note` is on its way and brings `with`. Only when that note has arrived does `with` become `had`. Until then every start compares with `had`
    again, so a note that was taken back is not sent again by itself, but what it said still comes with the next start. Where nobody has noted what a
    controller knows (`had` is None), it gets the short parts with commands."""
    from hub import going
    from .desk import LEAD
    parts, key = [" ".join(part.split()) for part in role.split("\n\n") if part.strip()], ROLE+target+"/"+method
    says = [[digest(part), " ".join(part.split(" ")[:HEAD])] for part in parts]
    with contexts.heartbeat(), store.db(True) as db:
        now, row = time.time(), db.execute("SELECT value FROM cache WHERE name=?", (key,)).fetchone()
        old = kept(json.loads(row[0])) if row else {}
        note = old.get("note") and db.execute("SELECT id,handed,delivered,stopped FROM seat_messages WHERE id=?", (old["note"],)).fetchone()
        if note and note["delivered"]:
            old, note = {**old, "had": old["with"]}, None
        elif note and note["stopped"]:
            note = None
        same = old.get("session") == digest(session)
        had = says if not resumed else old["had"] if same else None
        if note and same and resumed and [mark for mark, _ in old["with"]] == [mark for mark, _ in says]:
            return  # The same words are on their way.
        if note and not note["handed"]:
            # Later words, or another conversation, have overtaken it.
            db.execute("UPDATE seat_messages SET stopped=? WHERE id=? AND handed IS NULL AND delivered IS NULL AND stopped IS NULL", (now, note["id"]))
        if had is None:
            gone, new = [], [part for part in parts if part == " ".join(LEAD.split()) or "bin/hub" in part and len(part) < 2000] if TARGETS[target].kind == "controller" else []
        else:
            # A note that has left may arrive or not. So only what the conversation has either way counts as known.
            either = [dict(had), *([dict(old["with"])] if note and note["handed"] and resumed else [])]
            known, now_marks, heads = set.intersection(*map(set, either)), {mark for mark, _ in says}, {head for _, head in says}
            new = [part for part, (mark, _) in zip(parts, says) if mark not in known]
            # One that only changed begins as before and stands among the new ones.
            gone = [head for mark, head in {mark: head for one in either for mark, head in one.items()}.items() if mark not in now_marks and head not in heads]
        number = going.put(db, target, {"news": new, **({"gone": [head for head in gone if head]} if any(gone) else {}),
                                        **({"rest": True} if "" in gone else {})}, now, NEWS) if new or any(gone) else None
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, now, json.dumps(
            {"session": digest(session), "had": had if number else says, "note": number, "with": says})))


def kept(old):
    """What older versions kept names only marks, without the beginnings: all it `knows` with the note, and what it knew `before`."""
    if "knows" not in old:
        return old
    listed = lambda marks: None if marks is None else [[mark, ""] for mark in marks]
    return {"session": old["session"], "note": old["note"], "with": listed(old["knows"]), "had": listed(old["before"] if old["note"] else old["knows"])}


def confirm(db, target, method, session, now):
    """Only a matching provider signal can confirm a launch, never a delayed event from an old chat."""
    if not isinstance(session, str) or not session:
        return
    db.execute("""UPDATE cache SET value=json_set(value,'$.confirmed',?)
                  WHERE name=? AND at<=? AND json_extract(value,'$.method')=?
                  AND json_extract(value,'$.session')=? AND json_extract(value,'$.confirmed') IS NULL""",
               (now, KEY+target, now, method, digest(session)))


def report(store, target=None):
    from hub import children, people
    with store.db() as db:
        counts = people.latest(db)
    rows = []
    for chat in [TARGETS[target]] if target else shown():
        if chat.ai:
            rows.append({"chat": chat.id, "state": "project-managed"})
            continue
        guide_text = guide(chat.id)
        at, record = store.cache(KEY+chat.id)
        with store.db() as db:
            duty = shifts.current(db, chat.id)
        result = {"chat": chat.id, "people": counts.get(chat.id), "provider": duty["holder"], "state": "unverified" if guide_text else "disabled"}
        if duty["holder"] == "codex" and (activity := children.status(store,chat.id,duty)):
            result["helperActivity"] = activity
        if guide_text:
            result["guide"] = digest(guide_text)
        if guide_text and record and record["shift"] == duty["id"]:
            result.update(method=record["method"], started=at, confirmed=record["confirmed"], resumed=record["resumed"])
            if record["guide"] != result["guide"]:
                result["state"] = "previous-version"
            elif record["confirmed"]:
                result["state"] = "resume-acknowledged" if record["resumed"] else "start-acknowledged"
            else:
                result["state"] = "awaiting-start"
        rows.append(result)
    return rows
