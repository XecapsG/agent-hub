"""Background sampling, evidence-based briefing and independent reader cursors."""
import json
import logging
import os
import shutil
import stat
import sqlite3
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

from . import projects as agents
from . import repos, resources, versions, work
from . import machine, system, storage
from .config import english
from .markdown import progress
from .store import CHAT_SPACE, dump, require, string
from .words import many


def collect(cfg, now, git=None):
    home = Path(cfg.get("home") or cfg["project_root"])
    projects = system.discover(cfg)
    hardware = system.hardware(cfg, now)
    disks = system.disks(cfg, now)
    running = {}
    services, associations, units_ok = system.services(cfg, now, running=running)
    queues, spool = system.queues(cfg, now)
    unmatched = agents.collect_projects(projects, associations, now, home, git=git)
    return {"_running": running, "work": work.collect(cfg, now), "hardware": hardware, "storage": disks, "services": services, "user_units_ok": units_ok,
            "queues": queues, "spool": spool, "projects": projects, "unmatched": unmatched}


class Sampler:
    def __init__(self, store, cfg, collect_fn=collect, size_fn=system.size_project):
        self.store, self.cfg = store, cfg
        self.collect_fn, self.size_fn = collect_fn, size_fn
        self.stop, self.watch, self.repos = threading.Event(), None, None

    def sample(self):
        at = time.time()
        data = self.collect_fn(self.cfg, at, git=repos.view(self.store)) if self.collect_fn is collect else self.collect_fn(self.cfg, at)
        if "_running" in data:
            self.store.cache_put("programs", at, versions.compare(self.store, data.pop("_running")))
        with self.store.db(True) as db:
            storage.measure(db, data, at)
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", ("overview", at, dump(data)))

    def size_pass(self):
        if machine.WINDOWS and self.size_fn is system.size_project:
            return
        for name, path in storage.locations(self.cfg):
            if self.stop.is_set():
                break
            at = time.time()
            key = "du/"+name
            with self.store.db(True) as db:
                last = db.execute("SELECT at,value FROM cache WHERE name=?", (key,)).fetchone()
                # Nobody else measures: one that is still under way was cut off by a restart.
                if last and 0 <= at-last["at"] < {"Collecting": 0, "Collecting failed": 3600}.get(json.loads(last["value"]), 21600):
                    continue
                db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, at, '"Reading"'))
            result = (0, [])
            if path:
                try:
                    before = os.lstat(path)
                    result = self.size_fn(path) if stat.S_ISDIR(before.st_mode) else None
                    after = os.lstat(path)
                    if not os.path.samestat(before, after):
                        result = None
                    elif result and before.st_ctime_ns != after.st_ctime_ns and any(
                            not stat.S_ISDIR((Path(path)/item["name"].partition("/")[0]).lstat().st_mode) for item in result[1]):
                        # A large folder counted here may already be on the next disk.
                        result = None
                except OSError:
                    result = None
            if result is not None:
                finished = time.time()
                day = datetime.fromtimestamp(finished, timezone.utc).date().isoformat()
                self.store.size_put(name, day, finished, *result)
            self.store.cache_put(key, at, "Collected" if result is not None else "Collecting failed")

    def loop(self, fn, interval):
        last_error = None
        while not self.stop.is_set():
            try:
                fn()
                last_error = None
            except (OSError, sqlite3.OperationalError) as exc:
                # Keep polling, but log the same outage only once per collector.
                error = type(exc), getattr(exc, "errno", None), getattr(exc, "sqlite_errorcode", None)
                if error != last_error:
                    logging.exception("Collector failed: %s", fn.__name__)
                last_error = error
            except Exception:
                last_error = None
                logging.exception("Collector failed: %s", fn.__name__)
            # Event.wait pauses in suspend. Recheck long waits against time since boot
            # so one overdue pass runs soon after wake, without replaying missed passes.
            if self.stop.is_set():
                break
            left = interval
            end = machine.up()+interval
            while left > 0 and not self.stop.wait(min(left, 30)):
                left = end-machine.up()

    def usage_pass(self):
        from .metering import collect as collect_usage
        collect_usage(self.store,self.cfg)

    def claude_pass(self):
        from .claude_usage import start
        start()

    def preview_pass(self):
        if shutil.disk_usage(self.store.path).free < CHAT_SPACE:
            return
        from .reports import share_previews
        from .thumbnails import collect
        collect(self.store, self.cfg, self.stop)
        if not self.stop.is_set():
            share_previews(self.store)

    def answers_pass(self):
        from .asks import release
        release(self.store)

    def briefs_pass(self):
        from .briefs import remind, unasked
        remind(self.store, self.cfg)
        unasked(self.store, self.cfg)

    def morning_pass(self):
        from .morning import step
        step(self.store, self.cfg)

    def shown_pass(self):
        from controller.chinese import ahead
        ahead(self.store)

    def backup_pass(self):
        self.store.backup()

    def load_pass(self):
        from .load import Watch
        self.watch = self.watch or Watch(self.store, self.cfg)
        self.watch.look()

    def repos_pass(self):
        from .repos import Watch
        self.repos = self.repos or Watch(self.store, self.cfg)
        self.repos.look()

    def group_pass(self):
        from .groups import collect
        collect(self.store)

    def health_pass(self):
        from .health import read
        read(self.store)

    def start(self):
        from .usage import INTERVAL
        from .versions import Proof
        from .repos import EVERY as REPOS_EVERY
        proof = Proof(self.store.path.parent.parent)
        self.store.loaded_revision = proof.commit  # Proof forgets it after the first good run.
        for fn, interval in ((self.answers_pass, 2), (self.sample, 30), (self.size_pass, 300), (self.usage_pass, INTERVAL),
                             (self.claude_pass, INTERVAL), (self.preview_pass, 300), (self.briefs_pass, 600), (self.morning_pass, 60), (self.shown_pass, 10), (self.backup_pass, 3600),
                             (self.group_pass, 60), (self.health_pass, 20), (self.load_pass, resources.EVERY), (self.repos_pass, REPOS_EVERY), (proof.step, 60)):
            threading.Thread(target=self.loop, args=(fn, interval), daemon=True).start()


