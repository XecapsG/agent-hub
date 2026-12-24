"""The morning report: one report a day at a fixed time, asked for by the owner on 2026-12-23.

Half an hour before, each controller whose project moved is asked for its own lines (`bin/hub morning`). At the hour the Hub puts them together
with what it knows itself, so the report also comes when nobody answers. Lines that come later are added to it. `--owe` keeps a result that the
owner was promised, such as that of a trial, in every morning report until `--paid` closes it.

`morning` in config/hub.json switches it on: {"at": "08:00", "zone": "America/Los_Angeles"}. Without a zone it is the
clock of this computer, and also where the system has no list of zones, as on Windows.
"""
from datetime import datetime, timedelta
import json
import time

from . import machine, overview, usage
from .deliveries import fingerprint
from .names import LANGUAGE, SETTINGS
from .store import dump, require
from .targets import HUB, TARGETS, workspace, workspaces

PARTS = {"done": "Finished and checked", "tried": "Tried, and what came out", "stuck": "Stuck or late, and why", "today": "Today", "waits": "Waits for you"}
LINE, MANY = 240, 8
BEFORE, LATE, DAY = 1800, 6*3600, 86400


def local(at):
    """A time as the owner's clock shows it. Without a zone the date carries none, and Python counts with the clock of this computer."""
    return datetime.fromtimestamp(at, machine.zone(SETTINGS["morning"].get("zone")))


def hour(now, back=0):
    """The time of the report on the day of `now` in the owner's zone, and the name of that day."""
    here = local(now)
    at = datetime.strptime(SETTINGS["morning"]["at"], "%H:%M")
    due = here.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)-timedelta(days=back)
    return due.timestamp(), due.date().isoformat()


def coming(now):
    """The day whose report is the next one, or the one just published: lines given until noon still belong to it."""
    due, day = hour(now)
    return day if now < due+LATE else hour(now, -1)[1]


def lines(given):
    found = {}
    for part, rows in given.items():
        require(part in PARTS and len(rows) <= MANY, f"At most {MANY} lines in each part.")
        rows = [r.strip() for r in rows]
        require(all(r and len(r) <= LINE and r.isprintable() for r in rows), f"One sentence in a line, at most {LINE} characters.")
        if rows:
            found[part] = rows
    require(found, "Write at least one line.")
    return found


def write(store, cfg, actor, space, given, now=None):
    """A controller's own lines. The parts that it names replace the older ones."""
    workspace(space)
    now, given = now or time.time(), lines(given)
    day = coming(now)
    with store.db(True) as db:
        old = db.execute("SELECT lines FROM mornings WHERE day=? AND space=?", (day, space)).fetchone()
        kept = {**(json.loads(old["lines"]) if old else {}), **given}
        db.execute("INSERT OR REPLACE INTO mornings(day,space,lines,at,actor) VALUES(?,?,?,?,?)", (day, space, dump(kept), now, actor))
        row = db.execute("SELECT report FROM morning_days WHERE day=? AND report IS NOT NULL", (day,)).fetchone()
    if row:
        fresh = text(store, cfg, day, now)
        with store.db(True) as db:
            db.execute("UPDATE reports SET summary=? WHERE id=?", (fresh, row["report"]))
    return {"day": day, "space": space, "parts": list(kept), "published": bool(row)}


def owe(store, space, title, ask=None, now=None):
    workspace(space)
    require(title.strip() and len(title) <= LINE and title.isprintable(), f"One sentence in a line, at most {LINE} characters.")
    with store.db(True) as db:
        require(ask is None or db.execute("SELECT 1 FROM asks WHERE id=?", (ask,)).fetchone(), "There is no such question.")
        return {"owed": db.execute("INSERT INTO owed(space,title,ask,at) VALUES(?,?,?,?)", (space, title.strip(), ask, now or time.time())).lastrowid}


