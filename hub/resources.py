"""Who uses this computer: processor, memory and graphics card, divided by project.

Read-only: it reads /proc, asks nvidia-smi and looks at the queue of bin/heavy. A process belongs to the project of its
working directory, else of its container's folders, of its systemd unit (every tmux pane has one) or of its nearest parent. The kernel also counts
per unit, with the programs that have ended since the last look. The rest stays open and is shown as such.
Only program names are kept, never a command line, because arguments can carry tokens.
"""
from collections import deque
import os
import re
from pathlib import Path

from . import machine, names
from .projects import project_for
from .system import command

TICK, PAGE = machine.TICK, machine.PAGE
EVERY = 20  # Seconds between two passes.
REVIEW = 15  # Passes after which the folder and the unit of a process are read again.
SMOOTH = 3  # Passes that make up the share of the graphics card. nvidia-smi knows only the last second.
MINUTES = 60
QUEUE = Path(os.environ.get("HEAVY_DIR") or names.HEAVY)
ENDED = "Short jobs"  # Programs that began and ended between two passes.
SCRIPT = re.compile(r"[^/\s]+\.(py|js|mjs|cjs|ts|sh)$")
SEAT = re.compile(names.SEAT+r"@([a-z0-9-]+)\.service")
# Where Claude Code keeps the files of a session: the path of its project with a dash for every other sign.
TEMP = re.compile(r"/tmp/claude-\d+/(-[^/]+)")
# Units that hold work of many projects.
SHARED = re.compile(r"(init|session-.*)\.scope|(user@\d+|cron|ssh|docker|containerd)\.service")
GROUPS = "/sys/fs/cgroup"
MISSING = object()


def edge(comm):
    """Walking up stops here: the children of these are unrelated sessions, not parts of one job."""
    return comm.startswith(("tmux", "sshd", "containerd-shim")) or comm in ("systemd", "init", "(sd-pam)", "login", "cron")


def small(path):
    file = os.open(path, os.O_RDONLY | machine.OURS)
    try:
        return os.read(file, 4096)
    finally:
        os.close(file)


def named(path, comm):
    """The program in one word, from the name of its file. Its arguments are not read."""
    # The file is not told for programs in containers. Node calls itself MainThread.
    name = os.path.basename(path.removesuffix(" (deleted)")) or {"MainThread": "node"}.get(comm, comm)
    if "claude" in name or "/claude/" in path or re.fullmatch(r"\d+\.\d+\.\d+(-[0-9a-f]+)?", name):
        return "claude"
    if re.fullmatch(r"python[\d.]*", name):
        return "python"
    if name.startswith(("chrome", "chromium", "headless")):
        return "chrome"
    return name[:24]


def label(name, args):
    # For the list of a project's processes: interpreters are named by the script they run, e.g. "python run_f.py".
    words = [a.decode(errors="replace") for a in args[:6] if a]
    program = os.path.basename(words[0]) if words else name
    if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-[0-9a-f]+", program) or "/.claude/" in (words[0] if words else ""):
        program = "claude"
    program = program or name
    # Only a known interpreter's script position can name a file. A later
    # argument or inline command may contain private text ending in .py.
    if re.fullmatch(r"python[\d.]*|node|nodejs|bash|sh|dash", program):
        for word in words[1:]:
            if word in ("-u", "-B") or word.startswith("--max-old-space-size="):
                continue
            if not word.startswith("-") and (script := SCRIPT.search(word)):
                return program+" "+script[0]
            break
    return program


# ---- the graphics card

def gpu_memory(run):
    out = run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"]) or ""
    usage = {}
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            usage[int(parts[0])] = usage.get(int(parts[0]), 0)+int(parts[1])
    return usage


def graphics(run):
    """Per process its memory in MiB, and its share of the computing time in percent, or None when that cannot be read."""
    lines = (run(["nvidia-smi", "pmon", "-c", "1", "-s", "um"]) or "").splitlines()
    heads = lines[0].lstrip("# ").split() if lines else []
    if not {"gpu", "pid", "sm", "fb"} <= set(heads):
        return gpu_memory(run), None
    memory, shares, cards = {}, {}, set()
    for line in lines:
        row = dict(zip(heads, line.split()))
        if line.startswith("#") or not row.get("gpu", "").isdigit():
            continue
        cards.add(row["gpu"])
        if row.get("pid", "").isdigit():
            pid = int(row["pid"])
            for kept, key in ((memory, "fb"), (shares, "sm")):
                kept[pid] = kept.get(pid, 0)+(int(row[key]) if row.get(key, "").isdigit() else 0)
    if not cards:
        return gpu_memory(run), None
    return memory, {pid: share/len(cards) for pid, share in shares.items()}


