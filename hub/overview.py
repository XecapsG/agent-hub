"""Where every project stands: what its controller does now, who works on what, what is finished, stuck or waiting.

Boards come through the read-only collectors in collaboration.py. A board is read again only after its file changed, so
the page can ask every four seconds. A task counts as being worked on only while its board says so and its own agent left
an event there in the last ten minutes, or its worker is running by a name that means only this task (signs.py).
The host shows the list its controller keeps with `bin/hub todo`, and next to it its reports and what `bin/hub align` marked.
Who helps a controller comes from helpers.py. Who works with which model and effort comes from crew.py. people.py counts them.
"""
from collections import Counter
import json
import math
import re
import time

from . import asked as given, asks, bridge_engine, collaboration, contexts, crew, deliveries, going, health, helpers, moving, people, reports, todos, ultra
from .collaboration import cards
from .extras import extra, owner_pages
from .readonly import BROKEN, file_state
from .signs import workers
from .names import room
from .store import OWNED, Problem
from .system import project_time
from .targets import shown, workspaces
from .work import plain

FRESH, AHEAD, DAY, RECENT = 600, 30, 86400, 7*86400
FEW, LINES = 4, 3  # What a card shows: people at work, and lines of everything else.
GROUPS = ("working", "quiet", "yours", "blocked", "review", "queued", "paused", "done", "dropped")
# Why a task stands still, in the order of the list: without a word about the owner, or it waits for the owner and nobody wrote
# what the owner should do, or the owner put the question off. One with an open question is in the group "yours".
WAITS = ("", "unclear", "later", "resolved", "answered")
known = {}  # Board file: its state on disk and what was read from it.


def digest(data, space):
    """Everything about a board that does not depend on the time of the question."""
    _, started = ultra.receipt_states(data, math.inf)
    signs, ended = {}, {}
    for event in data.get("events", ()):
        if not isinstance(event, dict) or not isinstance(event.get("taskId"), str) or not isinstance(event.get("by"), str):
            continue
        uid, at = event["taskId"], project_time(event.get("at"))
        if at:
            signs[uid, event["by"]] = max(signs.get((uid, event["by"]), 0), at)
            if event.get("kind") == "done":
                ended[uid] = at
    rows = []
    for task, card in cards(data, space, math.inf):
        uid = card["id"]
        rows.append({"id": uid, "title": "" if card["title"] == uid else card["title"].removesuffix(todos.GONE), "owner": card["owner"],
                     "state": card["state"], "at": card["at"], "started": started.get(uid), "ended": ended.get(uid),
                     "sign": signs.get((uid, card["owner"])) if card["owner"] else None, "asks": deliveries.decision(task),
                     "key": deliveries.fingerprint([space, uid, task.get("pending_decision_json", task.get("pendingDecision"))]),
                     "step": plain(task.get("next"), room(120)), "waiting": task.get("waiting") is True, "dropped": task.get("dropped") is True or task.get("state") == "closed",
                     "held": bool(task.get("hold") or task.get("paused") or task.get("onHold")),
                     "said": plain(task.get("summary"), room(120)) if card["state"] == "done" else ""})
    notes = []
    for task in data["tasks"]:
        if isinstance(task, dict) and (task.get("role") == "management" or task.get("id") == extra(space).manager):
            note = {"at": project_time(task.get("updatedAt")), "text": plain(task.get("summary"), 320), "next": plain(task.get("next"), 320)}
            if note["at"] and (note["text"] or note["next"]):
                notes.append(note)
    return rows, sorted(notes, key=lambda n: -n["at"])


