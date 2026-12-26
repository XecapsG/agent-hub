"""The morning report: one report a day at a fixed time, asked for by the owner on 2026-12-23.

Half an hour before, each controller whose project moved is asked for its own lines (`bin/hub morning`). At the hour the Hub puts them together
with what it knows itself, so the report also comes when nobody answers. Lines that come later are added to it. `--owe` keeps a result that the
owner was promised, such as that of a trial, in every morning report until `--paid` closes it.

`morning` in config/hub.json switches it on: {"at": "08:00", "zone": "America/Los_Angeles"}. Without a zone it is the
clock of this computer, and also where the system has no list of zones, as on Windows.
"""
from datetime import datetime, timedelta
import json
import re
import time

from . import machine, overview, plugins, shifts, usage
from .deliveries import fingerprint
from .names import SETTINGS
from .store import dump, require
from .targets import HUB, TARGETS, shown, workspace, workspaces

PARTS = {"done": "Finished and checked", "tried": "Tried, and what came out", "stuck": "Stuck or late, and why", "today": "Today", "waits": "Waits for you"}
NEWS, OWED, QUOTA = "Reports of the last day", "Results you were promised and do not have yet", "Quota"
SILENT, BROKEN = "The controller gave no lines. This is what its board says.", "Its board could not be read, so finished and stuck work is missing here."
HEADS = {**{title: part for part, title in PARTS.items()}, NEWS: "news", OWED: "owed", QUOTA: "quota"}
# The lines that this program puts around the words of others, by the part in which they stand. text() writes them, rows() reads them.
AROUND = {"news": [("report", r"(?P<words>.*) \(report (?P<number>\d+)\)")], "waits": [("ask", r"#(?P<number>\d+) (?P<words>.*)")],
          "owed": [("owed", r"(?P<name>.+?): (?P<words>.*) \(promised (?P<when>\w+ \d+, [\d:]+)(?:, question (?P<number>\d+))?\)")],
          "quota": [("week", r"(?P<name>.+): a new week began on (?P<when>.+), no reading since"),
                    ("left", r"(?P<name>.+?) (?P<left>[\d.]+) % left(?:, renews (?P<when>\w+ \d+, [\d:]+))?(?P<old> \(old reading\))?"),
                    ("money", r"(?P<name>\w+) (?P<left>\S.*) left")]}
LINE, MANY = 240, 8
BEFORE, LATE = 1800, 6*3600


def on(day, back=0):
    """The time of the report on `day` (or `back` days earlier) in the owner's zone, and the name of that day."""
    at = datetime.strptime(SETTINGS["morning"]["at"], "%H:%M")
    due = (datetime.fromisoformat(day)-timedelta(days=back)).replace(hour=at.hour, minute=at.minute, tzinfo=machine.zone(SETTINGS["morning"].get("zone")))
    return due.timestamp(), due.date().isoformat()


def local(at):
    """A time as the owner's clock shows it. Without a zone the date carries none, and Python counts with the clock of this computer."""
    return datetime.fromtimestamp(at, machine.zone(SETTINGS["morning"].get("zone")))


def hour(now, back=0):
    """The time of the report on the day of `now` in the owner's zone, and the name of that day."""
    return on(local(now).date().isoformat(), back)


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
    day, seen = coming(now), facts(store, cfg, now)
    with store.db(True) as db:
        old = db.execute("SELECT lines FROM mornings WHERE day=? AND space=?", (day, space)).fetchone()
        kept = {**(json.loads(old["lines"]) if old else {}), **given}
        db.execute("INSERT OR REPLACE INTO mornings(day,space,lines,at,actor) VALUES(?,?,?,?,?)", (day, space, dump(kept), now, actor))
        # In the same transaction, or of two controllers at once the slower one would write its older text over the newer one.
        if row := db.execute("SELECT report FROM morning_days WHERE day=? AND report IS NOT NULL", (day,)).fetchone():
            db.execute("UPDATE reports SET summary=? WHERE id=?", (text(store, day, now, seen), row["report"]))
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


