import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from controller import desk, seat
from hub import dashboard, health, names, shifts, system, versions
from hub.store import Store
from ops import renew


class Programs(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.root = Path(room.name)
        self.store = Store(self.root/"test.db")
        self.unit = names.unit("host")

    def sample(self, active=True):
        def run(args):
            if "list-unit-files" in args:
                return self.unit+" enabled"
            if "list-units" in args:
                return ""
            self.assertIn("ExecMainStartTimestamp", args[-3])
            state = "active" if active else "inactive"
            return (f"UnitFileState=enabled\nActiveState={state}\nMainPID={os.getpid()}\n"
                    "ExecMainStartTimestamp=Thu 2020-12-24 12:00:00 UTC")
        running = {}
        system.services({"services": []}, time.time(), run, self.root, running)
        dashboard.Sampler(self.store, {}, lambda *_: {"_running": running, "hardware": {"monitor": {"latest": None}}}).sample()
        return dashboard.health(self.store)["programs"]

    def test_before_and_off(self):
        health.opened(self.store, "test", "host", True, chat="host")
        with self.store.db(True) as db:
            db.execute("UPDATE session_health SET changed=?", (time.time(),))
        self.assertIn("older than this check since Dec 24", self.sample()["host"])
        self.assertEqual(health.route(self.store, [])["sessions"][0]["program"]["started"], 1608811200)
        self.assertEqual(self.sample(False), {})
        self.assertNotIn("program", health.route(self.store, [])["sessions"][0])

    def test_late_import(self):
        path = self.root/"controller/feed.py"
        path.parent.mkdir()
        path.write_text("first")
        name = "controller.feed_test"

        class Late(desk.Desk):
            def start(self):
                sys.modules[name] = SimpleNamespace(__file__=path)

            def step(self):
                self.stopping = True

            def leave(self):
                pass

        with (patch.object(seat, "own_store", return_value=shifts.Seated(self.store.path, "host")),
              patch.object(seat, "lock", return_value=self.root/"lock"), patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__)),
              patch.dict(sys.modules), patch.object(versions, "ROOT", self.root)):
            desk.work("host", Late)
            self.assertIn("same", self.sample()["host"])
            path.write_text("second")
            self.assertIn("1 file differs", self.sample()["host"])
            path.write_text("first")
            self.assertIn("same", self.sample()["host"])

    def test_only_chat_code_prompts_a_restart(self):
        health.opened(self.store, "test", "host", True, chat="host")
        with self.store.db(True) as db:
            db.execute("UPDATE session_health SET changed=?", (time.time(),))
        for name, warn in (("hub/asks.py", False), ("private/other.py", False),
                           ("controller/desk.py", True), ("private/example.py", True)):
            with self.subTest(name=name), patch.dict("hub.targets.ROWS", host={"code": "example"}):
                self.store.cache_put("program/host", time.time(), {"pid": os.getpid(), "files": {name: "previous"}})
                self.assertIn("1 file differs", self.sample()["host"])
                self.assertEqual("program" in health.route(self.store, [])["sessions"][0], warn)

    def test_start(self):
        class Once(desk.Desk):
            def run(self):
                pass
        with (patch.object(seat, "own_store", return_value=shifts.Seated(self.store.path, "host")),
              patch.object(seat, "lock", return_value=self.root/"lock"), patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__))):
            desk.work("host", Once)
        files = self.store.cache("program/host")[1]["files"]
        self.assertIn("controller/desk.py", files)
        self.assertIn("hub/health.py", files)
        self.assertTrue(self.sample()["host"].startswith("same"))

    def test_page_edit_and_repair(self):
        path = self.root/"hub/test.py"
        path.parent.mkdir()
        path.write_text("first")
        start = time.time()
        old = versions.fingerprint(path)
        with patch.object(versions, "ROOT", self.root):
            self.store.cache_put("program/host", start, {"pid": os.getpid(), "files": {"hub/test.py": old}})
            (self.root/"page.js").write_text("new")
            self.assertIn("same", self.sample()["host"])
            path.write_text("second")
            self.assertIn("1 file differs", self.sample()["host"])
            path.unlink()
            self.assertIn("1 file differs", self.sample()["host"])

    def test_change_during_start(self):
        path = self.root/"controller/test.py"
        path.parent.mkdir()
        path.write_text("first")
        started = time.time()
        path.write_text("second")
        # Even on a file system with coarse timestamps, put the edit after startup.
        started = min(started, path.stat().st_ctime-1)
        with (patch.object(versions, "ROOT", self.root),
              patch.dict(sys.modules, {"controller.test": SimpleNamespace(__file__=path)})):
            note = versions.loaded(started, {})
            self.assertEqual(note["files"], {"controller/test.py": None})
            self.store.cache_put("program/host", started, note)
            self.assertIn("unknown", self.sample()["host"])
            note["pid"] += 1
            self.store.cache_put("program/host", started, note)
            self.assertIn("older than this check", self.sample()["host"])