def paid(store, number, now=None):
    with store.db(True) as db:
        done = db.execute("UPDATE owed SET closed=? WHERE id=? AND closed IS NULL", (now or time.time(), number)).rowcount
    require(done, "There is no such entry, or it is closed already.")
    return {"paid": number}


def owed(store, space=None):
    """What is still open, with the time of the owner's yes."""
    with store.db() as db:
        return [dict(r) for r in db.execute("SELECT id,space,title,ask,coalesce((SELECT decided FROM asks WHERE asks.id=ask),at) AS at FROM owed "
                                           "WHERE closed IS NULL AND (? IS NULL OR space=?) ORDER BY id", (space, space))]


def told(store, since):
    """Titles of the reports since then, by project."""
    with store.db() as db:
        rows = db.execute("SELECT id,space,title FROM reports WHERE at>? AND id NOT IN (SELECT report FROM morning_days WHERE report IS NOT NULL) "
                          "ORDER BY id", (since,)).fetchall()
    found = {}
    for row in rows:
        found.setdefault(row["space"], []).append(f"{row['title']} (report {row['id']})")
    return found


def asked(store):
    """The questions that wait for the owner, by project."""
    from .asks import WAITING, workspace as home
    with store.db() as db:
        rows = db.execute(f"SELECT id,seat,question FROM asks WHERE board IS NULL AND {WAITING} ORDER BY id").fetchall()
    found = {}
    for row in rows:
        found.setdefault(home(row["seat"]), []).append(f"#{row['id']} {row['question']}")
    return found


def clock(at):
    here = local(at)
    return f"{here:%b} {here.day}, {here:%H:%M}"


def quota(store, now):
    found = []
    for name, row in usage.quota(store, now).items():
        if row.get("reset") and row["reset"] <= now:
            found.append(f"{name.capitalize()}: a new week began on {clock(row['reset'])}, no reading since")
        elif "left" in row:
            found.append(f"{name.capitalize()} {row['left']:g} % left"+(f", renews {clock(row['reset'])}" if row["reset"] else "")+(" (old reading)" if row["old"] else ""))
        elif row.get("balance"):
            money = row["balance"]
            found.append("DeepSeek "+" + ".join(m["sign"]+format(m["total"], ".2f") for m in (money, *money.get("others", ())))+" left")
    return found


def bullets(name, rows):
    more = [f"and {len(rows)-MANY} more"] if len(rows) > MANY+1 else []
    return ["", f"**{name}**", *("- "+r for r in [*(rows[-MANY:] if more else rows), *more])] if rows else []


def text(store, cfg, day, now):
    with store.db() as db:
        own = {r["space"]: json.loads(r["lines"]) for r in db.execute("SELECT space,lines FROM mornings WHERE day=?", (day,))}
    news, open_ = told(store, now-DAY), asked(store)
    parts, silent = [], []
    for row in overview.summary(store, cfg, now)["spaces"]:
        space, name = row["space"], TARGETS[row["space"]].title
        given = own.get(space, {})
        facts = {"done": [t["title"] for t in row.get("finished", ())], "stuck": [t["title"] for t in row.get("stops", ())]}
        body = []
        for part, title in PARTS.items():
            rows = [*given.get(part, ()), *(open_.get(space, []) if part == "waits" else [])] if given or part == "waits" else facts.get(part, [])
            body += bullets(title, rows)
        body += bullets("Reports of the last day", news.get(space, []))
        if row.get("problem"):  # Silence would read as "nothing new".
            body = ["", "Its board could not be read, so finished and stuck work is missing here.", *body]
        if not body:
            silent.append(name)
            continue
        if not given and not row.get("problem"):
            body = ["", "The controller gave no lines. This is what its board says.", *body]
        parts.append("\n".join([f"## {name}", *body]))
    late = [f"{r['title']} (promised {clock(r['at'])}{', question '+str(r['ask']) if r['ask'] else ''})" for r in owed(store)]
    head = bullets("Results you were promised and do not have yet", late)+bullets("Quota", quota(store, now))
    return "\n".join(["\n".join(head).strip(), "", *("\n\n".join(parts).split("\n")), *(["", "Nothing new: "+", ".join(silent)+"."] if silent else [])]).strip()