def read(store, cfg, space, now=None, workers=()):
    if space == "host":
        # An unchanged file can still lose old tasks at the seven-day boundary.
        needed = [int(m[1]) for p in workers if p["space"] == space
                  if (m := re.match(r"T([0-9]{1,19})", p.get("task") or ""))]
        since = now-RECENT if now is not None else None
        seen = getattr(store, "_host_board", None)
        with store.db() as db:
            # An outer transaction may see older rows or uncommitted changes.
            key = (store.stamp(), needed) if since is not None and not db.in_transaction else None
            if key and seen and key == seen[2] and seen[3] <= since < seen[4]:
                return seen[1]
            board = todos.board(store, since=since, workers=needed)
        result = seen[1] if seen and seen[0] == board else digest({"hub": True, "tasks": board[0], "events": board[1]}, space)
        if key and key[0] == store.stamp():
            times = [t["updatedAt"] for t in board[0]] + [e["at"] for e in board[1] if e["kind"] == "done"]
            expires = min((at for at in times if at > since), default=math.inf)
            store._host_board = board, result, key, since, expires
        return result
    path = collaboration.root_for(cfg, space)/extra(space).board
    state, seen = file_state(path), known.get(path)
    if not seen or seen[0] != state:
        seen = known[path] = state, digest(collaboration.native(cfg, space), space)
    rows, notes = seen[1]
    return rows+taken(store, space), notes


def taken(store, space):
    """The tasks of a project that its controller keeps with `bin/hub todo`, beside its board."""
    lists = getattr(store, "_taken", None) or {}
    now, seen = todos.mark(store, space), lists.get(space)
    if not seen or seen[0] != now:
        tasks_, events = todos.board(store, space=space) if now[0] else ((), ())
        seen = now, digest({"hub": True, "tasks": tasks_, "events": events}, space)[0] if tasks_ else []
        store._taken = {**lists, space: seen}
    return seen[1]


def running(row, load, seen):
    """What shows that this task's worker runs, or that somebody runs who has several active tasks.

    A service and a Codex thread are known by the task. A window, a helper and the controller itself are known by the owner of the task."""
    for kind in ("service", "thread"):
        if row["id"] in seen.get(kind, ()):
            return kind
    if row["id"] in seen.get("helper", ()):
        return "agent"
    if row["owner"] == "host" and seen.get("turn") and max(row["started"] or 0, row.get("stepped") or 0) >= seen["turn"]:
        return "seat"  # The controller has begun it, or a step of it, in the turn that still runs.
    for kind in ("window", "agent", "seat"):
        if row["owner"] and row["owner"] in seen.get(kind, ()):
            return kind if load[row["owner"]] == 1 else "unsure "+kind
    return ""


def snapshot(store, now=None):
    """Resolve controller identities once, before deriving board activity or worker rows."""
    return crew.with_controllers(store, crew.workers.current(), now)


def signs(space, batch=None):
    """Windows and services of a project (signs.py), and the tickets on which a thread of the Codex app server works (crew.py)."""
    batch = crew.workers.current() if batch is None else batch
    return part_time(space, {**workers.current().get(space, {}), "thread": threads(space, batch)}, batch)


def threads(space, batch=None):
    return {p["task"] for p in (crew.workers.current() if batch is None else batch)
            if p.get("thread") and p["space"] == space and p["task"] and p.get("busy", True)}


def part_time(space, found, batch=None):
    """The same with the tickets that a run of Gemini or DeepSeek works on. A first reading is no work on the ticket."""
    busy = {p["task"] for p in (crew.workers.current() if batch is None else batch)
            if p.get("job") and p["space"] == space and p["task"] and p.get("busy", True) and not p.get("review")}
    return {**found, "service": {*found.get("service", ()), *busy}} if busy else found


def at_work(store, space, now, batch):
    """The controller of this chat: its last sign of life, and the turn that runs."""
    return contexts.live(store, space, now), next((p for p in batch if p["chat"] == space and p["busy"]), {})


