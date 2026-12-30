"""How long each AI session has worked and how often its context was compacted. Times and numbers only.

Nothing here opens a conversation. The sources are:
- Claude Code's own list of running sessions, ~/.claude/sessions/<pid>.json: folder, start, busy or idle and since when.
- The seats, which count their compactions themselves (controller/desk.py, controller/hook.py).
- controller/pulse.py, a hook that another project may give to the workers it starts.
- Codex's table of threads: start, last sign, validated assignment, model and effort. Its history: times of the turns and which entries are compactions.
  That file also holds the conversations, so only the columns in NUMBERS can be read, never a text column.
A value none of them tells is None. It means unknown and is never guessed.
"""
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import time

from . import machine
from .extras import extra
from .projects import cgroup_unit
from .readonly import read_rows
from .store import Problem, require
from .system import command, read_text
from .targets import TARGETS
from .work import HANDLE

# From when to look at a session, and from when to suggest a new one with a brief. None: no limit. Hours count only
# where the compactions are unknown. How full the context is, is shown but has no limit.
LIMITS = {"unit": "share",  # `used` is a share of the context, not tokens.
          "watch": {"worked": 12*3600, "compactions": 3, "used": None},
          "fresh": {"worked": None, "compactions": 10, "used": None}}
LEVELS = ("fresh", "watch", None, "fine")
KEEP = 86400  # A session that ended stays in the answer for a day.
GAP = 90  # Seconds between two readings after which something may have been missed.
OLD = 600  # Seconds after which a busy session's reading counts as unknown.
REST = 2*3600  # Codex never says that a worker's thread is over. After this silence it is: nothing is left to hand over.
START = 60  # Seconds a new session may take until its first turn.
PASS = "health/pass"
CODEX_PASS = "health/codex-pass"
SOURCES = "source NOT LIKE '%subagent%'"  # Codex's own approval helpers.
NUMBERS = {"thread_turns": {"thread_id", "rollout_ordinal", "started_at", "completed_at", "duration_ms"},
           "thread_items": {"thread_id", "item_type", "created_at_ms"}}


def reference(provider, ident):
    """A stable name for a session that tells nobody its id."""
    return hashlib.sha256(f"session {provider} {ident}".encode()).hexdigest()[:24]


def number(value):
    return value if type(value) is int and 0 <= value < 10**12 else None


# ---- reading

def alive(pid, start):
    fields = read_text(Path("/proc")/str(pid)/"stat").rsplit(")", 1)[-1].split()
    return len(fields) > 19 and fields[0] not in ("Z", "X") and fields[19] == start


def born(folder, ident):
    """When the conversation file was made. The file is not opened."""
    path = folder/(ident+".jsonl")
    out = command(["stat", "-c", "%W", "--", str(path)], timeout=3)
    return int(out) if out and out.strip().isdigit() and int(out) > 0 else None


