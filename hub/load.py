"""The first part of the page Hardware and services: what each project uses of this computer, its jobs in the queue of bin/heavy, and
what may be stuck. Numbers, times and program names only. Nothing here stops, slows down or starts anything.

A thing may be stuck when it has open work and gives no sign: no file written and next to no processor time. One that
runs for long but works is called busy.
"""
from pathlib import Path
import re
import stat
import time

from . import machine, resources, system, targets
from .targets import TARGETS

SILENT = 1800  # Seconds without a sign after which open work may be stuck.
QUIET = 600  # Seconds without processor time after which a job counts as idle.
WAIT = 3600  # Seconds in the queue.
HOURS = 7200  # Holding cores or graphics memory for so long is worth a line.
IDLE = .05  # Cores. A program that only waits uses less.
KNOWN = 5  # Runs of a kind before its usual time counts.
KINDS = 512  # Limit the cache of job durations, including one-off program names.
CHECK = 3  # Look for stuck things in every third pass.
AIS = {"claude", "codex", "gemini", "agy", "grok"}
# These only start or guard the real program.
WRAPPERS = {"bash", "sh", "dash", "timeout", "time", "nice", "ionice", "xargs", "env", "bwrap", "flock", "sleep", "tee", "setsid"}


def longer(past):
    """From when a job runs unusually long, given how long the last ones of its kind took."""
    return max(SILENT, 3*max(past)) if len(past) >= KNOWN else HOURS


def written(home, cwd, ident):
    """When a session or one of its helpers last wrote its own file. The files are not opened."""
    folder, times = home/".claude/projects"/re.sub(r"[^A-Za-z0-9]", "-", cwd), []
    try:
        if any(machine.led_away(part) for part in (folder.parent.parent, folder.parent, folder)):
            return None
        paths = [folder/(ident+".jsonl")]
        helpers = folder/ident/"subagents"
        if not machine.led_away(helpers.parent) and not machine.led_away(helpers):
            paths.extend(helpers.glob("agent-*.jsonl"))
    except OSError:
        return None
    for path in paths:
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                times.append(info.st_mtime)
        except OSError:
            continue
    return max(times, default=None)