def signals(store, space, help, now, batch=None):
    """The signs of running workers for one workspace."""
    batch = snapshot(store, now) if batch is None else batch
    if space != "host":
        found, (seat, lead) = signs(space, batch), at_work(store, space, now, batch)
        busy = bool(seat and seat["fresh"] and seat["busy"])
        if any(row["owner"] == "host" and row["state"] == "active" for row in taken(store, space)):
            found = {**found, "seat": {*found.get("seat", ()), *(("host",) if busy else ())}, "turn": lead.get("turn")}
        return {**found, "busy": True} if busy else found
    seat, lead = at_work(store, space, now, batch)
    names = Counter(h["title"] for h in help["rows"] if h["ended"] is None)
    return part_time(space, {"agent": {h["title"] for h in help["rows"] if h["title"] and names[h["title"]] == 1 and crew.helping(h, now)},
                             "thread": threads(space, batch), "seat": {"host"} if seat and seat["fresh"] and seat["busy"] else (), "turn": lead.get("turn"),
                             **({"busy": True} if seat and seat["fresh"] and seat["busy"] else {})}, batch)


def helped(store, cfg, space, seen, help, now, board=None):
    """The signs, and the tasks on which helpers of a project's controller work. Its board does not name them, see crew.match()."""
    if board is None:
        board = read(store, cfg, space)[0]
    ids = {r["id"] for r in board}
    seen = dict(seen)
    for kind in ("service", "thread"):
        # A review with no separate ticket belongs beside its parent, but is not work by the parent owner.
        if kind in seen:
            seen[kind] = {crew.ticket(i, ids) for i in seen[kind] if i and (i in ids or not crew.REVIEW.fullmatch(i))}
    if space == "host":
        # A task may have changed hands since the helper list was read.
        live = [h for h in help if h["ended"] is None and h.get("seat") == space]
        names = Counter(h["title"] for h in live)
        given = {}
        for t in board:
            owner = t["owner"]
            if t["state"] == "active" and owner not in ("", "host") and names[owner] == 1:
                given.setdefault(owner, []).append({"id": t["id"], "title": t["title"]})
        for h in live:
            h["tasks"] = given.get(h["title"], [])
        return seen
    crew.match(help, board, seen, now)
    return {**seen, "helper": {t["id"] for h in help if crew.helping(h, now) for t in h["tasks"]}}


def group(row, now, sign="", sure=False):
    if row["dropped"]:
        return "dropped"
    if row["state"] == "done":
        return "done"
    if sure and row["state"] != "review":
        return "working"  # Somebody runs on this very task, also when its board still says paused or queued. A review stays one.
    if row["held"]:
        return "paused"
    if row["state"] == "active":
        fresh = row["sign"] and -AHEAD <= now-row["sign"] < FRESH
        return "working" if fresh or sign and not sign.startswith("unsure") else "quiet"
    return row["state"]


def waiting(row, kind, named, handled, later, now):
    """How a task waits for the owner, and the question in Decisions that says what to do. None when it does not wait."""
    if kind in ("done", "dropped"):
        return None, None
    ask = named.get(row["id"])
    if row["asks"]:
        # The board's own decision is an entry in Decisions too, known by its key.
        state = "answered" if row["key"] in handled else asks.filing(later, row["key"])
        if not ask or state == "open" or ask["state"] == "answered":
            ask = {"state": state, "id": row["key"], "question": row["asks"], "decided": None}
    elif not (row["waiting"] or kind != "working" and moving.OWNER.search(row["step"]) or kind == "blocked" and ask and ask["state"] == "open"):
        return None, None
    # The controller has moved the task since that answer, and it still waits: a day later the answer explains nothing any more.
    if not ask or ask["decided"] and row["at"] > ask["decided"] and now-ask["decided"] > DAY:
        return "unclear", None
    return ask["state"], ask if ask["state"] == "open" else None