def request(store, space, due, now):
    rows = [f"{r['title']} (since {clock(r['at'])})" for r in owed(store, space)]
    return ("[HUB]" if space == "host" else "[HOST CONTROLLER] [HUB]")+(
        f" Morning report. This comes from the Hub's program, not from the owner, and approves nothing.\nThe owner reads it at {clock(due)} their time. "
        f"Give the lines for {TARGETS[space].title} before that: `{HUB} morning {space} --done \"...\" --tried \"...\" --stuck \"...\" --today \"...\"`. "
        f"Each option can be repeated, one sentence each, at most {LINE} characters, plain {LANGUAGE}, for somebody who has not followed the work.\n"
        "done: finished and checked since the last morning report, with the evidence. tried: every trial or review and what came out, with numbers for time, "
        "cost and quality, also when it failed. stuck: what is late and why. today: what comes next. Open questions to the owner are added by the Hub.\n"
        +("Still owed to the owner: "+"; ".join(rows)+f". Say what came out, or when it will. `{HUB} morning --paid ID` closes one ({', '.join(str(r['id']) for r in owed(store, space))}).\n" if rows else "")
        +"Write from what you know. Start no new work and no helper for this, and answer in the chat with one short sentence at most.")


def moved(row, news):
    """Whether it is worth waking the controller. Every question to it costs quota."""
    counts = row.get("counts", {})
    return bool(row["space"] == "host" or row.get("problem") or row.get("today") or counts.get("working") or counts.get("quiet") or row["questions"] or news.get(row["space"]))


def step(store, cfg, now=None):
    """Runs every minute."""
    if not SETTINGS["morning"]:
        return
    from controller import seat
    now = now or time.time()
    due, day = hour(now)
    if not due-BEFORE <= now < due+LATE:
        return
    with store.db() as db:
        row = db.execute("SELECT asked,report FROM morning_days WHERE day=?", (day,)).fetchone()
    if now < due and not row:
        news = told(store, now-DAY)
        spaces = [r["space"] for r in overview.summary(store, cfg, now)["spaces"] if r["space"] in workspaces() and moved(r, news) and seat.alive(r["space"])]
        words = [(s, request(store, s, due, now)) for s in spaces]
        with store.db(True) as db:
            db.execute("INSERT INTO morning_days(day,asked) VALUES(?,?)", (day, now))
            for space, said in words:
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES(?,'owner',?,?,1,'hub')", (space, said, now))
    elif now >= due and not (row and row["report"]):
        date = datetime.fromisoformat(day)
        whole, title = text(store, cfg, day, now), f"Morning report, {date:%B} {date.day}"
        with store.db(True) as db:
            number = db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES('host',?,?,'[]','','[]',?,'hub',?)",
                                (title, whole, now, fingerprint(["morning", day]))).lastrowid
            db.execute("INSERT INTO morning_days(day,report) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET report=excluded.report", (day, number))


def run(store, cfg, actor, args):
    given = {part: getattr(args, part) for part in PARTS if getattr(args, part)}
    require(bool(given)+bool(args.owe)+(args.paid is not None)+args.show == 1, "Give one of these: your lines, --owe, --paid or --show.")
    require(args.paid is not None or args.show or args.space, "Name the workspace.")
    require(bool(SETTINGS["morning"]) or not given, "config/hub.json has no `morning`, so there is no morning report.")
    if args.show:
        now = time.time()
        return {"day": coming(now), "text": text(store, cfg, coming(now), now), "owed": owed(store)}
    if args.paid is not None:
        return paid(store, args.paid)
    return owe(store, args.space, args.owe, args.ask) if args.owe else write(store, cfg, actor, args.space, given)
