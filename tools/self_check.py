"""Check the running Hub. Run with python3 -B tools/self_check.py as the Hub user.

No changes, external requests, transcripts, chat history or provider calls. Only
the private local socket, metadata and read-only databases. Some views can clear
records or pin reviews even on GET. Run those handlers locally with writes
refused. An incomplete check also exits 1. See the tests for offline examples.
"""

import argparse
from contextlib import closing, contextmanager
import http.client
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from hub import health, machine, readonly
from hub.crew import owned
from hub.engines import MODELS
from hub.store import Store

FAST = 2   # seconds for one local page request
LIMIT = 55
AI = {"codex": "codex", "claude": "claude", "agy": "gemini", "gemini": "gemini", "grok": "grok"}
EFFORT = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
MODEL = re.compile(r"(?:claude-|gemini-|gpt-|opus|sonnet|haiku|deepseek-)[a-zA-Z0-9.\[\]-]{0,48}")
STATE = ("active", "inactive", "failed", "reloading", "activating", "deactivating",
         "running", "dead", "busy", "idle", "offline", "gone", "unknown", "working", "quiet")
NUMERIC = (int, float)


class Audit:
    def __init__(self, now, tasks=False):
        self.now, self.ran, self.wrong, self.missed = now, 0, [], []
        self.tasks, self.notes, self.legacy, self.version = tasks, [], False, ""
        self.pending = None

    def moving(self, what, page, actual, at):
        """Cross-checks that can change while the page refreshes its worker cache."""
        if self.pending is None or page == actual:
            self.compare(what, page, actual, at)
        else:
            self.pending[what, page, actual] = at

    def age(self, at):
        if type(at) not in NUMERIC or not math.isfinite(at):
            return "age unknown"
        age = round(self.now-at)
        try:
            clock = time.strftime("%H:%M:%S UTC", time.gmtime(at))
        except (OverflowError, ValueError, OSError):
            return "invalid time"
        return f"{clock}, {age} s old" if age >= 0 else f"{clock}, {-age} s ahead"

    def compare(self, what, page, actual, at, observed=None, tolerance=0):
        """Only pass counts, constants and validated names here, never free text."""
        self.ran += 1
        if page == actual or (tolerance and type(page) in NUMERIC and abs(page-actual) <= tolerance):
            return
        if what.endswith(" time"):
            self.wrong.append(f"{what} shows {self.age(page)}, expected {self.age(actual)}.")
            return
        age = self.age(self.now if observed is None else observed)
        self.wrong.append(f"{what} shows {page} ({self.age(at)}), expected {actual} ({age}).")

    def skip(self, what, reason):
        self.missed.append(f"Could not check {what} because {reason}.")

    def try_read(self, what, read, *args):
        try:
            return read(*args)
        except Exception as exc:
            # Paths, SQL errors, command errors and HTTP bodies can all contain private words.
            reason = "the source timed out" if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else (
                "access was refused" if isinstance(exc, PermissionError) else
                "the source is missing" if isinstance(exc, FileNotFoundError) else
                "the database could not be read" if isinstance(exc, sqlite3.Error) else "the source could not be read")
            self.skip(what, reason)

    def recent(self, what, at, limit, *, shown=True):
        if type(at) not in NUMERIC or not math.isfinite(at):
            self.skip(what, "there is no reading time")
            return False
        current = -30 <= self.now-at <= limit
        if shown or current:
            self.compare(what+" age in seconds", round(self.now-at, 1),
                         round(self.now-at, 1) if current else f"-30 to {limit}", at)
        return current

    def finish(self):
        for line in (self.notes if self.tasks else [])+self.wrong+self.missed:
            print(line)
        print(f"{self.version}{self.ran} checks ran, {len(self.wrong)} faults, {len(self.missed)} checks could not run.")
        return int(bool(self.wrong or self.missed or not self.ran))


class ReadOnly(Store):
    """Use the Store's readers without its migrations, seeds or write transactions."""
    def __init__(self, path):
        self.path = path

    def writing(self):
        return False

    @contextmanager
    def db(self, write=False):
        if write:
            raise PermissionError
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.set_authorizer(self.allow)
            yield db

    @staticmethod
    def allow(op, table, field, *_):
        if op == sqlite3.SQLITE_READ and (table in ("seat_parts", "seat_files", "message_notes") or
                table == "seat_messages" and field not in ("seat", "id", "role", "at", "final", "handed", "delivered", "stopped")):
            return sqlite3.SQLITE_DENY
        if op == sqlite3.SQLITE_READ and ((table == "ask_notes" and field in ("about", "text", "said")) or
                (table == "asks" and field in ("question", "why", "words", "said", "meanwhile", "costs")) or
                (table == "projects" and field in ("purpose", "note"))):
            return sqlite3.SQLITE_IGNORE  # NULL in the local read-only handlers
        return sqlite3.SQLITE_OK

    def pin_versions(self, space, pairs):
        """Simulate the first pin of each pair in memory only. Never take the review write lock."""
        with self.db() as db:
            fixed = {key: json.loads(value) for key, value in db.execute(
                "SELECT name,value FROM cache WHERE name GLOB ?", ("frozen/"+space+"/*",))}
        for key, value in pairs:
            fixed.setdefault(key, value)
        return fixed

    def rows(self, sql):
        with self.db() as db:
            return db.execute(sql).fetchall()


# Every GET without a parameter in server.api, ultra.route and Handler.
DASH = "at hardware storage projects services queues spool issues plans requests quota build code opening user_units_ok"
FIELDS = {
    "dashboard": DASH, "ultra/host/dashboard": DASH+" asks reports spaces",
    "overview": "at spaces helpers working agents", "health/sessions": "at sessions limits",
    "usage": "now sources limits projects providers periods accounts hours minutes models modelMinutes spaces interval hide balance prompts notes",
    "load": "at projects other memory video graphics queue threads measured stuck every",
    "git": "at rows rest", "mcp": "at reading projects", "pet": "at targets",
    "look": "choice", "plugins": "plugins", "files": "projects", "client": "",
    "rules": "items guide review profiles studios", "reports": "items next unread",
    "asks": "asked boards unread decided hold", "contexts": "items live",
    "collaboration": "at spaces members pending",
}
ROWS = {
    "overview": {"spaces": "space crew questions"},
    "health/sessions": {"sessions": "id space chat role provider model name task started worked state level sign since compactions compacted used size reasons"},
    "pet": {"targets": "id title state answered"}, "git": {"rows": "at title"},
    "asks": {"asked": "id seat space later question options at", "boards": "space key later"},
    "contexts": {"items": "space role provider size default min max"},
    "reports": {"items": "id title space summary at links pictures fresh"},
    "plugins": {"plugins": "id parts name day limit"}, "files": {"projects": "key title space folder"},
    "mcp": {"projects": "key title space private"},
    "load": {"projects": "key space title share hour programs running waiting"},
    "usage": {"projects": None},
}
# Leave strings out of the decoder unless needed for an explicit comparison.
# In particular never decode the values of body, title, note, links, etc.
STRINGS = re.compile(rb'("(?:[^"\\]++|\\.)*+")(\s*:\s*)?')
KEEP = {b'"'+k.encode()+b'"' for k in "id key ai provider model effort space chat seat task group open state role unit scope path substate label owner level memory waits code revision updatedAt".split()}


def numbers(raw, git=False):
    allowed = -1

    def keep(m):
        nonlocal allowed
        if m[2]:
            allowed = m.end() if m[1] in KEEP or git and m[1] == b'"name"' else -1
            return m[0]
        return m[0] if m.start() == allowed else b'""'
    return json.loads(STRINGS.sub(keep, raw))


def contract(a, name, data):
    route = "overview/space" if name.startswith("overview/") else name
    path = "/api/"+name
    fields = "space at tasks stamp" if route == "overview/space" else FIELDS[route]

    if isinstance(data, dict):
        if route == "overview/space" and "problem" in data:
            a.skip(path, "the page reports an unreadable board")
            return False
        if (route == "load" or fields.startswith(DASH)) and "at" in data and data["at"] is None:
            a.skip(path, "the sampler has no first reading")
            return False

    if route == "usage" and a.legacy:
        fields = fields.replace(" modelMinutes", "")

    def needs(row, fields, where):
        if not isinstance(row, dict):
            a.skip(where, "the answer is not an object")
            return False
        missing = sorted(set(fields.split())-row.keys())
        a.compare(where+" missing fields", ", ".join(missing) or "none", "none", a.now)
        return not missing

    if not needs(data, fields, path):
        return False
    lists = ROWS.get(route, {})
    if route == "overview/space":
        lists = {"tasks": "id title owner group at"}
    if fields.startswith(DASH):
        lists = {"services": "unit scope state at substate", "projects": "at state activity_limit proc_ok"}
        needs(data["hardware"], "at gpus mem monitor sensors boots uptime load", path+" hardware")
        needs(data["storage"], "at disks devices", path+" storage")
        needs(data["hardware"].get("monitor"), "latest history", path+" monitor")
    if route == "usage":
        for i, account in enumerate(data["limits"].values()):
            if needs(account, "at windows", f"{path} account {i+1}"):
                for w in account["windows"]:
                    needs(w, "label used reset until", f"{path} window {i+1}")
    if route == "health/sessions":
        needs(data["limits"], "unit watch fresh", path+" limits")
    for key, required in lists.items():
        if not isinstance(data[key], list):
            a.skip(path+" "+key, "the answer is not a list")
            return False
        if required:
            for i, row in enumerate(data[key]):
                needs(row, required, f"{path} {key} row {i+1}")
    if route == "overview":
        for i, card in enumerate(data["spaces"]):
            if "problem" in card:
                a.skip(f"board {i+1}", "the page reports an unreadable board")
            else:
                needs(card, "counts total today yours calls stuck stops finished", path+f" card {i+1}")
            needs(card.get("crew"), "rows total idle told ais efforts lead", path+f" crew {i+1}")
    if route == "client":
        for row in (data, data.get("android", {})):
            if row.keys() & {"version", "size"}:
                needs(row, "version size", path+" installer")
    return True


