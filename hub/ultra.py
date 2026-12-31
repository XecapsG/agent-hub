"""Ultra projections. Native tasks and publications stay in their owning projects."""
import json
import re
import time

from . import collaboration as tasks, deliveries, pictures
from .extras import ORDINARY, extra
from .names import room
from .store import Problem, dump, require
from .system import project_time
from .targets import TARGETS, title_name, workspaces
from .work import PRIVATE, handle, plain

# The page waits for every part before showing this list. Each part rebuilds the
# entire board, so keep up to the existing 5,000-card organize limit together.
PAGE = 5000
NEW_PAGE = object()  # A browser GET without a stamp needs the same rows sent in full.
# The pages of the host. The tools of a project come from hub/extras.py.
HOST = ("plan", "server", "projects", "storage", "requests", "usage", "contexts", "accounts", "rules", "git", "files", "mcp")


def layout(actor, space):
    """Where the owner's arrangement of one workspace is kept."""
    return "layout/"+space+"/"+deliveries.fingerprint(actor)


def profile(store, actor, space, cards, now, action=None, lock=False):
    """Moves affect only the owner's list, and bind to the observed revision."""
    key = layout(actor, space)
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
                raise Problem(409, "Tidy-up settings changed. Edits not applied. Refresh settings.")
            op, value = action["op"], action["value"]
            if op == "frequency":
                require(type(value) is int and value in (0, 12, 24))
                prefs.update(frequency=value, kept={})
            elif op in ("chat-name", "chat-archive"):
                # Owner display preferences only. The source project owns the session and its lifecycle.
                require(isinstance(value, dict) and set(value) == {"id", "choice"} and isinstance(value["id"], str))
                target = TARGETS.get(value["id"])
                require(target and target.ready and target.kind == "agent" and target.parent == space)
                choice = value["choice"]
                if op == "chat-name":
                    require(choice == "" or title_name(choice), "Name not saved. Use one line of at most 16 characters without quotes or special symbols.")
                    field = "name"
                else:
                    require(type(choice) is bool)
                    field = "archived"
                chats = prefs.setdefault("chats", {})
                item = chats.setdefault(target.id, {})
                if choice:
                    item[field] = choice
                else:
                    item.pop(field, None)
                if not item:
                    chats.pop(target.id)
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
            require(all(uid in eligible for uid in chosen), "Task unfinished, pinned, paused or awaiting sign-off. Nothing moved. Check the task status.")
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
    owners = {row["id"]: tasks.person(data if data.get("hub") else row, row.get("owner")) for row in data["tasks"]
              if isinstance(row, dict) and handle(row.get("id"))}
    for event in data.get("events", ()):
        if not isinstance(event, dict):
            continue
        # Progress logs can dominate a board. Only receipt and reset events
        # below can update either state, so skip other kinds before parsing.
        kind = event.get("kind")
        if kind not in ("assign", "handoff", "pause", "reopen", "resume", "accept", "ack", "start"):
            continue
        at = project_time(event.get("at"))
        uid = handle(event.get("taskId"))
        if not uid or not at or at > now+30:
            continue
        if kind in ("assign", "handoff", "pause", "reopen", "resume"):
            received.pop(uid, None)
            started.pop(uid, None)
            continue
        if not owners.get(uid) or owners[uid] != event.get("by"):
            continue
        received[uid] = max(received.get(uid, 0), at)
        if kind == "start":
            started[uid] = max(started.get(uid, 0), at)
    return received, started


def host_inputs(store):
    """Every host task change appends a log row, and every plan edit appends an audit row.
    Task links can be replaced in place. Read them on the same snapshot as the counters."""
    from . import todos
    with todos.snapshot(store) as db:
        counts = tuple(db.execute("""SELECT (SELECT max(id) FROM todo_log), (SELECT max(rowid) FROM audit),
                                     (SELECT max(id) FROM todos), (SELECT max(id) FROM plans)""").fetchone())
        return counts, store.task_links("host")


def index_rows(store, cfg, actor, space, now, have):
    # Only the ordinary host has no external reviews, task files or permissions to check.
    # Keep the last display rows in this Store. Actions and details always do a fresh read.
    host = space == "host" and extra(space) is ORDINARY
    if host:
        # A transaction can see private changes whose log ids will be reused on rollback.
        with store.db() as db:
            inputs = None if db.in_transaction else host_inputs(store)
        cached = getattr(store, "_host_index", None)
        if cached:
            reader, checked, previous, result = cached
            if reader == actor and (have is NEW_PAGE or have == result[0]) and now >= checked and inputs == previous:
                return result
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
    cards.sort(key=tasks.task_order)
    management = []
    for row in data["tasks"]:
        if not isinstance(row, dict):
            continue
        if row.get("role") == "management" or row.get("id") == extra(space).manager:
            management.append({"id": handle(row.get("id")), "at": project_time(row.get("updatedAt")),
                               **{k: plain(row.get(k), 320) for k in ("title", "summary", "next")}})
    result = deliveries.fingerprint(cards), cards, pending, management
    # A second writer may have changed a source between the reads. A future task or
    # receipt may become visible without any writes when the clock catches up.
    if host and inputs is not None and inputs == host_inputs(store) and all(
            (project_time(row.get(field)) or 0) <= now+30
            for rows, field in ((data["tasks"], "updatedAt"), (data.get("events", ()), "at"))
            for row in rows if isinstance(row, dict)):
        store._host_index = actor, now, inputs, result
    return result