def tasks(store, cfg, space, now, seen, *, board=None, asked=None):
    """All open tasks and those finished in the last seven days, as the page shows them."""
    rows, notes = read(store, cfg, space, now) if board is None else board
    load = Counter(row["owner"] for row in rows if row["state"] == "active" and not row["held"])
    if asked is None:
        with store.db() as db:
            # The board shows a decision until its project clears it. An answered one no longer waits for the owner.
            handled = {r["board"] for r in db.execute("SELECT board FROM asks WHERE board IS NOT NULL AND cleared IS NULL")}
            later = asks.deferred(db)
            named = asks.naming(db, space, later)
    else:
        handled, later, named = asked
    with store.db() as db:
        plans, origins, results = given.facts(db, space)
    found = []
    for row in rows:
        if row["at"] > now+AHEAD:
            continue
        plan, more = plans.get(row["id"]), results.get(row["id"]) or {}
        if row["state"] == "active" and plan and plan["stepped"]:
            # The next step of the plan is a sign of work as well.
            row = {**row, "stepped": plan["stepped"], "sign": max(row["sign"] or 0, plan["stepped"])}
        sign, sure = running(row, load, seen), any(row["id"] in seen.get(k, ()) for k in ("service", "thread", "helper"))
        kind, at = group(row, now, sign, sure), row["at"]
        event = row["sign"] if row["sign"] and row["sign"] <= now+AHEAD else None
        if kind == "working" and event:
            at = event
        if kind in ("done", "dropped"):
            at = row["ended"] if row["ended"] and row["ended"] <= now+AHEAD else at
            if now-at >= RECENT:
                continue
        waits, ask = waiting(row, kind, named, handled, later, now)
        item = {"id": row["id"], "title": row["title"], "owner": row["owner"], "group": kind, "at": at}
        if kind in ("working", "quiet") and row["started"] and row["started"] <= now+AHEAD:
            item["started"] = row["started"]
        # Recent events tell which task it is. Only without them somebody with several tasks leaves a doubt.
        if sign and kind == ("quiet" if sign.startswith("unsure") else "working"):
            item["open"] = sign
        if kind == "working" and not event:
            item["silent"] = True
        if ask:
            item["ask"] = ask["id"]
            if ask.get("seat"):  # Its chat may have a rule of its own for the translation.
                item["asker"] = ask["seat"]
        runs = moving.program(plan["runs"], now) if plan and plan["runs"] and kind not in ("done", "dropped") else None
        # A review is work of whoever does it.
        item["lane"], why = moving.place(row, "working" if kind == "review" and sure else kind, plan, waits, ask, runs, more.get("gone"), now)
        if why:
            item["why"] = why
        if runs:
            item["runs"] = runs
        if event and item["lane"] in ("now", "next", "parked"):
            item["seen"] = event
        if kind == "paused" and row["step"]:
            item["note"] = row["step"]
        if kind != "working" and waits:
            # A worker that runs is not stuck, whatever the board says. An answered task is the controller's again.
            item["group"] = {"open": "yours", "answered": "queued" if row["waiting"] else kind}.get(waits, "blocked")
        if waits or kind == "blocked":
            item.update(waits=waits or "", note=ask["question"] if ask else row["asks"] or row["step"].removeprefix("Waiting for you").removeprefix(": "))
        item.update(given.shown(row, plan, origins.get(row["id"]), more, space))
        found.append(item)
    if seen.get("busy"):
        moving.likely(found, now)
    found.sort(key=lambda t: (GROUPS.index(t["group"]), -t["at"], t["id"]))
    return found, next((n for n in notes if n["at"] <= now+AHEAD), None)


