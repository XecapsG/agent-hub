"""The brief of a workspace: one page for the owner at a glance, and for a successor who knows nothing.

The controller writes what only it knows with `bin/hub brief`: goal, state, next steps, the owner's decisions, holds, and
where to continue. Every version is kept. The Hub adds the rest when somebody reads it, each value with its own time:
open questions, work, reports, quota, version control and the controller's session. It also says what has happened since
the text was written. No model takes part, so the export still works when every quota is used up.
"""
from collections import Counter
import json
import re
import sys
import time

from . import asked, asks, contexts, engines, health, helpers, reports, repos, shifts, todos, usage
from .config import english, load_config
from .deliveries import fingerprint
from .extras import extra
from .names import room
from .readonly import BROKEN
from .store import Problem, dump, require
from .targets import HUB, TARGETS, workspace, workspaces
from .words import many

# Characters in a line, and lines in a section. The whole text stays within what one reader takes in at once.
GOAL, LINE, ONWARD = 160, 120, 240
LISTS = {"state": (6, LINE), "next": (7, LINE), "decided": (12, LINE), "holds": (10, LINE), "onward": (16, ONWARD)}
NAMES = {"goal": "Goal", "state": "Where things stand", "next": "Next steps", "decided": "What the owner decided",
         "holds": "Do not touch, and risks", "onward": "For whoever takes over"}
KINDS = {"working": "In progress", "quiet": "Marked in progress, but quiet", "yours": "Waiting for the owner", "blocked": "Blocked", "review": "In review",
         "queued": "Queued", "paused": "Paused", "done": "Finished within 7 days"}
SECRET = re.compile(r"(?i)-----BEGIN|\b(?:sk|pk|gh[pousr]|xox[abprs]|AKIA)[-_]?[A-Za-z0-9]{12,}|://[^/\s]*:[^/\s]*@|[?&#](?:key|token|secret)="
                    r"|(?:password|passwd|secret|token|api[ _-]?key|cookie)\s*[:=]\s*\S")
HOUR = 3600
# Behind: some news after a while, or any news after half a day. A reminder at most every six hours.
SOME, SOON, LATE, PAUSE = 3, 2*HOUR, 12*HOUR, 6*HOUR
SHOWN, VERSIONS, RUNNING = 5, 30, 40
NAMED = 8  # Tasks that one reminder names.


def line(value, limit, name):
    require(isinstance(value, str))
    value = value.strip()
    require(len(value) <= limit and value.isprintable(), f"Invalid entry in “{name}”. Brief not saved. Use one line of at most {limit} characters.")
    require(not SECRET.search(value), f"“{name}” seems to hold a password or key, so nothing was saved. Only say where it is kept.")
    return value