def card(run):
    """Memory of all graphics cards together, in MiB."""
    out = run(["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"]) or ""
    rows = []
    for line in out.splitlines():
        if not re.fullmatch(r"\s*\d+\s*,\s*\d+\s*", line):
            return None
        rows.append([int(v) for v in line.split(",")])
    return {"total": sum(r[0] for r in rows), "used": sum(r[1] for r in rows)} if rows else None


def largest(row, whole):
    """For sorting: the largest part of anything that a program holds, the largest first. `whole` is what there is: threads, graphics cards, memory."""
    threads, cards, memory = whole
    return -max(row["cores"]/threads, row["share"]/100, row["video"]/(cards or {}).get("total", 1e5), row["memory"]/(memory or {}).get("total", 1e11))


# ---- the queue of bin/heavy

def queue(proc, folder):
    """The slots in use and the tickets that wait: process number and since when. None when there is no queue."""
    held = set()
    try:
        for line in Path(proc, "locks").read_text().splitlines():
            fields = line.split()
            if len(fields) > 5 and fields[1] == "FLOCK":  # A lock somebody only waits for has an arrow there.
                held.add(fields[5])
        files = [e for e in os.scandir(folder) if e.name.startswith("slot-")]
        line = list(os.scandir(folder/"line"))
    except OSError:
        return None

    def mine(entry):
        info = entry.stat()
        return info if f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}" in held else None
    running, waiting = [], []
    for entry in files:
        try:
            if info := mine(entry):
                text = small(entry.path).strip()
                running.append((int(text) if text.isdigit() else None, info.st_mtime))
        except OSError:
            return None  # A missing slot would count as a finished job.
    for entry in line:
        try:
            at, _, pid = entry.name.partition("-")
            if at.isdigit() and pid.isdigit() and mine(entry):
                waiting.append((int(pid), int(at)/1e6))
        except FileNotFoundError:
            continue  # The ticket left the line.
        except OSError:
            return None
    return {"running": running, "waiting": waiting}


# ---- the processes

class Process:
    __slots__ = ("pid", "start", "parent", "own", "ended", "pages", "shared", "comm", "program", "place", "group", "unit", "looks",
                 "project", "cores", "past", "video", "share", "holds")

    def __init__(self, pid, start):
        self.pid, self.start, self.looks = pid, start, 0
        self.pages, self.shared, self.own, self.ended, self.video, self.share = -1, 0, 0, 0, 0, 0
        self.comm = self.program = self.group = self.unit = ""
        self.place = self.project = self.holds = None
        self.cores = self.past = 0.0

    @property
    def private(self):
        """Memory nobody else uses. Shared pages would count once for every program."""
        return max(0, self.pages-self.shared)*PAGE