def hub(store, now, latest=False):
    """Next to the list of the host: reports, and the owner's messages whose work the controller named in words of its own."""
    low, high = now-RECENT, now+AHEAD
    with todos.snapshot(store) as db:
        limit = 1 if latest else reports.PAGE
        rows = db.execute(f"SELECT id,title,at,link,links FROM reports WHERE space='host' AND at>? AND at<=? AND {reports.REAL} "
                          "ORDER BY at DESC,id DESC LIMIT ?", (low, high, limit)).fetchall()
        shown = [{"kind": "report", "id": str(r["id"]), "title": r["title"], "at": r["at"], "link": r["link"], "links": reports.linked(r)} for r in rows]
        # Limit marks, not chat traffic. A host todo already has its own entry in the list.
        msgs = db.execute(f"""SELECT m.id,m.at,n.understood FROM seat_messages m INDEXED BY seat_voice_at
            LEFT JOIN message_notes n ON n.message=m.id
            WHERE m.seat='host' AND m.role='owner' AND {OWNED} AND m.at>? AND m.at<=?
            AND (n.understood<>'' OR EXISTS (SELECT 1 FROM task_origins WHERE space='host' AND message=m.id))
            AND NOT EXISTS (SELECT 1 FROM todo_log WHERE message=m.id AND todo IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM task_origins WHERE space='host' AND message=m.id
                            AND task GLOB 'T[1-9]*' AND substr(task,2) NOT GLOB '*[^0-9]*')
            ORDER BY m.at DESC,m.id DESC LIMIT ?""", (low, high, limit)).fetchall()
        if msgs:
            ids = [m["id"] for m in msgs]
            marks = ",".join("?"*len(ids))
            origins = db.execute(f"SELECT task,message FROM task_origins WHERE space='host' AND message IN ({marks}) ORDER BY message,task", ids).fetchall()
            by_msg = {}
            for r in origins:
                by_msg.setdefault(r["message"], []).append(r["task"])
            nums = sorted({int(t) for tasks_ in by_msg.values() for t in tasks_ if re.fullmatch(r"[1-9][0-9]{0,17}", t)})
            titles = {}
            if nums:
                for p in db.execute(f"SELECT id,fields,updated FROM plans WHERE archived=0 AND id IN ({','.join('?'*len(nums))})", nums):
                    fields = json.loads(p["fields"])
                    at = project_time(p["updated"])
                    if collaboration.HOST_STATES.get(fields.get("status")) in collaboration.STATES and at and at <= high:
                        titles[str(p["id"])] = plain(fields.get("title"), room(110)) or str(p["id"])
            for m in msgs:
                mid = m["id"]
                names = ", ".join(titles.get(t, t) for t in by_msg.get(mid, ()))
                understood = m["understood"] or ""
                shown.append({"kind": "mark", "id": "m"+str(mid), "title": names or understood, "at": m["at"],
                              "note": understood if names else ""})
    shown.sort(key=lambda i: -i["at"])
    return shown[:1] if latest else shown


def present(store, space, note, now):
    """What the controller said last about the present, on its board or in its brief. After a day without a word nobody knows it any more."""
    from .briefs import latest
    brief = latest(store, space)
    said = [note] if note else []
    if brief and brief["state"] and brief["checked"] <= now+AHEAD:
        said.append({"at": brief["checked"], "text": brief["state"][0], "next": brief["next"][0] if brief["next"] else ""})
    newest = max(said, key=lambda n: n["at"], default=None)
    return newest if newest and now-newest["at"] < DAY else None


def team(store, space, now, batch=None):
    """Use the same worker activity for matching helpers on the cards, lists and briefs."""
    batch = snapshot(store, now) if batch is None else batch
    seats = [t.id for t in shown() if space is None or space in (t.id, t.parent)]
    facts = helpers.snapshots(store, seats, now)
    views = {seat: helpers.view(store, seat, now, snapshots_by_seat=facts) for seat in seats}
    for chat, view in views.items():
        crew.level(chat, batch, view["rows"])
    return views


