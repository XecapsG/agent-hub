"""Project signals. Transcript files are only listed and stat'ed."""
import json
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

from . import machine
from . import names, repos, targets
from .readonly import read_rows
from .shut import cover
from .system import command, fresh, read_text, timestamp

SEAT = re.compile(names.SEAT+r"@([a-z0-9-]+)\.service")


def project_for(cwd, projects):
    if not isinstance(cwd, str) or not cwd:
        return None
    # As text: thousands of folders are compared at every look, and paths as objects took most of its time.
    whole = lambda folder: os.path.join(os.path.normcase(folder), "")  # With a stroke at the end. On Windows also with one way to write it.
    path = whole(Path(cwd))
    return next((p["name"] for p in projects if path.startswith(whole(p["path"]))), None)


def agent_kind(argv):
    if not argv:
        return None
    entry = Path(argv[0]).name
    if entry in ("node", "nodejs", "bun") and len(argv) > 1:
        entry = Path(argv[1]).name
        if entry == "cli.js" and "claude-code/" in argv[1]:
            entry = "claude"
    if entry in ("claude", "claude-code", "claude-remote", "claude-remote-control", "claude-code-remote"):
        helper = "remote" in entry or "remote-control" in argv[1:2] or "--sdk-url" in argv
        return "Claude remote helper" if helper else "Claude"
    if entry in ("codex", "codex.js"):
        return "Codex"
    if entry == "agy":
        return "Gemini"
    if entry in ("gemini", "gemini.js"):
        return "Gemini"
    return None


def cgroup_unit(path):
    for line in read_text(path).splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1] in ("", "name=systemd"):
            unit = Path(parts[2]).name
            if unit.endswith(".service"):
                return unit
    return None


def processes(projects, now, proc=Path("/proc")):
    groups = {p["name"]: [] for p in projects}
    unmatched = []
    if machine.WINDOWS and proc == Path("/proc"):
        return groups, unmatched, False
    uptime = read_text(proc/"uptime").split()
    boot = now-float(uptime[0]) if uptime else None
    hz = machine.TICK
    parents = {}

    def lineage(pid):
        chain = []
        while pid > 1 and pid not in chain:
            chain.append(pid)
            if pid not in parents:
                stat = read_text(proc/str(pid)/"stat").rsplit(")", 1)[-1].split()
                parents[pid] = int(stat[1]) if len(stat) > 1 and stat[1].isdigit() else 0
            pid = parents[pid]
        return chain
    try:
        dirs = list(proc.iterdir())
    except OSError:
        return groups, unmatched, False
    for path in dirs:
        if not path.name.isdigit():
            continue
        try:
            with (path/"cmdline").open("rb") as fp:
                argv = fp.read(65536).decode(errors="replace").rstrip("\x00").split("\x00")
            kind = agent_kind(argv)
            if not kind:
                continue
            try:
                cwd = machine.process_folder(path/"cwd")
            except OSError:
                cwd = ""
            stat = read_text(path/"stat").rsplit(")", 1)[-1].split()
            if not stat or stat[0] in ("Z", "X"):
                continue  # It ended between cmdline and stat.
            start = boot + int(stat[19])/hz if boot is not None and len(stat) > 19 else None
            remote = None
            for i, arg in enumerate(argv):
                if arg == "--remote-control" or arg.startswith("--remote-control="):
                    remote = arg.partition("=")[2] or (argv[i+1] if i+1 < len(argv) and not argv[i+1].startswith("-") else "")
                    break
            pid = int(path.name)
            row = {"pid": pid, "kind": kind, "cwd": os.fsencode(cwd).decode("utf-8", "replace"), "start": start, "at": now, "remote": remote,
                   "_lineage": lineage(pid), "_unit": cgroup_unit(path/"cgroup"),
                   "_wrapper": Path(argv[0]).name in ("node", "nodejs", "bun")}
            project = project_for(cwd, projects)
            (groups[project] if project else unmatched).append(row)
        except (OSError, ValueError):
            continue
    # A native CLI may change folders after launch. Count it once in its own folder.
    buckets = [*groups.values(), unmatched]
    wrappers = {r["pid"]: (r, rows) for rows in buckets for r in rows if r["_wrapper"]}
    duplicate = set()
    for rows in buckets:
        for r in rows:
            parent, source = wrappers.get(parents.get(r["pid"]), (None, None))
            if parent and not r["_wrapper"] and parent["kind"] == r["kind"]:
                duplicate.add(parent["pid"])
                if source is rows and r["remote"] is None:
                    r["remote"] = parent["remote"]
    for rows in buckets:
        rows[:] = [r for r in rows if r["pid"] not in duplicate]
    return groups, unmatched, True