def service_problem(service):
    state = service["state"]
    failed_results = {"exit-code", "signal", "core-dump", "timeout", "watchdog", "resources",
                      "protocol", "start-limit-hit", "oom-kill"}
    if (state == "failed" or service.get("substate") == "failed"
            or ((state == "inactive" or service.get("substate") in ("auto-restart", "auto-restart-queued"))
                and service.get("result") in failed_results)):
        return "Failed"
    if state == "inactive" and service.get("type") in ("simple", "exec", "forking", "dbus", "notify", "notify-reload", "idle"):
        return "Not running"
    return None


def blockers(data, cfg, now, boots_seen=0):
    rows = []
    def add(key, title, impact, action, evidence, at, actor="Owner", level="Notice"):
        rows.append(dict(key=key, title=title, impact=impact, action=action, evidence=str(evidence),
                         at=at, actor=actor, level=level))

    t = cfg["thresholds"]
    if data["at"] is not None:
        hw = data["hardware"]
        sample = hw["monitor"]["latest"]
        if not system.fresh(data["at"], now, 120):
            add("overview", "The overview is out of date", "The server may have changed since", "Check whether the collector is running", "Last overview", data["at"])
        watched = hw["monitor"].get("set", True)
        live = sample and system.monitor_fresh(sample["at"], now)
        if watched and not live:
            add("monitor", "Monitoring data is out of date" if sample else "Monitoring data is missing", "The current temperature is unknown",
                "Check the monitoring file and the job that writes it", "Last row" if sample else "No valid row was read", sample["at"] if sample else hw["at"])
        if live:
            for k in ("cpu", "gpu"):
                v = sample[k+"_temp_c"]
                if v is not None and v >= t[k+"_warn"]:
                    add(k, f"{k.upper()} is too hot", "Continued load may slow it down", "Check the cooling and heavy jobs", f"{v:g} °C",
                        sample["at"], level="Critical" if v >= t[k+"_crit"] else "Warning")
        for row in hw.get("sensors") or ():
            if watched and not live and row.get("source") != "hwmon":
                continue
            says, value, unit = row.get("says", {}), row["value"], "rpm" if row["unit"] == "rpm" else row["unit"]
            key, evidence = says.get("key", "sensor/"+row["label"]), None if value is None else f"{value:g} {unit}"
            fresh = system.fresh(row["at"], now, t["sensor_stale_seconds"])
            if "min" in row and (value is None or not fresh):
                add(says.get("lost", key+"/lost"), says.get("lost_title", f"No reading from {row['label']}"), says.get("lost_impact", "The present state is unknown"),
                    says.get("lost_action", "Check the sensor and the job that reads it"), says.get("lost_last", "Last reading") if row["at"] else says.get("lost_none", "Nothing was read"),
                    row["at"] or (hw if row.get("source") == "hwmon" else sample or hw)["at"])
            elif value is not None and fresh and ((low := value < row.get("min", float("-inf"))) or value >= row.get("warn", float("inf"))):
                add(key, says.get("title", f"{row['label']} too low" if low else f"{row['label']} too high"),
                    says.get("impact", "Parts may overheat or slow down"), says.get("action", "Check the cooling and heavy jobs"), evidence, row["at"],
                    level="Critical" if low or value >= row.get("crit", float("inf")) else "Warning")
        unseen = [e["at"] for e in hw["boots"]
                  if e["unclean"] and now-30*86400 <= e["at"] <= now and e["at"] > boots_seen]
        if unseen:
            newest = max(unseen)
            add("boot/"+str(newest), "Power loss", "There is no record of a shutdown before the start", "Check the power supply and the tasks that were affected",
                f"{len(unseen)} unconfirmed {many(len(unseen), 'start', 'starts')} after a crash or power cut in the last 30 days, most recently", newest, level="Warning")
        for s in data["services"]:
            problem = service_problem(s)
            if problem:
                evidence = " / ".join(v for v in (s.get("type"), s["state"], s.get("substate"), s.get("result")) if v)
                add("service/"+s["scope"]+"/"+s["unit"], s["unit"]+" "+problem, "Work that depends on this service may be held up",
                    "Check what the service is for and its log", evidence, s["at"], level="Warning")
        for d in data["storage"]["disks"]:
            if not system.fresh(d["at"], now, 120):
                continue
            if d.get("warning"):
                add("disk/"+d["path"], storage.warning(d), "Jobs that write files may stop", "Check what takes the space and plan a clean-up",
                    f'{d["pct"]}%', d["at"], level="Warning")
                rows[-1]["storage"] = True
            elif (d.get("pct") or 0) >= t["disk_warn"]:
                add("disk/"+d["path"], f"{d['path']} is almost full", "Jobs that write files may stop", "Check what takes the space and plan a clean-up",
                    f'{d["pct"]}%', d["at"], level="Warning")
        spool = data["spool"]
        if spool["failed"]:
            add("spool", "Render jobs failed", "Some output is missing", "Check the records of the failed jobs", f"{spool['failed']} failed {many(spool['failed'], 'file', 'files')}", spool["at"])
    else:
        add("overview", "Waiting for the first reading", "The state of the server is unknown", "Check the collector’s health", "No snapshot yet", None)
    for p in data["projects"]:
        disconnected = [c.get("name") or c["session"]+" "+c["pane"] for c in [*p["units"], *p["panes"]]
                        if c["activityCode"] == "disconnected" and c.get("agent", True)]
        # All tmux sessions share one tmux server, so a live agent can sit in another
        # unit's cgroup. Only report a disconnect when the project has no live agent at all.
        if disconnected and not p["processes"]:
            add("agent/"+p["name"], f"Session of {p['title']} disconnected", "Work in this session may have stopped", "Check the session and its processes",
                f"No agent was found for it: {', '.join(disconnected)}", p["at"], p["title"]+" Agent")
    for p in data["plans"]:
        if p["archived"] or p["status"] in ("Done", "On hold") or not p["target"]:
            continue
        days = (date.fromisoformat(p["target"])-datetime.fromtimestamp(now).date()).days
        if days <= 7:
            add("plan/"+str(p["id"]), p["title"]+(" is overdue" if days < 0 else " is due soon"), "The plan needs attention",
                "Confirm the progress or change the target date", p["target"], p["updated"], p["project"]+" Agent" if p["project"] else "Owner",
                "Warning" if days < 0 else "Notice")
    return sorted(rows, key=lambda r: ("Critical", "Warning", "Notice").index(r["level"]))


