"""Who works right now, with which model and which reasoning effort.

Most workers are a process `claude` or `codex` of this user. Of its command line only the model, the effort and the kind of
run are taken. The rest can hold instructions: it is dropped at once and never stored, logged or shown. What a command line
does not name stays unknown, with one exception: a new Codex run without them takes the two defaults of ~/.codex/config.toml.
A Codex worker can also be a thread of the running app server and has no process of its own then, see threads().
Gemini and DeepSeek run as services with a name that tells whose they are, see jobs(). A project's own services do the same for
the other AIs, see lane() and owned(). A place that is only reserved is no worker: hub/people.py counts those.
All are read in the background like the names in signs.py. join() puts them beside the tasks of one board.
"""
from collections import Counter
import os
from pathlib import Path
import re
import sqlite3
import time
import tomllib

from . import bridge_engine, contexts, health, load, machine, signs, todos
from .engines import MODELS
from .extras import coded
from .files import directory, opened
from .projects import cgroup_unit
from .providers import PROVIDERS
from .readonly import read_rows
from .signs import TIMEOUT, Signs
from .system import command, read_text
from .targets import TARGETS
from .work import HANDLE, JOBS, plain

AIS = {"claude": "claude", "codex": "codex", "agy": "gemini", "grok": "grok"}  # The name of the program and the AI behind it.
SERVERS = {"app-server", "mcp-server", "exec-server", "mcp"}  # These wait for others and do no work of their own.
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\[\]-]{0,59}")
# How a controller names a thread it starts: "Weather Site · codex:maps · MAP-3". The first part is the title of its workspace.
SEAT, TICKET, BETWEEN = re.compile(r"codex:[A-Za-z0-9_-]{1,30}"), re.compile(r"[A-Z][A-Za-z0-9_-]{0,47}"), " · "
NAMED = {"threads": {"id", "name", "model", "reasoning_effort", "updated_at", "archived"}}
BARE = {"threads": NAMED["threads"] | {"cwd", "source"}}
THREAD = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NEAR = 120  # Seconds from the start of a helper until its task on the board says that somebody has begun.
HUB = re.compile(r"hub-[A-Za-z0-9_.@-]+\.service")  # Services of the Hub itself.
SILENT = 600  # After this silence an open turn needs its own live service. Interrupted turns can stay open forever.
MAKERS = {name: row.maker for row in PROVIDERS for name in (row.maker, row.id)}


def flags(ai, line):
    """Model, effort and kind of run from one command line. Nothing else of it leaves this function."""
    found, words = {}, [w.decode(errors="replace") for w in line.split(b"\0")][1:]
    if "--" in words:
        words = words[:words.index("--")]
    names = {"--model": "model", **({"--effort": "effort"} if ai in ("claude", "grok") else {}), **({"-m": "model"} if ai != "claude" else {})}
    for word, after in zip(words, words[1:]+[""]):
        name, equals, value = word.partition("=")
        if word in names:
            found[names[word]] = after
        elif equals and name in names:
            found[names[name]] = value
        elif ai == "codex":
            # -c key=value, --config key=value or --config=key=value
            text = after if word in ("-c", "--config") else value if name == "--config" else ""
            key, _, value = text.partition("=")
            if key.strip() in ("model", "model_reasoning_effort"):
                found["model" if key.strip() == "model" else "effort"] = value.strip().strip("\"'")
    if ai == "gemini":
        # Its effort is the end of the model's name.
        model, _, last = found.get("model", "").rpartition("-")
        if model and last in EFFORTS:
            found = {"model": model, "effort": last}
    after = words[words.index("resume")+1:] if ai == "codex" and "resume" in words else ()
    return {"thread": next((w for w in after if THREAD.fullmatch(w)), None),
            "model": found["model"] if MODEL.fullmatch(found.get("model", "")) else None,
            "effort": found["effort"] if found.get("effort") in EFFORTS else None,
            "server": bool(SERVERS & set(words[:12])), "exec": alone(ai, words),
            # Another set of defaults, or those the thread was begun with.
            "own": "resume" in words or bool({"-p", "--profile"} & set(words)) or any(w.startswith("--profile=") for w in words)}


def alone(ai, words):
    """A run without a person at the keyboard. It works until it ends."""
    if ai == "codex":
        return "exec" in words
    names = {w.partition("=")[0] for w in words}
    # A seat of the Hub gives its Claude one message after another. Between them it does nothing.
    return bool(names & ({"--print"} if ai == "gemini" else {"--print", "-p", "--single"})) and "--input-format" not in names


def defaults(home):
    """The two defaults of Codex on this computer. Nothing else of that file is kept."""
    try:
        with open(home/".codex/config.toml", "rb") as file:
            data = tomllib.load(file)
    except (OSError, ValueError):
        return {}
    model, effort = data.get("model"), data.get("model_reasoning_effort")
    return {"model": model if isinstance(model, str) and MODEL.fullmatch(model) else None, "effort": effort if effort in EFFORTS else None}


def begun(home, thread):
    """Model and effort of the Codex thread that a run goes on with. Codex notes them anew with every turn."""
    try:
        (model, effort), = read_rows(home/".codex/state_5.sqlite", "SELECT model,reasoning_effort FROM threads WHERE id=?", (thread,), NAMED)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return {}  # Missing, busy or of a newer kind.
    return {"model": model if isinstance(model, str) and MODEL.fullmatch(model) else None, "effort": effort if effort in EFFORTS else None}


