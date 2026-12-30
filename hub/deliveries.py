"""Read published submissions of a project. Never use a path provided by the browser."""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
import re

from .extras import extra
from .store import dump
from .system import timestamp
from .work import handle, plain

HEX = re.compile("[a-f0-9]{64}")
BLOCK = re.compile(r"(?i)^\.|credential|password|secret|token|api[-_]?key|private|auth\.json|^id_rsa|^node_modules$")


def fingerprint(value):
    # A JS writer can cut a UTF-16 pair in half. Escape only lone surrogates, keeping existing pins stable.
    return sha256(dump(value).encode(errors="backslashreplace")).hexdigest()


def allowed(space, path):
    return isinstance(path, str) and len(path) <= 480 and publishable(space, path)


@lru_cache(65536)
def publishable(space, path):
    """The same few thousand names are checked at every page poll."""
    if (not path.isprintable() or any(c in path for c in "\\?#:%<>") or path != path.strip()):
        return False
    parts = path.split("/")
    return (len(parts) > 1 and parts[0] in extra(space).folders and
            all(part and not BLOCK.search(part) for part in parts))


def submissions(root, space):
    rows = defaultdict(list)
    try:
        source, rulings = extra(space).submitted(root)
        seen = set()
        for r in source:
            batch = r["batch"]
            ids = r["taskIds"]
            if (not isinstance(batch, str) or batch in seen or not isinstance(ids, list)
                    or not ids or len(set(ids)) != len(ids) or not all(isinstance(k,str) for k in ids)):
                raise ValueError()
            seen.add(batch)
            for uid in ids:
                rows[uid].append(r)
        return rows, rulings
    except (ValueError, OSError, TypeError, KeyError, RecursionError):
        return None, []


def receipt(space, row):
    if not isinstance(row, dict):
        return None
    batch, version = row.get("batch"), row.get("version")
    files = row.get("files")
    at = timestamp(row.get("submittedAt", row.get("at")))
    if (not isinstance(batch, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", batch)
            or not isinstance(version, str) or not version.strip() or not version.isprintable()
            or len(version) > 500 or not at or not isinstance(files,dict) or not 1 <= len(files) <= 96
            or not all(allowed(space,p) and isinstance(h,str) and HEX.fullmatch(h) for p,h in files.items())):
        return None
    evidence = row.get("evidence", list(files))
    if not isinstance(evidence,list) or not evidence or any(not isinstance(p,str) or p not in files for p in evidence):
        return None
    key = fingerprint([batch, version, files, evidence, row.get("versionPin"), row.get("by"),
                       row.get("taskIds"), row.get("rubric"), row.get("settings"), row.get("minPeers"), at])
    return {"batch":batch, "version":plain(version, 100) or batch, "at":at, "pin":key,
            "path":evidence[0], "by":handle(row.get("by")), "retired":bool(row.get("disposition"))}


def decision(task):
    raw = task.get("pending_decision_json", task.get("pendingDecision"))
    if isinstance(raw,str) and raw.lstrip().startswith(("{","[",'"')):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return "Decision details missing. Nothing submitted. Check the original task."
    if raw in (None, "", False, [], {}):
        return ""
    if isinstance(raw,list):
        raw = raw[0]
    if isinstance(raw,dict):
        raw = raw.get("question",raw.get("title"))
    return plain(raw, 75) or "Decision details missing. Nothing submitted. Check the original task."


def briefing(card, task, rows):
    """Derive a single short handoff on read. Never summarize messages or tool output."""
    latest = receipt(card["space"], rows[-1]) if rows else None
    pending = decision(task)
    if rows is None:
        version = "delivery record to be checked"
    elif rows and (not latest or card.get("conflict")):
        version = "evidence for the version is incomplete"
    elif latest:
        version = latest["version"]
    else:
        version = "no delivery yet"
    goal = plain(task.get("goal"), 100) or card["title"]
    step = plain(task.get("next"), 100) or "waiting for the project"
    path = latest["path"] if latest and not card.get("conflict") else "no file attached yet"
    def cut(text, limit):
        return text if len(text) <= limit else text[:limit-1]+"…"
    parts = (("Goal",goal,56),("Version",version,38),("Delivery",path,79),
             ("To decide",pending or "none",40),("Next step",step,48))
    brief = "\n".join(f"{key}\t{cut(value,n)}" for key,value,n in parts)
    card.update(brief=brief, decision=pending, delivery=latest)


def ruling(card, row, rulings, team, owners, now):
    """A presentation hint, never permission to apply, sign or publish."""
    item = card["delivery"]
    if not item or not row or item["retired"]:
        return None
    candidates = [(timestamp(r.get("at")), r) for r in rulings if r.get("batch") == item["batch"]
                  and isinstance(r.get("taskIds"), list) and card["id"] in r["taskIds"]]
    # An undated ruling might supersede a pass.
    if not candidates or any(not when for when, _ in candidates):
        return None
    at, r = max(candidates, key=lambda pair: pair[0])
    # Equal timestamps do not tell us which verdict superseded the other.
    if any(when == at and other.get("verdict") != r.get("verdict") for when, other in candidates):
        return None
    reviewer, shown = extra(card["space"]).signer(row, r, team)
    if (not item["at"] <= at <= now + 30 or not shown or not isinstance(reviewer, str)
            or reviewer in owners or reviewer == row.get("by") or not isinstance(r.get("summary"), str) or not r["summary"].strip()
            or r.get("verdict") not in ("pass","revise","missing")
            or r.get("version",row.get("version")) != row.get("version")):
        return None
    return {"reviewer": shown, "verdict": r["verdict"], "at":at, "pin":item["pin"],
            "version":item["version"], "batch":item["batch"], "record":fingerprint(r)}


def version_keys(space, uid, row):
    return ("frozen/"+space+"/"+fingerprint(["batch", row["batch"]]),
            "frozen/"+space+"/"+fingerprint([uid, row["version"]]))


def freeze(store, space, uid, row, item):
    for key in version_keys(space, uid, row):
        old = store.claim_index(key, item["pin"])
        if old is not None and old != item["pin"]:
            return False
    return True