def tmux(projects, now, run):
    rows = {p["name"]: [] for p in projects}
    if machine.WINDOWS and run is command:
        return rows
    panes = run(["tmux", "list-panes", "-a", "-F",
                 "#{session_name} #{pane_id} #{pane_current_path} #{pane_pid}:#{window_activity}"])
    # A pane is an agent session only if it was started with an agent CLI. Panes running
    # other programs (e.g. a vite preview server) are listed but never reported as disconnected.
    starts = {}
    commands = run(["tmux", "list-panes", "-a", "-F", "#{pane_id} #{pane_start_command}"])
    for line in (commands or "").splitlines():
        pane_id, _, start = line.partition(" ")
        starts[pane_id] = bool(re.search(r"(^|[\s/\"'(;&|])(claude|codex|agy|gemini)(?:\\?[\"']|[\s;&|)]|$)", start))
    seen = set()
    # Without a server there are no panes. Only one that runs and does not answer leaves them unknown.
    if panes is None and not machine.WINDOWS and run(["pgrep", "-x", "-u", str(os.getuid()), "tmux: server"]):
        for project in projects:
            project["panes_ok"] = False
    for line in (panes or "").splitlines():
        # Pane IDs and PIDs delimit names and absolute paths that can contain spaces.
        match = re.fullmatch(r"(.+?)\s+(%[0-9]+)\s+(/.*?)\s+([0-9]+)(?::(\S*))?", line)
        if not match:
            continue
        session, pane, cwd, pid, stamp = match.groups()
        project = project_for(cwd, projects)
        if project and pane not in seen:
            seen.add(pane)
            rows[project].append({"session": session, "pane": pane, "cwd": cwd, "pid": int(pid), "at": now,
                                  "agent": starts.get(pane) if commands is None else starts.get(pane, True),
                                  "output_at": int(stamp) if stamp and stamp.isdigit() else None})
    return rows


def claude_sessions(projects, base):
    rows = {p["name"]: {"count": 0, "latest": None} for p in projects}
    encoded = sorted([(re.sub(r"[^a-zA-Z0-9]", "-", p["path"]), p["name"]) for p in projects],
                     key=lambda pair: -len(pair[0]))
    try:
        if machine.led_away(base.parent) or machine.led_away(base):
            raise OSError("linked session folder")
        dirs = list(base.iterdir())
    except OSError:
        return {name: {"count": None, "latest": None} for name in rows}
    for directory in dirs:
        matches = [(key, name) for key, name in encoded if directory.name == key or directory.name.startswith(key+"-")]
        if not matches or machine.led_away(directory):
            continue
        key, project = matches[0]
        if len(matches) > 1 and matches[1][0] == key:
            continue
        row = rows[project]
        try:
            for f in directory.glob("*.jsonl"):
                if not machine.led_away(f) and f.is_file():
                    at = f.stat().st_mtime
                    row["count"] += 1
                    row["latest"] = at if row["latest"] is None else max(at, row["latest"])
        except OSError:
            continue
    return rows


def codex_threads(projects, path):
    rows = {p["name"]: {"count": 0, "latest": None, "threads": []} for p in projects}
    try:
        threads = read_rows(path, "SELECT id,cwd,created_at,updated_at,title,archived FROM threads")
        for ident, cwd, created, updated, title, archived in threads:
            project = project_for(cwd, projects)
            if project:
                row = rows[project]
                at = timestamp(updated)
                row["count"] += 1
                if at is not None:
                    row["latest"] = max(at, row["latest"] or at)
                row["threads"].append({"id": ident, "created": timestamp(created), "at": at,
                                       "title": title, "archived": bool(archived)})
    except (sqlite3.Error, OSError):
        return {name: {"count": None, "latest": None, "threads": []} for name in rows}
    for row in rows.values():
        row["threads"] = sorted(row["threads"], key=lambda t: t["at"] or 0, reverse=True)[:12]
    return rows