def processes(proc=Path("/proc")):
    """Running AIs of this user, the parent of every process on the way up, and the services of jobs() with what their AI's line tells."""
    if machine.WINDOWS and proc == Path("/proc"):
        return [], {}, {}
    boot = re.search(r"^btime (\d+)$", read_text(proc/"stat"), re.M)
    parents, found, ais, services, lines = {}, [], {}, {}, {}
    for place in proc.iterdir() if proc.is_dir() else ():  # Windows has no such folder.
        if not place.name.isdigit():
            continue
        try:
            if not machine.mine(place.stat()):
                continue
            fields = read_text(place/"stat").rsplit(")", 1)[-1].split()
            parents[int(place.name)] = int(fields[1])
            ai, unit = AIS.get(read_text(place/"comm").strip()), cgroup_unit(place/"cgroup") or ""
            since = int(boot[1])+int(fields[19])/machine.TICK if boot else None
            if fields[0] in ("Z", "X"):
                continue
            known = run_of(unit)
            job = services.setdefault(unit, {"since": since, "model": None, "effort": None}) if known or lane(unit) else None
            if job and since:
                job["since"] = min(since, job["since"])
            if not ai:
                continue
            line = (place/"cmdline").read_bytes()
            told, ais[int(place.name)] = flags(ai, line), ai
            lines[int(place.name)] = line.partition(b"\0")[2]  # Compared below and dropped here.
            if known:
                job.update({k: told[k] for k in ("model", "effort") if told[k]})
            elif not told["server"]:
                found.append({"pid": int(place.name), "ai": ai, "cwd": machine.process_folder(place/"cwd"), "unit": unit, "since": since, **told})
        except (OSError, ValueError, IndexError):
            continue  # It ended meanwhile.
    for p in found:
        # What the app server starts belongs to one of its threads, but not a run of its own that a controller has started.
        over = [pid for pid in above(p["pid"], parents) if pid in ais]
        outer = next((pid for pid in over if ais[pid] == p["ai"]), None)
        # Without a run of its own, a program below any AI is something that AI tries out. A small program around an AI has the same
        # line with its own name in front: both are one run.
        p["inner"] = bool(over) if not p["exec"] else outer is not None and (b"\0"+lines[outer]).endswith(b"\0"+lines[p["pid"]])
    return found, parents, services


def run_of(unit):
    """Workspace, AI, place of its notes and name of a run that is a service (JOBS in work.py, `jobs` in extras.py), or None for any other service."""
    for space, kinds in (("host", JOBS), *((space, extra.jobs) for space, extra in coded().items())):
        for prefix, pattern, ai, notes in kinds:
            if match := re.fullmatch(f"{re.escape(prefix)}({pattern})\\.service", unit):
                return space, ai, notes, match[1]
    return None


def lane(unit):
    """Workspace and ticket of a service in which a project's worker runs (`services` in extras.py), or None."""
    for space, extra in coded().items():
        for prefix, ticket, more in extra.services:
            if match := re.fullmatch(f"{re.escape(prefix)}({ticket})\\.service", unit):
                return space, match[1]+more
    return None


def owned(unit):
    """Workspace of any other service with a project's prefix, and its ticket when the name holds exactly one.

    An AI in it can work in a closed box outside the project's folder. Without this nobody would count it."""
    space = "host" if HUB.fullmatch(unit) else next((s for s, extra in coded().items() if extra.units and unit.startswith(extra.units) and unit.endswith(".service")), None)
    tickets = set(re.findall(r"(?<![A-Za-z0-9])T\d+", unit)) if space else ()
    return space, tickets.pop()+("R" if re.search("review|read", unit) else "") if len(tickets) == 1 else None


def started(space, run=command):
    """Services that somebody started by hand for this workspace and that still run, by name: long work goes on when its controller changes, and a new one
    could start it twice. Installed services are none of these. None: systemd gave no answer."""
    if not machine.SYSTEMD and run is command:
        return []  # What a controller starts on Windows ends with it, see machine.gather().
    out = run(["systemctl", "--user", "show", "--no-pager", "-p", "Id,Transient,ActiveState,SubState,WorkingDirectory", "*.service"], timeout=TIMEOUT)
    if out is None:
        return None
    units = (dict(line.split("=", 1) for line in block.splitlines() if "=" in line) for block in out.split("\n\n"))
    return sorted(u["Id"] for u in units if u.get("Transient") == "yes" and u.get("ActiveState") in ("active", "activating") and u.get("SubState") != "exited"
                  and u.get("Id", "").isprintable() and (owned(u["Id"])[0] or health.place(u.get("WorkingDirectory", ""))) == space)


def about(folder, notes, name):
    """Ticket and title of one run, from the line that its controller has left beside it."""
    pattern = Path(notes)/name/"ABOUT"
    paths = [pattern]
    if "*" in pattern.parts:
        # The run lists use one wildcard, in the second folder.
        try:
            with directory(folder) as root, directory(pattern.parts[0], parent=root) as runs:
                paths = [Path(pattern.parts[0], run, *pattern.parts[2:]) for run in os.listdir(runs)]
        except OSError:
            return None, ""
    latest, line = None, ""
    for path in paths:
        try:
            with opened(folder, path) as file:
                at = os.fstat(file.fileno()).st_mtime_ns
                if latest is None or at >= latest:
                    line = file.readline(1600).decode("utf-8", "replace")[:400]
                    latest = at
        except (OSError, ValueError):
            continue
    ticket, _, title = line.partition("|")
    return ticket.strip() if TICKET.fullmatch(ticket.strip()) else None, plain(title)


def jobs(services):
    """Runs of Gemini and DeepSeek. One works until its service ends, also while a script between two rounds checks what the AI has made."""
    rows = []
    for unit, told in services.items():
        if not (known := run_of(unit)):
            continue
        space, ai, notes, name = known
        task, title = about(TARGETS[space].folder, notes, name) if notes else (name[:-1], "")
        rows.append({"key": f"{unit}-{int(told['since'] or 0)}", "space": space, "chat": None, "ai": ai, "name": f"{ai}:{name}" if notes else None,
                     "task": task, "title": title, "sign": None, "busy": True, "job": True, "review": not notes, **told})
    return rows