class Renew(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        root = Path(room.name)
        self.store = Store(root/"test.db")
        self.pin = root/"session"
        self.pin.write_text("first")
        self.store.cache_put("engine/live/host", time.time(), ["model", "high"])
        self.store.cache_put("context/live/host", time.time(), {"busy": False})
        self.enterContext(patch.object(seat, "pin", return_value=self.pin))
        self.caller = self.enterContext(patch.object(renew, "cgroup_unit", return_value=None))
        self.service = self.enterContext(patch.object(renew, "service"))
        self.enterContext(patch.object(time, "sleep"))
        self.enterContext(patch.object(time, "monotonic", side_effect=iter(range(500))))

    def test_refuse(self):
        with self.store.db() as db:
            with self.assertRaisesRegex(SystemExit, "Unknown"):
                renew.renew(db, "no/such")
            self.caller.return_value = names.unit("host")
            with self.assertRaisesRegex(SystemExit, "itself"):
                renew.renew(db, "host")
            self.caller.return_value = None
            self.store.cache_put(shifts.ABLE+"host", 1, shifts.WINDOW)
            with self.assertRaisesRegex(SystemExit, "window of its own"):
                renew.renew(db, "host")
            self.store.cache_put(shifts.ABLE+"host", 1, True)
            shifts.begin(db, "host", "codex", "test", "owner")
            with self.assertRaisesRegex(SystemExit, "controller is on duty"):
                renew.renew(db, "host")
        self.service.assert_not_called()

    def test_wait(self):
        for busy, age in [(True, 0), (False, 150)]:
            self.store.cache_put("context/live/host", time.time()-age, {"busy": busy})
            with self.store.db() as db, self.assertRaisesRegex(SystemExit, "Not quiet"):
                renew.renew(db, "host")
        self.store.cache_put("context/live/host", time.time(), {"busy": False})
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('host','one','test','work',1)")
            with self.assertRaisesRegex(SystemExit, "Not quiet"):
                renew.renew(db, "host")
            db.execute("UPDATE helpers SET ended=2")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','test',1,1)")
            with self.assertRaisesRegex(SystemExit, "Not quiet"):
                renew.renew(db, "host")
        self.service.assert_not_called()

    def test_window_opened_while_waiting_blocks_restart(self):
        def probe(target, restart=False):
            self.assertFalse(restart, "restarted a window")
            self.store.cache_put(shifts.ABLE+target, time.time(), shifts.WINDOW)
            return (1, 2)
        self.service.side_effect = probe
        with self.store.db() as db, self.assertRaisesRegex(SystemExit, "window of its own"):
            renew.renew(db, "host")

    def test_active_stand_in_blocks_restart(self):
        with self.store.db(True) as db:
            number = shifts.begin(db, "host", "codex", "test", "owner")
            db.execute("UPDATE shifts SET state='on' WHERE id=?", (number,))
            with self.assertRaisesRegex(SystemExit, "controller is on duty"):
                renew.renew(db, "host")
        self.service.assert_not_called()

    def test_three_quiet_checks_then_one_last_check(self):
        def probe(target, restart=False):
            self.assertFalse(restart)
            self.assertEqual(quiet.call_count, 3)
            self.store.cache_put("context/live/host", time.time(), {"busy": True})
            return (1, 2)
        self.service.side_effect = probe
        with self.store.db() as db, patch.object(renew, "quiet", wraps=renew.quiet) as quiet:
            with self.assertRaisesRegex(SystemExit, "Not quiet"):
                renew.renew(db, "host")

    def test_no_restart_without_the_old_process(self):
        self.service.return_value = None
        with self.store.db() as db, self.assertRaisesRegex(SystemExit, "running chat"):
            renew.renew(db, "host")
        self.service.assert_called_once_with("host")

    def test_restart_once(self):
        calls = []
        def service(target, restart=False):
            if restart:
                calls.append(target)
                self.store.cache_put("engine/live/host", time.time(), ["model", "medium"])
            return (3, 4) if calls else (1, 2)
        self.service.side_effect = service
        with self.store.db() as db:
            self.assertEqual(renew.renew(db, "host"), "conversation same, model same, effort changed")
        self.assertEqual(calls, ["host"])
