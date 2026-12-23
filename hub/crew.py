"""Who works right now, with which model and which reasoning effort.

Every worker is a process `claude` or `codex` of this user. Of its command line only the model, the effort and the kind of
run are taken. The rest can hold instructions: it is dropped at once and never stored, logged or shown. What a command line
does not name stays unknown, with one exception: a new Codex run without them takes the two defaults of ~/.codex/config.toml.
The processes are read in the background like the names in signs.py. join() puts them beside the tasks of one board.
"""
from collections import Counter
import os
from pathlib import Path
import re
import time
import tomllib

from . import health, load
from .engines import MODELS
from .extras import coded
from .projects import cgroup_unit
from .signs import TIMEOUT, Signs
from .system import command, read_text
from .targets import TARGETS
from .work import HANDLE

AIS = ("claude", "codex")
SERVERS = {"app-server", "mcp-server", "exec-server", "mcp"}  # These wait for others and do no work of their own.
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\[\]-]{0,59}")
MAKERS = {"claude": "claude", "codex": "codex", "gemini": "gemini", "neon": "gemini", "grok": "grok", "deepseek": "deepseek"}


def flags(ai, line):
    """Model, effort and kind of run from one command line. Nothing else of it leaves this function."""
    found, words = {}, [w.decode(errors="replace") for w in line.split(b"\0")][1:]
    if "--" in words:
        words = words[:words.index("--")]
    names = {"--model": "model", **({"--effort": "effort"} if ai == "claude" else {"-m": "model"})}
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
    return {"model": found["model"] if MODEL.fullmatch(found.get("model", "")) else None,
            "effort": found["effort"] if found.get("effort") in EFFORTS else None,
            "server": bool(SERVERS & set(words[:12])), "exec": "exec" in words,
            # Another set of defaults, or those the thread was begun with.
            "own": "resume" in words or bool({"-p", "--profile"} & set(words)) or any(w.startswith("--profile=") for w in words)}


def defaults(home):
    """The two defaults of Codex on this computer. Nothing else of that file is kept."""
    try:
        with open(home/".codex/config.toml", "rb") as file:
            data = tomllib.load(file)
    except (OSError, ValueError):
        return {}
    model, effort = data.get("model"), data.get("model_reasoning_effort")
    return {"model": model if isinstance(model, str) and MODEL.fullmatch(model) else None, "effort": effort if effort in EFFORTS else None}


def processes(proc=Path("/proc")):
    """Running `claude` and `codex` processes of this user, and the parent of every process on the way up."""
    boot = re.search(r"^btime (\d+)$", read_text(proc/"stat"), re.M)
    parents, found = {}, []
    for place in proc.iterdir():
        if not place.name.isdigit():
            continue
        try:
            if place.stat().st_uid != os.getuid():
                continue
            fields = read_text(place/"stat").rsplit(")", 1)[-1].split()
            parents[int(place.name)] = int(fields[1])
            ai = read_text(place/"comm").strip()
            if ai not in AIS or fields[0] == "Z":
                continue
            told = flags(ai, (place/"cmdline").read_bytes())
            if not told["server"]:
                found.append({"pid": int(place.name), "ai": ai, "cwd": os.readlink(place/"cwd"), "unit": cgroup_unit(place/"cgroup") or "",
                              "since": int(boot[1])+int(fields[19])/os.sysconf("SC_CLK_TCK") if boot else None, **told})
        except (OSError, ValueError, IndexError):
            continue  # It ended meanwhile.
    ais = {p["pid"]: p["ai"] for p in found}
    for p in found:
        p["inner"] = any(ais.get(pid) == p["ai"] for pid in above(p["pid"], parents))
    return found, parents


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


def called(row, parents, windows):
    """Workspace, name and ticket of a worker whose project started it by its rules."""
    for space, extra in coded().items():
        for prefix, ticket, more in extra.services:
            if match := re.fullmatch(f"{re.escape(prefix)}({ticket})\\.service", row["unit"]):
                return space, None, match[1]+more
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


def look(proc=Path("/proc"), home=None, run=command, sessions=None, chats=pins):
    """Every worker and controller that runs in a workspace of the Hub."""
    home = home or Path.home()
    found, parents = processes(proc)
    windows, usual, chats = panes(run) if found else {}, defaults(home), chats()
    open_ = {s["pid"]: s for s in (sessions or health.running)(home) or ()}
    rows = []
    for p in found:
        session = open_.get(p["pid"]) if p["ai"] == "claude" else None
        if p["inner"] and not session:
            continue  # A part of the worker above it, such as a tool that is just starting.
        chat = chats.get(session["session"]) if session else None
        space, name, task = called(p, parents, windows)
        space = (TARGETS[chat].parent or chat) if chat else space or health.place(p["cwd"])
        if not space:
            continue
        row = {"key": f"{p['pid']}-{int(p['since'] or 0)}", "space": space, "chat": chat, "ai": p["ai"], "name": name, "task": task,
               "model": p["model"], "effort": p["effort"], "since": p["since"], "sign": None,
               # Codex does not tell. A run without a person at the keyboard works until it ends.
               "busy": session["busy"] if session else True if p["ai"] == "codex" and p["exec"] else None}
        if session:
            row["sign"] = max(filter(None, (load.written(home, session["cwd"], session["session"]), session["changed"])))
        if p["ai"] == "codex" and not p["own"]:
            row["usual"] = [k for k in ("model", "effort") if not row[k] and usual.get(k)]
            row.update({k: usual[k] for k in row["usual"]})
        rows.append(row)
    return rows