def lanes(services, rows, seen):
    """A lane works until its service ends, also while its script checks between two rounds and no AI runs in it.

    `seen` holds the services in which an AI was found. A thread of the Codex app server can do the work of a lane as well."""
    busy = {(r["space"], r["task"]) for r in rows if r["task"]}
    for unit, told in services.items():
        if run_of(unit) or unit in seen or not (known := lane(unit)):
            continue
        space, task = known
        if not {(space, task), (space, task.rsplit("R", 1)[0] if REVIEW.fullmatch(task) else task)} & busy:
            yield {"key": f"{unit}-{int(told['since'] or 0)}", "space": space, "chat": None, "ai": None, "name": None, "task": task,
                   "sign": None, "busy": True, "lane": True, **told}


def above(pid, parents):
    """The processes that started this one, the nearest first."""
    chain = []
    while (pid := parents.get(pid)) and len(chain) < 64:
        chain.append(pid)
    return chain


def panes(run):
    """Session and window of each tmux pane, by the number of its first process."""
    out = run(["tmux", "list-panes", "-a", "-F", "#{pane_pid} #{session_name} #{window_name}"], timeout=TIMEOUT) or ""
    rows = (line.split(" ") for line in out.splitlines())
    return {int(r[0]): (r[1], r[2]) for r in rows if len(r) == 3 and r[0].isdigit()}


def begun_by(row, parents, proc, programs):
    """Name and ticket of a worker from the line of the program that started it. Nothing else of that line is kept."""
    for pid in above(row["pid"], parents)[:8]:
        try:
            words = [w.decode(errors="replace") for w in (proc/str(pid)/"cmdline").read_bytes().split(b"\0")]
        except OSError:
            continue
        at = next((n for n, w in enumerate(words) if w.rsplit("/", 1)[-1] in programs), None)
        for name, ident in zip(words[at+1:], words[at+2:]) if at is not None else ():
            maker, colon, _ = name.partition(":")
            if colon and MAKERS.get(maker) == row["ai"] and HANDLE.fullmatch(name) and TICKET.fullmatch(ident):
                return name, ident
    return None


def called(row, parents, windows, proc=Path("/proc")):
    """Workspace, name and ticket of a worker whose project started it by its rules."""
    if known := lane(row["unit"]):
        return known[0], None, known[1]
    for space, extra in coded().items():
        if extra.starters and health.place(row["cwd"]) == space and (known := begun_by(row, parents, proc, extra.starters)):
            return space, *known
    session, window = next((windows[pid] for pid in (row["pid"], *above(row["pid"], parents)) if pid in windows), ("", ""))
    space = next((s for s, extra in coded().items() if session and extra.window == session), None)
    return space, window if space and HANDLE.fullmatch(window) else None, None


def pins():
    """Which session answers in which chat."""
    from controller import seat
    found = {}
    for chat in TARGETS:
        try:
            found[seat.pin(chat).read_text().strip()] = chat
        except (OSError, ValueError, KeyError):
            continue
    return found


class Reading(list):
    """Visible workers plus gaps in the reading. Empty and unreadable have different meanings."""
    def __init__(self, rows=(), partial=False):
        super().__init__(rows)
        self.partial, self.other = partial, Counter()
        # An unmatched turn can still belong to a controller or its helper.
        # Keep only the opaque reference and safe activity fields, never its title.
        self.unassigned = {}
        self.controllers = {}
        self.seat_reports = {}
        self.settings = {}  # Model and effort of a Codex controller, from its shift.


def packet(space, cwd):
    """A direct task folder supplies a label only, never evidence of board ownership."""
    target = TARGETS.get(space)
    path = Path(cwd)
    if target and path.parent == target.folder/"packets" and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", path.name):
        return path.name


def assignments(home, now):
    """Only the exact controller format may supply a worker name and ticket."""
    spaces = {t.title: t.id for t in TARGETS.values() if t.kind == "controller"}
    if not spaces:
        return
    begin = " OR ".join("name>=? AND name<?" for _ in spaces)
    found = read_rows(home/".codex/state_5.sqlite", "SELECT id,name,model,reasoning_effort,updated_at FROM threads WHERE archived=0 "
                      f"AND source='vscode' AND updated_at>? AND ({begin})", (now-health.KEEP, *(v for t in spaces for v in (t+BETWEEN, t+BETWEEN[:-1]+"!"))), BARE)
    for ident, name, model, effort, updated in found:
        parts = name.split(BETWEEN)
        if len(parts) == 3 and parts[0] in spaces and SEAT.fullmatch(parts[1]) and TICKET.fullmatch(parts[2]):
            space, seat, task = spaces[parts[0]], parts[1], parts[2]
            # windows.standby puts a folder label in the last slot until a host ticket is assigned.
            if space == "host" and seat == "codex:worker" and not todos.IDENT.fullmatch(task):
                seat, task = "codex:"+task, None
            yield ident, space, seat, task, model, effort, updated


