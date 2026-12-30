"""Interrupt real transactions in disposable child processes. Never start a service."""
from contextlib import closing
from datetime import date
import errno
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hub import machine
if machine.WINDOWS:
    raise unittest.SkipTest("Its children need fork")

from controller import desk, handover, hook, seat, stand_in, terminal
from hub import asks, dashboard, morning, reports, shifts
from empty_db import fresh_store
from hub.store import Problem, SCHEMA, Store
from ops import second_copy


def crash(*args, **kw):
    os._exit(77)  # No finally, rollback, or file cleanup in the child.


class Crash(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"hub.sqlite3")
        self.log = seat.Log(self.store)
        self.enterContext(patch.object(hook, "spool", return_value=self.root/"queue"))

    def interrupt(self, job, before=None, reopen=None):
        """Exit after the job, or just before a particular SQL statement."""
        pid = os.fork()
        if not pid:
            try:
                connect = sqlite3.connect

                def watched(*args, **kw):
                    db = connect(*args, **kw)
                    db.set_trace_callback(lambda sql: crash() if sql.startswith(before) else None)
                    return db

                if before:
                    sqlite3.connect = watched
                job()
                os._exit(1 if before else 77)
            except BaseException:
                traceback.print_exc()
                os._exit(2)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 77)
        self.store = Store(reopen or self.store.path)
        self.log = seat.Log(self.store)
        with self.store.db() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())

    def messages(self):
        return [(r["text"], r["final"]) for r in self.log.rows("1", (), "ASC", 100)]

    def test_page_dies_before_file_or_after_commit(self):
        payload = dict(text="Read", images=[b"picture"], request="one-send")

        def send():
            return next(seat.serve(self.log, "session", payload))

        self.interrupt(send, "INSERT INTO seat_files")
        self.assertEqual(self.messages(), [])
        self.interrupt(send)
        receipt = send()
        self.assertTrue(receipt["accepted"])
        self.assertEqual(self.messages(), [("Read", 1)])
        number = int(receipt["turn"][1:])
        self.assertEqual(self.log.claim()["files"], [(0, b"picture")])
        self.assertEqual(self.log.reached()[number]["step"], "sent")

    def test_restart_between_claim_and_delivery_or_after_receipt(self):
        number = self.log.add("owner", "Read")
        self.interrupt(self.log.claim)
        item = self.log.claim()
        self.assertTrue(item["again"])
        self.assertEqual(item["id"], number)
        self.interrupt(lambda: self.log.arrived(number))
        self.assertIsNone(self.log.claim())
        self.assertEqual(self.log.reached()[number]["step"], "seen")
        for _ in range(2):
            desk.Desk("host", self.store).interrupted()
        self.assertEqual(len(self.messages()), 2)
        self.assertTrue(self.messages()[-1][0].endswith(desk.RESTARTED))

    def test_channel_reply_receipt_survives_lost_ack(self):
        number = self.log.add("owner", "Read")
        # The reply raced the delivery mark, then the channel died before acknowledging it.
        self.log.claim()

        def answer():
            result = seat.Channel(self.log, io.StringIO()).reply(dict(text="Done", reply_to=str(number)))
            self.assertNotIn("isError", result)

        self.interrupt(answer)
        self.assertIsNone(self.log.claim())
        answer()
        self.assertEqual(self.messages(), [("Read", 1), ("Done", 1)])
        self.assertFalse(self.log.unanswered())

    def test_channel_cannot_confirm_another_seat_or_unsent_work(self):
        other = seat.Log(self.store, "other")
        foreign = other.add("owner", "Other")
        other.claim()
        waiting = self.log.add("owner", "Waiting")
        channel = seat.Channel(self.log, io.StringIO())
        for number in (foreign, waiting):
            self.assertTrue(channel.reply(dict(text="Done", reply_to=str(number)))["isError"])
        self.assertEqual(self.messages(), [("Waiting", 1)])
        self.assertEqual(self.log.waiting(), waiting)
        self.assertEqual(other.handed(), [foreign])

    def test_page_can_retry_after_30_seconds_locked(self):
        self.store.patience = 0
        request = dict(text="Read", request="after-lock")

        def send():
            try:
                return next(seat.serve(self.log, "session", request))
            except sqlite3.OperationalError as exc:
                return seat.failed(exc, request)

        with closing(sqlite3.connect(self.store.path)) as writer, patch("time.monotonic") as clock:
            writer.execute("BEGIN EXCLUSIVE")
            for elapsed in (0, 10, 20):
                clock.return_value = elapsed
                failure = send()
                self.assertFalse(failure["attempted"])
                self.assertTrue(failure["locked"])
            clock.return_value = 30
            writer.rollback()
            self.assertEqual(self.messages(), [])
            self.assertTrue(send()["accepted"])
            self.assertTrue(send()["accepted"])
        self.assertEqual(self.messages(), [("Read", 1)])

    def test_full_database_then_seat_dies_with_spooled_answer(self):
        connect = sqlite3.connect
        text = "a"*16000

        def capped(*args, **kw):
            db = connect(*args, **kw)
            db.execute("PRAGMA max_page_count=1")
            return db

        def answer():
            with patch("sqlite3.connect", capped), patch("sys.stderr"):
                hook.store(self.store.path, "host", dict(hook_event_name="Said", ref="said/one", text=text, final=True))

        self.interrupt(answer)
        self.assertEqual(self.messages(), [])
        self.assertEqual(len(list((self.root/"queue").glob("*.json"))), 1)
        hook.catch_up(self.store.path, "host")
        hook.catch_up(self.store.path, "host")
        self.assertEqual(self.messages(), [(text, 1)])

    def test_30_second_lock_and_clock_rollback_keep_reply_in_order(self):
        event = dict(hook_event_name="Said", ref="said/one")
        self.store.patience = 0
        number = self.log.add("owner", "Read")
        self.log.claim()
        with closing(sqlite3.connect(self.store.path)) as writer, patch("sys.stderr"):
            writer.execute("BEGIN EXCLUSIVE")
            for elapsed in (0, 10, 20):
                with (patch("time.monotonic", return_value=100+elapsed),
                      patch("time.monotonic_ns", return_value=(100+elapsed)*10**9)):
                    if not elapsed:
                        self.log.arrived(number)
                    self.assertFalse(self.log.settle())
                    wall = 1700000000+elapsed-(3600 if elapsed else 0)
                    with patch("time.time_ns", return_value=wall*10**9):
                        hook.store(self.store.path, "host",
                                   dict(event, final=True) if elapsed else dict(event, text="Done", final=False),
                                   patience=0, now=wall, up=100+elapsed)
            writer.rollback()
        with patch("time.monotonic", return_value=130):
            self.assertTrue(self.log.settle())
            with patch.object(Path, "unlink", crash):
                self.interrupt(lambda: hook.catch_up(self.store.path, "host", patience=0))
            hook.catch_up(self.store.path, "host", patience=0)
        self.assertIsNone(self.log.claim())
        self.assertEqual(self.messages(), [("Read", 1), ("Done", 1)])
        self.assertFalse(self.log.unanswered())

    def test_locked_seat_dies_before_flushing_the_receipt_and_answer(self):
        number = self.log.add("owner", "Read")
        self.log.claim()
        self.store.patience = 0

        def answer():
            worker = desk.Desk("host", self.store)
            worker.heard = [number]
            connect = sqlite3.connect
            with (self.store.db(True), patch("sys.stderr"), patch.object(worker, "standing"),
                  patch("sqlite3.connect", lambda path, **kw: connect(path, **{**kw, "timeout": 0}))):
                worker.handle(dict(type="assistant", message={"content": [dict(type="text", text="Done")]}))
                worker.handle(dict(type="result", is_error=False))
                crash()

        self.interrupt(answer)
        hook.catch_up(self.store.path, "host")
        self.assertEqual(self.messages(), [("Read", 1), ("Done", 1)])
        self.assertIsNone(self.log.claim())
        self.assertFalse(self.log.unanswered())

    def test_handover_drains_queued_window_parts_before_cut(self):
        event = dict(hook_event_name="MessageDisplay", shift=0, message_id="one", index=0, delta="Checked")
        with self.store.db(True), patch("sys.stderr"):
            hook.store(self.store.path, "host", event, patience=0)
        self.change("codex")
        window = terminal.Terminal("host", shifts.Seated(self.store.path, "host"))
        with patch.object(window, "clear"):
            window.end()
        hook.catch_up(self.store.path, "host")
        self.assertEqual(self.messages(), [("Checked", 0)])

    def test_restart_after_forward_jump_shows_the_known_prefix(self):
        part = dict(hook_event_name="MessageDisplay", message_id="one", index=0, delta="Checking")
        self.interrupt(lambda: hook.write(self.store.path, "host", part, 100))
        # A second window reports first. It must not clear this seat's unfinished reply.
        hook.write(self.store.path, "other", part, 3701)
        window = terminal.Terminal("host", self.store)
        with patch.object(window, "clear"), patch("time.time", return_value=3702):
            window.end()
            window.end()
        self.assertEqual(self.messages(), [("Checking", 0)])
        with self.store.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT message FROM seat_parts")], ["other/one"])

    def test_same_seat_restarts_without_switching(self):
        event = dict(hook_event_name="MessageDisplay", message_id="one", index=0, delta="Working")
        self.interrupt(lambda: hook.write(self.store.path, "host", event, time.time()))
        window = terminal.Terminal("host", self.store)
        window.guide = ""
        with (patch.object(window, "session", return_value=("test", True)), patch.object(window, "clear"),
              patch.object(window, "command", return_value=[]), patch.object(window, "tmux"),
              patch.object(terminal.startup, "record"), patch.object(terminal.startup, "renew")):
            window.start()
        self.assertEqual(self.messages(), [("Working", 0)])

    def test_channel_retry_does_not_reopen_an_answer(self):
        number = self.log.add("owner", "Read")
        self.log.claim()
        channel = seat.Channel(self.log, io.StringIO())
        for _ in range(2):
            channel.reply(dict(text="Done", reply_to=str(number)))
        self.log.arrived(number)  # The delivery thread finishes last.
        self.assertEqual(self.messages(), [("Read", 1), ("Done", 1)])
        self.assertFalse(self.log.unanswered())

    def change(self, holder):
        with self.store.db(True) as db:
            return shifts.begin(db, "host", holder, "owner", "owner")

    def test_upgrade_dies_between_shift_columns_and_restarts(self):
        legacy = self.root/"older.sqlite3"
        with closing(sqlite3.connect(legacy)) as db, db:
            db.executescript("BEGIN IMMEDIATE;"+SCHEMA)
            db.execute("INSERT INTO shifts(seat,holder,state,why,actor,at) VALUES('host','codex','on','owner','owner',100)")
        self.interrupt(lambda: Store(legacy), "ALTER TABLE shifts ADD COLUMN started_up", reopen=legacy)
        actor = self.acting()
        self.assertEqual(actor.since_shift(), ("m.at>=?", 100))
        self.assertIsNone(actor.row["started_up"])
        self.log.add("owner", "Queued")
        self.change("claude")
        with self.store.db() as db:
            row = shifts.current(db, "host")
            self.assertEqual(row["last_message"], self.log.waiting())
            self.assertIsNotNone(row["started_up"])

    def test_change_is_atomic_and_a_relieved_hook_cannot_write_after_rollback(self):
        old = shifts.Seated(self.store.path, "host")
        self.interrupt(lambda: self.change("codex"), "COMMIT")
        self.assertEqual(old.duty()["holder"], "claude")
        with patch("time.time", return_value=10000):
            self.interrupt(lambda: self.change("codex"))
        self.assertEqual(shifts.Seated(self.store.path, "host").duty()["holder"], "codex")
        with self.assertRaises(shifts.Relieved):
            old.note(state="on")
        with patch("time.time", return_value=6400), patch("sys.stderr"):
            desk.Desk("host", old).tell("Late")
        self.assertEqual(self.messages(), [])

    def test_reply_queued_before_a_shift_survives_clock_correction(self):
        event = dict(hook_event_name="Said", shift=0, ref="early", text="Earlier", final=True)
        with self.store.db(True), patch("time.time", return_value=10000), patch("sys.stderr"):
            hook.store(self.store.path, "host", event, patience=0)
        with patch("time.time", return_value=6400):
            self.change("codex")
        hook.catch_up(self.store.path, "host")
        self.assertEqual(self.messages(), [("Earlier", 1)])

    def acting(self):
        actor = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        actor.row = actor.store.duty()
        return actor

    def test_restart_after_clock_rollback_does_not_repeat_answer_or_resume_stop(self):
        with patch("time.time", return_value=10000):
            self.change("codex")
        actor = self.acting()
        with patch("time.time", return_value=6400):
            number = self.log.add("owner", "Read")
            self.log.claim()
            items = [dict(type="userMessage", clientId=f"message-{number}")]
            self.interrupt(lambda: actor.say("Done", True))
            turn = dict(status="completed", items=items+[dict(type="agentMessage", text="Done", phase="final_answer")])
            self.acting().recover([turn])
            self.assertEqual(self.messages(), [("Read", 1), ("Done", 1)])
            self.assertFalse(self.log.unanswered())
            self.acting().tell(desk.STOPPED, author="hub")
            self.assertEqual(self.acting().stopped_at([dict(status="interrupted", items=items)]), 6400)

    def test_change_after_clock_rollback_keeps_unfinished_work_in_brief(self):
        with patch("time.time", return_value=9999):
            self.change("codex")
        actor = self.acting()
        actor.store.note(state="on", began=10000)
        with patch("time.time", return_value=10000):
            self.log.arrived(self.log.add("owner", "Read the report"))
        with patch("time.time", return_value=6400):
            self.interrupt(lambda: self.change("claude"))
        with patch.object(handover, "changes", return_value=""):
            note = handover.returning(self.store, "host", actor.store.take())
        self.assertIn("These messages were taken and not answered", note)
        self.assertIn("> Read the report", note)

    def test_restart_receipts_cover_all_messages_in_a_turn(self):
        self.change("codex")
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,handed,final) VALUES('host','owner',?,?,?,1)",
                           [(str(i), time.time(), time.time()) for i in range(51)])
        items = [dict(type="userMessage", clientId=f"message-{i}") for i in range(1, 52)]
        items.append(dict(type="agentMessage", text="Done", phase="final_answer"))
        actor = self.acting()
        with patch.object(actor.log, "settle", return_value=False):
            actor.recover([dict(status="completed", items=items)])
        self.assertTrue(actor.log.settle())
        self.assertIsNone(self.log.claim())
        self.assertFalse(self.log.unanswered())

    def test_report_and_picture_publish_once(self):
        picture = dict(name="small.png", mime="image/png", data=b"image", preview=None,
                       sha256="sample", width=1, height=1)

        def send():
            return reports.add(self.store, {}, "cli", "host", "Ready", "Checks passed.", link="usage")

        with patch.object(reports, "gather", return_value=[picture]):
            self.interrupt(send, "INSERT INTO report_pictures")
            self.assertEqual(reports.listing(self.store)["items"], [])
            self.interrupt(send)
            with self.assertRaises(Problem) as caught:
                send()
        self.assertEqual(caught.exception.status, 409)
        page = reports.listing(self.store)
        self.assertEqual(page["unread"]["host"], 1)
        self.assertEqual(page["items"][0]["pictures"][0]["name"], "small.png")

    def test_daily_report_recovers_on_next_pass(self):
        with (patch.dict(morning.SETTINGS, morning={"at": "08:00", "zone": "UTC"}),
              patch.object(morning, "facts", return_value=([], [])),
              patch.object(morning, "text", return_value="Quiet")):
            def publish():
                morning.step(self.store, {}, 1800000000)

            self.interrupt(publish, "INSERT INTO morning_days")
            self.assertEqual(reports.unread(self.store)["host"], 0)
            morning.step(self.store, {}, 1800000060)
            morning.step(self.store, {}, 1800003660)
            publish()
            self.assertEqual(reports.unread(self.store)["host"], 1)

    def test_decision_survives_restart_and_reboot_before_queue_commit(self):
        with patch.object(reports, "gather", return_value=[]):
            number = asks.add(self.store, {}, "cli", "host", "Which day?")["id"]
        body = {"answers": [dict(id=number, words="Friday", choice=None)]}

        def pick():
            return asks.decide(self.store, {}, "owner", body)

        with (patch("controller.bridge.there", return_value=True), patch("time.time", return_value=10000) as wall,
              patch("time.monotonic", return_value=100) as awake):
            self.interrupt(pick, "INSERT OR REPLACE INTO cache")
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT decided FROM asks").fetchone()[0])
            self.interrupt(pick)
            self.assertEqual(pick()["saved"], [])
            wall.return_value -= 3600
            awake.return_value = asks.HOLD-1
            asks.release(self.store)
            self.assertEqual(self.messages(), [])
            awake.return_value = asks.HOLD
            self.interrupt(lambda: asks.release(self.store), "UPDATE asks SET message")
            self.assertEqual(self.messages(), [])
            self.interrupt(lambda: asks.release(self.store))
            asks.release(self.store)
        number = self.log.waiting()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT message FROM asks").fetchone()[0], number)
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Friday", self.messages()[0][0])

    def test_collector_crash_keeps_previous_snapshot_together(self):
        self.store.cache_put("overview", 10, {"sample": 1})
        self.store.cache_put("programs", 10, {"sample": 1})
        sampler = dashboard.Sampler(self.store, {}, collect_fn=lambda *_: {"_running": {}, "sample": 2})
        with patch.object(dashboard.versions, "compare", return_value={"sample": 2}), patch("time.time", return_value=40):
            with patch.object(dashboard.storage, "measure", crash):
                self.interrupt(sampler.sample)
            self.assertEqual(self.store.cache("overview"), self.store.cache("programs"))
            sampler.sample()
            self.assertEqual(self.store.cache("overview"), (40, {"sample": 2}))
            self.assertEqual(self.store.cache("overview"), self.store.cache("programs"))

    def test_size_pass_restarts_only_unfinished_measurements(self):
        with patch.object(dashboard.storage, "locations", return_value=[("lab", self.root)]):
            self.interrupt(dashboard.Sampler(self.store, {}, size_fn=crash).size_pass)
            self.assertEqual(self.store.sizes(), {})
            sampler = dashboard.Sampler(self.store, {}, size_fn=lambda path: (300, []))
            put = self.store.size_put

            def after(*args, **kw):
                put(*args, **kw)
                crash()

            with patch.object(self.store, "size_put", after):
                self.interrupt(sampler.size_pass)
            self.assertEqual(self.store.sizes()["lab"]["bytes"], 300)
            dashboard.Sampler(self.store, {}, size_fn=lambda path: self.fail("measured twice")).size_pass()
            self.store.cache_put("du/lab", time.time(), "Reading")
            dashboard.Sampler(self.store, {}, size_fn=lambda path: (301, [])).size_pass()
            self.assertEqual(self.store.sizes()["lab"]["bytes"], 301)

    def test_crash_before_backup_rename_then_midnight(self):
        folder = self.root/"backups"
        with patch("hub.store.date", wraps=date) as clock:
            clock.today.return_value = date(2026, 1, 1)
            previous = self.store.backup()
            clock.today.return_value = date(2026, 1, 2)
            with patch.object(Path, "rename", crash):
                self.interrupt(self.store.backup)
            self.assertEqual(list(folder.glob("*.sqlite3")), [previous])
            unrelated = folder/"hub-some-xx-xx.part"
            unrelated.write_text("keep")
            clock.today.return_value = date(2026, 1, 3)
            # The crash left only enough space for a new copy if the staging file is reclaimed.
            with patch("shutil.disk_usage") as usage:
                def space(path):
                    return SimpleNamespace(free=0 if (folder/"hub-2026-01-02.part").exists() else 10**10)
                usage.side_effect = space
                latest = self.store.backup()
            self.assertTrue(previous.is_file() and latest.is_file())
            self.assertEqual(list(folder.glob("*.part")), [unrelated])
            self.assertEqual(unrelated.read_text(), "keep")

    def test_backup_crash_after_rename_and_disk_full_before_rename(self):
        self.log.add("owner", "Read")
        with patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            self.store.backup()
        self.assertEqual(list((self.root/"backups").iterdir()), [])
        rename = Path.rename

        def moved(path, dest):
            rename(path, dest)
            crash()

        with patch.object(Path, "rename", moved):
            self.interrupt(self.store.backup)
        with patch.object(os, "fsync", wraps=os.fsync) as sync:
            copy = self.store.backup()
            sync.assert_called_once()
        with closing(sqlite3.connect(copy.as_uri()+"?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT text FROM seat_messages").fetchall(), [("Read",)])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_pipe_crashes_after_receiving_text_before_result(self):
        number = self.log.add("owner", "Read")
        self.log.claim()
        worker = desk.Desk("host", self.store)
        worker.heard = [number]
        output = dict(type="assistant", message={"content": [dict(type="text", text="Checked")]})
        self.interrupt(lambda: worker.handle(output))
        self.assertEqual(self.messages(), [("Read", 1), ("Checked", 0)])
        self.assertIsNone(self.log.claim())
        desk.Desk("host", self.store).interrupted()
        self.assertTrue(self.messages()[-1][0].endswith(desk.RESTARTED))

    def test_second_disk_interrupted_before_publish_and_before_status(self):
        hub, disk = self.root/"hub", self.root/"disk"
        (hub/"config").mkdir(parents=True)
        disk.mkdir(mode=0o700)
        daily = Store(hub/"data/hub.sqlite3")
        daily.backup()
        day = date.today()
        status = hub/"data/second-copy.json"
        save = second_copy.save

        def bundle(root, dest):
            dest.write_bytes(b"test")
            return second_copy.measure(dest)

        def late(path, data):
            if path == status:
                crash()
            save(path, data)

        def copy():
            return second_copy.backup(hub, disk, self.root/"units", day, mounted=lambda *_: True)

        with (patch.object(second_copy, "bundle", bundle), patch.object(second_copy, "room"),
              patch.object(second_copy.subprocess, "run", return_value=SimpleNamespace(returncode=0)), patch("time.sleep")):
            with patch.object(second_copy, "verify", crash):
                self.interrupt(copy)
            self.assertEqual(second_copy.days(disk), {})
            with patch.object(second_copy, "save", late):
                self.interrupt(copy)
            published = second_copy.days(disk)
            self.assertEqual(list(published), [day])
            self.assertFalse(status.exists())
            with patch.object(second_copy, "bundle", side_effect=AssertionError("already published")):
                self.assertEqual(copy(), published[day])
        result = json.loads(status.read_text())
        self.assertEqual((result["days"], result["error"]), (1, ""))

    def test_result_after_receipt_without_an_assistant_event(self):
        number = self.log.add("owner", "Read")
        self.log.claim()
        worker = desk.Desk("host", self.store)
        worker.turn = True
        worker.heard = [number]
        self.interrupt(lambda: worker.handle(dict(type="result", is_error=False, result="Checked")))
        self.assertEqual(self.messages(), [("Read", 1), ("Checked", 1)])
        self.assertFalse(self.log.unanswered())

    def test_restart_after_two_completed_turns_before_receipts(self):
        key = self.change("codex")
        actor = self.acting()
        actor.store.note(state="on", told=1)
        turns = [dict(status="completed", items=[dict(type="userMessage", clientId=f"shift-{key}")])]
        for word in ("first", "second"):
            number = self.log.add("owner", word)
            self.log.claim()
            actor.say(word+" done", True)
            turns.append(dict(status="completed", items=[dict(type="userMessage", clientId=f"message-{number}"),
                              dict(type="agentMessage", phase="final_answer", text=word+" done")]))
        self.acting().begin({}, turns)
        self.assertIsNone(self.log.claim())
        self.assertFalse(self.log.unanswered())

    def test_terminal_answer_after_enter_and_wall_clock_rollback(self):
        typed = hook.MARK+"Check"
        prompt = dict(hook_event_name="UserPromptSubmit", prompt=typed)
        for enter in (10000, 6500):
            with self.subTest(enter=enter):
                with patch("time.time", return_value=10000):
                    number = self.log.add("owner", "Check")
                    self.log.claim()
                window = terminal.Terminal("host", self.store)
                line = "─"*20
                screens = [f"{line}\n❯ {value}\n{line}" for value in ("", typed, typed, "")]
                with (patch("time.time", return_value=enter), patch.object(window, "screen", side_effect=screens),
                      patch.object(window, "tmux")):
                    self.interrupt(lambda: window.write("Check", ident=number))
                # A stale identical echo cannot take this receipt, even if its wall time looks newer.
                hook.write(self.store.path, "host", prompt, 10001, up=0)
                self.assertIsNone(self.log.rows("m.id=?", (number,), "ASC", 1)[0]["steered"])
                # The window lives on and answers before the seat can record the submission.
                hook.write(self.store.path, "host", prompt, 6400, up=hook.uptime())
                hook.write(self.store.path, "host", dict(hook_event_name="Stop", prompt_id=number,
                                                        last_assistant_message="Done"), 6401, up=hook.uptime())
                self.assertIsNone(self.log.claim())
                self.assertEqual(self.log.reached()[number]["step"], "seen")
                self.assertFalse(self.log.unanswered())

    def test_pipe_end_turn_before_result(self):
        number = self.log.add("owner", "Check")
        self.log.claim()
        worker = desk.Desk("host", self.store)
        worker.heard = [number]
        output = dict(type="assistant", message=dict(stop_reason="end_turn", content=[dict(type="text", text="Done")]))
        self.interrupt(lambda: worker.handle(output))
        desk.Desk("host", self.store).interrupted()
        self.assertEqual(self.messages(), [("Check", 1), ("Done", 1)])
        self.assertIsNone(self.log.claim())

    def test_pipe_exit_on_first_commit_of_result(self):
        number = self.log.add("owner", "Check")
        self.log.claim()
        worker = desk.Desk("host", self.store)
        worker.turn, worker.heard = True, [number]
        connect = sqlite3.connect

        class FirstWrite(sqlite3.Connection):
            def __exit__(self, *args):
                super().__exit__(*args)
                if self.total_changes:
                    crash()

        def answer():
            with patch("sqlite3.connect", lambda *a, **kw: connect(*a, **kw, factory=FirstWrite)):
                worker.handle(dict(type="result", result="Done"))
        self.interrupt(answer)
        self.assertIsNone(self.log.claim())
        self.assertEqual(self.messages(), [("Check", 1), ("Done", 1)])
        self.assertFalse(self.log.unanswered())

    def test_codex_final_before_turn_end_never_starts_more_work(self):
        key = self.change("codex")
        actor = self.acting()
        actor.store.note(state="on", told=1)
        turns = [dict(status="completed", items=[dict(type="userMessage", clientId=f"shift-{key}")])]
        # A child exit can leave the answer on the page as progress. A seat exit can lose even that copy.
        for copied in (False, True):
            with self.subTest(copied=copied):
                number = self.log.add("owner", "Check")
                self.assertEqual(self.log.claim()["id"], number)
                turns.append(dict(status="interrupted", items=[dict(type="userMessage", clientId=f"message-{number}"),
                                                               dict(type="agentMessage", phase="final_answer", text="Done")]))
                if copied:
                    self.interrupt(lambda: actor.say("Done", False))
                for _ in range(2):
                    again = self.acting()
                    with patch.object(again, "say_to") as send:
                        again.begin({}, turns)
                    send.assert_not_called()
                    self.assertEqual(self.messages(), [("Check", 1), ("Done", 1)]*(len(turns)-1))
                    self.assertIsNone(again.log.claim())
                    self.assertFalse(again.log.unanswered())

    def test_codex_exit_while_finishing_a_continuation(self):
        key = self.change("codex")
        actor = self.acting()
        actor.store.note(state="on", told=1)
        number = self.log.add("owner", "Check")
        self.log.claim()
        turns = [dict(status="completed", items=[dict(type="userMessage", clientId=f"shift-{key}")]),
                 dict(status="interrupted", items=[dict(type="userMessage", clientId=f"message-{number}")])]
        with patch.object(actor, "say_to") as send:
            actor.begin({}, turns)
        text, resume = send.call_args.args
        self.assertEqual(text, stand_in.CONTINUE)
        self.interrupt(lambda: actor.say("Done", False))
        turns.append(dict(status="inProgress", items=[dict(type="userMessage", clientId=resume),
                                                     dict(type="agentMessage", phase="final_answer", text="Done")]))
        again = self.acting()
        with patch.object(again, "say_to") as send:
            again.begin({}, turns)
        send.assert_not_called()
        self.assertEqual(self.messages(), [("Check", 1), ("Done", 1)])
        self.assertFalse(again.log.unanswered())