def probe(a, get, name):
    start = time.monotonic()
    status, data = get(name)
    elapsed = time.monotonic()-start
    path = "/api/"+name
    a.compare(path+" HTTP status", status, 200, a.now)
    if elapsed > FAST:
        a.compare(path+" response seconds", round(elapsed, 3), f"at most {FAST}", a.now)
    if status == 200 and contract(a, name, data):
        return data
    a.skip(path+" data", "the response failed its checks")


class Local(http.client.HTTPConnection):
    def connect(self):
        from hub.names import RUN
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(RUN/"hub.sock"))


class Page:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        self.actor = cfg["owners"][0]

    @contextmanager
    def local(self, path, lane=False):
        from hub.names import HOST, ORIGIN, WAY
        if WAY != "tailscale":
            raise PermissionError
        headers = {"Host": "localhost", "Tailscale-User-Login": self.actor,
                   "X-Forwarded-Host": HOST, "X-Forwarded-Proto": "https"}
        with closing(Local("localhost", timeout=8 if lane else 4)) as link:
            if lane:
                # A new empty stream, no chat, watch, ticket or data attached.
                headers.update({"X-Hub": "1", "Origin": ORIGIN, "Content-Type": "application/json"})
                link.request("POST", path, json.dumps({"lane": os.urandom(16).hex()}), headers)
            else:
                link.request("GET", path, headers=headers)
            with link.getresponse() as response:
                yield response

    def get(self, name):
        path = "/api/"+name
        if name in ("asks", "ultra/host/dashboard", "collaboration"):
            from hub.server import api
            return 200, api(self.db, self.cfg, self.actor, "GET", path, {})
        with self.local(path) as r:
            if r.status != 200:
                return r.status, None
            return 200, numbers(r.read(32*1024*1024), name == "git")

    def phone(self):
        with self.local("/ultra") as r:
            return r.status, r.getheader("Referrer-Policy") == "same-origin"

    def lane(self):
        with self.local("/controller/lane", True) as r:
            if r.status != 200:
                return r.status, 0, False
            first = r.readline(4096)
            return 200, len(first.rstrip(b"\n")) if first.strip() == b"{}" else 0, r.readline(16) == b"\n"


def phone(a, page):
    policy = a.try_read("phone entry", page.phone)
    if policy:
        a.compare("Phone entry HTTP status", policy[0], 200, a.now)
        a.compare("Phone sends the same origin", policy[1], True, a.now)
    stream = a.try_read("chat stream and heartbeat", page.lane)
    if stream:
        code, size, beat = stream
        a.compare("Chat stream HTTP status", code, 200, a.now)
        if code == 200:
            a.compare("Chat stream first line bytes", size, max(2048, size), a.now)
            a.compare("Chat stream heartbeat", beat, True, a.now)
        else:
            a.skip("chat heartbeat", "the stream did not open")


def workspace(folders, cwd):
    path = Path(cwd)
    if not path.is_absolute() or ".." in path.parts:
        return None
    return next((folders[p] for p in (path, *path.parents) if p in folders), None)


def settings(program, raw):
    """Filter NUL-separated launch options at the source. Keep no arguments."""
    model = effort = None
    kind, resumed = "", None
    take = b""
    for word in raw.partition(b"\0")[2].split(b"\0"):
        if word == b"--":
            break
        if take:
            key, value, take = take, word, b""
        else:
            key, eq, value = word.partition(b"=")
            if key in (b"--model", b"-m", b"--effort", b"-c", b"--config") and not eq:
                take = key
                continue
            if key in (b"exec", b"resume", b"app-server", b"mcp-server", b"exec-server", b"mcp", b"--print") and not kind:
                kind = key.decode()
            if key == b"-p" and program == "claude" and not kind:
                kind = "--print"
        if program == "codex" and (key == b"resume" or resumed == ""):
            if key == b"resume":
                resumed = ""
            elif re.fullmatch(rb"[0-9a-f-]{36}", word):
                resumed = health.reference("codex", word.decode())
        if key in (b"-c", b"--config") and program == "codex":
            field, _, value = value.partition(b"=")
            key = {b"model": b"--model", b"model_reasoning_effort": b"--effort"}.get(field.strip())
            value = value.strip().strip(b"\"'")
        if key in (b"-m", b"--model") and len(value) < 65:
            candidate = value.decode("ascii", "replace")
            if MODEL.fullmatch(candidate):
                model = candidate
        if key == b"--effort" and value.decode("ascii", "replace") in EFFORT:
            effort = value.decode()
    if program == "gemini" and model and model.rpartition("-")[2] in EFFORT:
        model, _, effort = model.rpartition("-")
    return {"model": model, "effort": effort, "kind": kind, "resumed": resumed or None}