def threads(home, now, run=None):
    """Codex threads that work on a ticket right now: an open turn with a recent sign or its own running service.

    Codex's table of threads gives the name, its table of turns and entries the times, both through a list of columns. A name
    may repeat what the owner wrote. Only names that begin with a workspace are asked for, and one that does not have
    exactly the form above is dropped here. A thread that nobody has named shows as well, without a name: only its folder
    says where it belongs. Other open turns may be personal. Count them without reading their titles."""
    rows = Reading()
    named, other, places = {}, set(), {}
    try:
        # Threads of the app server alone. Any other kind has a process of its own or belongs to one.
        folders = {str(t.folder): t.id for t in TARGETS.values() if t.kind == "controller"}
        bare = read_rows(home/".codex/state_5.sqlite", "SELECT id,cwd,model,reasoning_effort,updated_at,(name IS NULL OR name='') "
                         "FROM threads WHERE archived=0 AND source='vscode' AND updated_at>?", (now-health.KEEP,), BARE)
        for ident, cwd, model, effort, updated, unnamed in bare:
            places[ident] = cwd
            if unnamed and cwd in folders:
                named[ident] = folders[cwd], None, None, model, effort, updated
            elif isinstance(cwd, str) and (space := health.place(cwd)):
                label = packet(space, cwd) if unnamed else None
                named[ident] = space, label, None, model, effort, updated
                if not label:
                    other.add(ident)
    except (OSError, sqlite3.Error, TypeError, KeyError):
        rows.partial = True
    try:
        # The controller may have named a bare thread between the two reads.
        for ident, *assignment in assignments(home, now):
            if ident in named and named[ident][0] != assignment[0]:
                continue  # Like Sessions, trust the workspace folder over an old label.
            named[ident] = assignment
            other.discard(ident)
    except (OSError, sqlite3.Error, TypeError, AttributeError):
        rows.partial = True
    try:
        turns = health.history(home, list(named), strict=True)
        counts = Counter((v[0], v[2]) for ident, v in named.items() if turns.get(ident, {}).get("busy"))
        starts = {}
        for ident, (space, seat, ticket, model, effort, updated) in named.items():
            began = turns.get(ident, {}).get("busy")
            if not began:
                continue  # Only open.
            try:
                last = read_rows(home/".codex/thread_history_1.sqlite", "SELECT max(created_at_ms) FROM thread_items WHERE thread_id=?",
                                 (ident,), health.NUMBERS)[0][0]
            except (OSError, sqlite3.Error):
                rows.partial = True
                continue
            if any(not isinstance(t, (int, float)) for t in (began, updated, last if last is not None else 0)):
                rows.partial = True
                continue
            sign = max(began, updated, (last or 0)/1000)
            if now-sign >= SILENT:
                # An abandoned turn can stay open forever, even across a restart of the same lane.
                if not run or not ticket or counts[space, ticket] != 1:
                    continue
                if space not in starts:
                    starts[space] = {}
                    if (extra := coded().get(space)) and extra.services:
                        signs.services(run, extra.services, starts[space])
                if ticket not in starts[space] or began < int(starts[space][ticket]):
                    continue
            if now-sign >= -30:
                row = {"key": health.reference("codex", ident), "space": space, "chat": None, "ai": "codex", "name": seat, "task": ticket,
                       "model": model if isinstance(model, str) and MODEL.fullmatch(model) else None,
                       "effort": effort if effort in EFFORTS else None, "since": began, "sign": sign, "busy": True, "thread": True, "folder": places.get(ident)}
                if now-sign >= SILENT:
                    row["service"] = True  # The live service above confirms this otherwise silent turn.
                if ident in other:
                    rows.other[space] += 1
                    rows.unassigned[row["key"]] = row
                else:
                    rows.append(row)
    except (OSError, sqlite3.Error, TypeError, AttributeError):
        rows.partial = True  # Keep workers already seen.
    return rows


def look(proc=Path("/proc"), home=None, run=command, sessions=None, chats=pins):
    """Every worker and controller that runs in a workspace of the Hub."""
    home = home or Path.home()
    found, parents, services = processes(proc)
    windows, usual, chats = panes(run) if found else {}, defaults(home), chats()
    live = (sessions or health.running)(home)
    open_ = {s["pid"]: s for s in live or ()}
    rows, resumed = [], {}
    for p in found:
        session = open_.get(p["pid"]) if p["ai"] == "claude" else None
        if p["inner"] and not session:
            continue  # A part of the worker above it, such as a tool that is just starting.
        if not (session or p["exec"] or lane(p["unit"])) and p["unit"].endswith(".service"):
            continue  # Nobody sits before a service, and it has no run to do. It is a part of that service, such as a check.
        chat = chats.get(session["session"]) if session else None
        space, name, task = called(p, parents, windows, proc)
        if chat:
            target = TARGETS.get(chat)
            if not target:  # The workspace closed after pins() ran.
                continue
            space = target.parent or chat
        else:
            space = space or health.place(p["cwd"])
            if not name and not task:
                mine, number = owned(p["unit"])
                space = space or mine
                task = number if space == mine else None
        if not space:
            continue
        row = {"key": f"{p['pid']}-{int(p['since'] or 0)}", "space": space, "chat": chat, "ai": p["ai"], "name": name, "task": task,
               "model": p["model"], "effort": p["effort"], "since": p["since"], "sign": None,
               # Codex does not tell. A run without a person at the keyboard works until it ends.
               "busy": session["busy"] if session else True if p["exec"] or lane(p["unit"]) else None, "folder": p["cwd"]}
        if name and task and row["busy"] is not False:
            row.update(busy=True, thread=True)  # A run for one task: it works until it ends, see overview.signs().
        if session:
            row["process"] = (space, health.reference("claude", session["session"]), p["pid"], session.get("started"))
            row["ref"] = row["process"][1]
            row["sign"] = max(filter(None, (load.written(home, session["cwd"], session["session"]), session["changed"])))
            row["turn"] = session["changed"] if session["busy"] else None  # Since then it has been busy.
        if p["ai"] == "codex" and not p["own"]:
            row["usual"] = [k for k in ("model", "effort") if not row[k] and usual.get(k)]
            row.update({k: usual[k] for k in row["usual"]})
        elif p["thread"] and not (row["model"] and row["effort"]):
            row.update({k: v for k, v in begun(home, p["thread"]).items() if v and not row[k]})
        if p["thread"]:
            row["ref"] = health.reference("codex", p["thread"])
            resumed[row["ref"]] = row
        if not (name or task or chat) and (label := packet(space, p["cwd"])):
            row.update(name=label, packet=True)
        rows.append(row)
    rows += jobs(services)
    batch = threads(home, time.time(), run)
    rows += lanes(services, (*rows, *batch), {p["unit"] for p in found})
    # Two workers can share a ticket. Only a resume with the very same thread id proves a repeat.
    for turn in batch:
        if worker := resumed.get(turn["key"]):
            worker.update(busy=True, sign=turn["sign"], service=turn.get("service", False))
            if turn["space"] == worker["space"] and worker["task"] in (None, turn["task"]):
                if turn["name"] and (not worker["name"] or worker.get("packet")):
                    worker.update(name=turn["name"], thread=True)
                if turn["task"]:
                    worker.update(task=turn["task"], thread=True)
        else:
            rows.append(turn)
    batch[:] = rows
    batch.partial |= live is None
    return batch