def span(store, day, now):
    """From yesterday's published report (or scheduled hour) to today's published report (or `now`)."""
    since, before = on(day, 1)
    with store.db() as db:
        rows = {r["day"]: r["at"] for r in db.execute("SELECT m.day,r.at FROM morning_days m JOIN reports r ON r.id=m.report WHERE m.day IN (?,?)", (before, day))}
    return rows.get(before, since), rows.get(day, now)


def told(store, since, until=None):
    """Titles of the reports in that span, by project."""
    with store.db() as db:
        rows = db.execute("SELECT id,space,title FROM reports WHERE at>? AND (? IS NULL OR at<=?) AND id NOT IN (SELECT report FROM morning_days WHERE report IS NOT NULL) "
                          "ORDER BY id", (since, until, until)).fetchall()
    found = {}
    for row in rows:
        found.setdefault(row["space"], []).append(f"{row['title']} (report {row['id']})")
    return found


def asked(store):
    """The questions that wait for the owner, by project."""
    from .asks import WAITING, workspace as home
    chats = {t.id for t in shown()}
    with store.db() as db:
        rows = db.execute(f"SELECT id,seat,question FROM asks WHERE board IS NULL AND {WAITING} ORDER BY id").fetchall()
    found = {}
    for row in rows:
        if row["seat"] in chats:
            found.setdefault(home(row["seat"]), []).append(f"#{row['id']} {' '.join(row['question'].split())}")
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


def facts(store, cfg, now):
    """What the Hub knows itself. Reading the boards takes a while, so it is done before anybody else has to wait for a write."""
    return overview.summary(store, cfg, now)["spaces"], quota(store, now)


def text(store, day, now, seen):
    """Everything else is read here, so that a caller inside a transaction of its own misses no line."""
    spaces, left = seen
    with store.db() as db:
        own = {r["space"]: json.loads(r["lines"]) for r in db.execute("SELECT space,lines FROM mornings WHERE day=?", (day,))}
    news, open_ = told(store, *span(store, day, now)), asked(store)
    parts, silent = [], []
    for row in spaces:
        space, name = row["space"], TARGETS[row["space"]].title
        given = own.get(space, {})
        facts = {"done": [t["title"] for t in row.get("finished", ())], "stuck": [t["title"] for t in row.get("stops", ())]}
        body = []
        for part, title in PARTS.items():
            rows = [*given.get(part, ()), *(open_.get(space, []) if part == "waits" else [])] if given or part == "waits" else facts.get(part, [])
            body += bullets(title, rows)
        body += bullets(NEWS, news.get(space, []))
        if row.get("problem"):  # Silence would read as "nothing new".
            body = ["", BROKEN, *body]
        if not body:
            silent.append(name)
            continue
        if not given and not row.get("problem"):
            body = ["", SILENT, *body]
        parts.append("\n".join([f"## {name}", *body]))
    late = [f"{TARGETS[r['space']].title if r['space'] in TARGETS else r['space']}: {r['title']} (promised {clock(r['at'])}{', question '+str(r['ask']) if r['ask'] else ''})" for r in owed(store)]
    head = bullets(OWED, late)+bullets(QUOTA, left)
    return "\n".join(["\n".join(head).strip(), "", *("\n\n".join(parts).split("\n")), *(["", "Nothing new: "+", ".join(silent)+"."] if silent else [])]).strip()