def card(store, cfg, space, now, seen, help=None, *, batch=None, asked=None, running=0, for_report=False, day_start=None, all_given=False, numbers=False, worn=None):
    more = {"items": hub(store, now, latest=True)} if space == "host" and not numbers else {}
    workers = snapshot(store, now) if batch is None else batch
    board = read(store, cfg, space, now, workers)
    near = help if help is not None else [h for view in team(store, space, now, workers).values() for h in view["rows"]]
    seen = helped(store, cfg, space, seen, near, now, board[0])
    rows, note = tasks(store, cfg, space, now, seen, board=board, asked=asked)
    if all_given:
        more["given"] = given.view(store, space, rows, now, day_start)
    if running:
        # Everything that is left, for a new controller: what is in work, what waits, and first of the rest what the owner asked for.
        left = sorted((t for t in rows if t["group"] not in ("done", "dropped")), key=lambda t: (moving.LANES.index(t["lane"]), "from" not in t, "listed" not in t))
        more.update(running=left[:running], left=len(left))
    if asked is not None and space != "host":
        more["board_questions"] = board_questions(board[0], now)
    counts = {kind: sum(t["group"] == kind for t in rows) for kind in GROUPS}
    if asked is not None:
        # Work that can go on while the owner thinks about a question: see hub/going.py.
        held = {uid for uid, ask in asked[2].items() if ask["state"] in ("open", "later")}
        ready = [t for t in rows if t["lane"] in ("now", "next") and t.get("why", "") in ("", "begun", "likely") and ("starts" not in t or t["group"] != "queued") and t["id"] not in held]
        # Of these the ones that nobody has begun: work for a free place.
        more.update(ready=len(ready), startable=sum(t["lane"] == "next" and t["group"] == "queued" for t in ready))
    if help is not None:
        more["crew"] = crew.join(space, workers, board[0], rows, help, now, worn)
    if numbers:
        return {**more, "counts": counts}
    # The morning report applies its own time range and line limit at publication.
    today = [t for t in rows if t["group"] == "done" and (for_report or (now-t["at"] < DAY if day_start is None else t["at"] >= day_start))]
    limit = None if for_report else LINES
    active = counts["working"] if for_report else min(FEW, counts["working"])
    yours = sorted((t for t in rows if "ask" in t), key=lambda t: -t["at"])
    stuck = sorted((t for t in rows if t["group"] == "blocked"), key=lambda t: (WAITS.index(t["waits"]), -t["at"]))
    dropped = counts.pop("dropped")
    # Somebody is there, but has several tasks. That is more than silence and less than a task in work.
    more["unsure"] = sum(t["group"] == "quiet" and "open" in t for t in rows)
    return {**more, "now": present(store, space, note, now), "counts": counts, "total": len(rows)-dropped, "working": rows[:active],
            "yours": len(yours), "calls": yours[:LINES], "today": len(today), "finished": today[:limit], "stuck": len(stuck), "stops": stuck[:limit]}


def guarded(call, *args, **kwargs):
    """One unreadable board must not hide the others."""
    try:
        return call(*args, **kwargs)
    except Problem as exc:
        return {"problem": str(exc)}
    except BROKEN:
        return {"problem": "Board format unreadable. Content not updated. Ask the project controller to check."}


def board_questions(rows, now):
    """Use the same keys and time limit as the decision page, even for a task still in work."""
    return {r["key"]: r["asks"] for r in rows if r["asks"] and r["at"] <= now+AHEAD}