def running(home):
    """The Claude Code sessions that run now. None when their list cannot be read."""
    if machine.WINDOWS:
        return None  # There is no /proc start time to confirm the session.
    folder, found = home/".claude/sessions", []
    try:
        paths = [p for p in folder.iterdir() if re.fullmatch(r"[0-9]{1,10}\.json", p.name)]
    except FileNotFoundError:
        return [] if home.is_dir() else None  # Claude may never have run here.
    except OSError:
        return None
    for path in paths:
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                continue
            row = json.loads(path.read_bytes())
            item = {"session": row["sessionId"], "pid": row["pid"], "cwd": row["cwd"], "started": row["startedAt"]/1000,
                    "busy": row["status"] == "busy", "changed": row["statusUpdatedAt"]/1000, "tmux": row.get("tmux")}
            if (re.fullmatch(r"[0-9a-f-]{36}", item["session"]) and str(item["pid"]) == path.stem and
                    Path(item["cwd"]).is_absolute() and alive(item["pid"], row["procStart"])):
                found.append(item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # Just written, just ended or of a newer kind.
    return found


def place(cwd):
    """The workspace a folder belongs to: the innermost controller's folder around it."""
    from . import shifts
    path = Path(cwd)
    # A stand-in copy happens to live under the Hub. Without shift data its owner is unknown.
    if ".." in path.parts or path.is_relative_to(shifts.ACTING):
        return None
    found = [t for t in TARGETS.values() if t.kind == "controller" and path.is_relative_to(t.folder)]
    return max(found, key=lambda t: len(t.folder.parts)).id if found else None


def windows(run=command):
    out = run(["tmux", "list-windows", "-a", "-F", "#{session_name}:#{window_id} #{window_name}"], timeout=3) or ""
    return dict(line.split(" ", 1) for line in out.splitlines() if " " in line)


def worker(space, item, names):
    """What the project calls this worker: a ticket or a window. A session's own title can hold words of the talk."""
    unit = cgroup_unit(Path("/proc")/str(item["pid"])/"cgroup") or ""
    for prefix, ticket, more in extra(space).services:
        if match := re.fullmatch(f"{re.escape(prefix)}({ticket})\\.service", unit):
            return match[1]+more, match[1]+more
    where = str(item["tmux"] or "").rsplit(".", 1)[0]
    name = names.get(where, "") if where.split(":")[0] == (extra(space).window or None) else ""
    return (name, None) if HANDLE.fullmatch(name) else (None, None)


def unique(rows):
    """One entry per session, when two live processes hold the same id."""
    found = {}
    for item in rows:
        old = found.get(item["ref"])
        if old is None:
            found[item["ref"]] = item
            continue
        best = item if (bool(item.get("busy")), item.get("changed") or 0) > (bool(old.get("busy")), old.get("changed") or 0) else old
        found[item["ref"]] = {**best, "started": min(filter(None, (old.get("started"), item.get("started"))), default=None)}
    return list(found.values())


def claude(home, pins, known=()):
    """The running sessions with the place each has in the Hub. `pins` names the session of each chat, `known` the
    references whose start is on record already."""
    from . import crew
    found = running(home)
    if found is None:
        return None
    settings = crew.workers.settings()
    chats = {ident: chat for chat, ident in pins.items() if ident}
    titles, rows = windows() if any(i["tmux"] for i in found) else {}, []
    for item in found:
        chat = chats.get(item["session"])
        space = (TARGETS[chat].parent or chat) if chat else place(item["cwd"])
        if not space:
            continue
        name, task = (TARGETS[chat].title, None) if chat else worker(space, item, titles)
        ref = reference("claude", item["session"])
        process = {} if chat else settings.get((space, ref, item["pid"], item["started"]), {})
        if not (name or task):
            name, task = process.get("name"), process.get("task")
        role = TARGETS[chat].kind if chat else "reviewer" if re.search(r"(?i)review|\dR$", name or "") else "worker"
        made = None if ref in known else born(home/".claude/projects"/re.sub(r"[^A-Za-z0-9]", "-", item["cwd"]), item["session"])
        rows.append({**item, "ref": ref, "space": space, "chat": chat, "name": name or crew.packet(space, item["cwd"]) or "Claude session",
                     "role": role, "provider": "claude", "model": process.get("model"), "effort": process.get("effort"), "task": task,
                     "started": min(made or item["started"], item["started"]), "process": item["started"]})
    return unique(rows)


def history(home, idents, *, strict=False):
    """Working time and compactions of these threads, from numbers only. Empty when the file cannot be read or has changed."""
    path, marks, found = home/".codex/thread_history_1.sqlite", ",".join("?"*len(idents)), {}
    if not idents:
        return found
    try:
        turns = read_rows(path, "SELECT thread_id,min(rollout_ordinal),min(started_at),"
                          "sum(CASE WHEN completed_at IS NULL THEN 0 ELSE duration_ms END),"
                          "max(completed_at IS NOT NULL AND duration_ms IS NULL),"
                          "max(CASE WHEN completed_at IS NULL THEN started_at END),max(started_at),"
                          "max(CASE WHEN completed_at IS NULL THEN rollout_ordinal END),max(rollout_ordinal) "
                          f"FROM thread_turns WHERE thread_id IN ({marks}) GROUP BY thread_id", idents, NUMBERS)
        cuts = read_rows(path, "SELECT DISTINCT thread_id,created_at_ms FROM thread_items WHERE item_type='contextCompaction' "
                         f"AND thread_id IN ({marks})", idents, NUMBERS)
    except (OSError, sqlite3.Error):
        if strict:
            raise
        return found
    for ident, first, began, spent, missing, running, last, opened, latest in turns:
        if number(began) is not None:
            # An open turn that is not the last one was cut off long ago.
            worked = None if missing or number(spent) is None else spent/1000
            found[ident] = {"worked": worked, "since": None if first is not None and first < 10 else began,
                            "busy": running if running == last and opened == latest else None, "cuts": []}
    for ident, at in cuts:
        if ident in found and type(at) is int:
            found[ident]["cuts"].append(at/1000)
    return found


def codex_model(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,58}", value) else None


def codex_duties(db):
    """Match only recorded threads. A worker beside a controller can share its folder, never its role."""
    controllers, copies = {}, {}
    for number, seat, thread, state, began, latest in db.execute("""
            SELECT s.id,s.seat,s.thread,s.state,coalesce(s.began,s.at),
                   s.id=(SELECT max(id) FROM shifts WHERE seat=s.seat)
            FROM shifts s WHERE s.holder='codex' AND s.thread IS NOT NULL AND s.thread<>''"""):
        target = TARGETS.get(seat)
        ref = reference("codex", thread)
        if (not target or not target.ready or target.kind != "controller" or
                state not in ("on", "ending") or ref in controllers):
            # An ambiguous, closed or never-started seat cannot fall back to a host worker.
            controllers[ref] = None
            continue
        controllers[ref] = (target, began if latest else None)
        copies[f"{seat}-{number}"] = seat
    return controllers, copies


def codex(home, now, known=None, *, strict=False, duties=None):
    """Codex threads with a sign in the last day. `known` holds the last sign on record of each: no news, no second look."""
    from . import crew, shifts
    controllers, copies = duties or ({}, {})
    rows, idents = [], {}
    path = home/".codex/state_5.sqlite"
    query = "SELECT id,cwd,created_at,updated_at,model{} FROM threads WHERE archived=0 AND updated_at>? AND "+SOURCES
    try:
        try:
            found = read_rows(path, query.format(",reasoning_effort"), (now-KEEP,))
        except sqlite3.OperationalError as error:
            if "no such column: reasoning_effort" not in str(error):
                raise
            found = read_rows(path, query.format(""), (now-KEEP,))
    except (OSError, sqlite3.Error):
        return None if strict else rows
    try:
        labels = {i: (space, seat, task) for i, space, seat, task, *_ in crew.assignments(home, now)}
    except (OSError, sqlite3.Error, AttributeError):
        labels = {}  # Older versions have no name column.
    for ident, cwd, created, updated, model, *settings in found:
        ref, chat, role = reference("codex", ident), None, "worker"
        if ref in controllers:
            if not controllers[ref]:
                continue
            target, began = controllers[ref]
            space = target.id
            chat = space if began is not None else None
            role, name, task = "controller", target.title, None
        else:
            named, name, task = labels.get(ident, (None, None, None))
            if isinstance(cwd, str) and Path(cwd).is_relative_to(shifts.ACTING):
                # The copy is inside the Hub. An unregistered path there proves no project.
                parts = Path(cwd).relative_to(shifts.ACTING).parts
                if len(parts) < 2 or parts[1] != "files" or ".." in parts or parts[0] not in copies:
                    continue
                space = copies[parts[0]]
            else:
                space = place(cwd) if isinstance(cwd, str) else None
            if space and named and space != named:
                name = task = None
            space = space or named
        if space:
            if (known or {}).get(ref) != updated:
                idents[ident] = ref
            label = name or (crew.packet(space, cwd) if isinstance(cwd, str) else None)
            rows.append({"ref": ref, "space": space, "chat": chat, "name": label or "Codex session", "role": role,
                         "provider": "codex", "model": codex_model(model),
                         "effort": settings[0] if settings and settings[0] in crew.EFFORTS else None,
                         "task": task, "started": created, "changed": updated})
    counts = {idents[ident]: numbers for ident, numbers in history(home, list(idents)).items()}
    attempted = set(idents.values())
    return [{**row, "counts": counts.get(row["ref"]), "checked": row["ref"] in attempted} for row in rows]


# ---- counting

def first(item, now):
    """Values of a session seen for the first time. Work done before that is unknown unless it had just begun."""
    whole = item["process"]-item["started"] < START and (item["changed"]-item["started"] < START or now-item["started"] < START)
    return {"worked": 0, "since": None if whole else item["changed"], "busy": item["changed"] if item["busy"] else None}


def advance(row, item, last):
    """Add the turn that ended since the last reading. After a gap only what was surely seen counts."""
    if item["changed"] > item["now"]+30:
        return {}  # Keep the last valid turn open until a usable end arrives.
    if row["ended"] is None and item["changed"] == row["changed"] and item["busy"] == (row["busy"] is not None):
        return {}
    lost, worked = last is None or item["now"]-last > GAP, row["worked"]
    if row["busy"] is not None:
        until = min(last or row["busy"], item["changed"]) if lost else item["changed"]
        worked += max(0, until-row["busy"])
    # A temporarily missing process can return in the same turn. Its first part was booked at exit.
    start = max(item["changed"], row["ended"]) if row["ended"] is not None else item["changed"]
    return {"worked": worked, "busy": start if item["busy"] else None, "ended": None,
            "since": row["since"] or (item["changed"] if lost else None)}


def store(db, ref, values):
    db.execute(f"UPDATE session_health SET {','.join(k+'=?' for k in values)} WHERE ref=?", (*values.values(), ref))


def record(hub, seen, threads, now):
    """Bring the table up to date with one reading. `seen` is None when Claude Code's list could not be read."""
    seen, threads = (None if rows is None else unique(rows) for rows in (seen, threads))
    if seen and threads:
        # During handover an old Claude process can still have a pin for the same chat.
        occupied = {t["chat"] for t in threads if t["chat"]}
        seen = [t for t in seen if t["chat"] not in occupied]
    items = [*(seen or ()), *(threads or ())]
    with hub.db(True) as db:
        known = {r["ref"]: dict(r) for r in db.execute("SELECT * FROM session_health WHERE ended IS NULL")}
        refs = [item["ref"] for item in items if item["ref"] not in known]
        for i in range(0, len(refs), 500):
            chunk = refs[i:i+500]
            known.update({r["ref"]: dict(r) for r in db.execute(f"SELECT * FROM session_health WHERE ref IN ({','.join('?'*len(chunk))})", chunk)})
        mark = db.execute("SELECT at FROM cache WHERE name=?", (PASS,)).fetchone()
        last = mark["at"] if mark else None
        for item in items:
            row = known.get(item["ref"])
            if row is None:
                db.execute("INSERT INTO session_health(ref,space,name,role,provider) VALUES(?,?,?,?,?)",
                           [item[k] for k in ("ref", "space", "name", "role", "provider")])
            if item["provider"] == "codex":
                counts = item.get("counts")
                values = {} if not counts else {k: counts[k] for k in ("worked", "since", "busy")}
                values["ended"] = None
                if counts:
                    db.executemany("INSERT OR IGNORE INTO session_compactions(ref,at) VALUES(?,?)", [(item["ref"], t) for t in counts["cuts"]])
                    values["compactions"] = len(counts["cuts"])
                elif item.get("checked"):
                    # Do not advance an old open turn across a failed history read. Retry next pass.
                    values.update(worked=None, since=None, busy=None, compactions=None)
            elif row is None or row["changed"] is None:
                values = first(item, now)
            else:
                values = advance(row, {**item, "now": now}, last)
            values.update({k: item[k] for k in ("space", "chat", "name", "role", "model", "task", "changed")})
            if item["provider"] == "codex" and row and row["role"] == "controller" and not item["chat"]:
                # A renewal can replace the thread in the same shift. Its former controller was never a worker.
                values.update(space=row["space"], role="controller", name=row["name"], task=None)
            if "effort" in item:
                values["effort"] = item.get("effort")
            values["started"] = min(filter(None, (item["started"], row and row["started"])), default=None)
            new = {k: v for k, v in values.items() if row is None or row[k] != v}
            # Only the seat's own process knows its model. Do not wipe it.
            if new.get("model", 0) is None:
                del new["model"]
            if new:
                store(db, item["ref"], new)
        if threads is not None:
            # An archived thread leaves the list. Count an open turn only up to its last sign.
            listed = {item["ref"] for item in threads}
            for ref, row in known.items():
                if row["provider"] == "codex" and row["ended"] is None and row["changed"] is not None and ref not in listed:
                    worked = row["worked"]
                    if worked is not None and row["busy"] is not None:
                        worked += max(0, row["changed"]-row["busy"])
                    store(db, ref, {"ended": row["changed"], "busy": None, "worked": worked})
        # A failed Claude list must neither freeze Codex nor advance Claude's clock.
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (CODEX_PASS, now, json.dumps(threads is not None)))
        if seen is None:
            return
        here, chats = {item["ref"] for item in seen}, {item["chat"]: item["ref"] for item in seen if item["chat"]}
        for chat, ref in chats.items():
            db.execute("UPDATE session_health SET chat=NULL WHERE chat=? AND ref!=?", (chat, ref))  # Another session answers in that chat now.
        for ref, row in known.items():
            if row["provider"] == "claude" and row["ended"] is None and row["changed"] is not None and ref not in here:
                end = min(last or now, now)  # The clock may have moved back since the last poll.
                store(db, ref, {"ended": end, "busy": None,
                                "worked": row["worked"]+(max(0, end-row["busy"]) if row["busy"] is not None else 0)})
        # Keep the previous format for older readers.
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (PASS, now, json.dumps(threads is not None)))


