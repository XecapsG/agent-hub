"""Ultra projections. Native tasks and publications stay in their owning projects."""
import json
import re
import time

from . import collaboration as tasks, deliveries, pictures
from .extras import extra
from .names import room
from .store import Problem, dump, require
from .system import timestamp
from .targets import workspaces
from .work import PRIVATE, handle, plain

PAGE = 1000  # Every part costs the whole reading again, so nearly always there is one.
# The pages of the host. The tools of a project come from hub/extras.py.
HOST = ("plan", "server", "projects", "storage", "requests", "usage", "contexts", "accounts", "rules", "git", "files", "mcp")


def profile(store, actor, space, cards, now, action=None, lock=False):
    """Moves affect only the owner's list, and bind to the observed revision."""
    key = "layout/"+space+"/"+deliveries.fingerprint(actor)
    by_id = {item["id"]: item for item in cards}
    # Most page polls change nothing, so look first and take the write lock only for a real change.
    lock = lock or action is not None
    with store.db(lock) as db:
        record = db.execute("SELECT value FROM cache WHERE name=?", (key,)).fetchone()
        prefs = json.loads(record[0]) if record else {
            "version": 0, "frequency": 24, "last": now, "pins": [], "hidden": {}, "tools": [], "undo": {}}
        prefs.setdefault("kept", {})
        old = dump(prefs)
        # Older versions left pinned cards in the last tidy-up.
        prefs["undo"] = {uid: rev for uid, rev in prefs["undo"].items() if uid in prefs["hidden"]}
        if action is not None:
            require(set(action) == {"version", "op", "value"})
            if type(action["version"]) is not int or prefs["version"] != action["version"]:
                raise Problem(409, "The tidy-up settings have changed. Please refresh")
            op, value = action["op"], action["value"]
            if op == "frequency":
                require(type(value) is int and value in (0, 12, 24))
                prefs.update(frequency=value, kept={})
            elif op in ("pin", "tool"):
                values = prefs["pins" if op == "pin" else "tools"]
                require(isinstance(value, str) and value in (by_id if op == "pin" else HOST if space == "host" else extra(space).tools))
                if value in values:
                    values.remove(value)
                else:
                    values.insert(0, value)
            elif op in ("restore", "undo"):
                keys = list(prefs["undo"]) if op == "undo" else [value]
                for uid in keys:
                    require(isinstance(uid, str) and uid in prefs["hidden"])
                    # Stay in view until this card changes or the owner files it again.
                    prefs["kept"][uid] = prefs["hidden"].pop(uid)
                    prefs["undo"].pop(uid, None)
            else:
                require(op == "organize" and isinstance(value, list) and len(value) <= 5000)
                require(all(isinstance(k, str) and k in by_id for k in value))
        else:
            op = "timer"
        eligible = {uid: item["revision"] for uid, item in by_id.items()
                    if item["state"] == "done" and not item["decision"] and not item.get("conflict")
                    and uid not in prefs["pins"] and not item["awaitingReview"] and not item["held"]}
        # A reopened, changed or newly protected card immediately returns to view.
        for uid, rev in list(prefs["hidden"].items()):
            if uid in by_id and eligible.get(uid) != rev:
                del prefs["hidden"][uid]
                prefs["undo"].pop(uid, None)
        prefs["kept"] = {uid: rev for uid, rev in prefs["kept"].items() if eligible.get(uid) == rev}
        freq = prefs["frequency"]
        # Each finished card is filed on its own age, so old work never piles up in the list.
        due = [uid for uid in eligible if freq and op == "timer" and uid not in prefs["hidden"]
               and uid not in prefs["kept"] and now-by_id[uid]["at"] >= freq*3600]
        if op == "organize" or due:
            chosen = value if op == "organize" and value else due or eligible
            require(all(uid in eligible for uid in chosen), "Only finished tasks that are not pinned, paused or waiting for a signature can be tidied up")
            moved = {uid: eligible[uid] for uid in chosen if uid not in prefs["hidden"]}
            if moved:
                prefs["undo"] = moved
                prefs["hidden"].update(moved)
            if op == "timer" or not value:  # Other tabs close idle consultations after a full tidy.
                prefs["last"] = now
        changed = not record or old != dump(prefs)
        if changed and lock:
            prefs["version"] += 1
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, now, dump(prefs)))
    return prefs if lock or not changed else profile(store, actor, space, cards, now, lock=True)


def receipt_states(data, now):
    received, started = {}, {}
    owners = {row["id"]: tasks.person(data, row.get("owner")) for row in data["tasks"]
              if isinstance(row, dict) and handle(row.get("id"))}
    for event in data.get("events", ()):
        if not isinstance(event, dict):
            continue
        at = timestamp(event.get("at"))
        uid = handle(event.get("taskId"))
        if not uid or not at or at > now+30:
            continue
        if event.get("kind") in ("assign", "handoff", "pause", "reopen", "resume"):
            received.pop(uid, None)
            started.pop(uid, None)
        if not owners.get(uid) or owners[uid] != event.get("by"):
            continue
        if event.get("kind") in ("accept", "ack", "start"):
            received[uid] = max(received.get(uid, 0), at)
        if event.get("kind") == "start":
            started[uid] = max(started.get(uid, 0), at)
    return received, started


