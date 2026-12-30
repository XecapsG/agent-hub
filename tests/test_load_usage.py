"""Hardware load: pre-existing CPU runaways, host workspace outside project_root, and missing GPU/memory readings."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ground
from hub import load, resources, targets
from hub.store import Store
from hub.targets import Target


def put_proc(proc, pid, comm, ppid, utime, start, pages, cwd, cgroup, exe):
    folder = proc/str(pid)
    folder.mkdir(exist_ok=True)
    fields = ["S", str(ppid), "1", "1", "0", "-1", "0", "0", "0", "0", "0",
              str(utime), "0", "0", "0", "20", "0", "1", "0", str(start), "0", str(pages), "0"]
    (folder/"stat").write_text(f"{pid} ({comm}) " + " ".join(fields) + "\n")
    (folder/"statm").write_text(f"{pages} {pages} 0 0 0 0 0\n")
    (folder/"cgroup").write_text(cgroup + "\n")
    (folder/"cmdline").write_bytes(comm.encode() + b"\0")
    for link, target in (("cwd", cwd), ("exe", exe)):
        path = folder/link
        if not path.is_symlink():
            path.symlink_to(target, target_is_directory=link == "cwd")


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root/"test.sqlite3")
        self.enterContext(patch("hub.helpers.folder", return_value=None))
        self.enterContext(targets.TARGETS.attached(self.store, self.root))

    def test_job_history_for_reused_pid_and_changing_programs(self):
        reader = resources.Reader(proc=self.root, line=self.root, groups=self.root)
        watch = load.Watch(self.store, {}, reader, self.root, sessions=lambda: [])
        with (patch.object(resources, "queue", return_value={"running": [(20, 0)], "waiting": []}),
              patch.object(load, "KINDS", 3)):
            for i in range(7):
                p = resources.Process(20, i)
                p.parent, p.program, p.project = 1, f"job{i}", "project"
                reader.known = {20: p}
                watch.queue(100+i, {})
                watch.search(100+i, {}, [])
            self.assertEqual(watch.active, {(20, 6): 106})
            self.assertEqual(len(watch.past), 3)
            self.assertIn("project/job5", watch.past)
            self.assertEqual(self.store.cache("load/past")[1], watch.past)

    def test_moved_session(self):
        folder = self.root/".claude/projects/-srv-lab"
        folder.mkdir(parents=True)
        (folder/"sample.jsonl").touch()
        moved = folder.rename(self.root/"archive")
        ground.link(folder, moved)
        self.assertIsNone(load.written(self.root, "/srv/lab", "sample"))

    def test_preexisting_cpu_runaway_is_flagged_after_restart(self):
        home, proc = self.root/"home", self.root/"proc"
        proj = home/"app"
        proj.mkdir(parents=True)
        proc.mkdir()
        gpu = {"video": ""}

        def run(args):
            return gpu["video"] if "--query-compute-apps=pid,used_memory" in args else ""

        reader = resources.Reader(proc=proc, run=run, line=self.root/"no-queue", groups=self.root/"no-groups")
        cfg = {"project_root": str(home), "exclude": [], "projects": {}}
        watch = load.Watch(self.store, cfg, reader=reader, home=home, sessions=lambda: [])
        base, age = 1797920000.0, 3*3600
        tick = resources.TICK
        put_proc(proc, 1, "systemd", 0, 0, 0, 10, home, "0::/init.scope", "/sbin/init")
        for step in range(4):
            now = base + step*20
            (proc/"uptime").write_text(f"{age + step*20:.2f} 0.00\n")
            put_proc(proc, 100, "worker", 1, (age + step*20)*tick, 0, 100, proj, "0::/user.slice/session-1.scope", "/usr/bin/worker")
            put_proc(proc, 101, "gpuapp", 1, 0, 0, 100, proj, "0::/user.slice/session-2.scope", "/usr/bin/gpuapp")
            gpu["video"] = "101, 500\n" if step >= 1 else ""
            watch.look(now)
            if step == 1:
                self.assertEqual(watch.measured, base + 20)
                self.assertEqual(watch.held(reader.known[100], now), base - age)
                # Allocated GPU memory only after pass 0, so it is not backdated to process start.
                self.assertEqual(watch.held(reader.known[101], now), base + 20)
        stuck = load.view(self.store, base + 60)["stuck"]
        self.assertEqual([(r["state"], r["what"], r["name"], r["since"]) for r in stuck],
                         [("stuck", "left", "worker", base - age)])

    def test_without_units_only_a_real_parent_links_a_job_to_a_session(self):
        home, proc = self.root/"home", self.root/"proc"
        home.mkdir()
        proc.mkdir()
        reader = resources.Reader(proc=proc, run=lambda args: "", line=self.root/"no-queue", groups=self.root/"no-groups")
        cfg = {"project_root": str(home), "exclude": [], "projects": {}}
        base, age = 1797920000.0, 3*3600
        seen = [{"pid": 20, "busy": True, "changed": base, "session": "one", "cwd": str(home)}]
        watch = load.Watch(self.store, cfg, reader=reader, home=home, sessions=lambda: seen)
        put_proc(proc, 1, "init", 0, 0, 0, 10, home, "0::/", "/sbin/init")
        put_proc(proc, 20, "claude", 1, 0, 0, 10, home, "0::/", "/usr/bin/claude")
        for step in range(4):
            (proc/"uptime").write_text(f"{age + step*20} 0\n")
            for pid, name, parent in ((30, "worker", 20), (40, "other", 1)):
                put_proc(proc, pid, name, parent, (age + step*20)*resources.TICK, 0, 100, home, "0::/", "/usr/bin/"+name)
            watch.look(base + step*20)
        stuck = load.view(self.store, base + 60)["stuck"]
        self.assertEqual([(r["state"], r["what"], r["name"]) for r in stuck], [("busy", "program", "worker")])

    def test_host_workspace_load_when_project_root_is_subfolder(self):
        home, proc = self.root/"home", self.root/"proc"
        projects_dir, host_dir = home/"projects", home/"agent-hub"
        app_dir, nested_dir = projects_dir/"app", projects_dir/"app/nested"
        for folder in (host_dir, app_dir, nested_dir, proc):
            folder.mkdir(parents=True)
        host = Target("host", "controller", "Agent Hub controller", "Agent Hub", host_dir)
        nested = Target("nested", "controller", "Nested controller", "Nested", nested_dir)
        reader = resources.Reader(proc=proc, run=lambda args: "", line=self.root/"no-queue", groups=self.root/"no-groups")
        cfg = {"project_root": str(projects_dir), "exclude": [], "projects": {}}
        tick, base = resources.TICK, 1797920000.0
        (proc/"meminfo").write_text("MemTotal: 16777216 kB\nMemAvailable: 8388608 kB\n")
        put_proc(proc, 1, "systemd", 0, 0, 0, 10, home, "0::/init.scope", "/sbin/init")
        with targets.TARGETS.attached(self.store, projects_dir), \
                patch.dict(targets.BUILT_IN, {"host": host, "nested": nested}, clear=True), \
                patch.object(resources.os, "cpu_count", return_value=8):
            watch = load.Watch(self.store, cfg, reader=reader, home=home, sessions=lambda: [])
            for step in (0, 1):
                now = base + step*20
                (proc/"uptime").write_text(f"{1000 + step*20:.2f} 0.00\n")
                (proc/"stat").write_text(f"cpu  {10000 + step*80*tick} 0 0 {100000 + step*20*tick} 0 0 0 0 0 0\n")
                put_proc(proc, 200, "python3", 1, step*40*tick, 0, 2000, host_dir, f"0::/user.slice/{resources.names.SEAT}@host.service", "/usr/bin/python3")
                put_proc(proc, 201, "node", 1, step*20*tick, 0, 1000, app_dir, "0::/user.slice/session-1.scope", "/usr/bin/node")
                put_proc(proc, 202, "ruby", 1, step*20*tick, 0, 1000, nested_dir, "0::/user.slice/session-2.scope", "/usr/bin/ruby")
                watch.look(now)
            shown = load.view(self.store, base + 20)
        by_space = {r["space"]: r for r in shown["projects"] if r["space"]}
        app_row = next(r for r in shown["projects"] if r["key"] == "app")
        self.assertGreater(by_space["host"]["cpu"], app_row["cpu"])
        self.assertGreater(by_space["host"]["memory"], 0)
        self.assertGreater(by_space["host"]["hour"]["cpu"][-1], 0)
        self.assertGreater(by_space["nested"]["cpu"], 0)
        self.assertGreater(app_row["cpu"], 0)

    def test_partial_share_stays_partial(self):
        self.assertEqual([load.share(n, 10000) for n in (0, 1, 9999, 10000)], [0, .01, 99.99, 100])

    def test_missing_gpu_or_memory_reports_none_share(self):
        now = 1797920000.0
        base = {"at": now, "threads": 8, "busy": 200.0, "projects": {},
                "open": {"cpu": 200.0, "rss": 2**30, "gpu": 0, "share": None, "count": 5, "top": [], "programs": []},
                "queue": None, "stuck": []}
        self.store.cache_put("load", now, {**base, "memory": {"total": 16*2**30, "used": 8*2**30}, "video": None})
        shown = load.view(self.store, now)
        for row in (*shown["projects"], shown["other"]):
            self.assertIsNone(row["share"]["video"])
            self.assertIsNotNone(row["share"]["memory"])
        self.store.cache_put("load", now, {**base, "memory": None, "video": None})
        shown = load.view(self.store, now)
        for row in (*shown["projects"], shown["other"]):
            self.assertIsNone(row["share"]["memory"])
            self.assertIsNone(row["share"]["video"])
        self.store.cache_put("load", now, {**base, "memory": {"total": 16*2**30, "used": 8*2**30}, "video": {"total": 24576, "used": 6144}})
        shown = load.view(self.store, now)
        self.assertEqual((shown["other"]["share"]["memory"], shown["other"]["share"]["video"]), (50.0, 25.0))


if __name__ == "__main__":
    unittest.main()