def processes(a, proc, folders):
    """Read process identities first. Resolve ancestry even across shell wrappers."""
    boot = int(re.search(r"^btime (\d+)$", (proc/"stat").read_text(), re.M)[1])
    tick = machine.TICK
    found, parents, lines = {}, {}, {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            if not machine.mine(entry.stat()):
                continue
            fields = (entry/"stat").read_text().rsplit(")", 1)[1].split()
            parents[pid] = int(fields[1])
            name = (entry/"comm").read_text().strip()
            if name == "node" and fields[0] != "Z":
                # Field 24 gives resident pages. Use the budget of a whole seat.
                size = int(fields[21])*machine.PAGE
                a.ran += 1
                if size > 64*2**30:
                    a.wrong.append(f"Node PID {pid} uses {size/2**30:.4g} GiB of memory (over 64 GiB).")
            ai = AI.get(name)
            if not ai or fields[0] == "Z":
                continue
            cwd = machine.process_folder(entry/"cwd")
            since = boot+int(fields[19])/tick
            unit = next((part for part in (entry/"cgroup").read_text().strip().split("/")[::-1] if part.endswith(".service")), "")
            with (entry/"cmdline").open("rb") as f:
                line = f.read(65536)
            told, lines[pid] = settings(ai, line), line.partition(b"\0")[2]
            space = owned(unit)[0]  # A closed box can lie outside the project's folder.
            found[pid] = dict(pid=pid, key=f"{pid}-{int(since)}", start=fields[19], space=workspace(folders, cwd) or (space if space in folders.values() else None),
                              cwd=cwd, ai=ai, unit=unit, since=since, **told)
        except (FileNotFoundError, ProcessLookupError):
            if entry.exists():
                a.skip(f"process {pid}", "its metadata is missing")
        except (OSError, ValueError, IndexError):
            a.skip(f"process {pid}", "its metadata is unreadable")
    for pid, item in found.items():
        parent, item["inner"] = pid, False
        for _ in range(64):
            parent = parents.get(parent)
            if not parent:
                break
            if parent in found and found[parent]["ai"] == item["ai"]:
                # A run of its own that a controller has started is a worker like any other.
                item["inner"] = item["kind"] not in ("exec", "--print") or lines[parent] == lines[pid]
                break
    return found


def claude(a, home, procs, pins, proc, folders):
    sessions = {}
    for p in (home/".claude/sessions").iterdir():
        if not re.fullmatch(r"\d{1,10}\.json", p.name):
            continue
        pid = int(p.stem)
        item = procs.get(pid)
        try:
            # Claude can run under a launcher with another process name.
            if not item or item["ai"] != "claude":
                folder = proc/p.stem
                if not folder.exists() or not machine.mine(folder.stat()):
                    continue
                fields = (folder/"stat").read_text().rsplit(")", 1)[-1].split()
                if len(fields) < 20 or fields[0] == "Z":
                    continue
                item = {"pid": pid, "start": fields[19], "space": None}
            info = p.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                raise ValueError
            rec = json.loads(p.read_bytes())
            if rec["pid"] != pid or str(rec["procStart"]) != item["start"]:
                continue  # This PID has since been reused.
            if isinstance(rec.get("cwd"), str):
                item["space"] = item["space"] or workspace(folders, rec["cwd"])
            # Claude Code has more words than "idle", as while only a background command runs. The Hub counts "busy" alone as work.
            if not re.fullmatch("[0-9a-f-]{36}", rec["sessionId"]) or not re.fullmatch("[a-z_-]{1,24}", rec["status"]):
                raise ValueError
            key = health.reference("claude", rec["sessionId"])
            if key in sessions:
                a.compare("Claude processes on one session", 2, 1, a.now)
            if type(rec.get("statusUpdatedAt")) in NUMERIC:
                item["changed"] = rec["statusUpdatedAt"]/1000
            item.update(chat=pins.get(key), busy=rec["status"] == "busy", ref=key)
            if item["space"] or item["chat"]:
                sessions[key] = item
        except (OSError, ValueError, TypeError, KeyError):
            a.skip(f"Claude session for PID {pid}", "its metadata is invalid")
    return sessions


def codex(home, folders, now, shifts=None):
    """No condition on a name or a title. Latest turn by ordinal, not max of open start times."""
    folder = home/".codex"
    columns = {"threads": {"id", "cwd", "model", "reasoning_effort", "archived", "updated_at", "source"}}
    threads = readonly.read_rows(folder/"state_5.sqlite",
        "SELECT id,cwd,model,reasoning_effort,updated_at,source IN ('exec','cli'),source='vscode' "
        "FROM threads WHERE archived=0 AND updated_at>? AND source IN ('vscode','exec','cli')",
        (now-86400,), columns)
    found = {k: dict(key=health.reference("codex", k), space=space, ai="codex", cwd=cwd,
                     model=model, effort=effort, sign=at, updated=at, direct=direct, app=app)
             for k, cwd, model, effort, at, direct, app in threads if (space := workspace(folders, cwd))}
    history = folder/"thread_history_1.sqlite"
    for start in range(0, len(found), 400):
        keys = list(found)[start:start+400]
        marks = ",".join("?"*len(keys))
        turns = readonly.read_rows(history, "SELECT thread_id,started_at,completed_at,duration_ms FROM thread_turns "
                                   f"WHERE thread_id IN ({marks}) ORDER BY thread_id,started_at,rollout_ordinal", keys, health.NUMBERS)
        for k, began, end, ms in turns:
            item = found[k]
            seconds = (ms or 0)/1000 if end is not None else 0
            item.update(since=began, ended=end, busy=end is None, worked=item.get("worked", 0)+seconds, cuts=0)
        items = readonly.read_rows(history, "SELECT thread_id,max(created_at_ms),"
                                   "count(DISTINCT CASE WHEN item_type='contextCompaction' THEN created_at_ms END) "
                                   f"FROM thread_items WHERE thread_id IN ({marks}) GROUP BY thread_id", keys, health.NUMBERS)
        for k, last, count in items:
            item = found[k]
            item.update(sign=max(item["sign"], (last or 0)/1000), cuts=count)
    # A project can have many unnamed app turns. Only its current shift identifies the controller.
    leaders = {space: health.reference("codex", thread) for space, (_, _, thread) in (shifts or {}).items() if thread}
    for item in found.values():
        if item["app"] and item["key"] == leaders.get(item["space"]):
            item["controller"] = True
        item["sign"] = max(item["sign"], item.get("since") or 0)
    return list(found.values())


def command(args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=4, stdin=subprocess.DEVNULL).stdout


def voice(a, run=command):
    """Only recording reports from this Hub in the last day. Never print a journal line."""
    from hub.names import SLUG

    try:
        lines = run(["journalctl", "--user", "-u", SLUG+"-hub.service", "--since=24 hours ago",
                     "--no-pager", "-o", "cat", "--grep=^voice [{]", "-n", "10"])
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1 and not exc.stderr:  # No matching entries.
            return
        raise
    total = bad = empty = 0
    for line in lines.splitlines():
        if not line.startswith("voice {"):
            continue
        report = json.loads(line[6:])
        if report.get("reason") == 6:
            continue
        total += 1
        bad += report["outcome"] != "text" or report.get("english") == "failed"
        empty += report.get("reason") == 1
    if total >= 5:
        a.ran += 1
        if bad*2 > total:
            a.wrong.append(f"Voice had trouble in {bad} of {total} recent recordings ({empty} empty final replies).")


def versions(a, page, dash, folder, run=command):
    """Older servers expose a build ID and the last sampled Git head, not the loaded Python revision."""
    def commit(value):
        return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{7,64}", value) else None

    row = next((r for r in page["rows"] if r.get("name") == folder.name), {})
    live = commit(dash.get("revision")) or commit((row.get("last") or {}).get("id"))
    own = commit(run(["git", "--no-optional-locks", "-C", str(ROOT), "rev-parse", "HEAD"]).strip())
    build = commit(dash.get("code")) or "unknown"
    a.legacy = bool(live and live.startswith("9426863"))
    source = "running commit" if dash.get("revision") else "sampled Git head"
    if not live or not own or not (own.startswith(live) or live.startswith(own)):
        a.version = f"Hub build {build}, {source} {live or 'unknown'}, checker checkout {own or 'unknown'}. "


def service_id(name):
    return name if name.endswith(".service") else name+".service"


def units(scope, configured, run=command, changed=None):
    base = ["systemctl", "--no-pager"]+(["--user"] if scope == "user" else [])
    wanted = {service_id(name) for name in configured}
    if scope == "user":
        for line in run(base+["list-unit-files", "--type=service", "--state=enabled", "--no-legend"]).splitlines():
            parts = line.split()
            if parts and parts[0].endswith(".service") and not parts[0].endswith("@.service"):
                wanted.add(parts[0])
    names = sorted(wanted)+(["*.service"] if scope == "user" else [])
    rows = {}
    if names:
        out = run(base+["show", "-p", "Id,ActiveState,SubState,UnitFileState,LoadState,StateChangeTimestampMonotonic", "--", *names])
        for block in out.strip().split("\n\n"):
            props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            name = props["Id"]
            stamp = props.get("StateChangeTimestampMonotonic", "")
            if changed is not None and stamp.isdigit() and int(stamp):
                changed[name] = time.time()-time.monotonic()+int(stamp)/1e6
            if props.get("UnitFileState") in ("enabled", "enabled-runtime"):
                wanted.add(name)
            rows[name] = (props["ActiveState"], props["SubState"])
    return rows, wanted


def services(a, scope, result, dash, changed=None):
    states, wanted = result
    page = {service_id(r["unit"]): r for r in dash["services"] if r["scope"] == scope}
    if scope == "user" and not dash["user_units_ok"]:
        a.skip("user services on the page", "the Hub could not list them")
    for i, name in enumerate(sorted(page.keys() | wanted)):
        what = f"{scope} service {name}" if re.fullmatch(r"[a-zA-Z0-9_.@-]{1,80}\.service", name) else f"{scope} service {i+1}"
        if name not in states:
            a.skip(what, "systemd gave no state")
            continue
        if name not in page:
            if not (a.legacy and scope == "user" and "@" in name):
                a.compare(what, "missing", states[name][0], dash["at"])
            continue
        row = page[name]
        if (changed or {}).get(name, 0) > row["at"] and (row["state"], row["substate"]) != states[name]:
            a.skip(what+" state", "the service changed after the page sample")
            continue
        for key, value in zip(("state", "substate"), states[name]):
            if row.get(key) != value:
                a.compare(what+" "+key, row[key] if row.get(key) in STATE else "unknown", value, row["at"])
            else:
                a.ran += 1


def jobs(states, kinds):
    for unit, (state, _) in states.items():
        if state != "active":
            continue
        for space, prefix, pattern, ai, suffix in kinds:
            match = re.fullmatch(re.escape(prefix)+"("+pattern+r")\.service", unit)
            if match:
                yield {"space": space, "unit": unit, "ai": ai, "task": None if ai else match[1]+suffix}


def job_tickets(a, jobs, rules, targets):
    """A job may have an arbitrary service name. Only take the ticket before the first pipe."""
    for job in jobs:
        if not job["ai"]:
            continue
        for space, group in rules:
            if space != job["space"] or space not in targets:
                continue
            for prefix, pattern, _, notes in group:
                match = re.fullmatch(re.escape(prefix)+"("+pattern+r")\.service", job["unit"])
                if not match:
                    continue
                if not notes:
                    job["review"] = True
                    continue
                root = targets[space].folder
                try:
                    path = max(root.glob(notes+"/"+match[1]+"/ABOUT"), key=lambda p: p.stat().st_mtime)
                    if path.resolve() != path or not path.is_file():
                        raise ValueError
                    with path.open("rb") as file:
                        raw, sep, _ = file.read(52).partition(b"|")
                    if sep and re.fullmatch(rb"[A-Z][A-Za-z0-9_-]{0,47}", raw.strip()):
                        job["task"] = raw.strip().decode()
                except (ValueError, OSError):
                    pass
                if not job["task"]:
                    a.skip(space+" "+job["ai"]+" job ticket", "there is no readable ticket beside the job")


def check_model(a, label, row, actual, at, sign):
    for key in ("ai", "model", "effort"):
        want, got = actual.get(key), row.get(key)
        if not want:
            continue
        allowed = (lambda s: s in EFFORT) if key == "effort" else (
            (lambda s: s in (*AI.values(), "deepseek")) if key == "ai" else
            (lambda s: s in MODELS.values() or bool(MODEL.fullmatch(s))))
        want = MODELS.get(want, want)
        got = MODELS.get(got, got)
        if allowed(want):
            a.compare(label+" "+key, got if got and allowed(got) else "unknown", want, at, sign)


def ticket(key, ids):
    # A service or a thread can name a part of a ticket. Exact board IDs win.
    base = re.sub(r"(?<=\d)[A-Za-z]+$", "", key or "")
    return base if key not in ids and base in ids else key


def review_parent(code):
    return code.rsplit("R", 1)[0] if re.fullmatch(r".*\dR|T\d+R\d+", code or "") else code


def links(home, targets, jobs, threads):
    """Only structured workspace prefixes. Discard everything except a matching service ticket."""
    units = {(j["space"], j["task"]): j for j in jobs if j.get("task") and not j["ai"]}
    if not units or not threads:
        return
    spaces = {targets[s].title: s for s, _ in units if s in targets}
    if not spaces:
        return
    clause = " OR ".join("name>=? AND name<?" for _ in spaces)
    names = readonly.read_rows(home/".codex/state_5.sqlite",
        "SELECT id,name FROM threads WHERE archived=0 AND source='vscode' AND ("+clause+")",
        [v for t in spaces for v in (t+" · codex:", t+" · codex;")],
        {"threads": {"id", "name", "source", "archived"}})
    active = {t["key"]: t for t in threads if t.get("busy") and not t.get("controller")}
    parents = [(space, review_parent(code)) for space, code in units]
    named = {}
    for ident, name in names:
        title, _, rest = name.partition(" · ")
        seat, _, code = rest.partition(" · ")
        pair = spaces.get(title), code
        if pair not in units and pair not in parents:
            continue
        key = health.reference("codex", ident)
        if key in active and active[key]["space"] == pair[0] and re.fullmatch("codex:[A-Za-z0-9_-]{1,30}", seat):
            named.setdefault(pair, []).append(key)
    # Prefer an exact review ticket. A parent ticket alone must identify just one unit and one turn.
    for (space, code), unit in units.items():
        keys = named.get((space, code))
        parent = space, review_parent(code)
        if not keys and parents.count(parent) == 1:
            keys = named.get(parent)
        if keys and len(keys) == 1 and active[keys[0]]["since"] >= int(unit.get("changed", 0)):
            unit["thread"] = keys[0]
            active[keys[0]]["unit"] = unit["unit"]


def link_helpers(db, targets, threads):
    """A hidden Codex turn can appear under its helper row instead of exposing its thread key."""
    if not threads:
        return
    # Helpers starting together are numbered by identifier, including helpers of other kinds.
    active = {(t["space"], t["key"]): t for t in threads if t.get("app") and not t.get("controller")}
    for seat, ref, since, number in db.rows(
            "SELECT seat,ident,started,n FROM (SELECT seat,ident,kind,started,"
            "row_number() OVER (PARTITION BY seat,started ORDER BY ident) AS n FROM helpers WHERE ended IS NULL) "
            "WHERE kind='codex'"):
        if seat in targets and (turn := active.get((targets[seat].parent or seat, ref))):
            turn["helper_key"] = f"help-{seat}-{since}-{number}"


def workers(a, space, card, at, procs, threads, jobs, controllers, stand_in=False):
    """Rows may repeat for different tickets. A key counts once per worker."""
    crew = card["crew"]
    shown = {}
    seen = set()
    inactive = ("idle", "unknown", "told")
    for row in crew["rows"]:
        key = row["key"]
        pair = (key, row.get("task"))
        if pair in seen:
            a.compare(space+" duplicate worker and task", 2, 1, at)
        seen.add(pair)
        flags = {kind for kind in inactive if row.get(kind)}
        if len(flags) > 1 or key in shown and flags != {kind for kind in inactive if shown[key].get(kind)}:
            a.compare(space+" worker states", "conflicting", "consistent", at)
        shown[key] = row
    active = {k for k, r in shown.items() if not any(r.get(kind) for kind in inactive)}
    a.compare(space+" workers counted", crew["total"], len(active), at)
    for kind in inactive:
        a.compare(space+" workers "+kind, crew.get(kind, 0), sum(bool(r.get(kind)) for r in shown.values()), at)
    if crew.get("partial"):
        a.skip(space+" worker coverage", "the page reports an incomplete list")
    live_keys = {p["key"] for p in (procs or {}).values() if p["ai"] == "gemini"}
    live_keys.update(k for k in shown for j in jobs if k.startswith(j["unit"]+"-"))
    linked_keys = {j["thread"] for j in jobs if j["space"] == space and j.get("thread")}
    for i, key in enumerate(sorted(active)):
        row = shown[key]
        if not row.get("model") or not row.get("effort"):
            missing = " and ".join(k for k in ("model", "effort") if not row.get(k))
            a.skip(f"{space} worker {i+1} {missing}", "the page has no value")
        if key not in live_keys and row.get("sign") and (row["sign"] > at+30 or at-row["sign"] >= 600 and key not in linked_keys):
            if re.fullmatch("[0-9a-f]{24}", key) and row["sign"] <= at:
                a.moving(space+" worker "+key[:12]+" activity", "counted", "stale", row["sign"])
            else:
                a.compare(f"{space} worker {i+1} activity", "counted", "stale", row["sign"])
    for ai in set(AI.values()) | {"deepseek"}:
        a.compare(f"{space} {ai} count", crew["ais"].get(ai, 0), sum(shown[k].get("ai") == ai for k in active), at)
    lead = crew.get("lead")
    if stand_in and lead:
        a.moving(space+" controller is Codex", lead.get("ai") == "codex", True, at)
    expected = set()
    direct = []
    if procs is not None:
        leaders = [p for p in procs.values() if p.get("chat") == space]
        if controllers and not stand_in:
            if not leaders and not lead:
                a.skip(space+" controller", "there is no pinned running session")
            a.compare(space+" controller count", int(bool(lead)), len(leaders), at)
            if lead and leaders:
                check_model(a, space+" controller", lead, leaders[0], at, a.now)
        for p in procs.values():
            if p["space"] != space or p.get("chat") == space or p.get("chat") and not p.get("busy"):
                continue
            if p["kind"] in ("app-server", "mcp-server", "exec-server", "mcp") or p["inner"] and not p.get("ref"):
                continue
            key = p["key"]
            if any(j["unit"] == p["unit"] and j["ai"] for j in jobs):
                key = next((k for k in shown if k.startswith(p["unit"]+"-")), key)
            expected.add(key)
            label = f"{space} {p['ai']} PID {p['pid']}"
            if p["ai"] == "codex":
                direct.append((p, key))
            if key not in shown and at < (p.get("since") or 0) <= a.now:
                a.skip(label, "the process started after the overview")
            elif key not in shown:
                a.moving(label, "missing", "present", at)
            else:
                check_model(a, label, shown[key], p, at, a.now)
                busy = p.get("busy", True if p["kind"] in ("exec", "--print") else None)
                if busy is not None:
                    a.compare(label+" busy", key in active, busy, at)
    for j in jobs:
        if j["space"] != space:
            continue
        if j["ai"]:
            matches = [k for k in shown if k.startswith(j["unit"]+"-")]
            expected.update(matches)
        else:
            linked = j.get("thread")
            task = shown.get(linked, {}).get("task")
            tickets = (j["task"], review_parent(j["task"]))
            if task and task not in tickets and ticket(j["task"], {task}) != task:
                a.compare(space+" "+j["unit"]+" task", "different ticket", "matching ticket", at)
            matches = [r for r in crew["rows"] if not r.get("told") and
                       (r["key"] == linked or not linked and r.get("task") in tickets or
                        any(p["unit"] == j["unit"] and p["key"] == r["key"] for p in (procs or {}).values()))]
        if not matches and j.get("changed", 0) > at:
            a.skip(space+" "+j["unit"], "the service changed after the overview")
        elif j["ai"] or not matches:
            a.moving(space+" "+j["unit"]+" workers", len(matches), 1, at)
    if threads is not None:
        unmatched = []
        for t in threads:
            if t["space"] != space or not t.get("busy") or t["sign"] > a.now+30:
                continue
            if a.now-t["sign"] >= 600 and t["key"] not in linked_keys:
                continue
            key = t["key"]
            if t.get("controller"):
                expected.add(key)  # Check this row once, separately from ordinary workers below.
                a.moving(space+" Codex controller also listed as worker", key in shown, False, at)
                a.moving(space+" Codex controller visible", bool(lead), True, at)
                if lead:
                    check_model(a, space+" controller", lead, t, at, t["sign"])
                continue
            label = space+" Codex turn "+key[:8]
            alias = t.get("helper_key")
            if alias in shown and shown[alias].get("helper"):
                a.moving(label+" duplicate helper", key in shown, False, at)
                if key not in shown:
                    key = alias
            process = next((k for p, k in direct if p.get("resumed") == key), None)
            if process:
                if key in shown and process in shown:
                    a.compare(label+" rows", 2, 1, at)
                key = process
            if t["direct"] and not process and key not in shown:
                options = [(p, k) for p, k in direct if p["cwd"] == t["cwd"]]
                if procs is None:
                    a.skip(label, "processes were unreadable")
                    continue
                if options:
                    match = min(options, key=lambda pair: abs(pair[0]["since"]-t["since"]))
                    direct.remove(match)
                    key = match[1]
            expected.add(key)
            if key not in shown and t.get("app") and not t.get("unit") and crew.get("other"):
                unmatched.append(t)
                continue
            a.moving(label+" active", key in active, True, at)
            if key in shown:
                check_model(a, label, shown[key], t, at, t["sign"])
        if crew.get("other"):
            a.compare(space+" unmatched Codex turns", crew["other"], len(unmatched), at)
    for key, row in shown.items():
        if key in expected or row.get("told") or row.get("helper") or key.startswith("board-"):
            continue
        if (procs is not None and re.fullmatch(r"[0-9]+-[0-9]+", key) or
                threads is not None and re.fullmatch("[0-9a-f]{24}", key)):
            a.moving(space+" worker "+key[:12], "present", "absent", at)


def stable(a, sample):
    """Look once now. The second look comes at the very end, because its wait would set all other pages and records apart."""
    first = a.pending = {}
    try:
        sample(a, False)
    finally:
        a.pending = None
    return first


def lasting(a, sample, first):
    """Wait once for all workspaces. Keep only the same disagreement on both readings."""
    from hub.signs import KEEP
    if not first:
        return
    time.sleep(KEEP+1)
    second = Audit(time.time())
    second.pending = {}
    sample(second, True)
    a.missed.extend(m for m in second.missed if m not in a.missed)
    for key in first:
        if key in second.pending:
            a.compare(*key, first[key])


def confirm(a, page, data, running, read):
    """Recheck a disagreement across the sampler boundary, only after successful reads."""
    if running is None:
        return data, running

    def states(rows):
        return {r["id"]: r["state"] == "busy" for r in rows["sessions"]
                if r["provider"] == "claude" and r["state"] in ("busy", "idle")}

    if states(data) == {k: p["busy"] for k, p in running.items()}:
        return data, running
    time.sleep(2)
    again = a.try_read("second session sample", probe, a, page.get, "health/sessions")
    if again is None:
        return data, None
    now = a.try_read("second Claude sample", read)
    return again, now


def sessions(a, data, db, threads, running):
    at, rows = data["at"], data["sessions"]
    a.recent("Session sampler", at, 90)
    if data.get("codex_ok") is False:
        a.skip("Codex session list", "the page reports an incomplete reading")
    by_id = {r["id"]: r for r in rows}
    a.compare("Unique session rows", len(by_id), len(rows), at)
    # A controller can compact after the page has answered. Keep the count before the check as a lower bound.
    with db.db() as conn:
        cuts = {ref: (total, moving) for ref, total, moving in conn.execute(
            "SELECT ref,count(*),sum(at>? AND at<=?) FROM session_compactions GROUP BY ref", (a.now, time.time()))}
    for i, row in enumerate(rows):
        ref = row["id"]
        what = "Session "+ref[:8] if isinstance(ref, str) and re.fullmatch("[0-9a-f]{24}", ref) else f"Session {i+1}"
        if row["provider"] == "claude":
            role = row.get("role")
            space = row.get("space")
            what = "Claude "+(role+" " if role in ("controller", "agent", "worker", "reviewer") else "")+what
            if isinstance(space, str) and re.fullmatch("[a-z][a-z0-9-]{0,40}", space):
                what = space+" "+what
        count = row["compactions"]
        if row["provider"] == "claude" and (count is not None or row["id"] in cuts):
            total, moving = cuts.get(ref, (0, 0))
            expected = count if type(count) is int and total-moving <= count <= total else total
            a.compare(what+" compactions", count, expected, at)
        if count is not None:
            level = "fresh" if count >= 10 else "watch" if count >= 3 else None if row["since"] else "fine"
        else:
            level = "watch" if (row["worked"] or 0) >= 43200 else None
        a.compare(what+" level", row["level"] if row["level"] in ("watch", "fine", "fresh", None) else "invalid", level, at)
        if row["state"] == "busy" or row["provider"] == "codex" and row["state"] == "idle":
            a.recent(what+" signal", row["sign"], 90 if row["provider"] == "claude" else 600)
        if row["provider"] == "claude" and row["state"] in ("busy", "idle") and running is not None:
            a.compare(what+" process", "present", "present" if row["id"] in running else "missing", at)
    for key, item in (running or {}).items():
        row = by_id.get(key, {})
        state = row.get("state")
        expected = "busy" if item["busy"] else "idle"
        if state != expected and at and at < (item.get("changed") or 0) <= a.now+30:
            a.skip(f"Claude PID {item['pid']} health", "the status changed after the sample")
        else:
            a.compare(f"Claude PID {item['pid']} health", state if state in STATE else "unknown", expected, at)
        if item.get("chat"):
            a.compare(item["chat"]+" session linked", row.get("chat") == item["chat"], True, at)
    for thread in threads or ():
        key = thread["key"]
        label = thread["space"]+" Codex session "+key[:8]
        row = by_id.get(key)
        # Health uses the thread update. Crew also sees item and turn times.
        sign = thread.get("updated", thread.get("sign"))
        if data.get("codex_ok") is False or at is None:
            if row:
                claims = row["state"] in ("busy", "idle") or row["worked"] is not None or row["compactions"] is not None
                a.compare(label+" claims without a sample", claims, False, at)
            continue
        if any(at < (thread.get(field) or 0) <= a.now for field in ("since", "ended")):
            a.skip(label, "the turn changed after the sample")
            continue
        if not row:
            a.compare(label, "missing", "present", at, sign)
            continue
        if "busy" not in thread:
            a.skip(label, "no turns were recorded")
            continue
        if row["state"] is None and row["worked"] is None and row["compactions"] is None:
            a.skip(label, "the page has no turn history")
            continue
        a.compare(label+" compactions", row["compactions"], thread["cuts"], at, sign)
        if sign is None:
            a.skip(label+" working time", "there is no last signal")
            continue
        current = -30 <= a.now-sign <= 600
        if current:
            state = row["state"]
            a.compare(label+" state", state if state in STATE else "unknown",
                      "busy" if thread["busy"] else "idle", at, sign)
        until = (at or a.now) if current else sign
        worked = thread["worked"]+(max(0, until-thread["since"]) if thread["busy"] else 0)
        a.compare(label+" seconds worked", row["worked"], int(worked), at, sign, 90)


def chats(a, pet, context, db, targets, running, system, unit, shifts=None, home=None):
    states = {r["id"]: r["state"] for r in pet["targets"]}
    bridges = {k: (s, t) for k, s, t in db.rows("SELECT id,state,sign FROM bridges WHERE closed IS NULL")}
    # A legacy store may only have timestamps. Never echo a malformed string from the cache.
    fields = "NULL,NULL"
    if context and any(r[1] == "value" for r in db.rows("PRAGMA table_info(cache)")):
        fields = ",".join(f"CASE WHEN json_valid(value) THEN CAST(json_extract(value,'$.{k}') AS INTEGER) END"
                          for k in ("used", "size"))
    readings = {name: (at, used, size) for name, at, used, size in db.rows(
        f"SELECT name,at,{fields} FROM cache WHERE name LIKE 'context/live/%'")}
    # Older databases have no stop action. Inspect column names, never migrate the store.
    stop = " AND stopped IS NULL" if any(r[1] == "stopped" for r in db.rows("PRAGMA table_info(seat_messages)")) else ""
    silent = dict(a.try_read("delivery times", db.rows,
        "SELECT seat,min(at) FROM seat_messages WHERE role='owner' AND delivered IS NULL"+stop+" GROUP BY seat") or ())
    last = dict(a.try_read("reply times", db.rows,
        "SELECT seat,at FROM seat_messages m WHERE role='owner'"+stop+""" AND NOT EXISTS
        (SELECT 1 FROM seat_messages n WHERE n.seat=m.seat AND n.id>m.id AND (n.role='owner' OR n.final=1))""") or ())
    here = {r["chat"] for r in (running or {}).values() if r.get("chat")}
    for seat, target in targets.items():
        label = seat+" chat"
        state = states.get(seat)
        displayed = state if state in ("offline", "unknown") else "live" if state in ("idle", "active") else "missing"
        if target.ai:
            link, at = bridges.get(seat, (None, None))
            if link is None:
                a.skip(label, "there is no bridge record")
            else:
                expected = "offline" if link == "offline" else "live" if at and -30 <= a.now-at <= 600 else "unknown"
                a.compare(label+" connection", displayed, expected, pet["at"], at)
                # Projects can run a bridge under <folder>-<seat>-session.service.
                # A service can be up while its chat has stopped taking messages.
                if system is not None and getattr(target, "folder", None):
                    prefix = re.sub("[^a-z0-9]", "", target.folder.name.lower())
                    name = f"{prefix}-{seat}-session.service"
                    state_pair = system.get(name)
                    if state_pair and state_pair[0] in ("failed", "inactive") and displayed == "live":
                        a.compare(label+" with "+name, "live", state_pair[0], pet["at"])
                    elif state_pair == ("active", "running") and expected != "live":
                        a.skip(label+" delivery", f"the bridge is {expected} ({a.age(at)}) while {name} is running ({a.age(a.now)})")
        else:
            service = system.get(unit(seat)) if system is not None else None
            offline = service and service[0] in ("inactive", "failed")
            if service and service[0] not in ("active", "inactive", "failed"):
                a.skip(label+" connection", "the service is changing state")
            else:
                a.compare(label+(" service active" if service else " connection"), displayed,
                          "offline" if offline else "live", pet["at"])
            at, used, size = readings.get("context/live/"+seat, (None, None, None))
            if offline:
                a.skip(label+" heartbeat", "the seat is offline")
            else:
                a.recent(label+" heartbeat", at, 90)
            live = (context or {}).get("live", {}).get(seat)
            if context:
                moved = live and at and a.now-5 <= at <= time.time() and live.get("at") and 0 <= at-live["at"] <= 5+time.time()-a.now  # The page was read at a.now.
                if not moved:
                    a.compare(label+" context time", live and live["at"], at, live and live["at"], at)
                if live:
                    a.compare(label+" context fresh", live["fresh"], bool(live["at"] and -30 <= a.now-live["at"] <= 90), live["at"], at)
                    if at is not None and live["at"] == at:
                        for field, value in (("used", used), ("size", size)):
                            a.compare(label+" context "+field, live.get(field), value, at)
            if not offline and seat in (shifts or {}):
                _, status, ident = shifts[seat]
                if status != "on":
                    a.skip(label+" duty", "the shift is changing")
                else:
                    present = a.try_read(label+" Codex shift thread", shift_thread, home, ident)
                    if present is not None:
                        a.compare(label+" Codex shift thread", present, True, pet["at"])
            elif running is not None and not offline:
                a.compare(label+" pinned session", seat in here, True, pet["at"])
        if seat in silent and a.now-silent[seat] > 600:
            a.compare(label+" undelivered messages over 10 minutes", "waiting", "delivered", silent[seat])
        if seat in last and a.now-last[seat] > 600 and state != "active":
            a.compare(label+" unanswered turn", "idle or disconnected", "active or answered", last[seat])


def questions(a, db, targets, asks, cards, dash):
    open_ = db.rows("""SELECT id,seat,at FROM asks WHERE board IS NULL AND decided IS NULL AND withdrawn IS NULL
        AND NOT EXISTS(SELECT 1 FROM ask_later WHERE entry=CAST(asks.id AS TEXT))""")
    wanted = {i: (targets[s].parent or s, at) for i, s, at in open_ if s in targets}
    if asks:
        shown = {row["id"] for row in asks["asked"] if not row["later"]}
        a.compare("Waiting questions", len(shown), len(wanted), a.now)
        for key in shown ^ wanted.keys():
            a.compare(f"Question {key} waiting", key in shown, key in wanted, a.now, wanted.get(key, (None, a.now))[1])
        if asks["unread"]:
            a.skip("board decisions", f"{len(asks['unread'])} boards were unreadable")
    total = 0
    for space, card in cards.items():
        count = sum(s == space for s, _ in wanted.values())
        a.compare(space+" questions", card["questions"], count, a.now)
        if asks and dash and space not in asks["unread"]:
            count += sum(r["space"] == space and not r["later"] for r in asks["boards"])
            a.compare(space+" calls in the bar", dash["spaces"][space]["asks"], count, dash["at"])
            total += count
    if asks and dash and cards and not asks["unread"] and cards.keys() == dash["spaces"].keys():
        a.compare("Calls in the bar", dash["asks"], total, dash["at"])


def tasks(a, db, space, card, listed, jobs, procs, turns, card_at=None):
    from hub.extras import extra
    from hub.targets import TARGETS
    from hub.todos import ITSELF
    name = space+" tasks"
    seen = {t["id"]: t for t in listed["tasks"]}
    rows = card["crew"]["rows"]
    if space == "host":
        records = db.rows("SELECT id,who,changed,(SELECT max(at) FROM todo_log WHERE todo=todos.id) "
                          "FROM todos WHERE space='host' AND state='doing'")
        active = [(f"T{i}", owner or "host", stamp) for i, owner, stamp, _ in records]
        events = {f"T{i}": event for i, _, _, event in records}
    else:
        from hub.system import timestamp
        project = extra(space)
        path = TARGETS[space].folder/project.board
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 8*1024*1024 or path.resolve() != path:
            raise ValueError
        board = numbers(path.read_bytes())
        active = [(t["id"], t.get("owner"), timestamp(t["updatedAt"])) for t in board["tasks"]
                  if t.get("state") == "active" and t.get("role") != "management" and t["id"] != project.manager
                  and not any(t.get(k) for k in ("hold", "onHold", "paused", "dropped"))]
    before, after = card_at or listed["at"], listed["at"]
    if "problem" in card or any(before < t["at"] <= after for t in seen.values()):
        a.skip(name+" counts", "the board changed or could not be read")
    else:
        counts = card["counts"]
        for group in ("working", "quiet", "yours", "blocked", "review", "queued", "paused", "done"):
            if group == "working" or group in counts:
                label = "in work" if group == "working" else group
                a.compare(name+" "+label, counts.get(group), sum(t["group"] == group for t in seen.values()), before, after)
        if "total" in card:
            a.compare(name+" total", card["total"], sum(t["group"] != "dropped" for t in seen.values()), before, after)
            today = sum(t["group"] == "done" and before-t["at"] < 86400 for t in seen.values())
            a.compare(name+" finished in a day", card["today"], today, before, after)
    with db.db() as conn:
        live = set(map(tuple, conn.execute("SELECT seat,started FROM helpers WHERE started<=? AND (ended IS NULL OR ended>?)",
                                           (before, before))))
    for n, (key, owner, at) in enumerate(active):
        tag = key if isinstance(key, str) and re.fullmatch(r"[A-Z][A-Z0-9_-]{0,29}", key) else f"number {n+1}"
        label = space+" task "+tag
        if not at or at > listed["at"]+30 or key not in seen and at > listed["at"]:
            a.skip(label, "the board time is missing or newer than the list")
            continue
        task = seen.get(key)
        if not task:
            a.compare(label, "missing", "active on board", listed["at"], at)
            continue
        if task["group"] not in ("working", "quiet") or task.get("waits") in ("open", "later", "unclear") or task.get("ask"):
            a.notes.append(f"{label} is waiting or held on the page ({a.age(at)}).")
            continue
        candidates = [r for r in rows if r.get("task") == key and not r.get("review") and not r.get("told") and not r.get("idle") and not r.get("unknown")]
        # Review-only work beside its parent does not activate that parent. A real review ticket counts for itself.
        job = any(j["space"] == space and not j.get("review") and ticket(j.get("task"), seen) == key
                  and (j.get("task") == key or review_parent(j.get("task")) == j.get("task")) for j in jobs)
        alive = job
        if space == "host" and owner.lower() in ITSELF:
            alive |= any(p.get("chat") == space and p.get("busy") for p in (procs or {}).values())
            if task.get("open") == "seat" or any(r.get("key") == "board-host" for r in candidates):
                alive |= any(t.get("controller") and t["space"] == space and t.get("busy")
                             and -30 <= a.now-t["sign"] < 600 for t in turns or ())
        # A task of the controller itself is in work as well while a worker does it for them.
        for r in candidates:
            if r.get("helper"):
                alive |= (r.get("seat"), r.get("since")) in live
            else:
                alive |= any(p["key"] == r["key"] for p in (procs or {}).values())
                alive |= any(t["key"] == r["key"] and t.get("busy") and -30 <= a.now-t["sign"] < 600 for t in turns or ())
                alive |= any(r["key"].startswith(j["unit"]+"-") for j in jobs)
        if task["group"] == "quiet":
            why = "a matching worker exists" if alive else "no live match was found"
            a.notes.append(f"{label} is quiet on the page ({a.age(task['at'])}), {why}.")
            continue
        # The host board can show recent progress without claiming a live helper.
        if (not alive and space == "host" and owner.lower() in ITSELF and not task.get("open")
                and any(r.get("key") == "board-host" for r in candidates)
                and events[key] == task["at"] and -30 <= after-task["at"] < 600):
            a.notes.append(f"{label} has a recent board entry ({a.age(task['at'])}).")
            continue
        if not alive and (procs is None or turns is None or card["crew"].get("partial")):
            a.skip(label, "the worker list is incomplete")
        elif not alive and any(j["space"] == space and j["ai"] and not j.get("review") and not j.get("task") for j in jobs):
            a.skip(label+" shown working", "a live job has no known ticket")
        elif not alive:
            a.moving(label+" helper", "working on page", "no live match", task["at"])
        else:
            a.notes.append(f"{label} is working on the page ({a.age(task['at'])}) with a live match.")
        if task["group"] == "working" and not task.get("open"):
            a.recent(label+" sign", task["at"], 600)


def helpers(a, db, targets, overview):
    with db.db() as conn:
        counts = dict(conn.execute("SELECT seat,count(*) FROM helpers WHERE started<=? AND (ended IS NULL OR ended>?) GROUP BY seat",
                                   (overview["at"], overview["at"])))
    crews = {s["space"]: s["crew"] for s in overview.get("spaces", [])}
    omitted = {}
    for key, target in targets.items():
        space = target.parent or key
        found = overview["helpers"].get(key, {"running": 0, "rows": []})
        a.compare(key+" helper count", found["running"], counts.get(key, 0), overview["at"])
        active = [r for r in found["rows"] if r["ended"] is None]
        omitted[space] = omitted.get(space, 0)+counts.get(key, 0)-len(active)
        crew = crews.get(space, {})
        for i, row in enumerate(active):
            if row["sign"] and not -30 <= overview["at"]-row["sign"] < 600:
                disclosed = any(r.get("helper") and r.get("since") == row.get("since") and r.get("unknown")
                                for r in crew.get("rows", []))
                a.compare(key+f" helper {i+1} activity unknown", disclosed, True, overview["at"], row["sign"])
    for space, count in omitted.items():
        a.compare(space+" helpers omitted", crews.get(space, {}).get("omitted", 0), count, overview["at"])


def day_totals(a, conn, data, hidden):
    now = data["now"]
    # A counter sample covers the preceding five minutes. Slots already carry their start.
    rows = conn.execute("""
        SELECT provider,project,sum(amount) FROM (
            SELECT provider,project,amount FROM usage_increments WHERE at>=? AND at<=?
              AND (provider NOT IN ('codex','grok') OR at>=?)
              AND (provider != 'claude' OR NOT EXISTS (SELECT 1 FROM usage_slots WHERE provider='claude'))
            UNION ALL
            SELECT provider,project,fresh+coalesce(cached,0)+coalesce(cache_write,0)+output
            FROM usage_slots WHERE at>=? AND at<=?
        ) GROUP BY provider,project""", (now-86400, now+30, now-86400+300, now-86400, now+30)).fetchall()
    day = data["periods"]["24h"]
    for key in ("claude", "codex", "gemini", "deepseek", "grok", "openai"):
        source = data["sources"].get(key, {})
        if key in hidden or source.get("samples", 0) < 2 or source.get("at", 0) <= now-86400:
            continue
        actual = {project: count for provider, project, count in rows if provider == key}
        shown = day.get(key, {})
        for i, project in enumerate(sorted(actual.keys() | shown.keys())):
            a.compare(f"{key} day tokens project {i+1}", shown.get(project, 0), actual.get(project, 0), now)


def usage(a, db, data, quota, hidden):
    now = data.get("now", a.now)
    with db.db() as conn:
        conn.execute("BEGIN")  # Keep the sample times and totals on the same reading.
        times = dict(conn.execute("SELECT name,at FROM cache WHERE name='usage' OR name LIKE 'usage/%'"))
        if "periods" in data:
            if times.get("usage") != data.get("at") or times.get("usage/claude-files", 0) > now:
                a.skip("day totals", "the ledger changed during the check")
            else:
                a.try_read("day totals", day_totals, a, conn, data, hidden)
    a.recent("Usage collector", times.get("usage"), 600)
    a.recent("Usage page", data.get("at"), 600)
    for key in ("claude", "codex", "gemini", "deepseek", "grok", "openai"):
        if key in hidden:
            continue
        src = data["sources"].get(key)
        if src and not src.get("manual"):
            at = src.get("at")
            a.recent(key+" usage", at, 600, shown=not src.get("unavailable"))
            if src.get("unavailable"):
                a.skip(key+" usage", "the Hub kept an older reading")
            if key == "claude" and src.get("slots"):
                sampled = times.get("usage/claude-files")
                if sampled and now < sampled <= now+30:
                    a.skip("Claude usage time", "another reading followed the page")
                else:
                    a.compare("Claude usage time", at, sampled, at, sampled)
        elif not src and key in ("claude", "codex"):
            a.skip(key+" usage", "the account has no readings")
        account = data["limits"].get("grok-xai" if key == "grok" else key)
        if not account or not account.get("windows"):
            if key in ("claude", "codex", "gemini"):
                a.skip(key+" quota", "there are no windows")
            continue
        at = account["at"]
        original = at
        if key == "claude" and "usage/claude" in times:
            original = times["usage/claude"]
            # The old usage record held a poll time. New records flag the actual source time.
            saved = db.rows("""SELECT json_extract(value,'$.limits.claude.at') FROM cache WHERE name='usage'
                            AND json_extract(value,'$.limits.claude.observed')=1
                            AND coalesce(json_extract(value,'$.limits.claude.unavailable'),0)=0""")
            if saved and saved[0][0] < a.now+30:
                original = max(t for t in (original, saved[0][0]) if t < a.now+30)
            if now < original <= now+30 and at < original:
                a.skip("Claude quota time", "another reading followed the page")
                original = at
            else:
                a.compare("Claude quota time", at, original, at, original)
        if not account.get("manual"):
            a.recent(key+" quota", at, 1800, shown=not account.get("unavailable"))
            if account.get("unavailable"):
                a.skip(key+" quota", "the last reading failed")
        for i, w in enumerate(account["windows"]):
            label = f"{key} quota window {i+1}"
            end = w.get("reset") or math.inf
            manual = key == "grok" and w.get("reset")
            seen = w.get("observedAt", at)
            expires = end if manual else 0 if account.get("unavailable") else min(seen+1800, end)
            current = now < expires and seen <= now+30
            a.compare(label+" fresh", w["until"] > now, current, seen)
            if not 0 <= w["used"] <= 100:
                a.compare(label+" used percent", w["used"], "0 to 100", at)
        windows = [w for w in account["windows"] if key != "gemini" or w["label"].startswith("Gemini")]
        if quota is None or not windows:
            continue
        top = quota.get(key)
        if top is None:
            a.compare(key+" bar quota", "missing", "present", a.now, at)
            continue
        # Several windows can renew together. The bar prefers the weekly one.
        week = next((w for w in windows if re.search(r"7 (?:\u5929|days)", w.get("label", ""))), windows[0])
        original = week.get("observedAt", original)
        if top["at"] < original and a.now < original <= now:
            a.skip(key+" bar quota", "a new reading arrived between requests")
            continue
        a.compare(key+" bar reading time", top["at"], original, top["at"], original)
        a.compare(key+" bar reset time", top["reset"], week["reset"], top["at"], at)
        left = 100-week["used"]
        # The bar keeps fractions that would otherwise read as empty or full.
        expected = round(left, 1)
        if 0 < left < 100 and expected in (0, 100):
            expected = round(left, 10)
            if expected in (0, 100):
                expected = left
        a.compare(key+" bar percent", top["left"], expected, top["at"], original)
        end = week.get("reset") or math.inf
        if key != "grok" or not week.get("reset"):
            end = 0 if account.get("unavailable") else min(original+1800, end)
        if a.now < end <= now:
            a.skip(key+" bar freshness", "the window expired between requests")
        else:
            a.compare(key+" bar fresh", not top["old"], original <= now+30 and end > now, top["at"], at)
    if data.get("balance"):
        b = data["balance"]
        a.compare("Balance fresh", not b["old"], -30 <= now-b["at"] <= 3900, b["at"])


def hardware(a, cfg, dash, load, proc=Path("/proc"), run=command, disk=getattr(os, "statvfs", None)):
    hw = dash["hardware"]
    a.recent("Hardware", hw["at"], 120)
    memory = a.try_read("memory", (proc/"meminfo").read_text)
    if memory:
        values = {k: int(v)*1024 for k, v in re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)", memory, re.M)}
        if len(values) < 2:
            a.skip("memory", "the kernel did not report both counters")
        else:
            total, free = values["MemTotal"], values["MemAvailable"]
            a.compare("Memory bytes", hw["mem"].get("MemTotal"), total, hw["at"])
            # Usage moves during the sampler interval. Capacity must match exactly.
            a.compare("Available bytes", hw["mem"].get("MemAvailable"), free, hw["at"], tolerance=total*.1)
            if load:
                mem = load["memory"] or {}
                a.compare("Load memory bytes", mem.get("total"), total, load["at"])
                a.compare("Load used bytes", mem.get("used"), total-free, load["at"], tolerance=total*.1)
    for n, path in enumerate(cfg["disks"]):
        label = f"Disk {n+1}"
        info = a.try_read(label, disk, path)
        if info:
            row = next((r for r in dash["storage"]["disks"] if r["path"] == path), {})
            size = info.f_frsize*info.f_blocks
            at = row.get("at")
            a.recent(label, at, 120)
            a.compare(label+" bytes", row.get("total"), size, at)
            a.compare(label+" free bytes", row.get("free"), info.f_bavail*info.f_frsize, at, tolerance=size*.01)
            used = info.f_blocks-info.f_bfree
            if used+info.f_bavail:
                a.compare(label+" percent", row.get("pct"), math.ceil(100*used/(used+info.f_bavail)), at, tolerance=1)
    gpu = a.try_read("graphics cards", run, ["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"])
    if gpu is not None:
        cards = [tuple(map(int, row.split(","))) for row in gpu.splitlines()]
        if not cards:
            a.skip("graphics cards", "no reading came back")
        else:
            total = sum(t for t, _ in cards)
            a.compare("Graphics cards", len(hw["gpus"]), len(cards), hw["at"])
            a.compare("Card memory MiB", sum(int(c["memory"]) for c in hw["gpus"]), total, hw["at"])
            if load:
                video = load["video"] or {}
                a.compare("Load card memory MiB", video.get("total"), total, load["at"])
                a.compare("Used card memory MiB", video.get("used"), sum(u for _, u in cards), load["at"], tolerance=total*.1)


def freshness(a, cfg, dash, cache):
    a.recent("Dashboard", dash["at"], 120)
    monitor = dash["hardware"]["monitor"]
    if monitor.get("set", True):
        a.recent("Temperature monitor", (monitor.get("latest") or {}).get("at"), 60)
    for i, row in enumerate(dash["hardware"]["sensors"] or []):
        if row.get("value") is not None:
            a.recent(f"Sensor {i+1}", row.get("at"), cfg["thresholds"]["sensor_stale_seconds"])
    for n, proj in enumerate(dash["projects"]):
        limit = min(600, proj["activity_limit"])
        if proj.get("state_at") and proj["state"] != "\u672a\u77e5":
            a.recent(f"Project {n+1} activity", proj["state_at"], limit)
        if not proj["proc_ok"]:
            a.skip(f"project {n+1} processes", "the sampler could not read them")
        if proj.get("size"):
            a.recent(f"Project {n+1} size", proj["size"]["at"], 28800)
    for key in ("queues", "services"):
        for i, item in enumerate(dash[key]):
            a.recent(f"{key} row {i+1}", item["at"], 120)
    for key, limit in (("overview", 120), ("load", 180), ("git", 180), ("health/pass", 90)):
        a.recent(key+" cache", cache.get(key), limit)


def duty(db):
    """Only the latest shift owns each seat. A store before shifts has Claude throughout."""
    if not db.rows("PRAGMA table_info(shifts)"):
        return {}
    return {seat: (number, state, thread) for seat, number, state, thread in db.rows(
        "SELECT seat,id,state,thread FROM shifts WHERE holder='codex' AND id IN (SELECT max(id) FROM shifts GROUP BY seat)")}


def shift_thread(home, ident):
    # A stand-in can use a private work tree and be idle longer than the worker scan covers.
    return bool(ident and readonly.read_rows(home/".codex/state_5.sqlite",
        "SELECT id FROM threads WHERE id=? AND archived=0 AND source='vscode'", (ident,),
        {"threads": {"id", "archived", "source"}}))


def check(a, cfg, db, page, home, proc):
    from hub import targets
    from hub.extras import coded
    from hub.names import unit
    from hub.work import JOBS
    from controller import seat

    targets.TARGETS.attach(db, Path(cfg["project_root"]))
    table = a.try_read("registered chats", targets.shown)
    if table is None:
        table = list(targets.BUILT_IN.values())
    shown = {t.id: t for t in table}
    spaces = [t.id for t in table if t.kind == "controller"]
    folders = {t.folder: t.id for t in table if t.kind == "controller"}
    folders.update({home/k: v for k, v in targets.MORE.items() if v in spaces})
    pins = {}
    shifts = {}

    def readings(a):
        shifts.clear()
        shifts.update(a.try_read("chat duty", duty, db) or {})
        pins.clear()
        for t in table:
            if not t.ai and t.id not in shifts:
                sid = a.try_read(t.id+" session pin", seat.pin(t.id).read_text)
                if sid:
                    key = health.reference("claude", sid.strip())
                    if key in pins:
                        a.compare(t.id+" chats on one session", 2, 1, a.now)
                    pins[key] = t.id

        procs = a.try_read("AI processes", processes, a, proc, folders)
        running = a.try_read("Claude metadata", claude, a, home, procs, pins, proc, folders) if procs is not None else None
        for p in (procs or {}).values():
            if p.get("chat"):
                p["space"] = shown[p["chat"]].parent or p["chat"]
        threads = a.try_read("Codex turns and compactions", codex, home, folders, a.now, shifts)
        a.try_read("Codex helper links", link_helpers, db, shown, threads)
        return procs, running, threads

    procs, running, threads = readings(a)
    pages = {}
    for name in ("git", *(n for n in FIELDS if n != "git"), *("overview/"+key for key in spaces)):
        result = a.try_read("/api/"+name, probe, a, page.get, name)
        if result is not None:
            pages[name] = result
            if name == "dashboard" and "git" in pages and "host" in shown:
                a.try_read("Hub version", versions, a, pages["git"], result, shown["host"].folder)
    if a.try_read("chat duty", duty, db) != shifts:
        procs, running, threads = readings(a)
    dash, load = pages.get("dashboard"), pages.get("load")
    if dash:
        cache = a.try_read("cache times", db.rows, "SELECT name,at FROM cache WHERE name IN ('overview','git','load','health/pass')")
        a.try_read("sample ages", freshness, a, cfg, dash, dict(cache or ()))
        a.try_read("hardware", hardware, a, cfg, dash, load, proc)
    else:
        a.skip("hardware comparisons", "the dashboard is missing")
    for channel in ("load", "git", "overview", "pet"):
        if channel in pages:
            a.recent(channel+" response", pages[channel]["at"], 600 if channel == "overview" else 180)
    system = {}
    changes = {"system": {}, "user": {}}
    for scope, names in (("system", cfg["services"]), ("user", [])):
        changed = changes[scope]
        result = a.try_read(scope+" services", units, scope, names, command, changed)
        if result:
            system[scope] = result[0]
            if dash:
                a.try_read(scope+" service states", services, a, scope, result, dash, changed)
    groups = [("host", JOBS), *((s, x.jobs) for s, x in coded().items())]
    kinds = [(s, pre, patt, ai, "") for s, rules in groups
             for pre, patt, ai, _ in rules]
    kinds += [(s, pre, patt, None, suffix) for s, x in coded().items() for pre, patt, suffix in x.services]

    def services_in_work(a, states, changed, threads):
        active = list(jobs(states, kinds))
        for job in active:
            job["changed"] = changed.get(job["unit"], 0)
        job_tickets(a, active, groups, shown)
        a.try_read("service tickets", links, home, shown, active, threads)
        return active

    active, first = services_in_work(a, system.get("user", {}), changes["user"], threads), None
    overview = pages.get("overview")
    cards = {}
    if overview:
        cards = {r["space"]: r for r in overview["spaces"]}
        a.compare("Workspace cards", len(overview["spaces"]), len(spaces), overview["at"])
        a.compare("Agents in the bar", overview["agents"], sum(r["crew"]["total"] for r in overview["spaces"] if "crew" in r), overview["at"])
        a.try_read("helpers", helpers, a, db, shown, overview)

        def sample(a, second):
            if second:
                latest = probe(a, page.get, "overview")
                if latest is None:
                    return
                current = {r["space"]: r for r in latest["spaces"]}
                ps, sessions_now, turns = readings(a)
                if ps is None or sessions_now is None or turns is None:
                    return
                changed = {}
                states, _ = units("user", [], command, changed)
                work = services_in_work(a, states, changed, turns)
            else:
                latest, current = overview, cards
                ps, sessions_now, turns, work = procs, running, threads, active
            for space in spaces:
                if space not in current:
                    if second:
                        a.skip(space+" confirmation", "the second card is missing")
                    else:
                        a.compare(space+" card", "absent", "present", latest["at"])
                    continue
                a.try_read(space+" crew", workers, a, space, current[space], latest["at"], ps, turns, work, sessions_now is not None, space in shifts)
                name = "overview/"+space
                if name in pages:
                    listed = probe(a, page.get, name) if second else pages[name]
                    if listed:
                        a.try_read(space+" tasks", tasks, a, db, space, current[space], listed, work, ps, turns, latest["at"])

        if procs is None or threads is None or running is None or "user" not in system:
            sample(a, False)
        else:
            first = a.try_read("worker comparison", stable, a, sample)
    else:
        a.skip("workers and tasks", "there is no overview")
    if "health/sessions" in pages:
        recent_health, running = confirm(a, page, pages["health/sessions"], running,
                                         lambda: claude(a, home, processes(a, proc, folders), pins, proc, folders))
        a.try_read("session health", sessions, a, recent_health, db, threads, running)
    if "pet" in pages:
        a.try_read("chat state", chats, a, pages["pet"], pages.get("contexts"), db, shown, running, system.get("user"), unit, shifts, home)
    a.try_read("questions", questions, a, db, shown, pages.get("asks"), cards, pages.get("ultra/host/dashboard"))
    if "usage" in pages:
        a.try_read("usage", usage, a, db, pages["usage"], dash and dash["quota"], cfg.get("usage", {}).get("hide", []))
    a.try_read("voice reports", voice, a)
    phone(a, page)
    if first:
        a.try_read("worker confirmation", lasting, a, sample, first)


def main():
    if machine.WINDOWS:
        print("This check needs Linux, /proc and a UNIX socket.", file=sys.stderr)
        return 1
    from hub.config import DEFAULTS

    parser = argparse.ArgumentParser(description="Check the running Hub against local readings.")
    parser.add_argument("--tasks", action="store_true", help="also list quiet, held and matched tasks")
    a = Audit(time.time(), tasks=parser.parse_args().tasks)

    def stop(*_):
        a.skip("remaining checks", "the 55 second deadline expired")
        raise SystemExit(a.finish())

    signal.signal(signal.SIGALRM, stop)
    signal.alarm(LIMIT)
    try:
        # Do not load private links or instantiate a writable Store.
        settings = json.loads((ROOT/"config/hub.json").read_bytes())
        cfg = {**DEFAULTS, **settings, "home": str(Path.home()), "project_root": settings.get("project_root") or str(Path.home()),
               "thresholds": {**DEFAULTS["thresholds"], **settings.get("thresholds", {})}}
        db = ReadOnly(ROOT/"data/hub.sqlite3")
        check(a, cfg, db, Page(db, cfg), Path.home(), Path("/proc"))
    except Exception:
        a.skip("remaining checks", "the configuration or an input was unreadable")
    finally:
        signal.alarm(0)
    return a.finish()


if __name__ == "__main__":
    sys.exit(main())