def read(hub, home=None, now=None):
    """One reading in the background, about every 20 seconds."""
    from controller import seat
    pins = {}
    for chat in TARGETS:
        try:
            pins[chat] = seat.pin(chat).read_text().strip()
        except (OSError, ValueError):
            continue
    home, now = home or Path.home(), now or time.time()
    with hub.db() as db:
        duties = codex_duties(db)
        # Codex may write its history a moment after the last sign, so a thread counts as settled only later.
        known = {r["ref"]: r["changed"] if r["worked"] is not None and r["busy"] is None and r["changed"] < now-2*GAP else None
                 for r in db.execute("SELECT ref,changed,worked,busy FROM session_health WHERE ended IS NULL AND changed IS NOT NULL")}
    record(hub, claude(home, pins, known), codex(home, now, known, strict=True, duties=duties), now)


# ---- what a session says about itself

def opened(hub, ident, space, new, *, chat=None, provider="claude", now=None):
    """Compactions count from here. For a new conversation that is all of them, for an older one the rest is unknown."""
    if chat:
        space = TARGETS[chat].parent or chat
    ref, now = reference(provider, ident), now or time.time()
    with hub.db(True) as db:
        db.execute("INSERT OR IGNORE INTO session_health(ref,space,chat,name,role,provider,started) VALUES(?,?,?,?,?,?,?)",
                   (ref, space, chat, TARGETS[chat].title if chat else "Claude session" if provider == "claude" else "Codex session",
                    TARGETS[chat].kind if chat else "worker", provider, None if chat else now))
        db.execute("UPDATE session_health SET compactions=0,counted=? WHERE ref=? AND compactions IS NULL", (None if new else now, ref))