def gemini_sessions(projects, home):
    """Antigravity (agy) conversations and Gemini CLI chats. Only ids, workspaces and times are read."""
    rows = {p["name"]: {"count": 0, "latest": None} for p in projects}
    seen = {}
    ok = False
    # The agy CLI and the Antigravity hub server keep mirrored summary databases.
    for name in ("antigravity-cli", "antigravity"):
        try:
            found = read_rows(home/".gemini"/name/"conversation_summaries.db",
                              "SELECT conversation_id,workspace_uris,last_modified_time FROM conversation_summaries")
        except (sqlite3.Error, OSError):
            continue
        ok = True
        for ident, uris, modified in found:
            try:
                paths = json.loads(uris) if uris else None
                first = paths[0] if isinstance(paths, list) and paths else None
                from urllib.request import url2pathname  # Only here: it is slow to load.
                cwd = url2pathname(urlparse(first).path) if isinstance(first, str) and first.startswith("file://") else None
            except (ValueError, TypeError, RecursionError):
                cwd = None
            at = timestamp(modified)
            before, last = seen.get(ident, (None, None))
            if last is not None and (at is None or last > at):
                seen[ident] = (before or cwd, last)
            else:
                seen[ident] = (cwd or before, at)
    for cwd, at in seen.values():
        project = project_for(cwd, projects)
        if project:
            row = rows[project]
            row["count"] += 1
            if at is not None:
                row["latest"] = max(at, row["latest"] or at)
    # Gemini CLI keeps one folder per project root with a chats/ folder of session files.
    try:
        folders = list((home/".gemini/tmp").iterdir())
        ok = True
    except OSError:
        folders = []
    for folder in folders:
        root, chats = folder/".project_root", folder/"chats"
        try:
            if machine.led_away(folder) or machine.led_away(root) or machine.led_away(chats) or not root.is_file():
                continue
            project = project_for(read_text(root).strip(), projects)
            if not project:
                continue
            row = rows[project]
            for f in chats.glob("*.json*"):
                if not machine.led_away(f) and f.is_file():
                    at = f.stat().st_mtime
                    row["count"] += 1
                    row["latest"] = max(at, row["latest"] or at)
        except OSError:
            continue
    if not ok:
        return {name: {"count": None, "latest": None} for name in rows}
    return rows


def unit_matches(path, working, exec_start):
    if working and Path(working).is_relative_to(path):
        return True
    return re.search(r"(?:^|[=\s'\";])" + re.escape(path) + r"(?=$|[/\s'\";])",
                     exec_start.replace(r"\x20", " ")) is not None