class Crew(Signs):
    """Share a scan across requests. Leave time for the next page poll within ten seconds."""
    FIRST = 2.5

    def __init__(self, look=look):
        super().__init__()
        self.look = look

    def read(self):
        at, rows = machine.up(), Reading(partial=True)
        try:
            rows = self.look()
        except (OSError, sqlite3.Error):
            pass
        finally:
            self.last = at, rows

    def settings(self):
        """Reuse a recent process reading without starting a scan for the session list."""
        at, rows = self.last
        if machine.up()-at >= 60:  # A minute for model settings only.
            return {}
        return {r["process"]: r for r in rows if r.get("process") and not r["chat"]}

    def current(self):
        rows = super().current()
        return Reading(partial=True) if isinstance(rows, dict) else rows


workers = Crew()


# ---- beside the tasks

def with_controllers(store, batch, now=None):
    """Separate controller turns from workers, without editing the shared sample.

    A running app server can host many unrelated turns in the same folder.
    Only the exact session of the latest shift in that workspace is the lead.
    """
    rows = Reading(partial=getattr(batch, "partial", False))
    rows.other.update(getattr(batch, "other", {}))
    rows.unassigned.update(getattr(batch, "unassigned", {}))
    with store.db() as db:
        latest = {r["seat"]: r for r in db.execute(
            "SELECT seat,thread,holder,state,at,began,model,effort FROM shifts WHERE id IN (SELECT max(id) FROM shifts GROUP BY seat)")}
        rows.controllers = {space: health.reference("codex", r["thread"]) for space, r in latest.items()
                            if r["holder"] == "codex" and r["thread"]}
        rows.settings = {space: (r["model"], r["effort"]) for space, r in latest.items()}
        # A worker sample can outlive the turn. Require an independent busy signal
        # from the current seat before counting a controller between board tasks.
        for space in {"host", *(p["space"] for p in batch if p.get("chat"))} | rows.controllers.keys():
            duty = latest.get(space)
            at, live = store.cache("context/live/"+space)
            if live:
                current = not duty or duty["state"] == "on" and at >= (duty["began"] or duty["at"])
                if current and live.get("busy") is True:
                    rows.seat_reports[space] = (duty["holder"] if duty else "claude", at)
                else:
                    rows.seat_reports[space] = None
        # A completed helper can still be in the previous process sample. Only
        # suppress that exact thread if no newer turn or sign followed its end.
        ended = set()
        for p in (*batch, *rows.unassigned.values()):
            if not (p.get("ai") == "codex" and p.get("thread") and p.get("key") and p.get("since")
                    and p.get("sign") and p["key"] != rows.controllers.get(p["space"])):
                continue
            completed = db.execute("SELECT started,ended FROM helpers WHERE seat=? AND ident=? AND kind='codex' AND ended IS NOT NULL",
                                   (p["space"], p["key"])).fetchone()
            # A short turn can start and finish in one second. A different turn may
            # also start at that end time, so compare its start as well.
            if (completed and p["sign"] <= completed["ended"] <= (now or time.time())+30
                    and (p["since"] < completed["ended"] or p["since"] == completed["started"])):
                ended.add((p["space"], p["key"]))
                if rows.unassigned.pop(p["key"], None):
                    rows.other[p["space"]] -= 1
    for space, key in rows.controllers.items():
        row = rows.unassigned.get(key)
        if row and row["space"] == space:
            rows.other[space] -= 1
            del rows.unassigned[key]
            rows.append(dict(row, chat=space, turn=row["since"]))
    for row in batch:
        space = row["space"]
        if (space, row.get("key")) in ended:
            continue
        # A cached turn can expire between scans. A ticket alone cannot keep it alive.
        if (now is not None and row.get("busy") and row.get("sign") is not None and not row.get("service")
                and not -30 <= now-max(row["sign"], row.get("turn") or 0) < SILENT):
            row = dict(row, busy=None)
        if row.get("ai") == "codex" and row.get("key") and row["key"] == rows.controllers.get(space):
            row = dict(row, chat=space, task=None, name=None, turn=row.get("since") if row.get("busy") else None)
        rows.append(row)
    return connected(store, rows, now or time.time())