def renewed(hub, chat):
    """When the session that answers in this chat began, if another one answered there before. Coming back to the same conversation
    is no new session: it keeps its row. The former one has lost its chat, see `record`, but not its workspace and role."""
    with hub.db() as db:
        row = db.execute("""SELECT n.started FROM session_health n WHERE n.chat=? AND n.provider='claude' AND n.ended IS NULL AND EXISTS(
            SELECT 1 FROM session_health o WHERE o.ref!=n.ref AND o.provider='claude' AND o.space=n.space AND o.role=n.role AND o.started<n.started
            AND (o.chat=n.chat OR o.chat IS NULL AND (n.role='controller' OR o.name=n.name))) ORDER BY n.started DESC LIMIT 1""", (chat,)).fetchone()
    return row and row["started"]


def compacted(db, ident, before=None, after=None, *, provider="claude", now=None):
    """One compaction, on an open connection. It counts once, also when it is stored late or twice."""
    ref, now = reference(provider, ident), now or time.time()
    if not db.execute("SELECT 1 FROM session_health WHERE ref=?", (ref,)).fetchone():
        return
    if db.execute("INSERT OR IGNORE INTO session_compactions VALUES(?,?,?,?)", (ref, now, number(before), number(after))).rowcount:
        db.execute("UPDATE session_health SET counted=CASE WHEN compactions IS NULL THEN ? ELSE counted END,"
                   "compactions=coalesce(compactions,0)+1 WHERE ref=?", (now, ref))