def dated(value):
    """A decision with the day the owner made it."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\d)\s+(.+)", value)
    try:
        require(match and time.strptime(match[1], "%Y-%m-%d"))
    except (Problem, ValueError):
        raise Problem(400, "Missing decision date. Nothing saved. Start each decision with its date, such as 2026-12-21.") from None
    return {"date": match[1], "text": match[2]}


def content(row):
    return {"goal": row["goal"], **{name: json.loads(row[name]) for name in LISTS}}


def latest(store, space, number=None):
    with store.db() as db:
        if number is None:
            row = db.execute("SELECT * FROM briefs WHERE space=? ORDER BY id DESC LIMIT 1", (space,)).fetchone()
        else:
            row = db.execute("SELECT * FROM briefs WHERE space=? AND id=?", (space, number)).fetchone()
    return row and {"id": row["id"], "at": row["at"], "checked": row["checked"], **content(row)}


def versions(store, space):
    workspace(space)
    with store.db() as db:
        rows = db.execute("SELECT id,at FROM briefs WHERE space=? ORDER BY id DESC LIMIT ?", (space, VERSIONS)).fetchall()
    return [dict(row) for row in rows]


def write(store, actor, space, given):
    """Save a new version. A section that is not given keeps its text, so an update names only what changed."""
    workspace(space)
    language = extra(space).language
    old = latest(store, space)
    new = {k: old[k] for k in NAMES} if old else {"goal": "", **{name: [] for name in LISTS}}
    if given.get("goal") is not None:
        new["goal"] = line(given["goal"], room(GOAL, language), NAMES["goal"])
    for name, (most, limit) in LISTS.items():
        if given.get(name) is None:
            continue
        # One empty value clears the section.
        rows = [row for value in given[name] if (row := line(value, room(limit, language), NAMES[name]))]
        require(len(rows) <= most, f"Too many entries in “{NAMES[name]}”. Brief not saved. Keep at most {most} entries.")
        new[name] = [dated(row) for row in rows] if name == "decided" else rows
    require(new["goal"] and new["state"] and new["next"], "Incomplete first brief. Nothing saved. Add a goal, the current state and the next steps.")
    now, digest = time.time(), fingerprint(new)
    with store.db(True) as db:
        last = db.execute("SELECT id,digest FROM briefs WHERE space=? ORDER BY id DESC LIMIT 1", (space,)).fetchone()
        if (last["id"] if last else None) != (old["id"] if old else None):
            raise Problem(409, "A newer brief exists. Edits not saved. Read the latest brief.")
        if last and last["digest"] == digest:
            # Read again and still right. That is worth knowing, but it is no new version.
            db.execute("UPDATE briefs SET checked=? WHERE id=?", (now, last["id"]))
            return {"id": last["id"], "unchanged": True}
        number = db.execute("INSERT INTO briefs(space,goal,state,next,decided,holds,onward,at,checked,actor,digest) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (space, new["goal"], *(dump(new[name]) for name in LISTS), now, now, actor, digest)).lastrowid
    return {"id": number}


# What the Hub adds. Each part stands alone: one that cannot be read must not hide the others.

def questions(store, cfg, space, every=False):
    rows = [i for i in asks.outstanding(store, cfg) if i["space"] == space]
    return {"total": len(rows), "items": [{"id": i.get("id"), "seat": i.get("seat") or space, "question": i["question"], "waits": i.get("waits", ""),
                                           "at": i.get("at") or i.get("asked") or i.get("changed")} for i in rows[:None if every else SHOWN]]}


def answers(store, space, limit=asks.RECENT*4):
    """What the owner decided on the page or in the chat, newest first. One that can still be taken back is no decision yet."""
    with store.db() as db:
        # Only this workspace, before the limit: the answers of the others must not push these out.
        seats = [r["seat"] for r in db.execute("SELECT DISTINCT seat FROM asks") if asks.workspace(r["seat"]) == space]
        rows = db.execute(asks.ANSWERED.format(f"AND {asks.SETTLED} AND a.seat IN ({','.join('?'*len(seats))})"), (*seats, limit)).fetchall()
    answers = []
    for r in rows:
        choice = asks.chosen(r)
        answers.append({"id": r["id"], "seat": r["seat"], "question": r["question"], "at": r["decided"], "choice": choice,
                        "words": r["words"], "said": r["said"], "answer": ". ".join(filter(None, (asks.chosen(r, terminal=True), r["words"])))})
    return answers


def vcs(store, space):
    """The collector's last reading. No git command runs here."""
    at, snap = store.cache("overview")
    name = TARGETS[space].folder.name
    found = next((p["git"] for p in (snap or {}).get("projects", ()) if p["name"] == name), None)
    found = repos.summary(name, found)
    return {"folder": name, "at": found.get("at", at) if found else at,
            **{k: (found or {}).get(k) for k in ("state", "branch", "commit", "subject", "dirty")}}


def chores(store, now):
    """The host has no task board. Its controller keeps a list of its own."""
    found = todos.open_work(store, now)
    with store.db() as db:
        plans = asked.plans(db, "host")
    return {"open": [{**i, "step": asked.present(plan := plans.get(i.get("id"))), "seen": max(i.get("at") or 0, plan and plan["stepped"] or 0)}
                     for i in found["items"][:RUNNING]], "total": found["total"], "at": found["at"],
            "states": dict(Counter(i["state"] for i in found["items"]))}


def work(store, cfg, space, now, running=0):
    if space == "host":
        return chores(store, now)
    from . import overview
    batch = overview.snapshot(store, now)
    found = overview.card(store, cfg, space, now, overview.signals(store, space, {}, now, batch), batch=batch, running=running)
    if running:
        with store.db() as db:
            plans = asked.plans(db, space)
        found["running"] = [{**t, "step": asked.present(plans.get(t["id"]))} for t in found["running"]]
    return found


def wear(store, space, now):
    """Working time and compactions of the controller's session."""
    return next((s for s in health.sessions(store, now)["sessions"] if s["chat"] == space and s["state"] != "gone"), None)


def session(store, space, now):
    live = contexts.live(store, space, now) or {}
    with store.db() as db:
        duty = shifts.current(db, space)
    codex = duty["holder"] == "codex"
    if codex and not (duty["thread"] and shifts.full(space, duty)):
        return {"model": "Codex", "effort": duty["effort"], "began": duty["began"], "used": None, "size": None, "busy": None, "at": None,
                "fresh": None, "health": None}
    live = health.session_context(live, now, live.get("busy"))
    if codex:
        model, effort = duty["model"] or "Codex", duty["effort"] or ""
        ref = health.reference("codex", duty["thread"])
        worn = next((s for s in health.sessions(store, now)["sessions"] if s["id"] == ref), None)
        if live and live["at"] < (duty["began"] or duty["at"]):
            live = {}
    else:
        model, effort = engines.applied(store, space)
        worn = wear(store, space, now)
    return {"model": engines.MODELS.get(model, model), "effort": effort,
            **{k: live.get(k) for k in ("used", "size", "busy", "at", "fresh")}, "health": worn}


def part(call, *args):
    try:
        return call(*args)
    except Problem as exc:
        return {"problem": str(exc)}
    except BROKEN:
        return {"problem": "Entry unreadable. No update. Reload later."}