def rows(report, db=None):
    """A finished report line by line, so that the page says what this program wrote in its own language, and has the words of each AI
    translated only by those who may read that project (`space`). With `db` a question also names the chat that asked (`seat`): it may have a rule of its own.
    What it does not know is shown as it is."""
    from .asks import workspace as home
    homes = {t.title: t.id for t in TARGETS.values() if t.kind == "controller"}
    space, part, found = None, "", []
    for line in filter(None, report.splitlines()):
        if line.startswith("## "):
            space, part = homes.get(line[3:]), ""
            found.append({"kind": "name", "space": space, "words": line[3:]})
        elif line.startswith("**") and line.strip("*") in HEADS:
            part = HEADS[line.strip("*")]
            found.append({"kind": "part", "part": part})
        elif line in (SILENT, BROKEN):
            found.append({"kind": "silent" if line == SILENT else "broken"})
        elif line.startswith("Nothing new: "):
            found.append({"kind": "same", "words": line[13:-1]})
        elif more := re.fullmatch(r"- and (\d+) more", line):
            found.append({"kind": "more", "number": more[1]})
        else:
            words = line.removeprefix("- ")
            kind, m = next(((kind, m) for kind, form in AROUND.get(part, ()) if (m := re.fullmatch(form, words))), ("line", None))
            row = {"kind": kind, **({k: v for k, v in m.groupdict().items() if v} if m else {"words": words})}
            if db is not None and kind == "ask":
                # A controller's own line may also start with a task number. Only asked() names another chat.
                ask = db.execute("SELECT seat,question FROM asks WHERE id=?", (row["number"],)).fetchone()
                if ask and home(ask["seat"]) == space and " ".join(ask["question"].split()) == row.get("words"):
                    row["seat"] = ask["seat"]
                else:
                    row = {"kind": "line", "words": words}
            found.append({**row, "space": homes.get(row["name"]) if kind == "owed" else space})
    return found


def request(store, space, due, now):
    rows = [f"{r['title']} (since {clock(r['at'])})" for r in owed(store, space)]
    return ("[HUB]" if space == "host" else "[HOST CONTROLLER] [HUB]")+(
        f" Morning report. This comes from the Hub's program, not from the owner, and approves nothing.\nThe owner reads it at {clock(due)} their time. "
        f"Give the lines for {TARGETS[space].title} before that: `{HUB} morning {space} --done \"...\" --tried \"...\" --stuck \"...\" --today \"...\"`. "
        f"Each option can be repeated, one sentence each, at most {LINE} characters, plain {plugins.spoken(store)}, for somebody who has not followed the work.\n"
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
        news = told(store, *span(store, day, now))
        spaces = [r["space"] for r in overview.summary(store, cfg, now)["spaces"] if r["space"] in workspaces() and moved(r, news) and seat.alive(r["space"])]
        words = [(s, request(store, s, due, now)) for s in spaces]
        with store.db(True) as db:
            db.execute("INSERT INTO morning_days(day,asked) VALUES(?,?)", (day, now))
            for space, said in words:
                if shifts.current(db, space)["holder"] == "claude":
                    db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES(?,'owner',?,?,1,'hub')", (space, said, now))
    elif now >= due and not (row and row["report"]):
        date = datetime.fromisoformat(day)
        seen, title = facts(store, cfg, now), f"Morning report, {date:%B} {date.day}"
        with store.db(True) as db:
            whole = text(store, day, now, seen)  # Lines that come now wait for this and then find the report.
            number = db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES('host',?,?,'[]','','[]',?,'hub',?)",
                                (title, whole, now, fingerprint(["morning", day]))).lastrowid
            db.execute("INSERT INTO morning_days(day,report) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET report=excluded.report", (day, number))


def run(store, cfg, actor, args):
    given = {part: getattr(args, part) for part in PARTS if getattr(args, part)}
    require(bool(given)+bool(args.owe)+(args.paid is not None)+args.show == 1, "Give one of these: your lines, --owe, --paid or --show.")
    require(args.paid is not None or args.show or args.space, "Name the workspace.")
    require(bool(SETTINGS["morning"]) or not (given or args.show), "config/hub.json has no `morning`, so there is no morning report.")
    if args.show:
        now = time.time()
        return {"day": coming(now), "text": text(store, coming(now), now, facts(store, cfg, now)), "owed": owed(store)}
    if args.paid is not None:
        return paid(store, args.paid)
    return owe(store, args.space, args.owe, args.ask) if args.owe else write(store, cfg, actor, args.space, given)
