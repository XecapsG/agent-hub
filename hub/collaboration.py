"""Project-scoped projections of the native plan list and the projects' task boards."""
from collections import Counter
from pathlib import Path
import time

from . import deliveries
from .names import room
from .store import Problem
from .extras import Project, extra
from .readonly import read_json
from .system import project_time
from .targets import BUILT_IN, CODED, TARGETS, workspaces
from .work import handle, plain, task_rows

# The built-in workspaces. workspaces() also names the added projects.
SPACES = tuple(t.id for t in BUILT_IN.values() if t.kind == "controller")
# An added project keeps its board here. controller/workspaces.py writes the first one.
BOARD = Project.board
STATES = ("active", "blocked", "review", "queued", "paused", "done")
HOST_STATES = {"Idea": "queued", "Planned": "queued", "In progress": "active", "On hold": "paused", "Done": "done"}
EVENTS = {"assign": "task logged", "start": "started", "progress": "progress", "handoff": "handover",
          "review": "delivered for review", "done": "finished", "pause": "paused", "blocked": "blocked",
          "reopen": "reopened", "resume": "resumed", "drop": "Dropped"}


def root_for(cfg, space):
    if space == "host" or space not in TARGETS or TARGETS[space].kind != "controller":
        raise Problem(404, "There is no such workspace. Nothing opened. Check its name.")
    project = TARGETS[space].folder.name
    if (not cfg.get("project_root") or project in cfg.get("exclude", ()) or
            cfg.get("projects", {}).get(project, {}).get("hidden")):
        raise Problem(404, "Workspace unavailable. Nothing opened. Try opening it later.")
    # `home` is there only in settings that were read from the file, and then the table knows the place.
    return TARGETS[space].folder if cfg.get("home") else Path(cfg["project_root"]) / project


def board(store, cfg, space, *, selected=None, history=True):
    if space == "host":
        from . import todos
        taken, events = todos.board(store, selected=selected, history=history)
        plans = store.plans() if selected is None or any(uid.isdecimal() for uid in selected) else ()
        return {"hub": True, "events": events, "tasks": taken+[{"id": str(p["id"]), "title": p["title"], "owner": "host",
                           "state": HOST_STATES.get(p["status"]), "dueAt": p["target"],
                           "updatedAt": p["updated"], "version": str(p["version"]),
                           "association": next((tag for tag in p["tags"] if tag.startswith("HUB-")), None)}
                          for p in plans if not p["archived"]]}
    data = native(cfg, space)
    if store:
        # What its controller took out of the owner's messages with `bin/hub todo`. The file of the project stays as it is.
        from . import todos
        taken, events = todos.board(store, selected=selected, history=history, space=space)
        if taken:
            data = {**data, "tasks": data["tasks"]+taken, "events": [*data.get("events", ()), *events]}
    return data


def native(cfg, space):
    """The task board that a project keeps itself."""
    try:
        data = read_json(root_for(cfg, space) / extra(space).board)
        task_rows(data)
        if not isinstance(data.get("events", []), list):
            raise ValueError()
        return data
    except (OSError, ValueError, RecursionError) as exc:
        raise Problem(503, "Task board unavailable. Tasks not loaded. Check the project connection.") from exc


def person(row, value):
    """A project names its agents by handle. In the lists that the Hub keeps, helpers have plain names."""
    return handle(value) or (plain(value, 40) if row.get("hub") else "")


def cards(data, space, now):
    tasks = [t for t in data["tasks"] if isinstance(t, dict) and handle(t.get("id"))]
    counts = Counter(t["id"] for t in tasks)
    for t in tasks:
        # A task that a project closed without doing it. The pages tell it apart by `dropped`, see overview.digest().
        uid, state = t["id"], "done" if t.get("state") == "closed" else t.get("state")
        if (counts[uid] != 1 or state not in STATES or t.get("role") == "management"
                or uid == extra(space).manager):
            continue
        at = project_time(t.get("updatedAt"))
        if not at or at > now + 30:
            continue
        yield t, {"space": space, "id": uid, "state": state, "at": at,
                  "title": plain(t.get("title"), room(110)) or uid, "owner": person(data if data.get("hub") else t, t.get("owner")),
                  "due": project_time(t.get("dueAt"))}