# ---- answering

def judge(row):
    """The level of one session and what caused it."""
    share = row["used"]/row["size"] if row["used"] and row["size"] else None
    values = {"compactions": row["compactions"], "used": share, "worked": row["worked"] if row["compactions"] is None else None}
    for level in ("fresh", "watch"):
        reasons = [k for k, limit in LIMITS[level].items() if limit is not None and values[k] is not None and values[k] >= limit]
        if reasons:
            return level, reasons
    return ("fine" if row["compactions"] is not None and row["since"] is None else None), []


def worn(row):
    """What the page Tasks says beside a name: time worked and compactions of the whole session, and whether the owner's limit for a change is
    reached. What nobody knows is left out, it is never 0. `least`: the count began after the session did."""
    worked = row["worked"]
    found = {"worked": worked and -int(-worked//60)*60, "compactions": row["compactions"], "least": row["since"] is not None or None,
             "due": judge(row)[0] == "fresh" or None}
    return {k: v for k, v in found.items() if v is not None}


def everyone(hub, now=None):
    """The running sessions by their id and by their chat, and how many are due: as many as the page of the sessions names."""
    rows = [r for r in sessions(hub, now)["sessions"] if r["state"] != "gone"]
    return {**{r["id"]: worn(r) for r in rows}, **{"chat/"+r["chat"]: worn(r) for r in rows if r["chat"]}}, sum(r["level"] == "fresh" for r in rows)


def session_context(live, now, busy):
    """An idle session keeps its size. A busy one needs a recent reading."""
    if live and (live["at"] > now+30 or busy and now-live["at"] > OLD):
        return dict(live, used=None, size=None)
    return live


def sessions(hub, now=None, **wanted):
    """Every known session with its numbers. `wanted` narrows by space, role, provider, state or level."""
    from . import contexts
    now, rows = now or time.time(), []
    with hub.db() as db:
        # A handover may finish after the last health poll, including during a failed reading.
        controllers, _ = codex_duties(db)
        occupied = {entry[0].id for entry in controllers.values() if entry and entry[1] is not None}
        mark = db.execute("SELECT at,value FROM cache WHERE name=?", (PASS,)).fetchone()
        threads = db.execute("SELECT at,value FROM cache WHERE name=?", (CODEX_PASS,)).fetchone() or mark
        codex_ok = bool(threads and threads["at"] <= now+30 and threads["value"] != "false")
        found = [dict(r) for r in db.execute(
            "SELECT * FROM session_health WHERE ended>? AND ended<=? AND changed IS NOT NULL "
            "UNION ALL SELECT * FROM session_health WHERE ended IS NULL AND changed IS NOT NULL AND (provider='claude' OR changed>?)",
            (now-KEEP, now+30, now-KEEP))]
        times, refs = {}, [r["ref"] for r in found]
        for i in range(0, len(refs), 500):
            chunk = refs[i:i+500]
            # One indexed tail per session in one query. A late arrival can have an earlier time.
            marks = ",".join(["(?)"]*len(chunk))
            for r in db.execute(f"""WITH wanted(ref) AS (VALUES {marks})
                    SELECT c.ref,c.at,c.before FROM wanted w JOIN session_compactions c ON c.rowid IN (
                    SELECT rowid FROM session_compactions WHERE ref=w.ref ORDER BY at DESC LIMIT 20)""", chunk):
                times.setdefault(r["ref"], []).append((r["at"], r["before"]))
    at = mark["at"] if mark else None
    current = at is not None and -30 <= now-at <= GAP
    for r in found:
        marks, busy = sorted(times.get(r["ref"], [])), r["busy"] is not None
        claude = r["provider"] == "claude"
        began = None
        replaced = claude and r["chat"] in occupied
        if not claude and r["ref"] in controllers:
            if not controllers[r["ref"]]:
                continue
            target, began = controllers[r["ref"]]
            r.update(space=target.id, chat=target.id if began is not None else None,
                     role="controller", name=target.title, task=None)
        elif not claude or replaced:
            r["chat"] = None
        live = contexts.live(hub, r["chat"], now) if r["chat"] and r["ended"] is None else None
        if live and began is not None and live["at"] < max(began, r["started"] or 0):
            live = None
        live = session_context(live, now, busy)
        if not claude:
            r["model"] = codex_model(r["model"])  # Older rows predate the check.
        future = r["changed"] > now+30
        if future or claude and busy and at is not None and at > now+30:
            r["worked"] = None
        if not claude and not codex_ok:
            # Leave the last good reading in the store, but do not advance it on the page.
            r.update(worked=None, compactions=None)
        # Claude Code's list is read again and again. A Codex thread tells only when it last did something.
        shown = current and not future if claude else r["compactions"] is not None and -30 <= now-r["changed"] <= OLD
        over = replaced or r["ended"] is not None or not claude and not r["chat"] and (r["role"] == "controller" or now-r["changed"] > REST)
        until = r["changed"] if over else at if claude else threads["at"] if shown else r["changed"]
        row = {"id": r["ref"], **{k: r[k] for k in ("space", "chat", "name", "role", "provider", "model", "task", "started")},
               "state": "gone" if over else None if not shown else "busy" if busy else "idle",
               "worked": None if r["worked"] is None else int(r["worked"]+(max(0, until-r["busy"]) if busy and until else 0)),
               "compactions": r["compactions"], "compacted": None if r["compactions"] is None else [t for t, _ in marks],
               "before": marks[-1][1] if marks else None, "used": live and live["used"], "size": live and live["size"],
               "since": max(filter(None, (r["since"], r["counted"])), default=None),
               "sign": r["ended"] or (at if claude and busy else r["changed"])}
        if claude and r["chat"] and r["ended"] is None:
            engine = hub.cache("engine/live/"+r["chat"])[1] or [None]
            row["model"] = engine[0]
            r["effort"] = engine[1] if len(engine) > 1 else None
        if r["effort"]:
            row["effort"] = r["effort"]
        row["level"], row["reasons"] = judge(row)
        row["tired"] = None if row["level"] is None else row["level"] == "fresh"
        if all(row[k] == v for k, v in wanted.items()):
            rows.append(row)
    rows.sort(key=lambda r: (LEVELS.index(r["level"]), r["state"] == "gone", -(r["compactions"] or 0), -(r["worked"] or 0), r["id"]))
    return {"at": at, "limits": LIMITS, "sessions": rows, "codex_ok": codex_ok, "lacks": machine.LACKS.get("sessions")}


CHOICES = {"space": None, "role": ("controller", "agent", "worker", "reviewer"), "provider": ("claude", "codex"),
           "state": ("busy", "idle", "gone", "unknown"), "level": ("fresh", "watch", "fine", "unknown")}


def route(hub, query):
    """GET /api/health/sessions?space=host&level=fresh. The word `unknown` asks for the sessions without a value."""
    wanted = {}
    for key, value in query:
        require(key in CHOICES and key not in wanted, "Filter missing. Nothing applied. Choose another filter.")
        if value not in (CHOICES[key] or TARGETS):
            raise Problem(400, "Invalid filter. Nothing applied. Choose another filter.")
        wanted[key] = None if value == "unknown" else value
    from .versions import programs
    result = dict(sessions(hub, **wanted))
    # A project-run chat has its own stable inbox. Never infer a session link
    # from a worker name or the absence of usage counters.
    if not wanted:
        from controller import bridge, bridge_change
        chats = []
        with hub.db() as db:
            for linked in db.execute("SELECT * FROM bridges WHERE closed IS NULL ORDER BY parent,opened,id"):
                target = TARGETS.get(linked["id"])
                if not target or not target.ai or not target.ready or target.parent != linked["parent"]:
                    continue
                status = bridge_change.snapshot(db,linked)
                chats.append(dict(id=target.id, parent=target.parent, title=target.title,
                                  ai=bridge.AIS[target.ai], phase=status["phase"], version=status["version"],
                                  blocked=status.get("blocked"), **bridge.link(linked)))
        result["connected"] = chats
    checked = programs(hub, time.time())
    for row in result["sessions"]:
        program = checked.get(row["chat"])
        if row["state"] != "gone" and program and not program.get("shared_only"):
            row["program"] = program
    from . import cloud
    result.update(cloud.warning(hub))
    status = second_copy(hub, time.time())
    if status and status["late"]:
        result["copy_late"] = True
    return result


def second_copy(store, now):
    """The installer or the copy job creates this file. Never send its error to the page."""
    from . import config
    path = store.path.parent/"second-copy.json"
    if store.path == config.ROOT/"data/hub.sqlite3" and path.is_file():
        try:
            settings = json.loads((config.ROOT/"config/hub.json").read_text())
            from ops.second_copy import configured
            if not configured(config.ROOT, settings):
                return None
        except (ImportError, OSError, ValueError, TypeError):  # The copy needs Linux.
            return None
    return copy_status(path, now)


def copy_status(path, now):
    try:
        data = json.loads(path.read_text())
        counts = {key: int(data[key]) for key in ("at", "days", "good", "bytes")}
        return dict(counts, error=str(data["error"]), late=not counts["good"] or not -30 <= now-counts["good"] <= 172800)
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return dict(late=True, error="Cannot read copy status")