def connected(store, rows, now):
    """A chat that a project runs itself (controller/bridge.py) works while it says so.

    The program or the turn that answers in it is the same agent, not a second one. It is known by its folder, which carries the
    name of the chat. Failing that it is the only nameless one of its AI, beside the only busy chat of that AI."""
    with store.db() as db:
        busy = [(row, (bridge_engine.read(db, row) or {}).get("applied") or (None, None)) for row in db.execute(
            "SELECT * FROM bridges WHERE closed IS NULL AND state='busy' AND sign>? AND sign<=? ORDER BY id", (now-SILENT, now+30))
                if row["id"] in TARGETS]
        helping = {r[0] for r in db.execute("SELECT ident FROM helpers WHERE kind='codex' AND ended IS NULL")} if busy else ()
    def kind(row):
        return row["space"], row.get("ai")
    nameless = [r for r in (*rows, *rows.unassigned.values()) if busy and r.get("busy") and not r.get("chat") and not r.get("task")
                and (not r.get("name") or r.get("packet")) and r["key"] not in helping]
    parts = {r["key"]: Path(r.get("folder") or "").parts for r in nameless}
    chats = [{"key": "chat-"+chat["id"], "space": chat["parent"], "chat": chat["id"], "ai": chat["ai"], "name": chat["title"], "task": None, "model": model,
              "effort": effort if effort in EFFORTS else None, "since": None, "sign": chat["sign"], "busy": True} for chat, (model, effort) in busy]
    same = {}
    for fits in (lambda chat, r: chat["chat"] in parts[r["key"]], lambda chat, r: any(chat["chat"] in part.split("-") for part in parts[r["key"]]),
                 lambda chat, r: sum(kind(c) == kind(chat) and c["key"] not in same for c in chats) == sum(kind(n) == kind(chat) for n in nameless) == 1):
        for chat in chats:
            found = [r for r in nameless if kind(r) == kind(chat) and fits(chat, r)] if chat["key"] not in same else ()
            if found:
                own = same[chat["key"]] = min(found, key=lambda r: r.get("since") or now)
                nameless.remove(own)
                chat.update({k: own[k] for k in ("model", "effort") if own.get(k)}, ref=own.get("ref") or own["key"])
                if rows.unassigned.pop(own["key"], None):
                    rows.other[own["space"]] -= 1
    rows[:] = [r for r in rows if not any(r is own for own in same.values())]+chats
    return rows


def level(chat, found, help):
    """A helper whose start names no effort works at the level of its controller, as long as both have the same model. So says the
    documentation of Claude Code. With another model it stays unknown."""
    lead = next((p for p in found if p["chat"] == chat and p["ai"] == "claude" and p["model"] and p["effort"]), None)
    active = {h.ref: h for h in help if h["ended"] is None and getattr(h, "ref", None)}
    if active:
        target = TARGETS.get(chat)
        space = (target.parent or chat) if target else chat
        for row in (*found, *getattr(found, "unassigned", {}).values()):
            if row.get("ai") == "codex" and row.get("space") == space and not row["chat"] and row.get("key") in active:
                helper = active[row["key"]]
                helper.update({k: row[k] for k in ("model", "effort", "sign") if row.get(k) is not None})
    for h in help:
        if (lead and h["ended"] is None and h.get("ai") != "codex" and not h.get("effort")
                and (h.get("model") or "").partition("[")[0] == lead["model"].partition("[")[0]):
            h.update(effort=lead["effort"], usual=["effort"])
        h["seat"] = chat
        if h.get("model"):
            h["model"] = MODELS.get(h["model"], h["model"])


def match(help, board, seen, now=None):
    """On which task of a project's board each helper of its controller works. The board names a role there, such as claude:maps, and the
    helper has a title of its own.

    It is certain when the title carries the ticket and nobody else is at work on it. Otherwise the times have to tell: the task says
    that somebody has begun, within two minutes after the helper has started, and neither of them fits another one, also none that has
    ended since. `seen`: the signs of all other workers."""
    known = {*seen.get("service", ()), *seen.get("thread", ())}
    tickets = {t["id"] for t in board}
    free = {t["id"]: t for t in board if t["state"] == "active" and not t["held"] and not t["dropped"]}
    known |= {i for i, t in free.items() if t["owner"] in seen.get("window", ())} | {t["id"] for h in help if h["ended"] is None for t in h["tasks"]}
    several = set()
    left = [h for h in help if h["ended"] is None and not h["tasks"]]
    # For one ticket prefer a live helper, then the later start.
    for h in sorted(left, key=lambda h: (now is not None and not helping(h, now), -h["since"])):
        # A ticket has a number or a hyphen. A word like API in a title is none.
        named = [w for w in re.split(r"[^A-Za-z0-9_-]+", h["title"]) if w in tickets and re.search(r"[\d-]", w)]
        # A ticket in the controller's label can arrive before its board entry.
        named.extend(w for w in h["title"].split(BETWEEN) if w not in tickets and TICKET.fullmatch(w) and re.search(r"[\d-]", w))
        if not named:
            continue
        left.remove(h)  # It says itself what it works on, so its start says nothing about another task.
        if len(set(named)) > 1:
            several.update(named)
        elif named[0] in free and named[0] not in known:
            known.add(named[0])
            ticket = re.escape(named[0])
            h["tasks"] = [{"id": named[0], "title": free[named[0]]["title"]}]
            h["title"] = re.sub(rf"^{ticket}[\s·:\uff1a-]+|[\s·:\uff1a-]+{ticket}$", "", h["title"])
    if not left:
        return
    fits = [(h, t) for h in help if h.get("ai","claude") == "claude" and (h in left or h["ended"] is not None and not h["tasks"])
            for t in free.values() if t["id"] not in known and t["id"] not in several
            and MAKERS.get(t["owner"].split(":")[0].lower()) == "claude" and t["started"] and -10 <= t["started"]-h["since"] <= NEAR
            and (h["ended"] is None or h["ended"] >= t["started"])]
    per_helper = Counter(id(helper) for helper, _ in fits)
    per_task = Counter(task["id"] for _, task in fits)
    for h, t in fits:
        if h["ended"] is None and h["title"] and per_helper[id(h)] == per_task[t["id"]] == 1:
            h.update(tasks=[{"id": t["id"], "title": t["title"]}], matched=True)