def since(store, cfg, space, at, now):
    """What has happened after the brief. Boards list finished tasks for seven days only."""
    week = False
    if space == "host":
        done = todos.finished(store, at)
    else:
        from . import overview
        week = now-at > overview.RECENT
        rows = part(overview.tasks, store, cfg, space, now, {})
        done = None if isinstance(rows, dict) else sum(t["group"] == "done" and t["at"] > at for t in rows[0])
    with store.db() as db:
        told = db.execute("SELECT count(*) FROM reports WHERE space=? AND at>?", (space, at)).fetchone()[0]
        # Count all settled decisions since the check, even beyond the recent answers shown on the page.
        counts = db.execute(f"SELECT seat,count(*) FROM asks a WHERE decided>? AND {asks.SETTLED} GROUP BY seat", (at,)).fetchall()
    decisions = sum(n for seat, n in counts if asks.workspace(seat) == space)
    return {"done": done, "reports": told, "decisions": decisions, "week": week}


def behind(brief, news, now):
    if not brief:
        return True
    count, age = sum(news[k] or 0 for k in ("done", "reports", "decisions")), now-brief["checked"]
    return count >= SOME and age >= SOON or count > 0 and age >= LATE


def view(store, cfg, space, now=None, *, running=0, short=False):
    now = now or time.time()
    workspace(space)
    brief = latest(store, space)
    news = since(store, cfg, space, brief["checked"], now) if brief else None
    # The small chat panel only needs these sources when the controller has yet to write.
    busy, told = {}, []
    if not short or not brief:
        busy = part(work, store, cfg, space, now, running)
        with store.db() as db:
            rows = db.execute(f"SELECT id,title,at,link,links FROM reports WHERE space=? AND id<? AND {reports.REAL} ORDER BY id DESC LIMIT 3",
                              (space, 1 << 62))
            told = [dict(id=r["id"], title=r["title"], at=r["at"], links=reports.linked(r)) for r in rows]
    note = busy.get("now") or {}
    first = {}
    for item in busy.get("open", ()):
        first.setdefault(item["code"], item["title"])
    # Without a brief, the best that is known until the controller writes one.
    lines = ({"now": brief["state"][0], "next": brief["next"][0], "from": "brief", "at": brief["checked"]} if brief else
             {"now": note.get("text", ""), "next": note.get("next", ""), "from": "board", "at": note["at"]} if note else
             {"now": first.get("doing", ""), "next": first.get("todo", ""), "from": "todo", "at": busy["at"]} if first else
             {"now": told[0]["title"] if told else "", "next": "", "from": "report" if told else "", "at": told[0]["at"] if told else None})
    card = {"space": space, "lines": lines, "behind": behind(brief, news, now), "questions": part(questions, store, cfg, space)}
    if short:
        if "items" in card["questions"]:
            card["questions"]["items"] = card["questions"]["items"][:1]
        return {**card, "brief": bool(brief), "running": running_news(brief, news, now)}
    return {**card, "title": TARGETS[space].title, "at": now, "brief": brief, "versions": versions(store, space),
            "since": news, "answers": answers(store, space)[:SHOWN],
            "work": busy, "reports": told,
            "quota": part(usage.quota, store, now, space), "git": part(vcs, store, space), "session": part(session, store, space, now)}


# One Markdown file for a successor.

OPENING = """> For whoever takes over this workspace, person or model. The Hub put this together without a model at {at} (server time).
> The first part was written by the previous controller. The second part is what the Hub reads itself, each value with its age.
> Before you act: make sure that only one controller is at work here. Check the first step against the real files. A one-time
> approval given to the previous session is not yours. Say in one sentence what you take over, what you must not touch and
> how the next step will be checked."""


def clock(at):
    return time.strftime("%Y-%m-%d %H:%M%z", time.localtime(at)) if at else "at an unknown time"


def ago(at, now):
    if not at:
        return "at an unknown time"
    minutes = max(0, round((now-at)/60))
    return "less than a minute ago" if minutes < 1 else f"{minutes} min ago" if minutes < 120 else f"{minutes//60} h ago" if minutes < 2880 else f"{minutes//1440} {many(minutes//1440, 'day', 'days')} ago"


def news_text(brief, news, now, told=ago):
    """The one plain sentence about how fresh the text is. `told` writes an age."""
    if not brief:
        return "The controller has not written a brief yet."
    known = ", ".join(filter(None, [f"{news['done']} {many(news['done'], 'task', 'tasks')} finished" if news["done"] else "", f"{news['reports']} {many(news['reports'], 'report', 'reports')} sent" if news["reports"] else "",
                                   f"{news['decisions']} {many(news['decisions'], 'decision', 'decisions')} by you" if news["decisions"] else ""]))
    text = f"This brief was written {told(brief['at'], now)}"
    if brief["checked"] > brief["at"]:
        text += f", checked {told(brief['checked'], now)}"
    text += f". Since then: {known}" if known else "" if news["done"] is None else ", and nothing has changed since"
    if news["done"] is None:
        text += ". The task board cannot be read right now"
    return f"{text+(' (tasks count for the last 7 days only)' if news['week'] and news['done'] else '')}."


