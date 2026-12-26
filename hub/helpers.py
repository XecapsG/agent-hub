"""Helpers that a controller has opened inside its own session: a title, since when, the last sign, finished or not.

Claude Code reports them to the seat (controller/hook.py and controller/desk.py). What they were told and what they answered
is never stored. The last sign is the time at which Claude Code last wrote their transcript. Its content is not read.
Of the small file beside it only the model and the effort are taken.
"""
import json
import re
import time

from .names import room
from .plugins import spoken
from .store import require
from .work import plain

DAY, MANY = 86400, 40
IDENT, CHINESE = re.compile(r"[A-Za-z0-9_-]{1,64}"), re.compile("[\u4e00-\u9fff]")
ENGINE = {"model": re.compile(r"[a-z][a-z0-9.\[\]-]{0,59}"), "effort": re.compile("low|medium|high|xhigh|max")}


def folder(seat):
    """Where Claude Code keeps the transcripts of this session's helpers, or None without a pinned session."""
    from controller import desk, seat as seats
    try:
        return desk.folder(seats.root(seat))/seats.pin(seat).read_text().strip()/"subagents"
    except (OSError, KeyError):
        return None


def touched(place, ident):
    try:
        return (place/f"agent-{ident}.jsonl").stat().st_mtime if place and IDENT.fullmatch(ident) else None
    except OSError:
        return None


def engine(place, ident):
    """Model and effort of a helper, as far as Claude Code names them. Nothing else of that file is kept."""
    try:
        path = place/f"agent-{ident}.meta.json"
        data = json.loads(path.read_bytes()) if IDENT.fullmatch(ident) and path.stat().st_size < 65536 else {}
        return {k: data[k] for k, form in ENGINE.items() if isinstance(data.get(k), str) and form.fullmatch(data[k])}
    except (OSError, TypeError, ValueError, AttributeError):
        return {}


def rows(store, seat, now, running=False):
    with store.db() as db:
        # A stop between the live and past queries must not list the same helper twice.
        if not running and not db.in_transaction:
            db.execute("BEGIN")
        live = db.execute("SELECT * FROM helpers WHERE seat=? AND ended IS NULL ORDER BY started DESC, ident LIMIT ?", (seat, -1 if running else MANY)).fetchall()
        if running:
            return live, len(live), len(live)
        left = MANY-len(live)
        recent = "FROM helpers WHERE seat=? AND ended>? AND ended<=?"
        bounds = seat, now-DAY, now+30
        past = db.execute(f"SELECT * {recent} ORDER BY ended DESC, ident LIMIT ?", (*bounds, left)).fetchall() if left else []
        up = len(live) if len(live) < MANY else db.execute("SELECT count(*) FROM helpers WHERE seat=? AND ended IS NULL", (seat,)).fetchone()[0]
        gone = len(past) if len(past) < left else db.execute(f"SELECT count(*) {recent}", bounds).fetchone()[0]
        return live+past, up, up+gone


def readable(title, language):
    return bool(CHINESE.search(title)) if "Chinese" in language else bool(title.strip())


def view(store, seat, now=None, running=False):
    """Who helps now, and who finished in the last day.

    An owner who reads Chinese is not shown a description in another language: `bin/hub todo name` gives a Chinese name.
    A task of the host's own list belongs to the helper whose name it carries, letter for letter."""
    now = now or time.time()
    listed, up, total = rows(store, seat, now, running)
    if not listed:
        return {"running": up, "total": total, "rows": []}
    place, language, given = folder(seat), spoken(store), {}
    if seat == "host" and not running:
        with store.db() as db:
            for r in db.execute("SELECT id,title,who FROM todos WHERE state='doing' AND who<>'' ORDER BY id"):
                given.setdefault(r["who"], []).append({"id": f"T{r['id']}", "title": r["title"]})
    found = []
    for row in listed:
        live = row["ended"] is None
        sign = touched(place, row["ident"]) if live else None
        title = row["name"] or plain(row["title"], room(60), strip_id=seat == "host")
        title = title if readable(title, language) else ""
        found.append({"title": title, "since": row["started"], "sign": sign, "ended": row["ended"],
                      "tasks": given.get(title, []) if live else [], **(engine(place, row["ident"]) if live and not running else {})})
    return {"running": up, "total": total, "rows": found}


def name(store, start, text):
    """The host controller names a helper: its id from Claude Code, or a beginning that only one has.

    One that no hook has reported yet is entered here. The next end of a turn corrects whether it still runs."""
    require(isinstance(start, str) and len(start) >= 6 and IDENT.fullmatch(start), "Give at least the first 6 characters of the agent’s id.")
    require(readable(text, spoken(store)), f"Write a name in {spoken(store)}, so that the owner can read it.")
    place = folder("host")
    with store.db(True) as db:
        found = {r["ident"] for r in db.execute("SELECT ident FROM helpers WHERE seat='host' AND substr(ident,1,?)=?", (len(start), start))}
        found |= {f.stem.removeprefix("agent-") for f in place.glob(f"agent-{start}*.jsonl")} if place else set()
        require(len(found) == 1, "Several agents have an id that begins like this. Give more of it." if found else "There is no agent with this id.")
        ident = found.pop()
        try:
            # Written when a helper is started or asked again.
            began = (place/f"agent-{ident}.meta.json").stat().st_mtime
        except (OSError, TypeError):
            began = time.time()
        db.execute("INSERT OR IGNORE INTO helpers(seat,ident,kind,title,started) VALUES('host',?,'','',?)", (ident, began))
        db.execute("UPDATE helpers SET name=? WHERE seat='host' AND ident=?", (text, ident))
    return {"id": ident, "name": text}
