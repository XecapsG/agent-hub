"""Conversation changes with a fake desk and a private test database."""
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from controller import desk, renewal, seat, terminal
from hub import health, notes, shifts
from empty_db import fresh_store
from hub.store import Problem, Store


class Handover(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"test.db")
        self.pin = self.root/"session"
        self.old = str(uuid.uuid4())
        self.pin.write_text(self.old)
        self.enterContext(patch.object(seat, "pin", return_value=self.pin))
        self.enterContext(patch.object(seat, "root", return_value=self.root))
        self.enterContext(patch("controller.startup.renew"))
        self.chat = desk.Desk("host", self.store)
        self.chat.sid = self.old
        self.chat.write = Mock()
        self.live(False)
        health.opened(self.store, self.old, None, True, chat="host")
        with self.store.db(True) as db:
            for n in range(9):
                health.compacted(db, self.old, now=10+n)
        (self.root/"next.md").write_text("Keep the holds.")

    def live(self, busy):
        self.store.cache_put("context/live/host", time.time(), {"busy": busy, "size": 200000, "used": 42})

    def mark(self):
        with self.store.db(True) as db:
            health.compacted(db, self.old, now=20)
        renewal.check(self.chat)

    def ready(self):
        self.mark()
        renewal.ready(self.store, "host", "next.md")
        return self.chat.log.more()["sessionReady"]

    def ask(self, ticket):
        with self.store.db(True) as db:
            renewal.request(db, "host", ticket)

    def change(self):
        for _ in range(2):
            renewal.check(self.chat)
        with self.assertRaises(renewal.Change):
            renewal.check(self.chat)
        return renewal.prepare(self.store, "host", True)

    def cutoff(self, identified=True):
        now = time.time()
        with self.store.db(True) as db:
            desk.hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "Work"}, now-180)
            desk.hook.handle(db, "host", {"hook_event_name": "StopFailure", "error": "rate_limit",
                                         "session_id": self.old if identified else None}, now-150)
        self.live(False)
        for n in (1, 2):
            desk.usage.observe_claude(self.store, {"five_hour": (n, now+3000), "seven_day": (5, now+4000)},
                                      now-150+n*60)

    def test_quota_before_handover(self):
        self.cutoff()
        self.mark()
        self.chat.write.assert_not_called()
        self.chat.resume_quota()
        self.chat.resume_quota()
        self.chat.write.assert_called_once_with(desk.hook.CONTINUE)
        renewal.check(self.chat)
        renewal.check(self.chat)
        self.assertEqual(self.chat.write.call_count, 2)
        self.assertIn("session ready host", self.chat.write.call_args.args[0])

    def test_quota_during_shutdown(self):
        self.ask(self.ready())
        for _ in range(2):
            renewal.check(self.chat)
        with self.assertRaises(renewal.Change):
            renewal.check(self.chat)
        self.cutoff()
        self.assertIsNone(renewal.prepare(self.store, "host", True))
        self.assertEqual(self.pin.read_text(), self.old)
        self.chat = desk.Desk("host", Store(self.store.path))
        self.chat.sid = self.old
        self.chat.write = Mock()
        self.chat.resume_quota()
        self.chat.write.assert_called_once_with(desk.hook.CONTINUE)
        state = self.change()
        self.chat.sid = state["next"]
        self.chat.resume_quota()
        self.chat.write.assert_called_once()

    def test_late_quota_after_switch(self):
        self.ask(self.ready())
        state = self.change()
        self.chat.opening = state
        self.chat.sid, self.chat.fresh = state["next"], True
        self.chat.wait_for_start = Mock()
        self.chat.child = Mock()
        self.chat.child.poll.return_value = None
        renewal.confirm(self.chat)
        self.chat.write.reset_mock()
        for identified in (True, False):
            self.cutoff(identified)
            self.chat.resume_quota()
            self.chat.write.assert_not_called()

    def test_quota_waits_for_window(self):
        self.cutoff()
        chat = terminal.Terminal("host", self.store, run=Mock())
        chat.sid = self.old
        chat.free_box = Mock(return_value=True)
        chat.write = Mock(side_effect=[False, True])
        for _ in range(3):
            chat.resume_quota()
        self.assertEqual(chat.write.call_count, 2)
        chat.write.assert_called_with("", mark=desk.hook.CONTINUE)

    def test_one_note_and_two_tabs(self):
        renewal.check(self.chat)
        self.live(True)
        self.mark()
        self.chat.write.assert_not_called()
        self.live(False)
        ticket = self.ready()
        self.assertTrue(ticket)
        for _ in range(4):
            renewal.check(self.chat)
        self.chat.write.assert_called_once()
        self.assertIn("session ready host", self.chat.write.call_args.args[0])
        for name in ("../next.md", "/srv/next.md", "none.md"):
            with self.assertRaises(Problem):
                renewal.ready(self.store, "host", name)
        self.ask(ticket)
        self.assertIsNone(self.chat.log.more()["sessionReady"])
        with self.assertRaises(Problem):
            self.ask(ticket)

    def test_owner_helper_and_duty_hold(self):
        self.ask(self.ready())
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('host','one','test','work',1)")
        for _ in range(4):
            renewal.check(self.chat)
        with self.store.db(True) as db:
            db.execute("UPDATE helpers SET ended=2")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','test',1,1)")
        for _ in range(4):
            renewal.check(self.chat)
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET delivered=2")
            shifts.begin(db, "host", "codex", "test", "owner")
        for _ in range(4):
            renewal.check(self.chat)
        self.assertEqual(self.pin.read_text(), self.old)

    def test_controller_note_during_shutdown_keeps_the_pinned_session(self):
        self.ask(self.ready())
        for _ in range(2):
            renewal.check(self.chat)
        with self.assertRaises(renewal.Change):
            renewal.check(self.chat)
        with self.store.db(True) as db:
            number = notes.enqueue(db, "unknown", "host", "One", time.time())["id"]
        self.assertIsNone(renewal.prepare(self.store, "host", True))
        self.assertEqual(self.pin.read_text(), self.old)
        item = self.chat.log.claim()
        self.assertEqual((item["id"], item["author"]), (number, "hub"))
        self.chat.log.arrived(number)
        self.assertIsNone(seat.Log(self.store).claim())

    def test_late_turn(self):
        self.ask(self.ready())
        for _ in range(2):
            renewal.check(self.chat)
        with patch.object(renewal, "quiet", side_effect=[True, False]):
            renewal.check(self.chat)
        self.assertEqual(self.chat.calm, 0)
        self.assertEqual(self.pin.read_text(), self.old)

    def test_reboot_during_start(self):
        self.ask(self.ready())
        state = self.change()
        self.assertEqual(self.pin.read_text(), state["next"])
        self.assertEqual((self.root/"before-new-session").read_text(), self.old)
        renewal.prepare(Store(self.store.path), "host", False)
        self.assertEqual(self.pin.read_text(), self.old)
        self.assertTrue(self.chat.log.more()["sessionReady"])

    def test_failed_child(self):
        self.ask(self.ready())
        self.chat.opening = self.change()
        self.chat.sid, self.chat.fresh = self.chat.opening["next"], True
        self.chat.events.put((self.chat.child, None))
        with self.assertRaises(ConnectionError):
            renewal.confirm(self.chat)
        renewal.prepare(self.store, "host", False)
        self.assertEqual(self.pin.read_text(), self.old)

    def test_window_confirmation_and_cooldown(self):
        self.chat = terminal.Terminal("host", self.store, run=Mock())
        self.chat.sid = self.old
        self.chat.free_box = self.chat.until = self.chat.write = Mock(return_value=True)
        self.chat.report = Mock()
        self.chat.brief = Mock(return_value="Start here.")
        self.ask(self.ready())
        with self.store.db() as db:
            state = renewal.read(db, "host")
            state["last"] = time.time()
            self.assertIsNone(renewal.plan(db, "host", self.chat.sid, state))
            state["last"] -= 21601
            self.assertEqual(renewal.plan(db, "host", self.chat.sid, state), "change")
        self.chat.opening = self.change()
        self.chat.sid, self.chat.fresh = self.chat.opening["next"], True
        with patch.object(time, "sleep"), patch.object(desk.handover, "brief", return_value="Brief"):
            renewal.confirm(self.chat)
        self.assertIn("next.md", self.chat.write.call_args.args[0])
        self.assertEqual(self.chat.write.call_args.kwargs["mark"], "[HUB] Shift 0: ")
        self.assertTrue(self.chat.log.more()["newSince"])

    def test_early_offer_waits_for_the_owner_and_requires_a_file(self):
        with self.assertRaises(Problem):
            renewal.ready(self.store, "host", "missing.md", early=True)
        self.assertFalse(self.chat.log.more()["sessionReady"])
        renewal.ready(self.store, "host", "next.md", early=True)
        ticket = self.chat.log.more()["sessionReady"]
        self.assertTrue(ticket)
        for _ in range(4):
            renewal.check(self.chat)
        self.assertEqual(self.chat.log.more()["sessionReady"], ticket)
        self.assertEqual(self.pin.read_text(), self.old)
        self.ask(ticket)
        self.change()

    def test_only_the_owner_offer_can_queue_a_change(self):
        with self.assertRaises(Problem):
            renewal.ready(self.store, "host", "next.md")
        ticket = self.ready()
        with self.assertRaises(Problem):
            self.ask(None)
        for _ in range(5):
            renewal.check(self.chat)
        self.assertEqual(self.chat.log.more()["sessionReady"], ticket)
        self.assertEqual(self.pin.read_text(), self.old)

    def test_old_queue_without_an_offer_does_not_switch(self):
        self.ready()
        with self.store.db(True) as db:
            state = renewal.read(db, "host")
            state["request"] = self.old
            renewal.save(db, "host", state)
        for _ in range(5):
            renewal.check(self.chat)
        self.assertTrue(self.chat.log.more()["sessionReady"])

    def run_desk(self, fails):
        # The real seat loop, including close and resume. No service or subprocess.
        launches = []
        root, old = self.root, self.old
        (root/(old+".jsonl")).touch()
        self.pin.with_name("quiet").touch()
        self.chat.log.add("agent", "Previous answer", answers=self.chat.log.add("owner", "Hello"))
        self.ask(self.ready())

        class FakeDesk(desk.Desk):
            def start(self):
                self.spawn = Mock(return_value=Mock(stdout=[]))
                super().start()
                launches.append(self.sid)
                if self.opening:
                    self.child.poll.return_value = None
                    self.child.stdin.write.assert_called_once()
                    assert "next.md" in self.child.stdin.write.call_args.args[0]

            def read(self, child):
                if self.opening:
                    self.events.put((child, None if fails else {"type": "system", "subtype": "init"}))

            def close(self):
                self.events.put((self.child, None))

            def serve(self):
                if len(launches) == 1:
                    for _ in range(3):
                        self.step(0)

        store = shifts.Seated(self.store.path, "host")
        with patch.object(seat, "own_store", return_value=store), patch.object(seat, "LOCKS", root), \
                patch.object(desk, "folder", return_value=root), patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__)), \
                patch.object(desk.handover, "brief", return_value="Brief"), patch.object(FakeDesk, "brief", return_value="Start"), \
                patch.object(time, "sleep"):
            desk.work("host", FakeDesk)
        self.assertEqual(self.chat.log.page()["turns"][-1]["messages"][0]["text"], "Previous answer")
        self.assertNotEqual(launches[1], old)
        self.assertEqual(launches, [old, launches[1]]+([old] if fails else []))
        self.assertEqual(self.pin.read_text(), launches[-1])

    def test_desk_resumes_after_failure(self):
        self.run_desk(True)

    def test_desk_starts_with_note(self):
        self.run_desk(False)

    def test_owner_arrives_as_desk_leaves(self):
        self.ask(self.ready())
        for _ in range(2):
            renewal.check(self.chat)
        with self.assertRaises(renewal.Change):
            renewal.check(self.chat)
        number = self.chat.log.add("owner", "Wait")
        self.assertIsNone(renewal.prepare(self.store, "host", True))
        self.assertEqual(self.pin.read_text(), self.old)
        self.chat.log.arrived(number)
        with self.store.db() as db:
            self.assertEqual(renewal.plan(db, "host", self.old, renewal.read(db, "host")), "change")

    def test_handover_moved_during_shutdown(self):
        ticket = self.ready()
        self.ask(ticket)
        for _ in range(2):
            renewal.check(self.chat)
        with self.assertRaises(renewal.Change):
            renewal.check(self.chat)
        (self.root/"next.md").rename(self.root/"later.md")
        renewal.prepare(self.store, "host", True)
        self.assertEqual(self.pin.read_text(), self.old)
        self.assertIsNone(self.chat.log.more()["sessionReady"])
        renewal.ready(self.store, "host", "later.md")
        self.assertNotEqual(self.chat.log.more()["sessionReady"], ticket)

    def test_old_tab_after_failure(self):
        ticket = self.ready()
        self.ask(ticket)
        self.change()
        renewal.prepare(self.store, "host", False)
        with self.assertRaises(Problem):
            self.ask(ticket)

    def test_duty_change_cancels_old_request(self):
        self.ask(self.ready())
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "test", "owner")
            shifts.begin(db, "host", "claude", "test", "owner")
            db.execute("UPDATE shifts SET state='on',told=1")
        self.assertTrue(self.chat.log.more()["sessionReady"])

    def test_failed_opening_after_init(self):
        self.ask(self.ready())
        self.chat.opening = self.change()
        self.chat.sid, self.chat.fresh = self.chat.opening["next"], True
        self.chat.child = Mock()
        self.chat.child.poll.return_value = None
        for event in ({"type": "system", "subtype": "init"}, {"type": "result", "is_error": True}):
            self.chat.events.put((self.chat.child, event))
        with patch.object(time, "sleep"), self.assertRaises(ConnectionError):
            renewal.confirm(self.chat)

    def test_page_can_queue_only_the_offered_chat(self):
        from email.message import Message
        from io import BytesIO
        import json
        from controller.gateway import OwnerHandler

        handler = OwnerHandler.__new__(OwnerHandler)
        handler.path = "/controller/new-session"
        handler.server = Mock(store=self.store)
        handler.trust, handler.reply = Mock(), Mock()

        def post(**body):
            data = json.dumps(body).encode()
            handler.headers = Message()
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Content-Length"] = str(len(data))
            handler.rfile = BytesIO(data)
            handler.answer_post()
            return handler.reply.call_args.args[0]

        ticket = self.ready()
        self.assertEqual(post(target="host", ready=ticket, path="/srv/project"), 400)
        self.assertEqual(post(target="host", ready=None), 400)
        self.assertEqual(post(target="host", ready=ticket), 200)
        self.assertEqual(post(target="host", ready=ticket), 400)
        self.assertEqual(self.pin.read_text(), self.old)

    def test_host_window_does_not_get_the_first_time_setup_prompt(self):
        window = terminal.Terminal("host", self.store, run=Mock())
        window.opening = {"old": self.old, "file": "docs/open-work.md"}
        (self.root/"docs").mkdir()
        (self.root/"docs/open-work.md").touch()
        with patch.object(window, "brief", return_value="First setup"), patch.object(desk.handover, "brief", return_value="Brief"):
            note = window.welcome()
        self.assertIn("docs/open-work.md", note)
        self.assertNotIn("First setup", note)
        self.assertIn("brief host", note)