def fresh(brief, news, now):
    """The same for an AI."""
    return english(news_text(brief, news, now)).replace(" by you", " by the owner")


def markdown(data):
    """For whoever takes over, so in English throughout, apart from what people and AIs wrote."""
    now, brief, space = data["at"], data["brief"], data.get("space", "host")
    since, when = lambda at: english(ago(at, now)), lambda at: english(clock(at))
    out = [f"# Handover brief for {data['title']}", "", OPENING.format(at=when(now)), "", "## 1. From the controller", "", fresh(brief, data["since"], now), ""]

    def section(name, rows, empty="None."):
        out.extend([f"### {name}", "", *(rows or [empty]), ""])
    if data.get("storage"):
        section("Storage", data["storage"])
    if brief:
        section(NAMES["goal"], [brief["goal"]])
        section(NAMES["state"], ["- "+t for t in brief["state"]])
        section(NAMES["next"], [f"{i}. {t}" for i, t in enumerate(brief["next"], 1)])
        section(NAMES["decided"], [f"- {d['date']}  {d['text']}" for d in brief["decided"]], "Nothing written.")
        section(NAMES["holds"], ["- "+t for t in brief["holds"]], "Nothing written. That does not mean there is no risk. Check rules and holds before acting.")
        section(NAMES["onward"], ["- "+t for t in brief["onward"]], "Nothing written.")
    out += ["## 2. Checked by the Hub", ""]

    def given(name, value, rows):
        section(name, [english(value["problem"])] if isinstance(value, dict) and value.get("problem") else rows(value))

    def left(count, way):
        """What this brief leaves out, and where it is. A list that just ends looks complete."""
        return [f"- {count} more, left out here. All of them: `{HUB} {way}`"] if count > 0 else []
    listed = "todo list" if space == "host" else f"todo --chat {space} list"

    def waiting(q):
        rows = [f"- {i['question']} ({since(i['at'])}"+(f", holds up: {i['waits']}" if i["waits"] else "")+")" for i in q["items"]]
        return rows+left(q["total"]-len(rows), f"ask {space} --list")

    def tasks(w):
        if "open" in w:
            rows = [f"- {todos.SAID[t['code']]}: {t['id']} {t['title']} ({', '.join(filter(None, (t['owner'] or 'the controller itself', t.get('step'), 'changed '+since(t['at']))))})"
                    +(f": {t['note']}" if t["note"] else "")
                    for t in w["open"]]
            return rows+left(w["total"]-len(rows), listed) or ["Nothing is left to do."]
        if "counts" not in w:
            return ["This workspace has no task board."]
        rows = ["- "+", ".join(f"{KINDS[k]} {n}" for k, n in w["counts"].items() if n)] if w["total"] else ["There are no tasks on the board."]
        rows += [f"- {KINDS[t['group']]}: {t['id']} {t['title']} ({', '.join(filter(None, (t['owner'] or 'nobody named', t.get('step'), 'last active '+since(t['at']))))})"
                 +(f": {t['note']}" if t.get("note") else "") for t in w.get("running", w["working"])]
        named = {t["id"] for t in w.get("running", ())}
        rows += left(w.get("left", 0)-len(named), listed)
        rows += [f"- Needs the owner’s decision: {t['id']} {t['title']} ({t['note']})" for t in w["calls"] if t["id"] not in named]
        return rows+[f"- Blocked: {t['id']} {t['title']} ({t.get('note') or 'no reason given'})" for t in w["stops"] if t["id"] not in named]

    def version(g):
        return ["- "+", ".join(filter(None, (
            f"folder ~/{g['folder']}", g["branch"] and f"branch {g['branch']}", english(g["state"] or "") or "state unknown",
            g["commit"] and (f"last commit {when(g['commit'])} “{g['subject']}”" if g["subject"] else f"last commit {when(g['commit'])}"),
            g["dirty"] is not None and f"uncommitted changes: {g['dirty']}",
            f"read {since(g['at'])}")))]

    def quota(q):
        def read(a, by="read"):
            return f" ({by} {since(a['at'])}{', may be out of date' if a['old'] else ''})"
        rows = []
        for name, a in q.items():
            if "left" not in a:
                continue
            if a["reset"] and a["reset"] <= now:
                rows.append(f"- {name}: quota reset on {when(a['reset'])}, no reading since")
            else:
                rows.append(f"- {name}: {a['left']}% left, resets {when(a['reset'])}{read(a, 'entered by hand' if a.get('manual') else 'read')}")
                if "share" in a:
                    rows[-1] += f", weekly share {a['share']} points"
            if goal := a.get("wish"):
                points = f"{goal.get('points3') if goal.get('points3') is not None else '—'} / {goal.get('points24') if goal.get('points24') is not None else '—'}"
                rate = f" Need {goal['needed']:.3g} points/h. Used {points} points in 3 / 24 h." if "needed" in goal else ""
                rows.append(f"  Keep {goal['reserve']}% by {goal['by']}.{rate} {goal['sentence']}.")
        money = (q.get("deepseek") or {}).get("balance")
        return rows+([f"- deepseek: balance {' + '.join(m['sign']+format(m['total'], '.2f') for m in (money, *money.get('others', ())))}{read(money)}"] if money else []) or ["Unknown."]

    def chat(s):
        if "began" in s:
            return [f"- Codex has been the controller since {when(s['began'])}."
                    if s["began"] else "- The owner selected Codex as controller. It has not started yet."]
        used = f"context {s['used']:,} / {s['size']:,}" if s["used"] is not None and s["size"] else "context unknown"
        rows = [f"- {s['model']}, reasoning effort {s['effort']}, {used}, "+(f"last active {since(s['at'])}" if s["at"] else "no recorded activity")]
        worn = s["health"] or {}
        least = "at least " if worn.get("since") else ""
        worked = worn.get("worked")
        duration = "unknown" if worked is None else least+(
            f"{(worked+30)//60} min" if worked < 5400 else f"{worked/HOUR:.1f} hours")
        rows.append(f"- Time worked: {duration}")
        return rows+([f"- Compactions: {least}{worn['compactions']}"] if worn.get("compactions") is not None else ["- Compactions: unknown"])
    given("Waiting for the owner’s answer", data["questions"], waiting)
    if "running" in data:
        section("Runs now, do not start it a second time", ["- "+t for t in data["running"]], "Nothing that the Hub can see.")
    given("The owner’s latest answers", data["answers"], lambda rows: [f"- {when(a['at'])}  {a['question']}  Answer: {' '.join(a['answer'].split())}" for a in rows])
    given("Tasks", data["work"], tasks)
    given("Latest reports", data["reports"], lambda rows: [f"- {when(r['at'])}  {r['title']}" for r in rows])
    given("Version", data["git"], version)
    given("Quota", data["quota"], quota)
    given("The controller’s session", data["session"], chat)
    return "\n".join(out).rstrip()+"\n"