def dashboard(store, cfg, now=None, *, boots_seen=0, short=False):
    now = time.time() if now is None else now
    at, snapshot = store.cache("overview")
    data = dict(snapshot or {"projects": [], "unmatched": [], "services": [], "queues": []}, at=at)
    seconds = min(600, cfg["thresholds"]["activity_seconds"])
    for p in data["projects"]:
        for c in [*p["panes"], *p["units"]]:
            c["activityCode"] = agents.session_activity(p, c, now, seconds)
            c["state"] = agents.ACTIVITY[c["activityCode"]]
    if short:
        with store.db() as db:
            data["plans"] = [dict(r) for r in db.execute(
                "SELECT id,archived,updated,json_extract(fields,'$.title') AS title,json_extract(fields,'$.status') AS status,"
                "json_extract(fields,'$.target') AS target,json_extract(fields,'$.project') AS project FROM plans "
                "WHERE archived=0 ORDER BY updated DESC,id DESC")]
        issues = blockers(data, cfg, now, boots_seen)
        hw = data.get("hardware")
        if hw and "monitor" in hw:
            # The bar needs the latest reading and the first card's memory. Alerts above use the full sample.
            hw = {"monitor": {"latest": hw["monitor"]["latest"]}, "gpus": hw.get("gpus", [])[:1]}
        return {"at": at, **({"hardware": hw} if "hardware" in data else {}), "issues": issues}
    _, load = store.cache("load")
    data["resources"] = load and {k: load[k] for k in ("at", "threads", "projects")}
    sizes = store.sizes(now)
    for disk in data.get("storage", {}).get("disks", ()):
        storage.parts(disk, now)
    attempts = store.size_attempts()
    for p in data["projects"]:
        p["activityCode"], p["state_at"] = agents.activity(p, now, seconds)
        p["state"] = agents.ACTIVITY[p["activityCode"]]
        p["activity_limit"] = seconds
        if "git" in p:
            p["git"] = repos.summary(p["name"], p["git"])
        p["size"] = sizes.get(p["name"])
        if p["size"]:
            p["size"]["folders"] = storage.visible(p["size"]["folders"], p["name"])
        p["size_attempt"] = attempts.get(p["name"])
        p["storage_visible"] = not storage.ROOT_RULES.hides_name(p["name"])
    data["plans"] = []
    for p in store.plans():
        p["checklist"] = progress(p.pop("body"))
        data["plans"].append(p)
    data["requests"] = store.requests()
    data["issues"] = blockers(data, cfg, now, boots_seen)
    return data