def linked(store, cfg, space, now, uid=None):
    data = board(store, cfg, space, selected=[uid] if uid is not None else None)
    receipts = store.task_links(space)
    links = {r["id"]: r for r in receipts if r["action"] == "create"}
    root = root_for(cfg, space) if space != "host" else None
    records, rulings = deliveries.submissions(root, space)
    rulings = extra(space).approvals(root, rulings)
    team = roster(cfg, space)["reviewer"]
    owners = {t["id"]: t.get("owner") for t in data["tasks"] if isinstance(t,dict) and handle(t.get("id"))}
    entries, pins, checks = [], [], []
    for task, card in cards(data, space, now):
        if uid is not None and card["id"] != uid:
            continue
        key = task.get("association") if space == "host" else card["id"]
        link = links.pop(key, None)
        if link:
            card["due"] = card["due"] or project_time(link["dueAt"])
            card["reviewer"] = link["reviewer"]
            card["requested"] = link["executor"]
            card["requestedModel"] = link.get("requestedModel")
            card["request"] = link.get("request")
        card["reviewer"] = handle(task.get("reviewer")) or card.get("reviewer")
        if space == "host" and link:
            card["owner"] = link["executor"] or card["owner"]
        card["held"] = bool(task.get("hold") or task.get("paused") or task.get("onHold"))
        rows = records.get(card["id"], []) if records is not None else None
        deliveries.briefing(card, task, rows)
        if card["delivery"]:
            people = [owners.get(k) for k in rows[-1]["taskIds"]]
            review = deliveries.ruling(card, rows[-1], rulings, team, people, now)
            card["review"] = review
            if uid:
                card["ineligible"] = [m for m in team if m in people or m == rows[-1].get("by")]
            if review:
                ref = deliveries.fingerprint(["review",card["id"],review["batch"],review["at"],review["reviewer"]])
                pair = ("frozen/"+space+"/"+ref,review["record"])
                pins.append(pair)
                checks.append((task,card,rows,[pair],None))
        if uid:
            card["history"] = []
            card["receipts"] = [r for r in receipts if r["id"] == uid][:100]
        for row in rows or []:
            item = card["delivery"] if row is rows[-1] else deliveries.receipt(space, row)
            if not item:
                continue
            # History adds fields that must stay out of the card revision.
            item = item.copy()
            pairs = [(key,item["pin"]) for key in deliveries.version_keys(space,card["id"],row)]
            pins.extend(pairs)
            checks.append((task,card,rows,pairs,item))
            if uid:
                evidence = list(row.get("evidence", row["files"]))
                item["images"] = [i for i,path in enumerate(evidence)
                                  if Path(path).suffix.lower() in (".png",".jpg",".jpeg",".webp")]
                item["models"] = [i for i,path in enumerate(row["files"]) if Path(path).suffix.lower() == ".glb"]
                item["views"] = [Path(evidence[i]).name for i in item["images"]]
                card["history"].append(item)
        entries.append((task, card))
    fixed = store.pin_versions(space,pins)
    for task,card,rows,pairs,item in checks:
        conflict = any(fixed[key] != pin for key,pin in pairs)
        if item:
            item["conflict"] = conflict
            if not card["delivery"] or card["delivery"]["pin"] != item["pin"]:
                continue
            conflict = conflict or item["at"] > now+30 or item["retired"]
        if conflict:
            card.update(conflict=True,review=None)
            deliveries.briefing(card,task,rows)
    for task,card in entries:
        card["revision"] = deliveries.fingerprint([task,card["delivery"],card["decision"],
                                                   card.get("review"),card.get("conflict")])
    return data, entries, list(links.values())


def task_order(row):
    # A host label without a matching card has only an id and a title.
    return STATES.index(row.get("state", STATES[0])), -(row.get("at") or 0), row["id"]


def overview(store, cfg, now=None):
    now = now or time.time()
    spaces, members, pending = {}, {}, {}
    for space in workspaces():
        try:
            _, entries, pending[space] = linked(store, cfg, space, now)
            rows = [card for _, card in entries]
            members[space] = roster(cfg, space)
            spaces[space] = sorted(rows, key=task_order)
        except Problem:
            spaces[space] = None
    return {"at": now, "spaces": spaces, "members": members, "pending": pending}


PAGE = 24


def history_page(space, uid, channel, items, cursor=None):
    """Anchor the upper bound to a public prefix, stable across new arrivals."""
    items.sort(key=lambda item: item["at"])
    end = len(items)

    def marker(offset):
        return str(offset) + "-" + deliveries.fingerprint([space, uid, channel, items[:offset]])

    if cursor:
        end = int(cursor.split("-", 1)[0])
        if end < 1 or end > len(items) or marker(end) != cursor:
            raise Problem(409, "History no longer matches this task. Nothing shown. Refresh the task.")
    start = max(0, end - PAGE)
    return {channel: items[start:end], "remaining": start,
            "cursor": marker(start) if start else None, "total": len(items)}


def detail(store, cfg, space, uid, now=None, *, cursor=None, owner=False):
    now = now or time.time()
    data, entries, _ = linked(store, cfg, space, now, uid)
    for task, card in entries:
        if uid != card["id"]:
            continue
        events = []
        for e in data.get("events", []):
            if not isinstance(e, dict) or e.get("taskId") != uid or not isinstance(e.get("kind"), str):
                continue
            label, at = EVENTS.get(e["kind"]), project_time(e.get("at"))
            if label and at and at <= now + 30:
                events.append({"at": at, "label": label, "by": person(data if data.get("hub") else task, e.get("by"))})
        # Never put the owner's messages in task handoffs, revisions or public history.
        if owner:
            from . import alignment, asked, ultra
            card["thread"] = alignment.thread(store, space, task, card)
            card["given"] = asked.detail(store, cfg, space, task, card, now)
            # The page of a task stands by itself. It does not wait for the board of the whole workspace.
            received, started = ultra.receipt_states(data, now)
            card.update(acceptedAt=received.get(uid), startedAt=started.get(uid), members=roster(cfg, space))
        return {**card, "summary": plain(task.get("summary"), room(200)), "next": plain(task.get("next"), room(120)),
                "depends": [handle(k) for k in task.get("depends", []) if handle(k)] if isinstance(task.get("depends", []), list) else [],
                **history_page(space, uid, "events", events, cursor)}
    raise Problem(404, "Task missing or number shared. No task changed. Check the task number.")


def roster(cfg, space):
    """Who may do a task and who may review it."""
    return extra(space).roster(root_for(cfg, space) if space in CODED else None)