def export(store, cfg, space, every=False):
    """The whole brief. `every`: for the command, with what runs now, every open question and all answers that the brief does not know yet, since the short form only counts them."""
    data = view(store, cfg, space, running=RUNNING)
    if every:
        news = answers(store, space, -1)
        data.update(running=part(running, store, space, data["at"]), questions=part(questions, store, cfg, space, True), answers=news[:max(SHOWN, len(unwritten(data["brief"], news)))])
    from .storage import warnings
    data["storage"] = warnings(store, data["at"], space)
    from .rules import project_text
    with store.db() as db:
        active = project_text(db, space)
    section = "\n## Project rules from Settings\n\n"+active+"\n" if active else ""
    if plan := places(store, space):
        from .extras import owner_pages
        section += "\n## Helper places set in Tasks, to be filled\n\n"+owner_pages().staffing().describe(plan)+"\n"
    return {"name": f"brief-{space}-{time.strftime('%Y%m%d-%H%M', time.localtime(data['at']))}.md", "text": markdown(data)+section}


def safe(call, *args):
    """For the text at a change of duty: whatever is wrong with one part, the holds and the rest must arrive."""
    try:
        return call(*args)
    except Exception as exc:
        print("brief without a part:", type(exc).__name__, file=sys.stderr, flush=True)
        return {"problem": type(exc).__name__}


def places(store, space):
    """The helper places that the owner has set in Tasks, or None."""
    from .extras import owner_pages
    plan = (pages := owner_pages()) and pages.staffing().view(store, space)
    return plan if plan and plan["enabled"] else None


def unwritten(brief, rows):
    """The answers that came after the controller last checked its brief."""
    return [a for a in rows if not brief or a["at"] > brief["checked"]]


def running(store, space, now):
    """What works for this workspace at this moment, under the name by which it is found: long work that somebody started as a service, workers, and the
    helpers inside the controller's own session."""
    from . import crew
    batch = crew.with_controllers(store, crew.workers.current(), now)
    units = crew.started(space)
    lines = [] if units is not None else ["the running services could not be read, so look with `systemctl --user list-units` before you start long work"]
    lines += units or ()
    if getattr(batch, "partial", False):
        lines.append("perhaps more, since the workers could not all be read")
    help = helpers.view(store, space, now)["rows"]
    crew.level(space, batch, help)
    help = [h for h in help if crew.helping(h, now)]
    # The page leaves out a name in another language. Here nobody may be missing for that.
    names = {r["started"]: r["name"] or crew.plain(r["title"]) for r in helpers.rows(store, space, now, running=True)[0]}
    for h in help:
        lines.append(" ".join(["helper", h["title"] or names.get(h["since"]) or "without a name", *(t["id"] for t in h["tasks"])]))
    known = {h.ref for h in help if getattr(h, "ref", None)}
    for p in batch:
        if p["space"] != space or p["chat"] or p.get("busy") is False or p.get("key") in known or p.get("ref") in known:
            continue
        # A lane or a run of Gemini is one of the services above.
        if not any(p["key"].startswith(unit) or p["task"] and p["task"] in unit for unit in units or ()):
            lines.append(" ".join(filter(None, (p["name"] or f"{p['ai'] or 'a worker'} without a name", p["task"]))))
    return [name+(f" ({n} times)" if n > 1 else "") for name, n in Counter(lines).items()]