def index(store, cfg, actor, space, offset=0, stamp=None, action=None, now=None, have=None):
    """`have`: the stamp of the rows that the page holds already. The same ones are not sent again."""
    now = now or time.time()
    data, pairs, pending = tasks.linked(store, cfg, space, now)
    received, started = receipt_states(data, now)
    cards = []
    for task, card in pairs:
        uid = card["id"]
        item = card["delivery"]
        signed = (card.get("review") or {}).get("verdict") == "pass"
        card.update(acceptedAt=received.get(uid), startedAt=started.get(uid),
                    held=bool(task.get("hold") or task.get("paused") or task.get("onHold")),
                    awaitingReview=bool(task.get("pendingReview") or task.get("awaitingSignoff") or
                                        ((item or card.get("reviewer")) and not signed)),
                    summary=plain(task.get("summary"), room(200)), next=plain(task.get("next"), room(120)))
        cards.append(card)
    cards.sort(key=lambda t: (tasks.STATES.index(t["state"]), -t["at"], t["id"]))
    management = []
    for row in data["tasks"]:
        if not isinstance(row, dict):
            continue
        if row.get("role") == "management" or row.get("id") == extra(space).manager:
            management.append({"id": handle(row.get("id")), "at": timestamp(row.get("updatedAt")),
                               **{k: plain(row.get(k), 320) for k in ("title", "summary", "next")}})
    prefs = profile(store, actor, space, cards, now, action)
    # Over everything that the page shows of them, because it keeps its rows while this stays the same.
    revision = deliveries.fingerprint(cards)
    if offset and (revision != stamp or offset >= len(cards) or offset % PAGE):
        raise Problem(409, "The project’s tasks have changed. Please load them again")
    result = {"space": space, "stamp": revision, "rows": cards[offset:offset+PAGE],
              "total": len(cards), "next": offset+PAGE if offset+PAGE < len(cards) else None}
    if not offset:
        if have == revision:
            result.update(rows=[], next=None, same=True)
        result.update(at=now, prefs=prefs, pending=pending, management=management,
                      members=tasks.roster(cfg, space), pictures=pictures.summary(store, cfg, actor, space),
                      receipts=store.task_links(space)[:100])
    return result


def public_history(data, uid, space, now, cursor=None):
    """Never parse untyped raw board text, hidden messages or agent transcripts."""
    records = data.get("publicMessages")
    messages = []
    if isinstance(records, list):
        for row in records:
            if not isinstance(row, dict) or row.get("taskId") != uid or row.get("visibility") != "public":
                continue
            at, body = timestamp(row.get("at")), row.get("text")
            if (not at or at > now+30 or not isinstance(body, str) or not 0 < len(body) <= 4000
                    or PRIVATE.search(body.replace("\n", " "))):
                continue
            messages.append({"at": at, "text": body, "by": handle(row.get("by")),
                             "model": plain(row.get("model")), "role": plain(row.get("role")),
                             "pin": row["pin"] if deliveries.HEX.fullmatch(str(row.get("pin"))) else None})
    return {"available": isinstance(records, list),
            **tasks.history_page(space, uid, "messages", messages, cursor)}


def rooms(store, open_asks, unread):
    """What the switcher in the top bar says about each workspace: numbers and the time of the last answer, no text."""
    with store.db() as db:
        last = {space: db.execute("SELECT at FROM seat_messages WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1",
                                  (space,)).fetchone() for space in workspaces()}
    return {space: {"asks": open_asks[space], "reports": unread.get(space, 0), "answered": row["at"] if row else None} for space, row in last.items()}


def route(store, cfg, actor, method, path, body):
    if method == "GET" and path == "/api/ultra/host/dashboard":
        from .dashboard import web_dashboard
        from . import asks, reports
        short = bool(body.get("short"))
        open_asks, unread = asks.waits(store, cfg), reports.unread(store)
        result = {**web_dashboard(store, cfg, actor, short=short), "reports": sum(unread.values()), "asks": sum(open_asks.values()),
                  "spaces": rooms(store, open_asks, unread)}
        if short:
            mark = deliveries.fingerprint(result)
            return {"stamp": mark, "same": True} if body.get("have") == mark else {**result, "stamp": mark}
        for row in result["projects"]:
            row.pop("links", None)
            row.pop("hub_url", None)
            for proc in row.get("processes", []):
                proc.pop("remote", None)
        return result
    match = re.fullmatch(r"/api/ultra/([a-z0-9-]{1,24})/index(?:/([1-9][0-9]{0,6})/([a-f0-9]{64}))?", path)
    try:
        if match and (method == "GET" or method == "POST" and not match[2]):
            return index(store, cfg, actor, match[1], int(match[2] or 0), match[3],
                         body if method == "POST" else None, have=body.get("have") if method == "GET" else None)
        match = re.fullmatch(r"/api/ultra/([a-z0-9-]{1,24})/([A-Za-z0-9_-]{1,30})/messages(?:/([1-9][0-9]{0,7}-[a-f0-9]{64}))?", path)
        if match and method == "GET":
            now = time.time()
            data = tasks.board(store, cfg, match[1], selected=[match[2]], history=False)
            require(any(c["id"] == match[2] for _, c in tasks.cards(data, match[1], now)))
            return public_history(data, match[2], match[1], now, match[3])
        match = re.fullmatch(r"/api/ultra/([a-z0-9-]{1,24})/tools/([a-z]+)", path)
        if match and method == "GET" and match[2] in extra(match[1]).tools:
            return extra(match[1]).read(cfg, match[2])
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError, OverflowError):
        raise Problem(503, "The project’s records are missing or cannot be read. Please check what the project published") from None
    raise Problem(404, "Unknown page of this workspace")