class Watch:
    """The background part. One pass every `resources.EVERY` seconds."""
    def __init__(self, store, cfg, reader=None, home=None, sessions=None):
        from . import health
        self.store, self.cfg, self.reader, self.home = store, cfg, reader or resources.Reader(), home or Path.home()
        self.sessions = sessions or (lambda: health.running(self.home))
        self.jobs, self.active, self.passes, self.minute, self.began, self.measured = {}, {}, 0, None, None, None
        self.past = dict(list((store.cache("load/past")[1] or {}).items())[-KINDS:])
        self.reader.recall(store.cache("load/hour")[1] or {}, time.time())

    def look(self, now=None):
        now = now or time.time()
        self.began = self.began or now
        targets = TARGETS.table()
        seats = {t.id: t.folder.name if t.kind == "controller" else targets[t.parent].folder.name for t in targets.values()}
        projects = system.discover(self.cfg)
        seen = {p["name"] for p in projects}
        for target in targets.values():
            if target.kind == "controller" and target.folder.name not in seen:
                projects.append({"name": target.folder.name, "path": str(target.folder)})
                seen.add(target.folder.name)
        found = self.reader.look(sorted(projects, key=lambda p: (-len(p["path"]), p["path"])), now, seats)
        if self.measured is None and found["open"]["cpu"] is not None:
            self.measured = now
        family = self.reader.family()
        found["queue"] = self.queue(now, family)
        if self.passes % CHECK == 0:
            self.stuck = self.search(now, family, found["queue"])
        found["sessions_ok"] = self.sessions_ok
        found["stuck"], self.passes = self.stuck, self.passes+1
        self.store.cache_put("load", now, found)
        if self.minute != int(now//60):
            self.minute = int(now//60)
            self.store.cache_put("load/hour", now, self.reader.hour())

    def working(self, pid, now, family):
        """Cores, memory and graphics memory of a job with all its parts, and since when it hardly computes."""
        tree = self.reader.tree(pid, family)
        cores = sum(p.cores for p in tree)
        key = (pid, tree[0].start if tree else None)
        # Time of children that ended is a sign as well: some jobs start one short program after the other.
        if cores+sum(p.past for p in tree) >= IDLE or key not in self.active:
            self.active[key] = now
        return {"cores": round(cores, 2), "memory": sum(p.private for p in tree), "video": sum(p.video for p in tree)}, self.active[key], tree

    # -- the queue

    def queue(self, now, family):
        line = resources.queue(self.reader.proc, self.reader.line)
        if line is None:
            return None
        rows, seen = [], {}
        for pid, at in line["running"]:
            p = self.reader.known.get(pid)
            use, last, tree = self.working(pid, now, family) if p else ({"cores": 0, "memory": 0, "video": 0}, now, [])
            names = {}
            for part in tree:
                if part.program not in WRAPPERS:
                    names[part.program] = names.get(part.program, 0)+part.own+part.ended
            old = self.jobs.get((pid, p and p.start), {})
            job = {"folder": p.project if p else None, "at": at, "name": max(names, key=names.get) if names else old.get("name", ""),
                   "active": last, "waits": False, **use}
            rows.append(job)
            # A slot of an older bin/heavy does not say whose it is. It is counted and not judged.
            if p:
                seen[pid, p.start] = job
        changed = False
        for key, job in self.jobs.items():
            if key not in seen and job["name"]:
                kind = f"{job['folder']}/{job['name']}"
                self.past[kind] = [*self.past.pop(kind, []), round(now-job["at"])][-30:]
                changed = True
        if changed:
            while len(self.past) > KINDS:
                del self.past[next(iter(self.past))]
            self.store.cache_put("load/past", now, self.past)
        self.jobs = seen
        for pid, at in line["waiting"]:
            p = self.reader.known.get(pid)
            rows.append({"folder": p.project if p else None, "at": at, "name": "", "active": now, "waits": True,
                         "cores": 0, "memory": 0, "video": 0})
        return rows

    # -- what may be stuck

    def search(self, now, family, queue):
        found = []

        def add(state, what, folder, name, since, use, space=None):
            found.append({"state": state, "what": what, "folder": folder, "space": space, "name": name, "since": since,
                          **{k: use[k] for k in ("cores", "memory", "video")}})
        for job in queue or ():
            if job["waits"]:
                if now-job["at"] > WAIT:
                    add("stuck", "wait", job["folder"], "", job["at"], job)
            elif job["name"] and now-job["at"] > longer(self.past.get(f"{job['folder']}/{job['name']}", [])):
                add("stuck" if now-job["active"] > QUIET else "busy", "job", job["folder"], job["name"], job["at"], job)
        self.search_sessions(now, family, add)
        self.search_helpers(now, add)
        # A reused PID belongs to another job, even if no pass saw it leave.
        self.active = {k: v for k, v in self.active.items() if (p := self.reader.known.get(k[0])) and p.start == k[1]}
        order = {"stuck": 0, "busy": 1}
        return sorted(found, key=lambda r: (order[r["state"]], r["since"]))

    def search_sessions(self, now, family, add):
        """Sessions with an open turn that write nothing, and programs that hold much without a session that works."""
        from .health import reference
        listed, states = self.sessions(), {}
        self.sessions_ok = listed is not None
        with self.store.db() as db:
            names = {r["ref"]: r["name"] for r in db.execute("SELECT ref,name FROM session_health WHERE ended IS NULL")}
        for item in listed or ():
            sign = max(filter(None, (written(self.home, item["cwd"], item["session"]), item["changed"])))
            use, last, _ = self.working(item["pid"], now, family)
            states[item["pid"]] = {"busy": item["busy"], "sign": sign}
            if item["busy"] and now-sign > SILENT:
                p = self.reader.known.get(item["pid"])
                # A long compile or render writes nothing either, but it computes.
                add("stuck" if now-last > QUIET else "busy", "session", p.project if p else None,
                    names.get(reference("claude", item["session"]), "Claude session"), sign, use)
        if listed is None:
            return
        rooms = {}
        for p in self.reader.known.values():
            if p.program in AIS and p.unit:
                rooms.setdefault(p.unit, []).append(p.pid)
        for p in list(self.reader.known.values()):
            since = self.held(p, now)
            if since is None or now-since < HOURS or p.program in AIS:
                continue
            above, chain = p, []
            while above and not resources.edge(above.comm) and len(chain) < 64:
                chain.append(above.pid)
                above = self.reader.known.get(above.parent)
            near = [pid for pid in chain if self.reader.known[pid].program in AIS] or rooms.get(p.unit, [])
            use = {"cores": p.cores, "memory": p.private, "video": p.video}
            told = [states[pid] for pid in near if pid in states]
            if told:
                sign = max(t["sign"] for t in told)
                if any(t["busy"] for t in told) or now-sign < SILENT:
                    add("busy", "program", p.project, p.program, since, use)
                else:
                    add("stuck", "silent", p.project, p.program, sign, use)
            # Another AI's program is there but does not tell whether it works. A service and an open terminal belong there.
            elif not near and p.unit and not p.unit.endswith(".service") and above and not above.comm.startswith("tmux"):
                add("stuck", "left", p.project, p.program, since, use)

    def held(self, p, now):
        """Since when a program holds cores or graphics memory. What was there before the first look counts from its start."""
        if not p.holds or now-p.holds[1] > QUIET:
            return None
        if p.holds[0] not in (self.began, self.measured):
            return p.holds[0]
        age = self.age(p)
        # Uptime may lag or be unavailable. It can extend a measured hold, never shorten it.
        if age and age > 0 and ((p.holds[0] == self.began and p.video >= 400) or p.own/resources.TICK/age >= .5):
            return min(p.holds[0], now-age)
        return p.holds[0]

    def age(self, p):
        try:
            return float(resources.small(self.reader.proc+"/uptime").split()[0])-int(p.start)/resources.TICK
        except (OSError, ValueError, IndexError):
            return None

    def search_helpers(self, now, add):
        from . import helpers
        nothing = {"cores": 0, "memory": 0, "video": 0}
        for seat in TARGETS:
            for row in helpers.view(self.store, seat, now, running=True)["rows"]:
                # Without a sign to read nothing is known, and nothing is claimed.
                if row["ended"] is None and row["sign"] and now-row["sign"] > SILENT:
                    add("stuck", "helper", None, row["title"], row["sign"], nothing, TARGETS[seat].parent or seat)


# ---- the page

def share(part, whole):
    value = 100*part/whole if whole else 0.0
    rounded = round(value, 1)
    return value if 0 < value < 100 and rounded in (0, 100) else rounded


def view(store, now=None):
    """Everything the page draws, by project. Folders of one workspace are one project."""
    now = now or time.time()
    at, data = store.cache("load")
    if not data:
        return {"at": None}
    known, groups = targets.folders(), {}
    threads, memory, video = data["threads"], data["memory"], data["video"]

    def group(folder):
        ident, title = known.get(folder, (None, folder))
        key = ident or folder or ""
        return groups.setdefault(key, {"key": key, "space": ident, "title": title or "", "cpu": 0.0, "memory": 0, "video": 0,
                                       "graphics": 0.0, "count": 0, "programs": {}, "running": 0, "waiting": 0, "oldest": None,
                                       "folders": []})
    # The open workspaces come first, always in the same order, so that a colour never changes its place.
    for folder in known:
        group(folder)
    readable = True
    for folder, row in [*data["projects"].items(), (None, data["open"])]:
        mine = group(folder)
        mine["folders"].append(folder or "")
        mine["cpu"] += (row["cpu"] or 0)/100
        mine["memory"] += row["rss"]
        mine["video"] += row["gpu"]
        mine["count"] += row["count"]
        readable = readable and row["share"] is not None
        mine["graphics"] += row["share"] or 0
        for program in row["programs"]:
            kept = mine["programs"].setdefault(program["name"], {"cores": 0, "memory": 0, "video": 0, "share": 0})
            for key in kept:
                kept[key] += program[key]
    for job in data.get("queue") or ():
        mine = group(job["folder"])
        mine["waiting" if job["waits"] else "running"] += 1
        if job["waits"]:
            mine["oldest"] = min(filter(None, (mine["oldest"], job["at"])))
    hour = store.cache("load/hour")[1] or {}
    minutes = range(int(at//60)-resources.MINUTES+1, int(at//60)+1)
    rows, rest = [], groups.pop("")
    busy = None if data["busy"] is None else data["busy"]/100
    small = []
    for key, mine in [*groups.items()]:
        parts = (share(mine["cpu"], threads), share(mine["memory"], memory and memory["total"]),
                 share(mine["video"], video and video["total"]), mine["graphics"])
        if mine["space"] or max(parts) >= .5 or mine["running"] or mine["waiting"]:
            rows.append(mine)
        else:
            if mine["count"]:
                small.append(mine["title"])
            for k in ("cpu", "memory", "video", "graphics", "count"):
                rest[k] += mine[k]
            rest["folders"] += mine["folders"]
    # What no process shows: the kernel, shared memory, the driver.
    sums = {k: sum(r[k] for r in rows) for k in ("cpu", "memory", "video")}
    if busy is not None:
        rest["cpu"] = max(rest["cpu"], busy-sums["cpu"])
    rest["memory"] = max(rest["memory"], memory["used"]-sums["memory"]) if memory else rest["memory"]
    rest["video"] = max(rest["video"], video["used"]-sums["video"]) if video else rest["video"]
    rest["title"], rest["small"] = "Other", small

    def average(minute, folders, index, scale):
        saved = hour.get(str(minute), {})
        values = [saved[f][index] for f in folders if f in saved]
        return round(sum(values)/scale, 1) if values and None not in values else None

    for mine in (*rows, rest):
        mine["hour"] = {name: [average(m, mine["folders"], i, scale) for m in minutes]
                        for i, (name, scale) in enumerate((("cpu", threads), ("graphics", 1)))}
        mine["share"] = {"cpu": None if busy is None else share(mine["cpu"], threads),
                         "memory": share(mine["memory"], memory["total"]) if memory and memory["total"] else None,
                         "graphics": round(mine["graphics"], 1) if readable else None,
                         "video": share(mine["video"], video["total"]) if video and video["total"] else None}
        mine["programs"] = sorted(({"name": n, **v} for n, v in mine["programs"].items()),
                                  key=lambda p: resources.largest(p, (threads, video, memory)))[:4]
        for key in ("cpu", "graphics"):
            mine[key] = round(mine[key], 1)
            # The stored hour ends with the last full minute. The line goes on to the reading above it.
            mine["hour"][key][-1] = mine["share"][key]
        del mine["folders"]
    stuck = []
    for row in data.get("stuck") or ():
        ident, title = known.get(row["folder"], (None, row["folder"]))
        space = row["space"] or ident
        stuck.append({**{k: row[k] for k in ("state", "what", "name", "since", "cores", "memory", "video")}, "space": space,
                      "title": TARGETS[space].title if space else title or ""})
    return {"at": at, "every": resources.EVERY, "threads": threads, "measured": busy is not None, "memory": memory, "video": video,
            "graphics": readable, "sessions_ok": data.get("sessions_ok"), "queue": data.get("queue") is not None, "projects": rows, "other": rest, "stuck": stuck}