def cached_git(path, row, now):
    """Reuse the background pass, including its own reading time. Apply today's privacy rules."""
    if row is None and not repos.present(path):
        return {"state": "Not a repository", "at": now}
    if row is None or row.get("error"):
        return {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": (row or {}).get("at", now)}
    last = row.get("last") or {}
    private = targets.private(row["name"]) or (Path(path).name != row["name"] and targets.private(Path(path).name))
    branch = "Detached HEAD" if row["detached"] else row["branch"]
    return {"state": "No commits yet" if row["empty"] else "Has commits", "at": row["at"],
            "branch": None if private else branch, "subject": None if private else last.get("subject") or None,
            "commit": last.get("at", row.get("commit_at")), "dirty": row["changed"]+row["new"]+row["deleted"]}


def git_info(path, now):
    if not repos.present(path):
        return {"state": "Not a repository", "at": now}
    unknown = {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": now}
    if not repos.own(path) or (repos.run(path, "rev-parse", "--is-inside-work-tree") or b"").strip() != b"true":
        return unknown
    private = targets.private(Path(path).name)
    log = repos.run(path, "log", "-1", "--format=%ct" if private else "--format=%ct%x00%s")
    branch = None if private and log else repos.run(path, "symbolic-ref", "--short", "-q", "HEAD")
    calm = repos.unfiltered(path)
    status = None if calm is None else repos.run(path, "status", "--porcelain=v1", "-z", "--untracked-files=normal", "--ignore-submodules=dirty", more=calm)
    if not repos.present(path) or not repos.own(path):
        return unknown
    count = None
    if status is not None:
        records = iter(status.split(b"\x00"))
        count = 0
        for record in records:
            if record:
                count += 1
                if b"R" in record[:2] or b"C" in record[:2]:
                    next(records, None)
    when, _, subject = (log.decode("utf-8", "replace").strip() if log else "").partition("\x00")
    head = branch.decode("utf-8", "replace").strip() if branch else ""
    return {"state": "Has commits" if log else "No commits yet" if head and status is not None else "Unknown",
            "branch": None if private else (cover(head)[0] if head else ("Detached HEAD" if log else None)),
            "commit": timestamp(when), "subject": None if private or not log else (cover(subject)[0] or None),
            "dirty": count, "at": now}


ACTIVITY = {"running": "Running", "recent": "Recently active", "disconnected": "Disconnected", "idle": "Idle",
            "unknown": "Unknown", "service": "Not an agent service", "pane": "Not an agent pane"}


def activity(project, now, seconds):
    at = project["at"]
    if not fresh(at, now, seconds):
        return "unknown", at
    if project["processes"] or any(u["agent_pids"] for u in project["units"]):
        return "running", at
    if not project["proc_ok"]:
        return "unknown", at
    if any(p.get("agent", True) for p in project["panes"]) or any(u.get("agent_container") for u in project["units"]):
        return "disconnected", at
    signal = project["activity"]
    if signal is not None:
        return ("recent" if fresh(signal, now, seconds) else "unknown"), signal
    if project.get("panes_ok") is False or any(p.get("agent", True) is None for p in project["panes"]):
        return "unknown", at
    known = any(project[k]["count"] is not None for k in ("claude", "codex", "gemini"))
    return ("idle" if known else "unknown"), at


def session_activity(project, container, now, seconds):
    if container.get("agent_container") is False:
        return "service"
    if not fresh(project["at"], now, seconds) or not project["proc_ok"]:
        return "unknown"
    if container["agent_pids"]:
        return "running"
    if container.get("agent", True) is None:
        return "unknown"
    if container.get("agent") is False:
        return "pane"
    if "name" in container and "agent_container" not in container:
        return "unknown"  # Cached before units were classified.
    if container["pid"] is None and project["processes"]:
        return "unknown"
    return "disconnected"


def state(project, now, seconds):
    code, at = activity(project, now, seconds)
    return ACTIVITY[code], at


def session_state(project, container, now, seconds):
    return ACTIVITY[session_activity(project, container, now, seconds)]


def collect_projects(projects, associations, now, home, run=command, proc=Path("/proc"), git=None):
    groups, unmatched, proc_ok = processes(projects, now, proc)
    panes = tmux(projects, now, run)
    claude = claude_sessions(projects, home/".claude/projects")
    codex = codex_threads(projects, home/".codex/state_5.sqlite")
    gemini = gemini_sessions(projects, home)
    cached = {r["name"]: r for r in git["rows"]} if git is not None else None
    by_folder = {Path(p["path"]): p["name"] for p in projects}

    seats = targets.TARGETS.table()

    def seat_project(ident):
        target = seats.get(ident)
        if not target:
            return None
        # Discovery excludes linked project folders. A seat cannot claim the link destination.
        folder = target.folder
        if folder in by_folder:
            return by_folder[folder]
        if target.parent and (parent := seats.get(target.parent)):
            return by_folder.get(parent.folder)
        return None

    host = seats.get("host")
    acting = host.folder/".work/acting" if host else None
    if acting is not None:
        # Codex stand-in runs under <hub>/.work/acting/<target>-<id>/files, which project_for() maps to the hub folder.
        for source_name, rows in [*groups.items(), (None, unmatched)]:
            kept = []
            for r in rows:
                dest = source_name
                if r["cwd"] and (seat := SEAT.fullmatch(r["_unit"] or "")):
                    cwd = Path(r["cwd"])
                    if cwd.is_relative_to(acting) and (rel := cwd.relative_to(acting).parts) and re.fullmatch(seat[1]+r"-[0-9]+", rel[0]):
                        dest = seat_project(seat[1])
                if dest == source_name:
                    kept.append(r)
                else:
                    (groups[dest] if dest is not None else unmatched).append(r)
            rows[:] = kept
    members = {}
    for rows in [*groups.values(), unmatched]:
        for r in rows:
            if r["_unit"]:
                members.setdefault(r["_unit"], set()).add(r["pid"])
    owned = {r["pid"] for rows in groups.values() for r in rows}
    for p in projects:
        name = p["name"]
        local = groups[name]
        local_pids = {r["pid"] for r in local}
        other_pids = owned - local_pids
        units = []
        for unit, (working, exec_start, pid) in associations.items():
            unit_pids = members.get(unit, set())
            if seat := SEAT.fullmatch(unit):
                if seat_project(seat[1]) != name:
                    continue
                agent_container = True
                matched = unit_pids - other_pids
            else:
                if not (local_pids & unit_pids or unit_matches(p["path"], working, exec_start)):
                    continue
                agent_command = re.search(r"(?<![a-z0-9])(?:claude|codex|agy|gemini)(?![a-z0-9])", exec_start, re.I)
                matched = (local_pids & unit_pids) if (unit_pids & other_pids) else set(unit_pids)
                agent_container = bool(matched or agent_command)
            if agent_container:
                matched.update(r["pid"] for r in local if not r["_unit"] and pid in r["_lineage"])
            units.append({"name": unit, "pid": pid, "at": now, "agent_container": agent_container,
                          "agent_pids": sorted(matched)})
        for pane in panes[name]:
            pane["agent_pids"] = [r["pid"] for r in local if pane["pid"] in r["_lineage"]]
        p.update(at=now, processes=groups[name], proc_ok=proc_ok, panes=panes[name], claude=claude[name],
                 codex=codex[name], gemini=gemini[name], units=units,
                 git=git_info(p["path"], now) if cached is None else cached_git(p["path"], cached.get(name), now))
        times = [v for v in (p["claude"]["latest"], p["codex"]["latest"], p["gemini"]["latest"]) if v is not None]
        p["activity"] = max(times, default=None)
    for rows in [*groups.values(), unmatched]:
        for r in rows:
            del r["_wrapper"], r["_lineage"], r["_unit"]
    return unmatched