def boot_cursor(actor):
    return "web-boot/"+actor


def waiting(store):
    """New projects that are not ready yet, for the page's + button."""
    with store.db() as db:
        return [dict(r) for r in db.execute("SELECT id,title,state,note FROM projects WHERE state IN ('submitted','opening','failed') ORDER BY changed")]


def web_dashboard(store, cfg, actor, short=False):
    with store.db():
        _, seen = store.cache(boot_cursor(actor))
        from .server import build, code
        from .usage import PAID, quota
        mark = code()
        return {**dashboard(store, cfg, boots_seen=seen or 0, short=short), "quota": quota(store), "payer": PAID["payer"], "build": build(mark), "code": mark,
                "revision": getattr(store, "loaded_revision", None), "opening": waiting(store), **({"lacks": machine.LACKS} if machine.LACKS else {})}


def mark_boot(store, actor, until):
    require(type(until) in (float, int) and 0 < until <= time.time()+30)
    with store.db(True) as db:
        db.execute("""INSERT INTO cache VALUES(?,?,?) ON CONFLICT(name) DO UPDATE
                   SET value=excluded.value, at=excluded.at WHERE CAST(cache.value AS REAL)<excluded.at""",
                   (boot_cursor(actor), until, dump(until)))


def stamp(at):
    if at is None:
        return "at an unknown time"
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def brief(store, cfg, name):
    string(name, 100, True)
    # Serialize snapshot selection with cursor advancement for concurrent readers.
    with store.db(True) as db:
        row = db.execute("SELECT value FROM cursors WHERE name=?", (name,)).fetchone()
        prev = json.loads(row[0]) if row else {}
        seen = prev.get("boots", 0)
        data = dashboard(store, cfg, boots_seen=seen)
        when = lambda at: english(stamp(at))
        lines = ["Report for the controller · "+when(data["at"])]
        current = {i["key"]: [i["title"], i["level"]] for i in data["issues"]}
        changes = {}
        times = {}
        for p in data["projects"]:
            key = "project/"+p["name"]
            git = p["git"]
            changes[key] = [p["state"], git.get("branch"), git.get("subject"),
                            stamp(git["commit"]) if git.get("commit") else None,
                            f'uncommitted changes: {git["dirty"]}' if git.get("dirty") is not None else None]
            times[key] = p["at"]
        for p in data["plans"]:
            if not p["archived"]:
                key = "plan/"+str(p["id"])
                changes[key] = [p["title"], p["status"], f'version {p["version"]}']
                times[key] = p["updated"]
        for r in data["requests"]:
            key = "resource request/"+str(r["id"])
            changes[key] = [r["purpose"], r["status"]]
            times[key] = r["updated"]
        for i in data["issues"]:
            key = i["key"]
            label = "still open" if prev.get("issues", {}).get(key) == current[key] else "new or changed"
            lines.append(f'{label} · {english(i["title"])} | {english(i["impact"])} | {english(i["actor"])}: {english(i["action"])} | {english(i["evidence"])} ({when(i["at"])})')
        for key, item in prev.get("issues", {}).items():
            if key not in current and not key.startswith("boot/"):
                lines.append("no longer reported · "+english(item[0]))
        for key in sorted(changes.keys() | prev.get("changes", {}).keys()):
            if changes.get(key) != prev.get("changes", {}).get(key):
                lines.append("news · "+key+" · "+(" / ".join(english(str(v)) for v in changes[key] if v is not None)
                                              if key in changes else "gone")+" · "+when(times.get(key, data["at"])))
        boot_max = max([seen]+[i["at"] for i in data["issues"] if i["key"].startswith("boot/")])
        db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?)", (name, dump({"issues": current, "changes": changes, "boots": boot_max})))
    return "\n".join(lines if len(lines)>1 else lines+["Nothing new and nothing open"])