class Reader:
    """Looks at all processes again and again and remembers what it needs for the next look."""
    def __init__(self, proc="/proc", run=command, line=QUEUE, groups=GROUPS):
        self.proc, self.run, self.line, self.groups = str(proc), run, Path(line), str(groups)
        # PID 2 can be an ordinary process inside a PID namespace.
        try:
            self.kthreadd = 2 if re.match(rb"2 \(kthreadd\) \S 0 ", small(self.proc+"/2/stat")) else None
        except OSError:
            self.kthreadd = None
        self.used, self.mounts = {}, {}
        self.known, self.passes, self.at, self.total = {}, 0, None, None
        self.shares, self.minutes = deque(maxlen=SMOOTH), {}
        self.projects, self.folders = None, {}

    # -- reading

    def place(self, cwd):
        """The project of a folder."""
        found = self.folders.get(cwd, MISSING)
        if found is MISSING:
            found = project_for(cwd, self.projects)
            if not found and (match := TEMP.match(cwd)):
                names = {}
                for project in self.projects:
                    key = re.sub(r"[^A-Za-z0-9]", "-", project["path"])
                    names[key] = None if key in names else project["name"]
                near = [n for n in names if match[1] == n or match[1].startswith(n+"-")]
                found = names[max(near, key=len)] if near else None
            if len(self.folders) > 4000:
                self.folders.clear()
            self.folders[cwd] = found
        return found

    def study(self, p):
        """What seldom changes: unit and program."""
        base = f"{self.proc}/{p.pid}/"
        try:
            p.group = small(base+"cgroup").decode(errors="replace").strip().rsplit("::", 1)[-1]
        except OSError:
            p.group = ""
        p.unit = p.group.rsplit("/", 1)[-1]
        try:
            path = os.readlink(base+"exe")
        except OSError:
            path = ""
        p.program = named(path, p.comm)

    def mounted(self, p):
        """The project whose folders a container was given. Its own working directory says nothing."""
        if p.unit not in self.mounts:
            try:
                paths = [line.split(" ", 5)[3] for line in Path(self.proc, str(p.pid), "mountinfo").read_text().splitlines()]
            except (OSError, IndexError, UnicodeError):
                return None
            paths = [re.sub(r"\\(040|011|012|134)", lambda m: chr(int(m[1], 8)), path) for path in paths]
            found = [place for path in paths if (place := self.place(path))]
            if not found and p.looks < 2:
                return None  # It is being set up.
            if len(self.mounts) > 500:
                self.mounts.clear()
            self.mounts[p.unit] = max(set(found), key=found.count) if found else None
        return self.mounts[p.unit]

    def scan(self):
        found = {}
        for entry in os.scandir(self.proc) if os.path.isdir(self.proc) else ():  # Windows has no such folder.
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            old = self.known.get(pid)
            # Threads of the kernel are more than half of the list and belong to nobody.
            if old and old.parent == self.kthreadd and (pid+self.passes) % REVIEW:
                found[pid] = old
                continue
            try:
                raw = small(f"{self.proc}/{pid}/stat")
                end = raw.rindex(b")")
                fields = raw[end+2:].split(None, 22)
                parent, own, ended = int(fields[1]), int(fields[11])+int(fields[12]), int(fields[13])+int(fields[14])
                start, pages = fields[19], int(fields[21])
            except (OSError, ValueError, IndexError):
                continue
            p = old if old and old.start == start else Process(pid, start)
            comm = raw[raw.index(b"(")+1:end].decode(errors="replace")
            found[pid], p.parent = p, parent
            if parent == self.kthreadd or pid == self.kthreadd:
                p.comm, p.parent = comm, self.kthreadd
                continue
            # A program that has just begun may still change its folder and its name.
            if p.looks < 2 or comm != p.comm or (pid+self.passes) % REVIEW == 0:
                p.comm = comm
                self.study(p)
            # A rename changes cwd even when the program and PID stay the same.
            try:
                place = self.place(machine.process_folder(f"{self.proc}/{pid}/cwd"))
            except OSError:
                place = None
            if not place and p.unit.startswith("docker-"):
                place = self.mounted(p)
            if p.place != place:
                p.place, p.project = place, None
            if pages != p.pages:
                p.pages = pages
                try:
                    p.shared = int(small(f"{self.proc}/{pid}/statm").split(None, 3)[2])
                except (OSError, ValueError, IndexError):
                    p.pages, p.shared = -1, 0  # Retry even if RSS stays the same.
            p.cores, p.past = own-(p.own if p.looks else 0), ended-(p.ended if p.looks else 0)
            p.own, p.ended, p.looks = own, ended, p.looks+1
        return found

    def finished(self, elapsed):
        """What ended programs used since the last look, by unit: its own count less that of the programs still there."""
        members, before, self.used = {}, self.used, {}
        for p in self.known.values():
            if p.parent != self.kthreadd and p.group.count("/") > 1:
                members.setdefault(p.group, []).append(p)
        for group in members:
            try:
                self.used[group] = int(small(f"{self.groups}{group}/cpu.stat").split(None, 2)[1])/1e6
            except (OSError, ValueError, IndexError):
                continue
        # Each counter already includes its descendants. Charge its delta
        # only to the nearest ancestor for which we have both readings.
        inner = {}
        for group in self.used.keys() & before.keys():
            parent = group.rpartition("/")[0]
            while parent:
                if parent in self.used and parent in before:
                    inner[parent] = inner.get(parent, 0)+max(0, self.used[group]-before[group])
                    break
                parent = parent.rpartition("/")[0]
        found = []
        for group, used in self.used.items() if elapsed else ():
            if group not in before:
                continue
            cores = (used-before[group]-inner.get(group, 0))/elapsed-sum(p.cores for p in members[group])
            if cores > 0:
                votes = [p.project for p in members[group]]
                found.append((max(set(votes), key=votes.count), ENDED, cores))
        return found

    def owners(self, seats):
        """Folder first, then the unit, then the parents, then what it belonged to while its parent still lived."""
        votes, sure = {}, {}
        for p in self.known.values():
            if p.place and p.unit and not edge(p.comm) and not SHARED.fullmatch(p.unit):
                votes.setdefault(p.unit, set()).add(p.place)
        units = {unit: next(iter(places)) for unit, places in votes.items() if len(places) == 1}
        for p in self.known.values():
            chain, result, at = [], None, p
            while at and at.parent != self.kthreadd and len(chain) < 64:
                if at.pid in sure:
                    result = sure[at.pid]
                    break
                # The edge comes first: the folder of a tmux server says nothing about its sessions.
                if edge(at.comm):
                    break
                chain.append(at)
                seat = SEAT.fullmatch(at.unit)
                result = at.place or (seat and seats.get(seat[1])) or units.get(at.unit)
                if result:
                    break
                at = self.known.get(at.parent)
            for at in reversed(chain):
                result = at.project = sure[at.pid] = result or at.project

    def machine(self):
        """Busy and all ticks since the start, and the memory in bytes."""
        try:
            ticks = [int(v) for v in small(self.proc+"/stat").split(b"\n", 1)[0].split()[1:9]]
        except (OSError, ValueError, IndexError):
            ticks = []
        cpu = (sum(ticks)-ticks[3]-ticks[4], sum(ticks)) if len(ticks) >= 5 else None
        try:
            memory = dict(line.split(":", 1) for line in small(self.proc+"/meminfo").decode().splitlines() if ":" in line)
            total, free = (int(memory[k].split()[0])*1024 for k in ("MemTotal", "MemAvailable"))
        except (OSError, ValueError, KeyError, IndexError):
            return cpu, None
        return cpu, {"total": total, "used": total-free}

    # -- one look

    def look(self, projects, now, seats=None):
        """The use since the last look, by project folder. The first look has no processor time yet."""
        if projects != self.projects:
            self.projects = projects
            self.folders.clear()
            self.mounts.clear()
        elapsed = now-self.at if self.at and now > self.at else None
        found = self.scan()
        for p in found.values():
            p.cores, p.past = (max(0, v)/TICK/elapsed if elapsed else 0.0 for v in (p.cores, p.past))
        ticks, memory = self.machine()
        threads = os.cpu_count()
        busy = None
        if elapsed and ticks and self.total and ticks[1] > self.total[1]:
            busy = max(0, ticks[0]-self.total[0])/(ticks[1]-self.total[1])*threads
        self.known, self.at, self.total, self.passes = found, now, ticks, self.passes+1
        self.owners(seats or {})
        video, shares = graphics(self.run)
        rows = {p["name"]: {"cpu": 0.0, "rss": 0, "gpu": 0, "share": None if shares is None else 0.0, "count": 0, "top": []}
                for p in projects}
        rows[None] = {"cpu": 0.0, "rss": 0, "gpu": 0, "share": None if shares is None else 0.0, "count": 0, "top": []}
        programs, used = {}, {}
        for p in found.values():
            if p.parent == self.kthreadd:
                continue
            p.video, p.share = video.get(p.pid, 0), (shares or {}).get(p.pid, 0)
            folder = p.project if p.project in rows else None
            row = rows[folder]
            row["count"] += 1
            row["rss"] += p.private
            row["gpu"] += p.video
            row["cpu"] += p.cores
            row["top"].append(p)
            mine = programs.setdefault((folder, p.program), [0.0, 0, 0])
            mine[0] += p.cores
            mine[1] += p.private
            mine[2] += p.video
            if p.share:
                used[folder, p.program] = used.get((folder, p.program), 0)+p.share
            # Since when it holds a good part of the machine without a longer break.
            if p.cores >= .5 or p.video >= 400:
                p.holds = (p.holds[0], now) if p.holds else (now, now)
            elif p.holds and now-p.holds[1] > 600:
                p.holds = None
        for folder, name, cores in self.finished(elapsed):
            folder = folder if folder in rows else None
            rows[folder]["cpu"] += cores
            programs.setdefault((folder, name), [0.0, 0, 0])[0] += cores
        if shares is None or elapsed is None or elapsed > EVERY*SMOOTH:
            self.shares.clear()
        if shares is not None:
            self.shares.append(used)
        cards = card(self.run)
        whole = threads, cards, memory
        # Small differences between the two clocks must not make more than the whole.
        said = sum(row["cpu"] for row in rows.values())
        fit = busy/said if busy is not None and said > busy else 1
        for folder, row in rows.items():
            row["cpu"] = round(row["cpu"]*fit*100, 1) if elapsed else None
            if row["share"] is not None:
                row["share"] = round(sum(v for used in self.shares for k, v in used.items() if k[0] == folder)/len(self.shares), 1)
            row["programs"] = self.programs(folder, programs, fit if elapsed else 0, whole)
            row["top"] = [self.line_of(p, elapsed) for p in
                          sorted(row["top"], key=lambda p: (-p.cores, -p.video, -p.private))[:6]] if folder else []
        self.remember(now, rows, elapsed)
        others = rows.pop(None)
        return {"at": now, "threads": threads, "busy": None if busy is None else round(busy*100, 1), "memory": memory,
                "video": cards, "projects": rows, "open": others}

    def programs(self, folder, programs, fit, whole):
        share = {}
        for used in self.shares:
            for (place, name), value in used.items():
                if place == folder:
                    share[name] = share.get(name, 0)+value/len(self.shares)
        found = [{"name": name, "cores": round(cores*fit, 2), "memory": size, "video": video, "share": round(share.get(name, 0), 1)}
                 for (place, name), (cores, size, video) in programs.items() if place == folder]
        found = [r for r in found if r["cores"] >= .1 or r["video"] >= 100 or r["share"] >= 1 or r["memory"] >= 1 << 30]
        # Whatever holds the largest part of anything comes first.
        return sorted(found, key=lambda r: largest(r, whole))[:6]

    def line_of(self, p, elapsed):
        """One process for the page of the projects."""
        try:
            args = small(f"{self.proc}/{p.pid}/cmdline").split(b"\0")
        except OSError:
            args = []
        return {"pid": p.pid, "name": label(p.comm, args), "cpu": p.cores*100 if elapsed else None, "rss": p.private, "gpu": p.video}

    # -- the last hour

    def remember(self, now, rows, elapsed):
        minute = int(now//60)
        slot = self.minutes.setdefault(minute, {"n": 0, "rows": {}, "gpu_counts": {}})
        if elapsed:
            for folder, row in rows.items():
                mine = slot["rows"].setdefault(folder or "", [0.0, None])
                mine[0] = round((mine[0]*slot["n"]+row["cpu"])/(slot["n"]+1), 1)
                if row["share"] is not None:
                    count = slot["gpu_counts"].get(folder, 0)
                    mine[1] = round(((mine[1] or 0)*count+row["share"])/(count+1), 1)
                    slot["gpu_counts"][folder] = count+1
            slot["n"] += 1
        self.minutes = {m: s for m, s in self.minutes.items() if minute-MINUTES < m <= minute}

    def recall(self, saved, now):
        """Go on with the hour that an earlier run of the Hub has stored."""
        try:
            self.minutes = {int(m): {"n": 1, "gpu_counts": {}, "rows": {str(k): [float(a), None if b is None else float(b)] for k, (a, b) in rows.items()}}
                            for m, rows in saved.items() if int(now//60)-MINUTES < int(m) < int(now//60)}
        except (AttributeError, TypeError, ValueError):
            self.minutes = {}

    def hour(self):
        return {str(m): s["rows"] for m, s in self.minutes.items() if s["n"]}

    # -- the parts of one job

    def family(self):
        """Every process with its children, by number."""
        found = {}
        for p in self.known.values():
            if p.parent != self.kthreadd:
                found.setdefault(p.parent, []).append(p)
        return found

    def tree(self, pid, family):
        """A process and everything below it."""
        found, todo = [], [self.known[pid]] if pid in self.known else []
        while todo:
            p = todo.pop()
            found.append(p)
            todo += family.get(p.pid, ())
        return found