def running_news(brief, news, now):
    """The page replaces the timestamps with ages that keep changing."""
    return news_text(brief, news, now, lambda at, now: f"[{int(at)}]")


def route(store, cfg, method, path, *, short=False):
    match = re.fullmatch(r"/api/brief/([a-z0-9-]{1,24})(?:/(export|[1-9][0-9]{0,17}))?", path)
    if not match or method != "GET":
        raise Problem(404, "Page not found. Nothing opened. Check the link on the home page.")
    space = workspace(match[1])
    if match[2] and match[2] != "export":
        brief = latest(store, space, int(match[2]))
        if not brief:
            raise Problem(404, "Brief version missing. Nothing opened. Check the version list.")
        return brief
    if match[2]:
        return export(store, cfg, space)
    data = view(store, cfg, space, short=short)
    if short:
        return data
    from .extras import owner_pages
    if (pages := owner_pages()) and (more := pages.brief(store, space)):
        data["more"] = more  # What only one installation knows about a project. The page has a module for it.
    return {**data, "fresh": news_text(data["brief"], data["since"], data["at"]),
            "running": running_news(data["brief"], data["since"], data["at"])}


# The reminders. The Hub decides, the seat process passes them on inside a turn that runs anyway.

def remind(store, cfg, now=None):
    """Leave one line for each controller whose brief is behind, at most every six hours."""
    from controller import seat
    now = now or time.time()
    for space in workspaces():
        with store.db() as db:
            old = db.execute("SELECT at FROM brief_reminders WHERE space=?", (space,)).fetchone()
        if old and now-old["at"] < PAUSE or not seat.alive(space):
            continue
        brief = latest(store, space)
        news = since(store, cfg, space, brief["checked"], now) if brief else None
        if behind(brief, news, now):
            text = (f"[HUB] {fresh(brief, news, now)} At the next break, update changed sections only: `{HUB} brief {space} ...`. "
                    "Hub note, not from the owner. No chat reply.")
            with store.db(True) as db:
                db.execute("INSERT OR REPLACE INTO brief_reminders VALUES(?,?,?,NULL)", (space, now, text))


def unasked(store, cfg, now=None):
    """Leave one line for each controller whose tasks wait for the owner without a question, at most once a day.

    Until it is passed on, every look renews it, and it goes away when nothing is left to tell."""
    from controller import seat
    from . import overview
    now = now or time.time()
    for space in workspaces():
        with store.db() as db:
            old = db.execute("SELECT text,sent FROM wait_reminders WHERE space=?", (space,)).fetchone()
        if old and old["sent"] and now-old["sent"] < overview.DAY or not seat.alive(space):
            continue
        rows = overview.listed(store, cfg, space, now=now).get("tasks")
        if rows is None:
            continue  # The board cannot be read now.
        found = [t["id"] for t in rows if t.get("waits") == "unclear"]
        text = found and (f"[HUB] No open question for {', '.join(found[:NAMED])}{f' and {len(found)-NAMED} more' if len(found) > NAMED else ''}: "
                          "Within scope, decide it yourself. Keep holds. Only for a missing owner decision "
                          f"use `{HUB} ask {space} --kind KIND --question \"...\" --why \"...\" --task ID`. "
                          "Hub note, not from the owner. No chat reply.")
        if text and (not old or old["sent"] or old["text"] != text):
            with store.db(True) as db:
                # The controller may have taken the pending line while we read the board.
                db.execute("""INSERT INTO wait_reminders VALUES(?,?,?,NULL)
                              ON CONFLICT(space) DO UPDATE SET at=excluded.at,text=excluded.text,sent=NULL
                              WHERE sent IS NULL OR sent<=?""", (space, now, text, now-overview.DAY))
        elif not text and old and not old["sent"]:
            with store.db(True) as db:
                db.execute("DELETE FROM wait_reminders WHERE space=? AND sent IS NULL", (space,))


def take(store, space):
    """The waiting lines for this controller, each once."""
    return "\n".join(filter(None, (behind_line(store, space), unasked_line(store, space))))


def unasked_line(store, space):
    with store.db() as db:
        row = db.execute("SELECT text FROM wait_reminders WHERE space=? AND sent IS NULL", (space,)).fetchone()
    if not row:
        return ""
    with store.db(True) as db:
        taken = db.execute("UPDATE wait_reminders SET sent=? WHERE space=? AND sent IS NULL AND text=?", (time.time(), space, row["text"])).rowcount
    return row["text"] if taken else ""