def health(store):
    from . import cloud
    from .health import second_copy
    now = time.time()
    at, snap = store.cache("overview")
    latest = snap["hardware"]["monitor"]["latest"] if snap else None
    def freshness(at, limit):
        return {"at": at, "age_seconds": round(now-at, 1) if at is not None else None,
                "fresh": system.fresh(at, now, limit)}
    with store.db() as db:
        workers = [row[0].removeprefix("worker/quota/") for row in db.execute(
            "SELECT name FROM cache WHERE name GLOB 'worker/quota/*' AND value='true' ORDER BY name")]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        # Include copies on other disks. Only disk totals end in a slash.
        sizes = dict(db.execute("SELECT project,max(at) FROM sizes WHERE project NOT LIKE '%/' GROUP BY project"))
    attempts = store.size_attempts()
    copy = second_copy(store, now)
    programs = {}
    for chat, row in versions.programs(store, now).items():
        when = datetime.fromtimestamp(row["started"], timezone.utc).strftime(" since %b %d %H:%M UTC") if row["started"] else ""
        count = row.get("changed")
        detail = ("1 file differs" if count == 1 else f"{count} files differ") if count else ""
        programs[chat] = row["state"]+when+(". "+detail if detail else "")
    return {"programs": programs, "quota_workers": workers, **cloud.warning(store), **({"second_copy": copy} if copy else {}), "integrity": integrity, "overview": freshness(at, 120),
            "monitor": {**freshness(latest["at"] if latest else None, 60),
                        "fresh": system.monitor_fresh(latest["at"] if latest else None, now)},
            "sizes": {k: {**freshness(sizes.get(k), 28800), **attempts.get(k, {})}
                      for k in (sizes.keys() | attempts.keys())}}
