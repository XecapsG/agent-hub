"""Codex stand-in respects stopping during its return brief instead of hanging or losing the brief."""
import os
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from controller import desk, stand_in
from hub import machine, shifts
from hub.store import Store


@unittest.skipUnless(machine.STANDS_IN, "Codex cannot stand in without the Linux sandbox")
class StandInStopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root/"run")}))
        path = self.root/"hub.sqlite3"
        base = Store(path)
        with base.db(True) as db:
            number = shifts.begin(db, "host", "codex", "owner", "owner", now=1000.0)
            db.execute("UPDATE shifts SET state='ending',began=1001.0,told=1001.0,thread='th-1' WHERE id=?", (number,))
        self.store = shifts.Seated(path, "host")
        self.acting = stand_in.StandIn("host", self.store)
        self.acting.thread, self.acting.child = "th-1", object()

    def test_listen_exits_at_once_when_stopping(self):
        calls = 0

        def get(timeout=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.acting.stopping = True
                raise queue.Empty
            raise AssertionError("listen kept waiting after stopping")

        self.acting.events = Mock(get=get, get_nowait=Mock(side_effect=queue.Empty))
        self.acting.listen(stand_in.BRIEF, lambda: False)
        self.assertEqual(calls, 1)

    def test_finish_and_step_stop_before_brief_and_do_not_claim_messages(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','queued',1002.0,1)")
        self.acting.active = "turn-1"
        self.acting.call = Mock(return_value={})
        self.acting.say_to = Mock()
        self.acting.give_back = Mock()
        self.acting.send = Mock()
        calls = 0

        def get(timeout=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.acting.stopping = True
                raise queue.Empty
            raise AssertionError("listen kept waiting after stopping")

        self.acting.events = Mock(get=get, get_nowait=Mock(side_effect=queue.Empty))
        self.acting.step(wait=0)
        self.acting.call.assert_called_once_with("turn/interrupt", threadId="th-1", turnId="turn-1")
        self.acting.say_to.assert_not_called()
        self.acting.give_back.assert_not_called()
        self.acting.send.assert_not_called()
        with self.store.db() as db:
            row = db.execute("SELECT handed,delivered FROM seat_messages WHERE seat='host'").fetchone()
            self.assertEqual((row["handed"], row["delivered"]), (None, None))
            self.assertEqual(db.execute("SELECT count(*) FROM shifts").fetchone()[0], 1)

    def test_finish_preserves_ending_shift_when_codex_exits_on_sigterm(self):
        def start_brief(text, ident, files=()):
            self.acting.active = "turn-brief"
            return "turn-brief"

        self.acting.say_to = Mock(side_effect=start_brief)

        def get(timeout=None):
            self.acting.stopping = True
            return self.acting.child, None

        self.acting.events = Mock(get=get, get_nowait=Mock(side_effect=queue.Empty))
        with patch.object(desk.Desk, "step", side_effect=AssertionError("step fell through while stopping")):
            self.acting.step(wait=0)
        self.acting.say_to.assert_called_once()
        with self.store.db() as db:
            rows = db.execute("SELECT holder,state,brief FROM shifts ORDER BY id").fetchall()
        self.assertEqual([(r["holder"], r["state"], r["brief"]) for r in rows], [("codex", "ending", None)])

    def test_finish_still_hands_back_with_brief_when_not_stopping(self):
        def start_brief(text, ident, files=()):
            self.acting.active = "turn-brief"
            self.acting.events.put((self.acting.child, {"method": "item/completed", "params": {
                "threadId": "th-1", "item": {"type": "agentMessage", "text": "Summary for Claude."}}}))
            self.acting.events.put((self.acting.child, {"method": "turn/completed", "params": {
                "threadId": "th-1", "turn": {"id": "turn-brief", "status": "completed"}}}))
            return "turn-brief"

        self.acting.say_to = Mock(side_effect=start_brief)
        with self.assertRaises(shifts.Relieved):
            self.acting.step(wait=0)
        with self.store.db() as db:
            rows = db.execute("SELECT holder,state,brief FROM shifts ORDER BY id").fetchall()
        self.assertEqual([(r["holder"], r["state"], r["brief"]) for r in rows],
                         [("codex", "ending", None), ("claude", "asked", "Summary for Claude.")])


if __name__ == "__main__":
    unittest.main()