def behind_line(store, space):
    """One that the brief has overtaken is dropped."""
    with store.db() as db:
        row = db.execute("SELECT at,text FROM brief_reminders WHERE space=? AND sent IS NULL", (space,)).fetchone()
    if not row:
        return ""
    with store.db(True) as db:
        if not db.execute("UPDATE brief_reminders SET sent=? WHERE space=? AND sent IS NULL AND at=?", (time.time(), space, row["at"])).rowcount:
            return ""
        renewed = db.execute("SELECT 1 FROM briefs WHERE space=? AND checked>?", (space, row["at"])).fetchone()
    return "" if renewed else row["text"]


# ---- after a shortened context

SHORT, LEFT, TITLE, NOTE = "context/shortened/", 8, 90, 60  # The mark of a chat, and how many rows and signs its reminder takes.
RECALL = """[HUB] Your context has just been shortened. This is from the Hub's records. It is no order, approves nothing and needs no answer. Go on where you were, and repeat nothing that runs or is done.
Your duty: talk with the owner, plan, give each longer task to one named helper, settle conflicts, accept the results. The owner's order comes first. Your instructions, limits and holds stand as they were."""


def shortened(db, space, ref):
    """This conversation (`ref`: health.reference) has just lost its details. Its controller hears of them once, in a turn that runs anyway."""
    if (row := TARGETS.get(space)) and row.kind == "controller":
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (SHORT+space, time.time(), dump(ref)))


def recall(store, space, ref):
    """The reminder after a shortened context, once and only for the conversation that it belongs to."""
    with store.db() as db:
        if not db.execute("SELECT 1 FROM cache WHERE name=?", (SHORT+space,)).fetchone():
            return ""
    with store.db(True) as db:
        row = db.execute("SELECT value FROM cache WHERE name=?", (SHORT+space,)).fetchone()
        db.execute("DELETE FROM cache WHERE name=?", (SHORT+space,))
    try:
        return reminder(store, space) if row and json.loads(row[0]) == ref else ""
    except Exception as exc:  # Whatever is wrong with the records, the session goes on.
        print("no reminder:", type(exc).__name__, file=sys.stderr, flush=True)
        return ""


OPEN = "Open tasks, newest first (in progress if nothing else is said):"


def cut(text, size):
    """One line of somebody's words. A sign shows that they go on."""
    return (short := " ".join(text.split()))[:size]+("…" if len(short) > size else "")


def task_lines(found, space):
    """The open tasks with who and step, the newest first, and how many more there are."""
    rows = found.get("open") or found.get("running") or []
    if "open" in found:
        rows = sorted(rows, key=lambda t: (todos.OPEN.index(t["code"]), -(t.get("seen") or t["at"])))
    else:
        rows = [t for t in rows if "from" in t] or rows  # On a project's own board those of the owner come first.
    lines = []
    for t in rows[:LEFT]:
        state = todos.SAID[t["code"]] if "code" in t else KINDS[t["group"]].lower()
        state = "" if state == "in progress" else state  # The line above the list says so.
        who = "you" if t["owner"] == "host" else t["owner"]
        lines.append(" · ".join(filter(None, (f"- {t['id']} {cut(t['title'], TITLE)}", who, state, t.get("step") or t.get("note") and cut(t["note"], NOTE)))))
    more = max(found.get("total" if "open" in found else "left") or 0, len(rows))-len(lines)
    return lines, (f"{more} more. " if more > 0 else "")+(
        "" if rows else "The task list could not be read. " if "problem" in found else "None are listed. ")+f"All of them: `{HUB} todo list`."


def waiting_line(asked_, size):
    """What waits for the owner. The number is what `ask --explain` wants."""
    return "; ".join(f"{'#'+str(q['id'])+' ' if q['id'] else ''}{cut(q['question'], size)}"+(f" (holds up: {cut(q['waits'], size)})" if q.get("waits") else "")
                     for q in asked_["items"])


def unsorted_line(store, space):
    with store.db() as db:
        unread = [str(row["id"]) for row in asked.unsorted(db, space)]
    more = f"{len(unread)-LEFT} older ones and " if len(unread) > LEFT else ""
    return f"Messages of the owner that are not sorted into tasks: {more}{', '.join(unread[-LEFT:])}. `{HUB} todo read ID` shows the words." if unread else ""


def reminder(store, space, now=None):
    """The duty in a few lines, the open tasks of the owner with who and step, and what waits for whom. Nothing of the chat, and no handbook."""
    now, cfg, out = now or time.time(), load_config(), [RECALL]
    rows, rest = task_lines(part(work, store, cfg, space, now, RUNNING), space)
    out += [OPEN, *rows] if rows else []
    out.append(f"{rest} The brief: `{HUB} brief {space}`.")
    if (asked_ := part(questions, store, cfg, space)).get("items"):
        out.append("Waits for the owner, do not ask again: "+waiting_line(asked_, TITLE))
    return "\n".join(filter(None, (*out, unsorted_line(store, space))))


# ---- the short form, for whoever takes over

TOP = {"state": 1, "next": 3, "decided": 5, "onward": 2}  # Lines of a section. Holds are never left out.
REST = {"state": "lines on where things stand", "next": "next steps", "decided": "decisions", "onward": "lines on where to go on"}


