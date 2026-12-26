"""Hook spooling and standalone invocation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from controller import hook
from hub import machine, health, shifts
from hub.store import Store

ROOT = Path(__file__).resolve().parents[1]


class HookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root/"run")}))

    @unittest.skipIf(machine.WINDOWS, "Linux runtime and shared memory permissions")
    def test_manual_seat_can_spool_without_a_runtime_directory(self):
        users, memory = self.root/"users", self.root/"shared"
        users.mkdir(mode=0o755)
        memory.mkdir()
        os.environ.pop("XDG_RUNTIME_DIR")
        with patch.multiple(hook, USERS=users, SHM=memory):
            with self.store.db(True):
                hook.store(self.store.path, "host", {"hook_event_name": "Said", "ref": "one", "text": "hello", "final": True}, patience=0)
            folder = hook.spool(self.store.path, "host")
            self.assertTrue(folder.is_relative_to(memory))
            self.assertEqual((memory/folder.relative_to(memory).parts[0]).stat().st_mode & 0o777, 0o700)
            kept, = folder.glob("*.json")
            self.assertEqual(kept.stat().st_mode & 0o777, 0o600)
            (users/str(os.getuid())).mkdir(mode=0o700)
            hook.catch_up(self.store.path, "host")
            hook.catch_up(self.store.path, "host")
            self.assertFalse(kept.exists())
            with self.store.db() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT text FROM seat_messages")], ["hello"])

    @unittest.skipUnless(machine.WINDOWS, "Windows keeps pending hooks in the user folder")
    def test_pending_hook_survives_a_busy_database(self):
        with patch.object(machine, "passing", return_value=self.root/"runtime"):
            with self.store.db(True):
                hook.store(self.store.path, "host", {"hook_event_name": "Said", "ref": "one", "text": "hello", "final": True}, patience=0)
            folder = hook.spool(self.store.path, "host")
            self.assertTrue(folder.is_relative_to(self.root/"runtime"))
            kept, = folder.glob("*.json")
            hook.catch_up(self.store.path, "host")
            hook.catch_up(self.store.path, "host")
            self.assertFalse(kept.exists())
            with self.store.db() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT text FROM seat_messages")], ["hello"])

    def test_spool_catch_up_and_handle_do_not_grow_sys_path(self):
        health.opened(self.store, "sid-1", None, True, chat="host", now=1000.0)
        before = list(sys.path)
        for _ in range(5):
            hook.spool(self.store.path, "host")
            hook.catch_up(self.store.path, "host")
        hook.store(self.store.path, "host", {"hook_event_name": "Stop", "last_assistant_message": "done"}, now=1000.0)
        hook.write(self.store.path, "host", {"hook_event_name": "StopFailure", "error": "rate_limit", "error_details": "limit"}, 1001.0)
        hook.write(self.store.path, "host", {"hook_event_name": "SessionStart", "source": "compact", "session_id": "sid-1"}, 1002.0)
        self.assertEqual(sys.path, before)
        self.assertEqual(self.store.cache(shifts.REFUSED)[1]["why"], "quota")
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT compactions FROM session_health WHERE chat='host'").fetchone()[0], 1)

    def test_standalone_script_refuses_permission_and_stores_events(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"XDG_RUNTIME_DIR": str(self.root/"run")}
        refused = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT/"controller/hook.py"), str(self.root/"missing.sqlite3"), "host"],
                                 input=json.dumps({"hook_event_name": "PermissionRequest"}), text=True, capture_output=True, env=env, check=True)
        self.assertEqual(json.loads(refused.stdout), hook.REFUSED)
        stored = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT/"controller/hook.py"), str(self.store.path), "host"],
                                input=json.dumps({"hook_event_name": "Stop", "last_assistant_message": "from script"}),
                                text=True, capture_output=True, env=env, check=True)
        self.assertEqual(stored.stderr, "")
        with self.store.db() as db:
            rows = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE seat='host'")]
        self.assertEqual(rows, ["from script"])


if __name__ == "__main__":
    unittest.main()