def index(store, cfg, actor, space, offset=0, stamp=None, action=None, now=None, have=None):
    """`have`: the stamp of the rows that the page holds already. The same ones are not sent again."""
    now = now or time.time()
    revision, cards, pending, management = index_rows(store, cfg, actor, space, now, have if not offset and action is None else None)
    prefs = profile(store, actor, space, cards, now, action)
    if offset and (revision != stamp or offset >= len(cards) or offset % PAGE):
        raise Problem(409, "Tasks changed. Edits not applied. Reload the tasks.")
    result = {"space": space, "stamp": revision, "rows": cards[offset:offset+PAGE],
              "total": len(cards), "next": offset+PAGE if offset+PAGE < len(cards) else None}
    if not offset:
        from . import groups
        if group := groups.view(store, space):
            result["group"] = group
        if have == revision:
            result.update(rows=[], next=None, same=True)
        result.update(at=now, prefs=prefs, pending=pending, management=management,
                      members=tasks.roster(cfg, space), pictures=pictures.summary(store, cfg, actor, space))
    return result


def public_history(data, uid, space, now, cursor=None):
    """Never parse untyped raw board text, hidden messages or agent transcripts."""
    records = data.get("publicMessages")
    messages = []
    if isinstance(records, list):
        for row in records:
            if not isinstance(row, dict) or row.get("taskId") != uid or row.get("visibility") != "public":
                continue
            at, body = project_time(row.get("at")), row.get("text")
            if (not at or at > now+30 or not isinstance(body, str) or not 0 < len(body) <= 4000
                    or PRIVATE.search(body.replace("\n", " "))):
                continue
            messages.append({"at": at, "text": body, "by": handle(row.get("by")),
                             "model": plain(row.get("model")), "role": plain(row.get("role")),
                             "pin": row["pin"] if deliveries.HEX.fullmatch(str(row.get("pin"))) else None})
    return {"available": isinstance(records, list),
            **tasks.history_page(space, uid, "messages", messages, cursor)}


def desk(store, cfg, actor, space):
    """What the list shows of a workspace that is not open: its newest pictures, the names of its chats and its pinned tools.
    The page reads the whole board for the open one alone. What cannot be read is left out, and the page keeps what it has."""
    with store.db() as db:
        record = db.execute("SELECT value FROM cache WHERE name=?", (layout(actor, space),)).fetchone()
    prefs = json.loads(record[0]) if record else {}
    found = {"chats": prefs.get("chats", {}), "tools": prefs.get("tools", [])}
    try:
        found["pictures"] = pictures.summary(store, cfg, actor, space)
    except (Problem, ValueError, TypeError, KeyError, AttributeError, OSError):
        pass
    return found


def rooms(store, open_asks, unread):
    """What the switcher in the top bar says about each workspace: numbers and the time of the last answer, no text."""
    with store.db() as db:
        last = {space: db.execute("SELECT at FROM seat_messages INDEXED BY seat_final WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1",
                                  (space,)).fetchone() for space in workspaces()}
    return {space: {"asks": open_asks[space], "reports": unread.get(space, 0), "answered": row["at"] if row else None} for space, row in last.items()}


def route(store, cfg, actor, method, path, body):
    if method == "POST" and path == "/api/ultra/search":
        from .search import search
        require(actor in cfg.get("owners", ()))
        return search(store, body)
    line = re.fullmatch(r"/api/ultra/message/([a-z0-9-]{1,24})/([1-9][0-9]{0,17})", path)
    if method == "GET" and line:
        from .search import message
        require(actor in cfg.get("owners", ()))
        return message(store, line[1], int(line[2]))
    if method == "GET" and path == "/api/ultra/host/dashboard":
        from .dashboard import web_dashboard
        from . import asks, reports
        short = bool(body.get("short"))
        open_asks, unread = asks.waits(store, cfg), reports.unread(store)
        result = {**web_dashboard(store, cfg, actor, short=short), "reports": sum(unread.values()), "asks": sum(open_asks.values()),
                  "spaces": rooms(store, open_asks, unread)}
        if short:
            with store.db():
                result["desks"] = {space: desk(store, cfg, actor, space) for space in result["spaces"]}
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
            if method == "POST":
                return index(store, cfg, actor, match[1], action=body)
            with store.db():
                return index(store, cfg, actor, match[1], int(match[2] or 0), match[3], have=body.get("have", NEW_PAGE))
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
        raise Problem(503, "Project records missing or unreadable. Nothing moved. Check the published records.") from None
    raise Problem(404, "Workspace link missing. Nothing opened. Open it from the workspace list.")
