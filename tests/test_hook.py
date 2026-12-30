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
from empty_db import fresh_store

ROOT = Path(__file__).resolve().parents[1]


class HookTests(unittest.TestCase):
    def test_interrupted_turn_confirms_queued_input_even_before_the_mark(self):
        from controller import seat
        log = seat.Log(self.store, "host")
        self.store.cache_put("context/live/host", 10, {"busy": True})
        first, second = [log.add("owner", text) for text in ("One", "Two")]
        log.claim()
        log.submitted(first, 11, True, 2)
        log.claim()
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Interrupt"}, 12, up=3)
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "Next"}, 13, up=4)
        log.submitted(second, 11, True, 2)
        self.assertEqual(log.handed(), [])

    def test_compaction_is_a_wait_and_never_a_receipt(self):
        import time
        from controller import seat
        from hub import contexts
        log = seat.Log(self.store)
        contexts.observe(self.store, "host", 10, 200000, True)
        with patch("time.time", return_value=time.time()-61):
            number = log.add("owner", "Question")
            log.claim()
            log.submitted(number, time.time(), True)
        for event, reason in [({"hook_event_name": "PreCompact"}, "compact"),
                              ({"hook_event_name": "SessionStart", "source": "compact", "session_id": "s"}, "turn")]:
            with self.store.db(True) as db:
                hook.handle(db, "host", event)
            self.assertEqual(log.more()["deliveryWait"], reason)
            self.assertEqual(log.handed(), [number])

    def test_store_drains_the_queue_before_new_work(self):
        folder = self.root/"queue"
        folder.mkdir()
        event = {"hook_event_name": "Said", "ref": "one", "text": "First", "final": True}
        (folder/"1.json").write_text(json.dumps([1, event]))
        with patch.object(hook, "spool", return_value=folder):
            hook.store(self.store.path, "host", dict(event, ref="two", text="Next"))
        with self.store.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT text FROM seat_messages ORDER BY id")], ["First", "Next"])

    def test_failed_spool_write_leaves_no_fragment(self):
        folder = self.root/"queue"
        folder.mkdir()
        prior = folder/"prior.json"
        prior.write_text("[]")
        def full(data, file):
            file.write("[")
            raise OSError("disk full")
        with patch.object(hook, "spool", return_value=folder), patch.object(hook, "catch_up"), patch.object(json, "dump", full):
            with self.assertRaises(OSError):
                hook.store(self.store.path, "host", {"hook_event_name": "Said"})
        self.assertEqual(list(folder.iterdir()), [prior])

    def test_failure_spool_drops_provider_details_but_keeps_quota_evidence(self):
        event = dict(hook_event_name="StopFailure", session_id="sample", error="rate_limit",
                     error_details="PRIVATE", last_assistant_message="PRIVATE")
        self.assertEqual(hook.short(event), dict(hook_event_name="StopFailure", session_id="sample", error="rate_limit"))
        self.assertNotIn("PRIVATE", str(hook.short(dict(event, error="PRIVATE"))))
        self.assertTrue(hook.short(dict(event, agent_id="child"))["agent_id"])

    def test_failure_notes_do_not_quote_the_provider(self):
        from hub.config import english
        for error in ("rate_limit", "server_error", "authentication_failed"):
            with self.store.db(True) as db:
                hook.handle(db, "host", {"hook_event_name": "StopFailure", "error": error, "error_details": "PRIVATE"*100}, 1000)
                note = db.execute("SELECT text FROM seat_messages ORDER BY id DESC LIMIT 1").fetchone()[0]
            self.assertTrue(note.startswith(hook.BROKEN))
            for message in (note, english(note)):
                with self.subTest(error=error):
                    self.assertLess(len(message), 140)
                    self.assertNotIn(error, message)
                    self.assertNotIn("PRIVATE", message)
                    self.assertRegex(message, r"Check|Review|Open|See|Wait|\u8bf7")

    def test_partial_reply_keeps_author_and_marks_only_the_failure(self):
        from controller import seat
        log = seat.Log(self.store, "host")
        text = hook.failed("My own text", hook.LIMIT_REACHED)
        with self.store.db(True) as db:
            hook.add(db, "host", "agent", text, 1000, True, author="codex")
        row, = log.rows("1", (), "ASC", 1)
        message, = log.view(row)["messages"]
        self.assertEqual((message["by"], message["text"], message["failure"]), ("codex", text, hook.LIMIT_REACHED))

    def test_shortening_a_long_reply_leaves_room_for_the_failure(self):
        long = "x"*(hook.LIMIT+1)
        self.assertEqual(hook.fitting(long[:-1]), long[:-1])
        self.assertLessEqual(len(hook.fitting(long)), hook.LIMIT)
        self.assertTrue(hook.fitting(hook.failed(long, hook.BROKEN)).endswith(hook.BROKEN))

    def test_bad_stream_position_cannot_block_the_next_piece(self):
        event = {"hook_event_name": "MessageDisplay", "message_id": "m", "delta": "ok", "index": 0, "final": True}
        with self.store.db(True) as db:
            hook.handle(db, "host", dict(event, index=-1), 1)
            hook.handle(db, "host", event, 2)
            self.assertEqual(db.execute("SELECT text FROM seat_messages").fetchall()[0][0], "ok")
            self.assertEqual(db.execute("SELECT count(*) FROM seat_parts").fetchone()[0], 0)

    def test_stream_gap_and_cut_keep_only_the_known_prefix(self):
        event = {"hook_event_name": "MessageDisplay", "message_id": "one", "prompt_id": "a"}
        with self.store.db(True) as db:
            hook.handle(db, "host", dict(event, index="2", delta="end", final=True), 1)
            hook.handle(db, "host", dict(event, index="0", delta="start "), 2)
            self.assertFalse(db.execute("SELECT 1 FROM seat_messages").fetchone())
            hook.handle(db, "host", dict(event, index="0", delta="start "), 3)
            self.assertEqual(db.execute("SELECT at FROM seat_parts WHERE position=0").fetchone()[0], 2)
            hook.handle(db, "host", dict(event, index="1", delta="and "), 3)
            self.assertEqual(db.execute("SELECT text FROM seat_messages").fetchone()[0], "start and end")
            hook.handle(db, "host", {"hook_event_name": "Stop", "prompt_id": "a", "last_assistant_message": "start  and end"}, 4)
            for i in (0, 2):
                hook.handle(db, "host", dict(event, message_id="two", index=i, delta=str(i)), 5)
            hook.cut(db, "host", 6)
            self.assertFalse(db.execute("SELECT 1 FROM seat_parts").fetchone())
            rows = db.execute("SELECT text,final FROM seat_messages ORDER BY id")
            self.assertEqual(list(map(tuple, rows)), [("start and end", 1), ("0", 0)])

    def test_reset_rejects_old_events_on_either_clock(self):
        key = "context/live/host"
        for up, wall, expected in ((9, 101, False), (11, 99, True), (None, 99, False), (None, 101, True)):
            with self.subTest(up=up, wall=wall):
                self.store.cache_put(key, 100, {"busy": False, "reset": 100, "reset_up": 10})
                with self.store.db(True) as db:
                    hook.busy(db, "host", True, wall, up, live=False)
                self.assertIs(self.store.cache(key)[1]["busy"], expected)

    def test_changed_tool_input_keeps_only_the_helper_id(self):
        event = {"hook_event_name": "PostToolUse", "tool_input": "private", "tool_response": {"agentId": "a"}}
        self.assertEqual(hook.short(event)["changed"], [hook.helper("a", run=False)])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"hub.sqlite3")
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root/"run")}))

    def test_repeated_app_prompt_is_shown_once(self):
        event = {"hook_event_name": "UserPromptSubmit", "prompt": "Keep going", "prompt_id": "one"}
        with self.store.db(True) as db:
            hook.handle(db, "host", event, 10)
            hook.handle(db, "host", event, 10, "kept/copy")
            hook.handle(db, "host", dict(event, prompt_id="two"), 11)
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages").fetchone()[0], 2)

    def test_old_helper_list_cannot_undo_the_new_list(self):
        def snapshot(at, title):
            event = {"hook_event_name": "Helpers", "live": [hook.helper("a", title=title)]}
            hook.write(self.store.path, "host", event, at)
        snapshot(10, "First")
        snapshot(30, "Current")
        snapshot(20, "Previous")
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT title FROM helpers").fetchone()[0], "Current")

    def test_late_list_can_fill_a_missing_title(self):
        with self.store.db(True) as db:
            hook.helpers(db, "host", 10, live=[hook.helper("a")])
            hook.helpers(db, "host", 30, live=[hook.helper("a")])
            hook.helpers(db, "host", 20, live=[hook.helper("a", title="Read files"), hook.helper("b")])
            rows = db.execute("SELECT ident,title,ended FROM helpers")
            self.assertEqual([tuple(row) for row in rows], [("a", "Read files", None)])

    def test_late_helper_events_respect_the_last_full_list(self):
        with self.store.db(True) as db:
            hook.helpers(db, "host", 10, live=[hook.helper("a")])
            hook.helpers(db, "host", 30, live=[hook.helper("a", title="Current")])
            hook.helpers(db, "host", 20, changed=[hook.helper("a", run=False)])
            hook.helpers(db, "host", 25, changed=[hook.helper("b", run=True)])
            live = db.execute("SELECT ident FROM helpers WHERE ended IS NULL")
            self.assertEqual([row[0] for row in live], ["a"])

    def test_late_stop_cannot_clear_a_newer_quota_warning(self):
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "StopFailure", "error": "rate_limit"}, 20)
            hook.handle(db, "other", {"hook_event_name": "Stop"}, 10, "kept/old")
        self.assertEqual(self.store.cache(shifts.REFUSED), (20, {"why": "quota", "reset": None}))

    def test_late_quota_warning_cannot_undo_a_newer_success(self):
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Stop"}, 20)
            hook.handle(db, "other", {"hook_event_name": "StopFailure", "error": "rate_limit"}, 10, "kept/old")
        self.assertIsNone(self.store.cache(shifts.REFUSED)[1])

    def test_helper_words_never_wait_on_disk(self):
        event = {"hook_event_name": "MessageDisplay", "agent_id": "helper", "delta": "private draft"}
        with self.store.db(True):
            hook.store(self.store.path, "host", hook.short(event), patience=0, now=50, up=5)
        self.assertFalse(list((self.root/"run").rglob("*.json")))

    def test_queued_answers_keep_their_order(self):
        folder = self.root/"queue"
        folder.mkdir()
        for n in (2, 1):
            event = {"hook_event_name": "Said", "text": str(n), "final": True, "ref": str(n)}
            (folder/f"{n}.json").write_text(json.dumps([n, event]))
        with patch.object(hook, "spool", return_value=folder):
            hook.catch_up(self.store.path, "host")
        with self.store.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT text FROM seat_messages ORDER BY id")], ["1", "2"])

    def test_return_note_typed_mid_turn_waits_for_the_end(self):
        with self.store.db(True) as db:
            shift = shifts.begin(db, "host", "claude", "owner", "owner", now=10)
            hook.expect(db, "host", shift, 20, steered=True, up=5)
            hook.told(db, "host", 21, False, up=6)
            self.assertIsNone(shifts.current(db, "host")["told"])
            hook.told(db, "host", 22, True, up=7)
            self.assertEqual(shifts.current(db, "host")["told"], 22)
            shift = shifts.begin(db, "host", "claude", "owner", "owner", now=23)
            db.execute("INSERT OR REPLACE INTO cache VALUES(?, ?, ?)",
                       ("context/live/host", 25, json.dumps({"busy": False, "turned": 25, "turned_up": 9})))
            with patch.object(hook, "uptime", return_value=10):
                hook.expect(db, "host", shift, 24)
            self.assertIsNone(shifts.current(db, "host")["told"])
            hook.expect(db, "host", shift, 24, up=8)
            self.assertEqual(shifts.current(db, "host")["told"], 25)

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