class Crew(Signs):
    """The last look, at most 15 seconds old while somebody asks. See signs.py."""
    def __init__(self, look=look):
        super().__init__()
        self.look = look

    def read(self):
        at, rows = time.monotonic(), ()
        try:
            rows = self.look()
        finally:
            self.last = at, rows

    def current(self):
        return super().current() or ()


workers = Crew()


# ---- beside the tasks

def join(space, found, board, tasks, help, now):
    """One line for each worker and task of a workspace. Nobody is dropped: a worker without a task has a line, and so has a
    task in work whose worker cannot be seen.

    `board` holds all tasks, `tasks` those the page shows with their group, `help` the helpers of its chats."""
    titles = {t["id"]: t for t in board}
    working = [t for t in tasks if t["group"] == "working"]
    unsure = Counter(t["owner"] for t in tasks if t["group"] == "quiet" and "open" in t)
    rows, taken, lead = [], set(), None

    def add(worker, task=None, own=True, **more):
        row = {k: worker.get(k) for k in ("key", "ai", "name", "model", "effort", "usual", "since", "sign", "busy")}
        if task:
            row.update(task=task["id"], title=task["title"])
            # The owner of the task and what they left on the board. Somebody else who reviews it is neither.
            if own:
                taken.add(task["id"])
                # The process tells which AI it is. A board may still name another one.
                same = MAKERS.get(task["owner"].split(":")[0].lower(), row["ai"]) == row["ai"]
                row["name"] = worker.get("name") or (task["owner"] if same else None)
                event = task["at"] if task.get("group") == "working" and "silent" not in task else None
                row["sign"], row["since"] = max(filter(None, (row["sign"], event)), default=None), row["since"] or task.get("started")
        row.update(more, model=MODELS.get(row["model"], row["model"]))
        row["sign"] = min(row["sign"], now) if row["sign"] else None
        rows.append({k: v for k, v in row.items() if v is not None and v != []})
    shown = {t["id"]: t for t in tasks}
    for p in found:
        if p["space"] != space:
            continue
        if p["chat"] and TARGETS[p["chat"]].kind == "controller":
            lead = p
            continue
        ident, name = p["task"], p["name"]
        if ident:
            # The review of a ticket may have none of its own.
            first = ident if ident in titles else ident.removesuffix("R")
            review = {"review": True} if re.fullmatch(r".*\dR", ident) else {}
            if first in titles:
                task = shown.get(first) or {k: titles[first][k] for k in ("id", "title", "owner")}
                add(p, task, first == ident, **review)
            else:
                add({**p, "name": ident if HANDLE.fullmatch(ident) else None}, **review)
        elif p["chat"]:
            if p["busy"]:
                add({**p, "name": TARGETS[p["chat"]].title})
        else:
            mine = [t for t in working if name and t["owner"] == name]
            for task in mine:
                add(p, task)
            if not mine:
                add(p, **({"several": unsure[name]} if name and unsure[name] else {}))
    for number, h in enumerate(h for h in help if h["ended"] is None):
        worker = {"key": f"help-{number}", "ai": "claude", "name": h["title"], "since": h["since"], "sign": h["sign"], "busy": True,
                  "model": h.get("model"), "effort": h.get("effort"), "helper": True}
        mine = [t for t in working if h["title"] and t["owner"] == h["title"]]
        for task in mine:
            add(worker, task, helper=True)
        if not mine:
            add(worker, helper=True, **({"several": unsure[h["title"]]} if h["title"] and unsure[h["title"]] else {}))
    for task in working:
        if task["id"] not in taken:
            own = task["owner"] == "host" and space == "host"
            told = lead if own and lead else {}
            add({"key": "board-"+task["owner"], "ai": "claude" if own else MAKERS.get(task["owner"].split(":")[0].lower()), "busy": True,
                 "model": told.get("model"), "effort": told.get("effort")}, task, **({} if own else {"told": True}))
    # A worker that is open and does nothing comes last and is not counted.
    rows = [{**r, "idle": True} if r.get("busy") is not True and not (r.get("busy") is None and "task" in r) else r for r in rows]
    rows.sort(key=lambda r: ("idle" in r, "told" in r, -(r.get("since") or 0), r["key"], r.get("task", "")))
    people = {r["key"]: r for r in rows}.values()
    # Only a record on the board: perhaps an AI whose program is not looked for, perhaps somebody who has just finished.
    told = sum("told" in r for r in people)
    active = [r for r in people if "idle" not in r and "told" not in r]
    for r in rows:
        r.pop("busy", None)
    return {"rows": rows, "total": len(active), "idle": len(people)-len(active)-told, "told": told,
            "ais": dict(Counter(r.get("ai", "") for r in active).most_common()),
            "efforts": dict(sorted(Counter(r.get("effort", "") for r in active).items(), key=lambda e: EFFORTS.index(e[0]) if e[0] else 99)),
            "lead": lead and {k: MODELS.get(lead[k], lead[k]) for k in ("ai", "model", "effort")}}