def short(store, cfg, space, now=None, *, told=False, away=None):
    """What a new controller needs at once: where things stand, what runs, what waits for the owner, what it could break in its first hour. Of all
    else the number and the command. `told`: its predecessor has just written what was done and what comes next, so the older lines about that stay out.
    `away`: since when somebody else led, for a conversation that goes on. It knows the goal and what was decided before."""
    now = now or time.time()
    workspace(space)
    brief, every, left = latest(store, space), f"`{HUB} brief {space} --all`", []
    news = safe(since, store, cfg, space, brief["checked"], now) if brief else {}
    out = [f"# The workspace brief of {TARGETS[space].title}, short", "", f"This brief is from {english(clock(brief['at']))}." if "problem" in news else fresh(brief, news, now)]

    def listed(name, title, rows, mark=lambda n: "- ", most=None):
        rows = list(rows)
        if len(rows) > (size := len(rows) if most is None else most):
            left.append(f"{len(rows)-size} {name}")
        out.extend(["", title, *(mark(n)+t for n, t in enumerate(rows[:size], 1))] if rows[:size] else ())

    from .storage import warnings
    listed("", "Storage:", full if isinstance(full := safe(warnings, store, now, space), list) else ())
    if brief:
        out += [] if away else [f"Goal: {brief['goal']}"]
        if told:
            left.append(f"{len(brief['state'])+len(brief['next'])} lines on the state and the next steps, older than the handover above")
        else:
            listed(REST["state"], "Where things stand:", brief["state"], most=TOP["state"])
            listed(REST["next"], "Next:", brief["next"], lambda n: f"{n}. ", TOP["next"])
    works = safe(running, store, space, now)
    if isinstance(works, dict):
        works = ["this could not be read, so look before you start anything long"]
    out += ["", "Runs now, do not start it a second time: "+("; ".join(works) or "nothing that the Hub can see")+"."]
    rows, rest = task_lines(safe(work, store, cfg, space, now, RUNNING), space)
    out += ["", OPEN, *rows, rest] if rows else ["", "Open tasks: "+rest]
    asked_, aside = safe(questions, store, cfg, space), safe(lambda: sum(q["later"] for q in asks.listing(store, space)["waiting"]))
    if isinstance(aside, dict):
        asked_, aside = {**asked_, **aside}, 0
    more = asked_.get("total", 0)-len(asked_.get("items", ()))
    if asked_.get("items") or aside or "problem" in asked_:
        said = "; ".join(filter(None, (waiting_line(asked_, 160) if asked_.get("items") else "", f"{more} more: {every}" if more > 0 else "",
                                       f"{aside} that the owner put off: `{HUB} ask {space} --list`" if aside else "",
                                       f"the questions could not be read: `{HUB} ask {space} --list`" if "problem" in asked_ else "")))
        out += ["", f"Waits for the owner, do not ask again and assume no yes: {said}"]
    unread = safe(unsorted_line, store, space)
    out += ["", unread if isinstance(unread, str) else f"Which messages of the owner are not sorted into tasks could not be read: `{HUB} todo list`"] if unread else []
    # From here on what a new controller could break without knowing it.
    listed("holds", "Do not touch, and risks:", brief and brief["holds"] or ["Nothing is written. That is no proof that there is no risk: check the project's rules before you act."])
    from .rules import project_list
    with store.db() as db:
        rows = safe(project_list, db, space)
    listed("rules of the owner for this project", "Rules of the owner for this project:", [f"They could not be read: {every}"] if isinstance(rows, dict) else
           [f"#{r['id']} {cut(r['body'], 200)}" for r in sorted(rows, key=lambda r: -r["id"])], most=TOP["decided"])
    rows = safe(answers, store, space, -1)
    given = [f"They could not be read: `{HUB} ask {space} --list`"] if isinstance(rows, dict) else [f"{time.strftime('%Y-%m-%d', time.localtime(a['at']))}  #{a['id']} {cut(a['question'], TITLE)} Answer: {cut(a['answer'], 200)}" for a in unwritten(brief, rows)]
    listed("answers to questions", "The owner answered since the brief:" if brief else "The owner's latest answers:", given, most=TOP["decided"])
    if brief:
        rows = sorted(brief["decided"], key=lambda d: d["date"], reverse=True)
        most = min(max(2, TOP["decided"]-len(given)), sum(not away or d["date"] >= time.strftime("%Y-%m-%d", time.localtime(away)) for d in rows))
        listed(REST["decided"], "The owner decided, newest first:", [f"{d['date']}  {d['text']}" for d in rows], most=most)
        listed(REST["onward"], "To go on:", brief["onward"], most=0 if away else TOP["onward"])
    if plan := safe(places, store, space):
        out += ["", f"Helper places that the owner has set: {plan['total']} at once. `{HUB} staff {space}`" if "total" in plan else f"Helper places: `{HUB} staff {space}`"]
    out += ["", f"Only counted here: {', '.join(left)}. {every} has them all, with reports, versions and quota." if left else f"{every} adds reports, versions and quota."]
    return "\n".join(out)+"\n"