def helping(row, now):
    """An open helper with a stale or invalid activity time cannot keep a task active.

    Without any sign its launch counts, and an old launch alone cannot show continuing activity: a helper whose
    session has gone leaves nothing to read, and it would count as working for ever."""
    stamp = row["since"] if row["sign"] is None else row["sign"]
    return row["ended"] is None and -30 <= now-stamp < SILENT


REVIEW = re.compile(r".*\dR|T\d+R\d+")


def ticket(ident, board):
    """A lane can work on one part of a numbered ticket. A real sub-ticket always takes priority."""
    if not ident or ident in board:
        return ident
    base = ident.rsplit("R", 1)[0] if REVIEW.fullmatch(ident) else re.sub(r"(?<=\d)[A-Za-z]+$", "", ident)
    return base if base in board else ident


def lasted(h, now):
    """How long one helper has worked. Claude Code says nothing about its compactions, so they stay unknown. It may have been asked again after an
    earlier run, so its present one is the least."""
    if h.get("ai") == "codex":
        return h.get("worn")
    until = now if helping(h, now) else h["sign"]
    return until and dict(worked=max(0, until-h["since"]), compactions=None, since=h["since"])


def join(space, found, board, tasks, help, now, worn=None):
    """One line for each worker and task of a workspace. Nobody is dropped: a worker without a task has a line, and so has a
    task in work whose worker cannot be seen.

    `board` holds all tasks, `tasks` those the page shows with their group, `help` the helpers of its chats, `worn` what health.everyone() knows."""
    titles = {t["id"]: t for t in board}
    working = [t for t in tasks if t["group"] == "working"]
    unsure = Counter(t["owner"] for t in tasks if t["group"] == "quiet" and "open" in t)
    rows, taken, jobbed, lead = [], set(), set(), None

    def add(worker, task=None, own=True, **more):
        row = {k: worker.get(k) for k in ("key", "ai", "name", "model", "effort", "usual", "since", "sign", "busy", "seat")}
        if task:
            row.update(task=task["id"], title=task["title"])
            if worker.get("lane"):
                row["ai"] = MAKERS.get(task["owner"].split(":")[0].lower()) if own else None  # No AI runs in it at this moment.
            # The owner of the task and what they left on the board. Somebody else who reviews it is neither.
            if own:
                taken.add(task["id"])
                # The process tells which AI it is. A board may still name another one.
                same = MAKERS.get(task["owner"].split(":")[0].lower(), row["ai"]) == row["ai"]
                row["name"] = worker.get("name") or (task["owner"] if same else None)
                event = task["at"] if task.get("group") == "working" and "silent" not in task else None
                if worker.get("thread") and row["sign"] and now-row["sign"] >= SILENT:
                    event = None  # A board edit is not a new sign from the silent conversation.
                if event and (worker.get("busy") and now-event >= SILENT or event < (worker.get("since") or 0)):
                    event = None  # It runs. What the board heard long ago, or before its start, would make it look quiet.
                row["sign"], row["since"] = max(filter(None, (row["sign"], event)), default=None), row["since"] or task.get("started")
        if worn is not None and "told" not in more:
            # A chat has one session at a time, whichever program answers in it. A helper is known by its controller only.
            chat, own = space if more.get("controller") else worker.get("chat"), worker.get("worn")
            row["worn"] = health.worn({"used": None, "size": None, **own}) if own else worn.get(f"chat/{chat}") or worn.get(worker.get("ref") or worker.get("key"))
        row.update(more, model=MODELS.get(row["model"], row["model"]))
        if row["sign"] and row["sign"] > now+30:
            row["sign"] = None
        rows.append({k: v for k, v in row.items() if v is not None and v != [] and v != {}})
    shown = {t["id"]: t for t in tasks}
    # A Codex helper may also have an open app turn. A shared ticket does not prove identity.
    live = [h for h in help if h["ended"] is None]
    helper_names = Counter(h["title"] for h in live)
    helpers = {h.ref: h for h in live if h.get("ai") == "codex" and getattr(h, "ref", None)}
    unassigned = getattr(found, "unassigned", {})
    turns = {key: p for key, p in unassigned.items() if p["space"] == space and key in helpers}
    other = getattr(found, "other", {}).get(space, 0)-len(turns)
    for p in found:
        if p["space"] != space:
            continue
        if p["chat"]:
            target = TARGETS.get(p["chat"])
            if not target:
                continue
            if target.kind == "controller":
                if p.get("ai") == "codex" or space not in getattr(found, "controllers", {}):
                    lead = p
                continue
        ident, name, does = p["task"], p["name"], {"about": p["title"]} if p.get("title") else {}
        if p.get("ai") == "codex" and p["key"] in helpers:
            turns[p["key"]] = p
            if not ident:
                continue  # Merge its activity with the helper below.
            # The turn's explicit ticket takes priority over an old helper assignment.
            h = helpers[p["key"]]
            name = h["title"] or name
            p = {**p, "name": name, "seat": h.get("seat"), "worn": lasted(h, now)}
            does["helper"] = True
        if ident:
            # The review of a ticket may have none of its own.
            first = ticket(ident, titles)
            review = {"review": True} if p.get("review") or REVIEW.fullmatch(ident) else {}
            if first in titles:
                task = shown.get(first) or {k: titles[first][k] for k in ("id", "title", "owner")}
                # Gemini or DeepSeek often does one part of somebody else's ticket.
                own = first == ident or not review
                if p.get("job"):
                    own = not review and MAKERS.get(task["owner"].split(":")[0].lower()) == p["ai"]
                if p.get("job") and not p.get("review"):
                    jobbed.add(first)
                add(p, task, own, **review, **does)
            elif p.get("job"):
                add(p, **review, **does)
            elif name:
                does["about"] = ident if HANDLE.fullmatch(ident) else None
                add(p, **review, **does)
            else:
                add({**p, "name": ident if HANDLE.fullmatch(ident) else None}, **review, **does)
        elif p["chat"]:
            if p["busy"] is not False:
                add({**p, "name": target.title, "seat": p["chat"]}, chat=True)
        else:
            if p.get("packet") or p.get("thread"):
                add(p)  # A folder label is not the owner of a board task.
                continue
            mine = [t for t in working if name and t["owner"] == name]
            for task in mine:
                add(p, task)
            if not mine:
                add(p, **does, **({"several": unsure[name]} if name and unsure[name] else {}))
    # The page anchors its scroll position to this key. New helpers enter at the front.
    starts = Counter()
    for h in live:
        start = f"help-{h.get('seat', space)}-{h['since']}"
        starts[start] += 1
        turn = turns.get(getattr(h, "ref", None))
        if turn and turn["task"]:
            continue
        worker = {"key": f"{start}-{starts[start]}", "ai": h.get("ai", "claude"), "name": h["title"], "since": h["since"], "sign": h["sign"], "busy": True,
                  "model": h.get("model"), "effort": h.get("effort"), "usual": h.get("usual"), "seat": h.get("seat"), "worn": lasted(h, now)}
        if turn:
            if turn["key"] not in unassigned:
                worker["key"] = turn["key"]
            worker.update({k: turn[k] for k in ("model", "effort", "sign", "busy") if turn.get(k) is not None})
        # A cached turn can cross the silence limit between two worker scans.
        if worker["busy"] and not helping(h, now):
            worker["busy"] = None
        named = {t["id"] for t in h.get("tasks", ())}
        # The board names a role, not a particular one of two identically named helpers.
        by_name = space != "host" and not named and worker["busy"] and h["title"] and helper_names[h["title"]] == 1
        mine = [t for t in working if t["id"] in named or by_name and t["owner"] == h["title"]]
        for task in mine:
            add(worker, task, helper=True, **({"matched": True} if h.get("matched") else {}))
        if not mine:
            add(worker, helper=True, **({"several": unsure[h["title"]]} if h["title"] and unsure[h["title"]] else {}))
    reports = getattr(found, "seat_reports", {})
    confirmation = reports.get(space)
    current = bool(confirmation and -30 <= now-confirmation[1] <= contexts.FRESH)
    if lead is None and current and confirmation[0] == "codex" and space in getattr(found, "controllers", {}):
        # Codex leads this project in a copy of its own, and its thread is not looked for there. Its seat reports the running turn.
        model, effort = getattr(found, "settings", {}).get(space) or (None, None)
        lead = {"chat": space, "ai": "codex", "model": model, "effort": effort if effort in EFFORTS else None, "busy": True, "sign": confirmation[1], "reported": True}
    for task in working:
        if task["id"] not in taken:
            own = task["owner"] == "host" and space == "host"
            if task["id"] in jobbed:
                sign = titles.get(task["id"], {}).get("sign")
                active = own and lead and lead.get("busy") and (bool(lead.get("turn") and (task.get("started") or 0) >= lead["turn"])
                                                                or sum(t["owner"] == "host" and t["state"] == "active" and not t.get("held") for t in board) == 1)
                if not (sign is not None and -30 <= now-sign < SILENT or active):
                    continue
            # A recent task edit does not override an idle or expired controller signal.
            if own and (not lead or lead.get("busy") is not True or space in reports and not current):
                own = False
            told = lead if own and lead else {}
            owner_ai = "codex" if space in getattr(found, "controllers", {}) else "claude"
            add({"key": "board-"+task["owner"], "ai": told.get("ai", owner_ai) if own else MAKERS.get(task["owner"].split(":")[0].lower()), "busy": True,
                 "model": told.get("model"), "effort": told.get("effort")}, task, **({"controller": True} if own else {"told": True}))
    # A confirmed busy controller counts once even when it has no explicit task.
    # Host tasks share one worker key. Do not disclose the controller's thread key.
    if (lead and current and lead.get("busy") is True and lead.get("chat") == space
            and lead["ai"] == confirmation[0]
            and lead.get("sign") and -30 <= now-lead["sign"] < SILENT
            and (lead["ai"] == "claude" or lead.get("reported") or lead["key"] == found.controllers.get(space))
            and not any(r["key"] == "board-host" and not r.get("told") for r in rows)):
        add({**lead, "key": "controller-"+space, "name": TARGETS[space].title}, chat=True, controller=True)
    # A worker that is open and does nothing comes last and is not counted.
    for r in rows:
        if r.get("busy") is False:
            r["idle"] = True
        elif r.get("busy") is None:
            r["unknown"] = True
    rows.sort(key=lambda r: ("idle" in r, not (r.get("helper") and r.get("unknown")), "told" in r,
                             -(r.get("since") or 0), r["key"], r.get("task", "")))
    people = {r["key"]: r for r in rows}.values()
    # Only a record on the board: perhaps an AI whose program is not looked for, perhaps somebody who has just finished.
    told = sum("told" in r for r in people)
    unknown = sum("unknown" in r for r in people)
    active = [r for r in people if not r.keys() & {"idle", "told", "unknown"}]
    for r in rows:
        r.pop("busy", None)
    return {"rows": rows, "total": len(active), "idle": len(people)-len(active)-told-unknown, "told": told,
            "unknown": unknown, "partial": getattr(found, "partial", False), "other": other,
            "ais": dict(Counter(r.get("ai", "") for r in active).most_common()),
            "efforts": dict(sorted(Counter(r.get("effort", "") for r in active).items(), key=lambda e: EFFORTS.index(e[0]) if e[0] else 99)),
            **({"worn": worn["chat/"+space]} if worn and worn.get("chat/"+space) else {}),
            "lead": lead and {k: MODELS.get(lead[k], lead[k]) for k in ("ai", "model", "effort")}}