def summary(store, cfg, now=None, stamp=None, *, for_report=False, day_start=None, all_given=False, numbers=False):
    """`all_given`: also how many tasks are moving, what is being worked on and what nobody arranged, for the page Tasks. The other pages do without."""
    now = now or time.time()
    # Local midnight on the owner's device. Allow for a long day at the end of daylight saving.
    start = int(day_start) if day_start and re.fullmatch(r"[0-9]{1,11}", day_start) else None
    if start is not None and not 0 <= now-start <= 26*3600:
        start = None
    # Projects first, the host last.
    order = sorted(workspaces(), key=lambda s: s == "host")
    with store.db() as db:
        later = asks.deferred(db)
        waiting = Counter(space for space, _ in asks.direct(db, later))
        handled = {r["board"] for r in db.execute("SELECT board FROM asks WHERE board IS NOT NULL AND cleared IS NULL")}
        named = asks.naming(db, later=later)
        pages = owner_pages()
        slots = pages.staffing().overview(db, order, now) if pages else {}
        previous, quota = people.latest(db, now), people.quota_waits(db, now)
        fixed, removed = bridge_engine.open_chats(db, now) if all_given else {}, bridge_engine.removed_chats(db, now)
    batch = snapshot(store, now)
    help = team(store, None, now, batch)
    # The helper files have been read. Share one connection for all cards, without a long transaction.
    with store.db():
        worn, due = health.everyone(store, now) if all_given else (None, None)
        spaces = []
        for space in order:
            if space not in help:  # Closed between the two lists.
                continue
            views = [help[t.id] for t in shown() if (t.parent or t.id) == space and t.id in help]
            near = [h for view in views for h in view["rows"]]
            found = guarded(card, store, cfg, space, now, signals(store, space, help[space], now, batch), near, batch=batch,
                            asked=(handled, later, named.get(space, {})), for_report=for_report, day_start=start, all_given=all_given, numbers=numbers, worn=worn)
            if "problem" in found and all_given:  # The words of the owner are known without a board.
                found["given"] = given.view(store, space, (), now, start)
            if "problem" in found:  # Without its board the workers are still known.
                found["crew"] = crew.join(space, batch, (), (), near, now, worn)
            if space in slots:
                found["staffing"] = slots[space]
            if space in fixed:
                found["fixed"] = fixed[space]
            if space in removed:
                found["removed"] = removed[space]
            found["going"] = going.view(store, space)
            found["crew"]["omitted"] = sum(view["running"] for view in views)-sum(h["ended"] is None for h in near)
            p = found["people"] = people.count(found["crew"], slots.get(space), sum(view["total"]-view["running"] for view in views))
            for seat in (t.id for t in shown() if (t.parent or t.id) == space and t.id in help):
                # Those of its open helpers that are seen at work, with the same names as in the list of the project.
                help[seat]["working"] = len({r["key"] for r in found["crew"].get("rows") or () if "helper" in r and not r.keys() & people.IDLE and r.get("seat", space) == seat})
            questions = found.get("board_questions", {}) if for_report else found.pop("board_questions", {})
            total = waiting[space]+len(questions.keys()-handled-later.keys())
            if not p["working"] and not p["partial"] and "counts" in found:
                since = previous.get(space, {}).get("idle", {}).get("since")
                p["idle"] = {"reason": people.reason(found["counts"], p, total, space in quota),
                             "since": since or (now if numbers else None)}
            spaces.append({"space": space, "questions": waiting[space], "waiting": total, **found})
    if numbers:
        if slots:
            pages.staffing().observe(store, spaces, now)
        return {s["space"]: {**{k: v for k, v in s["people"].items() if k != "accounts"}, "at": now} for s in spaces}
    result = {"spaces": spaces, "helpers": {seat: h for seat, h in help.items() if h["total"]}, "working": sum(s.get("counts", {}).get("working", 0) for s in spaces),
              "agents": sum(s["crew"]["total"] for s in spaces)}
    if due is not None:
        result["due"] = due
    mark = deliveries.fingerprint(result)
    return {"at": now, "stamp": mark, "same": True} if stamp == mark else {**result, "at": now, "stamp": mark}


def listed(store, cfg, space, stamp=None, now=None):
    now = now or time.time()

    def rows():
        batch = snapshot(store, now)
        help = team(store, space, now, batch)
        with store.db():
            board = read(store, cfg, space, now, batch)
            seen = helped(store, cfg, space, signals(store, space, help[space], now, batch), [h for view in help.values() for h in view["rows"]], now, board[0])
            found = tasks(store, cfg, space, now, seen, board=board)[0]
            return {"tasks": found, "said": given.heard(store, space, found), **({"items": hub(store, now)} if space == "host" else {})}
    result = {"space": space, **guarded(rows)}
    mark = deliveries.fingerprint(result)
    # An open page asks again and again. An unchanged list is not sent again.
    return {"space": space, "at": now, "stamp": mark, "same": True} if stamp == mark else {**result, "at": now, "stamp": mark}


def route(store, cfg, method, path, have=None, day_start=None, all_given=False):
    match = re.fullmatch(r"/api/overview(?:/([a-z0-9-]{1,24})(?:/([a-f0-9]{64}))?)?", path)
    if not match or method != "GET" or match[1] and match[1] not in workspaces():
        raise Problem(404, "Page not found. Nothing opened. Check the link on the home page.")
    return listed(store, cfg, match[1], match[2]) if match[1] else summary(store, cfg, stamp=have, day_start=day_start, all_given=bool(all_given))
