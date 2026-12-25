"""Codex stand-in, Desk event handling, and handover return prompts. Temporary stores only."""
import json
from pathlib import Path
import queue
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from controller import handover, hook, seat, stand_in
from controller.desk import Desk
from controller.stand_in import StandIn
from hub import contexts, shifts
from hub.store import Store


class Sink:
    def __init__(self, written, on_write=None):
        self.written, self.on_write, self.closed = written, on_write, False

    def write(self, data):
        if self.closed:
            raise ValueError("I/O operation on closed file.")
        for line in data.splitlines():
            if line:
                msg = json.loads(line)
                self.written.append(msg)
                if self.on_write:
                    self.on_write(msg)
        return len(data)

    def flush(self):
        if self.closed:
            raise ValueError("I/O operation on closed file.")

    def close(self):
        self.closed = True


class FakeChild:
    def __init__(self, lines=(), on_write=None):
        self.written = []
        self.stdout = list(lines)
        self.stdin = Sink(self.written, on_write)

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        pass


class ClockQueue(queue.Queue):
    """Deterministic queue that advances a fake monotonic clock instead of sleeping."""
    def __init__(self, clock, step=0):
        super().__init__()
        self.clock, self.step = clock, step

    def get(self, block=True, timeout=None):
        try:
            item = super().get(block=False)
            if block and self.step:
                self.clock[0] += self.step
            return item
        except queue.Empty:
            if block and timeout:
                self.clock[0] += timeout
            raise


class StandInTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(hook, "spool", side_effect=lambda path, target: self.folder/"spool"/target))
        self.enterContext(patch.object(stand_in, "ACTING", self.folder/"acting"))

    def seated_codex(self, name="test.sqlite3", state="on", began=1010.0, at=1000.0):
        path = self.folder/name
        store = shifts.Seated(path, "host")
        with store.db(True) as db:
            shifts.begin(db, "host", "codex", "owner", "me", now=at)
        store.take()
        if state != "asked" or began is not None:
            fields = {"state": state}
            if began is not None:
                fields["began"] = began
            store.note(**fields)
        return store

    def make_stand_in(self, store, on_write=None, clock=None, step=0):
        desk = StandIn("host", store)
        desk.child = FakeChild(on_write=on_write)
        desk.thread = "thr-1"
        desk.row = store.duty()
        desk.engine = ("codex", "")
        desk.begun = False
        if clock is not None:
            desk.events = ClockQueue(clock, step=step)
        return desk

    def test_stand_in_does_not_consume_reminders_or_write_claude_json(self):
        store = self.seated_codex()
        with store.db(True) as db:
            db.execute("INSERT INTO brief_reminders VALUES('host',900,'[HUB] Renew brief',NULL)")
            db.execute("INSERT INTO wait_reminders VALUES('host',900,'[HUB] Unclear task',NULL)")
        desk = self.make_stand_in(store)
        desk.events.put((desk.child, {"method": "turn/started", "params": {"threadId": "thr-1", "turn": {"id": "t1"}}}))
        desk.step(0)
        self.assertTrue(desk.turn)
        self.assertEqual(desk.child.written, [])
        with store.db() as db:
            self.assertIsNone(db.execute("SELECT sent FROM brief_reminders WHERE space='host'").fetchone()["sent"])
            self.assertIsNone(db.execute("SELECT sent FROM wait_reminders WHERE space='host'").fetchone()["sent"])

    def test_deltas_and_subagent_events_do_not_write_sqlite_or_block_stop(self):
        store = self.seated_codex()
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))
        writes = []
        real_observe = contexts.observe

        def counted(*args, **kwargs):
            writes.append(args[2:5])
            return real_observe(*args, **kwargs)

        # Codex deltas neither trigger SQLite writes nor enter the queue from stdout.
        stand = self.make_stand_in(store)
        stand.events.put((stand.child, {"method": "turn/started", "params": {"threadId": "thr-1", "turn": {"id": "t1"}}}))
        stand.step(0)
        with patch.object(contexts, "observe", side_effect=counted):
            for i in range(10):
                stand.handle({"method": "item/agentMessage/delta", "params": {"threadId": "thr-1", "delta": f"tok{i}"}})
                stand.report()
                stand.handle({"method": "item/commandExecution/outputDelta", "params": {"threadId": "thr-1", "delta": "out"}})
                stand.report()
            self.assertEqual(writes, [])
            stand.handle({"method": "thread/tokenUsage/updated",
                          "params": {"threadId": "thr-1", "tokenUsage": {"last": {"totalTokens": 4200}, "modelContextWindow": 272000}}})
            stand.report()
            stand.handle({"method": "thread/tokenUsage/updated",
                          "params": {"threadId": "thr-1", "tokenUsage": {"last": {"totalTokens": 4200}, "modelContextWindow": 272000}}})
            stand.report()
            self.assertEqual(writes, [(4200, 272000, True)])

        lines = [json.dumps({"method": "item/agentMessage/delta", "params": {"delta": "x"}})+"\n"]*10 + [
            json.dumps({"method": "item/commandExecution/outputDelta", "params": {"delta": "y"}})+"\n",
            json.dumps({"method": ["bad"]})+"\n",
            json.dumps({"id": 1, "result": {}})+"\n",
            json.dumps({"id": 2, "method": "item/tool/call", "params": {}})+"\n",
            json.dumps({"method": "turn/started", "params": {"turn": {"id": "t2"}}})+"\n"]
        reader = FakeChild(lines=lines)
        stand.read(reader)
        queued = []
        while not stand.events.empty():
            queued.append(stand.events.get_nowait()[1])
        self.assertEqual(queued, [{"id": 1, "result": {}}, {"id": 2, "method": "item/tool/call", "params": {}},
                                  {"method": "turn/started", "params": {"turn": {"id": "t2"}}}, None])

        # Stop fires in a single pass even when many ignored events are already queued.
        stand.rested = 100.0
        stand.child = FakeChild(on_write=lambda m: stand.events.put((stand.child, {"id": m["id"], "result": {}})))
        store.cache_put(seat.STOP+"host", 200.0, 200.0)
        for i in range(10):
            stand.events.put((stand.child, {"method": "item/agentMessage/delta", "params": {"delta": str(i)}}))
        stand.step(0)
        self.assertTrue(stand.halted)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt"])

        # Claude subagent events neither write SQLite nor stall Stop.
        plain = Store(self.folder/"claude.sqlite3")
        claude = Desk("host", plain)
        claude.child = FakeChild()
        claude.applied, claude.engine = claude.wanted()
        claude.turn, claude.busy, claude.rested = True, True, 100.0
        claude.report()
        writes.clear()
        with patch.object(contexts, "observe", side_effect=counted):
            for _ in range(10):
                claude.handle({"type": "assistant", "parent_tool_use_id": "tool-1",
                               "message": {"usage": {"input_tokens": 99}, "content": [{"type": "text", "text": "sub"}]}})
                claude.report()
            self.assertEqual(writes, [])
            claude.handle({"type": "assistant", "message": {"usage": {"input_tokens": 300}, "content": [{"type": "text", "text": "ok"}]}})
            claude.report()
            self.assertEqual(writes, [(300, claude.applied, True)])
        plain.cache_put(seat.STOP+"host", 200.0, 200.0)
        for _ in range(10):
            claude.events.put((claude.child, {"type": "assistant", "parent_tool_use_id": "tool-1",
                                              "message": {"content": [{"type": "text", "text": "sub"}]}}))
        claude.step(0)
        self.assertTrue(claude.halted)
        self.assertEqual(claude.child.written[0]["type"], "control_request")

    def test_rpc_timeout_does_not_resend_or_clear_handed(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Active turn: turn/steer timeout must not fall back to turn/start or clear handed.
        store = self.seated_codex("steer.sqlite3")
        desk = self.make_stand_in(store, clock=clock)
        desk.active, desk.busy, desk.turn = "t1", True, True
        mid = desk.log.add("owner", "Check the build")
        with self.assertRaises(TimeoutError):
            desk.step(0)
        self.assertEqual([m["method"] for m in desk.child.written], ["turn/steer"])
        with store.db() as db:
            row = db.execute("SELECT handed,delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()
        self.assertIsNotNone(row["handed"])
        self.assertIsNone(row["delivered"])
        # On restart, begin() reconciles arrived clientIds and avoids resending.
        restarted = self.make_stand_in(store, clock=clock)
        restarted.begin({}, [{"id": "t1", "status": "completed", "items": [
            {"type": "userMessage", "clientId": f"shift-{restarted.row['id']}"},
            {"type": "userMessage", "clientId": f"message-{mid}"}]}])
        self.assertIsNone(restarted.log.claim())
        with store.db() as db:
            self.assertIsNotNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()["delivered"])

        # Idle: turn/start timeout must keep handed set so a later retry carries AGAIN.
        store2 = self.seated_codex("start.sqlite3")
        desk2 = self.make_stand_in(store2, clock=clock)
        mid2 = desk2.log.add("owner", "Start fresh")
        with self.assertRaises(TimeoutError):
            desk2.step(0)
        self.assertEqual([m["method"] for m in desk2.child.written], ["turn/start"])
        with store2.db() as db:
            row2 = db.execute("SELECT handed,delivered FROM seat_messages WHERE id=?", (mid2,)).fetchone()
        self.assertIsNotNone(row2["handed"])
        self.assertIsNone(row2["delivered"])
        next_item = seat.Log(store2, "host").claim()
        self.assertEqual((next_item["id"], bool(next_item["again"])), (mid2, True))

        # Explicit JSON-RPC error still falls through turn/steer -> turn/start, and releases on turn/start error.
        store3 = self.seated_codex("refused.sqlite3")
        desk3 = self.make_stand_in(store3, clock=clock)
        desk3.active, desk3.busy, desk3.turn = "t1", True, True
        desk3.child = FakeChild(on_write=lambda m: desk3.events.put((desk3.child, {"id": m["id"], "error": {"code": -1, "message": "no"}})))
        mid3 = desk3.log.add("owner", "Refused message")
        desk3.step(0)
        self.assertEqual([m["method"] for m in desk3.child.written], ["turn/steer", "turn/start"])
        with store3.db() as db:
            self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (mid3,)).fetchone()["handed"])

    def test_call_times_out_and_checks_relief_during_continuous_streaming(self):
        clock = [0.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Continuous events without queue.Empty still hit the deadline instead of waiting forever.
        store = self.seated_codex("stream.sqlite3")
        desk = self.make_stand_in(store, clock=clock, step=5.0)
        for i in range(5):
            desk.events.put((desk.child, {"method": "item/started", "params": {"item": {"type": "commandExecution", "n": i}}}))
        desk.events.put((desk.child, {"id": 1, "result": {"late": True}}))
        with self.assertRaises(TimeoutError):
            desk.call("turn/interrupt", patience=20, threadId="thr-1", turnId="t1")
        self.assertEqual(len(desk.later), 4)

        # Manual relief ("Switch now, do not wait") interrupts call() even while notifications stream.
        clock[0] = 0.0
        store2 = self.seated_codex("relief.sqlite3")
        desk2 = self.make_stand_in(store2, clock=clock, step=2.0)
        with Store(store2.path).db(True) as db:
            shifts.begin(db, "host", "claude", "owner", "me", now=1050.0)
        for i in range(3):
            desk2.events.put((desk2.child, {"method": "item/started", "params": {"item": {"type": "commandExecution", "n": i}}}))
        desk2.events.put((desk2.child, {"id": 1, "result": {"late": True}}))
        with self.assertRaises(shifts.Relieved):
            desk2.call("turn/interrupt", patience=20, threadId="thr-1", turnId="t1")

    def test_malformed_json_events_do_not_crash_desk_or_stand_in(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        stand.active, stand.busy, stand.turn = "t1", True, True
        for bad in (
            {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"last": None, "modelContextWindow": 272000}}},
            {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": None}},
            {"method": "thread/tokenUsage/updated", "params": {}},
            {"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": None}}},
            {"method": "turn/started", "params": {"turn": None}},
            {"method": "turn/completed", "params": {"turn": {"status": "failed", "error": "boom"}}},
            {"method": "item/completed", "params": ["not-a-dict"]},
        ):
            stand.handle(bad)
        self.assertEqual((stand.used, stand.applied), (None, 272000))
        stand.recover([{"id": "t-rec", "status": "completed", "items": [
            {"type": "agentMessage", "text": None}, {"type": "agentMessage", "text": "Recovered text"}]}])
        stand.handle({"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Still alive"}}})
        stand.handle({"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}})
        self.assertIsNone(stand.active)
        with store.db() as db:
            texts = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' ORDER BY id")]
        self.assertIn("Recovered text", texts)
        self.assertIn("Still alive", texts)

        plain = Store(self.folder/"claude_bad.sqlite3")
        claude = Desk("host", plain)
        claude.sid = str(uuid.UUID(int=1))
        claude.child = FakeChild()
        for bad in (
            {"type": "assistant"},
            {"type": "assistant", "message": None},
            {"type": "assistant", "message": {"content": None}},
            {"type": "assistant", "message": {"usage": {"input_tokens": "bad"},
                                              "content": [{"type": "text", "text": None}, {"type": "text", "text": "Good part"}]}},
            {"type": "rate_limit_event", "rate_limit_info": "bad"},
            {"type": "system", "subtype": "background_tasks_changed", "tasks": "bad"},
            {"type": "system", "subtype": "compact_boundary", "compact_metadata": "bad"},
        ):
            claude.handle(bad)
        self.assertEqual(claude.pending, "Good part")
        claude.handle({"type": "result"})
        with plain.db() as db:
            self.assertEqual([r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent'")], ["Good part"])

    def test_owner_message_not_claimed_during_codex_takeover(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Message stays unclaimed while Codex is still starting, so Claude gets it if takeover fails.
        store = self.seated_codex("takeover_fail.sqlite3", state="asked", began=None)
        stand = self.make_stand_in(store, clock=clock)
        stand.active, stand.busy, stand.turn, stand.limit = "t-open", True, True, 1060.0
        mid = stand.log.add("owner", "Do not lose this message")
        stand.step(0)
        self.assertEqual(stand.child.written, [])
        with store.db() as db:
            row = db.execute("SELECT handed,delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()
        self.assertEqual((row["handed"], row["delivered"]), (None, None))
        stand.events.put((stand.child, {"method": "turn/completed",
                                        "params": {"turn": {"id": "t-open", "status": "failed", "error": {"codexErrorInfo": "serverOverloaded"}}}}))
        with self.assertRaises(shifts.Relieved):
            stand.step(0)
        store.take()
        claimed = seat.Log(store, "host").claim()
        self.assertEqual(claimed["id"], mid)

        # Once Codex shows real work and commits state='on', the message is claimed normally.
        store2 = self.seated_codex("takeover_ok.sqlite3", state="asked", began=None)
        stand2 = self.make_stand_in(store2, clock=clock)
        stand2.active, stand2.busy, stand2.turn, stand2.limit = "t-open", True, True, 1060.0
        stand2.child = FakeChild(on_write=lambda m: stand2.events.put((stand2.child, {"id": m["id"], "result": {}})))
        mid2 = stand2.log.add("owner", "Now ready")
        stand2.events.put((stand2.child, {"method": "item/started", "params": {"threadId": "thr-1", "item": {"type": "commandExecution"}}}))
        stand2.step(0)
        self.assertIsNone(stand2.limit)
        self.assertEqual(store2.duty()["state"], "on")
        self.assertIsNotNone(store2.duty()["began"])
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/steer"])
        self.assertEqual(stand2.waiting[f"message-{mid2}"], mid2)

    def test_finish_preserves_answer_and_brief_when_turn_just_ended_and_skips_brief_when_stuck(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Case A: turn finishes right before turn/interrupt -> events move to self.later and turn/interrupt returns error.
        store = self.seated_codex("finish_race.sqlite3", state="ending", began=900.0)
        stand = self.make_stand_in(store, clock=clock)
        stand.active, stand.busy, stand.turn = "t1", True, True

        def reply_race(msg):
            if msg["method"] == "turn/interrupt":
                stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Finished answer."}}}))
                stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
                stand.events.put((stand.child, {"id": msg["id"], "error": {"code": -32000, "message": "already ended"}}))
            elif msg["method"] == "turn/start":
                stand.events.put((stand.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Brief for Claude."}}}))
                stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))

        stand.child = FakeChild(on_write=reply_race)
        with self.assertRaises(shifts.Relieved):
            stand.step(0)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt", "turn/start"])
        with Store(store.path).db() as db:
            row = shifts.current(db, "host")
            saved = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
        self.assertIn("Finished answer.", saved)
        self.assertEqual(row["brief"], "Brief for Claude.")

        # Case B: completion already queued in self.events before finish() -> no interrupt needed.
        store2 = self.seated_codex("finish_queued.sqlite3", state="ending", began=900.0)
        stand2 = self.make_stand_in(store2, clock=clock)

        def reply_brief(msg):
            if msg["method"] == "turn/start":
                stand2.events.put((stand2.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand2.events.put((stand2.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Queued brief."}}}))
                stand2.events.put((stand2.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))

        stand2.child = FakeChild(on_write=reply_brief)
        stand2.active, stand2.busy, stand2.turn = "t1", True, True
        stand2.events.put((stand2.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Queued answer."}}}))
        stand2.events.put((stand2.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
        with self.assertRaises(shifts.Relieved):
            stand2.step(0)
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/start"])
        with Store(store2.path).db() as db:
            saved2 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
            self.assertIn("Queued answer.", saved2)
            self.assertEqual(shifts.current(db, "host")["brief"], "Queued brief.")

        # Case C: turn does not stop within 10 s -> must not steer LAST into the dying turn.
        store3 = self.seated_codex("finish_stuck.sqlite3", state="ending", began=900.0)
        stand3 = self.make_stand_in(store3, clock=clock)
        stand3.active, stand3.busy, stand3.turn = "t1", True, True
        stand3.child = FakeChild(on_write=lambda m: stand3.events.put((stand3.child, {"id": m["id"], "result": {}})))
        with self.assertRaises(shifts.Relieved):
            stand3.step(0)
        self.assertEqual([m["method"] for m in stand3.child.written], ["turn/interrupt"])
        with Store(store3.path).db() as db:
            self.assertIsNone(shifts.current(db, "host")["brief"])

    def test_returning_prompt_omits_pre_shift_messages_answered_by_codex(self):
        # Case A: Codex stood in, answered the pre-shift message, and handed back cleanly.
        store = Store(self.folder/"handover_clean.sqlite3")
        with store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,handed,delivered) VALUES('host','owner','Fix the parser',100,1,100,101)")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES('host','agent',?,105,1,'claude')", (hook.BROKEN+"rate_limit",))
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host','h1','worker','Old helper',150,205)")
            s1 = shifts.begin(db, "host", "codex", "owner", "me", now=200.0)
            db.execute("UPDATE shifts SET state='on',began=210.0 WHERE id=?", (s1,))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES('host','agent','Parser is fixed.',250,1,'codex')")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES('host','agent','Return brief.',290,1,'codex')")
            s2 = shifts.begin(db, "host", "claude", "owner", "me", now=300.0, brief="Return brief.")
            row2 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s2,)).fetchone())
        prompt = handover.returning(store, "host", row2)
        self.assertNotIn("You were stopped before you finished", prompt)
        self.assertNotIn("These messages were taken and not answered", prompt)
        self.assertIn("Old helper (h1)", prompt)
        self.assertIn("Return brief.", prompt)

        # Case B: Codex stood in, never answered the pre-shift message (only wrote the return brief).
        store2 = Store(self.folder/"handover_unanswered.sqlite3")
        with store2.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,handed,delivered) VALUES('host','owner','Fix the parser',100,1,100,101)")
            s1 = shifts.begin(db, "host", "codex", "owner", "me", now=200.0)
            db.execute("UPDATE shifts SET state='on',began=210.0 WHERE id=?", (s1,))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES('host','agent','Only a brief.',290,1,'codex')")
            s2 = shifts.begin(db, "host", "claude", "owner", "me", now=300.0, brief="Only a brief.")
            row2 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s2,)).fetchone())
        prompt2 = handover.returning(store2, "host", row2)
        self.assertIn("These messages were taken and not answered", prompt2)
        self.assertIn("> Fix the parser", prompt2)

        # Case C: Codex never began -> Claude still gets the pre-shift unfinished-messages warning.
        store3 = Store(self.folder/"handover_never_began.sqlite3")
        with store3.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,handed,delivered) VALUES('host','owner','Fix the parser',100,1,100,101)")
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host','h1','worker','Old helper',150,250)")
            shifts.begin(db, "host", "codex", "owner", "me", now=200.0)
            s2 = shifts.begin(db, "host", "claude", "Codex did not start", "hub", now=300.0)
            row2 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s2,)).fetchone())
        prompt3 = handover.returning(store3, "host", row2)
        self.assertIn("You were stopped before you finished with these messages:", prompt3)
        self.assertIn("> Fix the parser", prompt3)
        self.assertIn("Old helper (h1)", prompt3)

    def test_step_does_not_drop_201st_queued_event(self):
        # Claude: 201 queued events leave #201 in the queue for the next pass instead of dropping it.
        plain = Store(self.folder/"burst_claude.sqlite3")
        claude = Desk("host", plain)
        claude.child = FakeChild()
        claude.applied, claude.engine = claude.wanted()
        claude.turn = claude.busy = True
        for _ in range(199):
            claude.events.put((claude.child, {"type": "assistant", "parent_tool_use_id": "t", "message": {"content": []}}))
        claude.events.put((claude.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Burst reply"}]}}))
        claude.events.put((claude.child, {"type": "result"}))
        claude.step(0)
        self.assertEqual((claude.pending, claude.busy, claude.events.empty()), ("Burst reply", True, False))
        claude.step(0)
        self.assertEqual((claude.pending, claude.busy), (None, False))
        with plain.db() as db:
            self.assertEqual([r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND final=1")], ["Burst reply"])

        # Codex: same 200-event cap keeps turn/completed at #201 for the next pass.
        store = self.seated_codex("burst_codex.sqlite3")
        stand = self.make_stand_in(store)
        stand.active, stand.busy, stand.turn = "t1", True, True
        for _ in range(199):
            stand.events.put((stand.child, {"method": "item/agentMessage/delta", "params": {"delta": "x"}}))
        stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Codex burst"}}}))
        stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
        stand.step(0)
        self.assertEqual((stand.pending, stand.active, stand.events.empty()), ("Codex burst", "t1", False))
        stand.step(0)
        self.assertEqual((stand.active, stand.busy), (None, False))
        with store.db() as db:
            self.assertEqual([r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND final=1")], ["Codex burst"])

    def test_halt_timeout_resets_halted_and_keeps_session_alive(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))
        store = self.seated_codex("halt_timeout.sqlite3")
        stand = self.make_stand_in(store, clock=clock)

        def on_write(msg):
            if len(stand.child.written) == 1:
                stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Still working"}}}))
            else:
                stand.events.put((stand.child, {"id": msg["id"], "result": {}}))

        stand.child = FakeChild(on_write=on_write)
        stand.active, stand.busy, stand.turn, stand.rested = "t1", True, True, 100.0
        store.cache_put(seat.STOP+"host", 200.0, 200.0)
        stand.step(0)
        self.assertEqual((stand.halted, stand.active, len(stand.later)), (False, "t1", 1))
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt"])
        # Next pass drains self.later and allows another Stop tap to succeed.
        store.cache_put(seat.STOP+"host", 300.0, 300.0)
        stand.step(0)
        self.assertEqual((stand.halted, stand.later), (True, []))
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt", "turn/interrupt"])
        with store.db() as db:
            self.assertEqual([r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent'")], ["Still working"])

    def test_finish_error_path_drains_events_and_flushes_pending_without_replying(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # BrokenPipeError on turn/interrupt after Codex already wrote a request, final answer, and EOF into self.events.
        store = self.seated_codex("finish_broken.sqlite3", state="ending", began=900.0)
        stand = self.make_stand_in(store, clock=clock)
        stand.active, stand.busy, stand.turn = "t1", True, True

        def die_after_answer(_):
            stand.events.put((stand.child, {"id": 9, "method": "item/tool/call", "params": {"tool": "ask_owner"}}))
            stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Saved on broken pipe."}}}))
            stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
            stand.events.put((stand.child, None))
            raise BrokenPipeError("closed")

        stand.child = FakeChild(on_write=die_after_answer)
        with self.assertRaises(shifts.Relieved):
            stand.step(0)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt"])
        with Store(store.path).db() as db:
            saved = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
            self.assertIn("Saved on broken pipe.", saved)
            self.assertEqual(shifts.current(db, "host")["holder"], "claude")

        # Partial answer without turn/completed in self.events is flushed before give_back().
        store2 = self.seated_codex("finish_partial.sqlite3", state="ending", began=900.0)
        stand2 = self.make_stand_in(store2, clock=clock)
        stand2.active, stand2.busy, stand2.turn = "t1", True, True

        def die_mid_turn(_):
            stand2.events.put((stand2.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Partial before crash."}}}))
            stand2.events.put((stand2.child, None))
            raise BrokenPipeError("closed")

        stand2.child = FakeChild(on_write=die_mid_turn)
        with self.assertRaises(shifts.Relieved):
            stand2.step(0)
        self.assertIsNone(stand2.pending)
        with Store(store2.path).db() as db:
            saved2 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=0")]
            self.assertIn("Partial before crash.", saved2)

    def test_stand_in_leave_drains_later_and_events_without_writing_closed_stdin(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # item/completed buffered in self.later pairs with turn/completed in self.events; server requests do not touch closed stdin.
        store = self.seated_codex("leave_drain.sqlite3")
        stand = self.make_stand_in(store, clock=clock)
        stand.active, stand.busy, stand.turn = "t1", True, True
        stand.later = [
            {"id": 7, "method": "item/commandExecution/requestApproval", "params": {}},
            {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Answer from later."}}},
        ]
        stand.events.put((stand.child, {"id": 8, "method": "item/tool/call", "params": {"tool": "ask_owner"}}))
        stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
        stand.events.put((stand.child, None))
        stand.leave()
        self.assertTrue(stand.child.stdin.closed)
        self.assertEqual((stand.child.written, stand.later, stand.busy), ([], [], False))
        self.assertFalse(contexts.live(store, "host")["busy"])
        with store.db() as db:
            saved = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
        self.assertIn("Answer from later.", saved)

        # Pending message from self.later without turn/completed is still flushed and busy cleared.
        store2 = self.seated_codex("leave_pending.sqlite3")
        stand2 = self.make_stand_in(store2, clock=clock)
        stand2.active, stand2.busy, stand2.turn = "t1", True, True
        stand2.later = [{"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Pending on exit."}}}]
        stand2.events.put((stand2.child, {"id": 9, "method": "item/commandExecution/requestApproval", "params": {}}))
        stand2.events.put((stand2.child, None))
        stand2.leave()
        self.assertEqual((stand2.pending, stand2.busy), (None, False))
        self.assertFalse(contexts.live(store2, "host")["busy"])
        with store2.db() as db:
            saved2 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=0")]
        self.assertIn("Pending on exit.", saved2)

    def test_codex_exit_after_rpc_write_keeps_handed_while_broken_pipe_releases(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Codex exits after post() flushed turn/start -> bare ConnectionError leaves handed set for begin() reconciliation.
        store = self.seated_codex("exit_after_post.sqlite3")
        desk = self.make_stand_in(store, clock=clock)
        desk.child = FakeChild(on_write=lambda _: desk.events.put((desk.child, None)))
        mid = desk.log.add("owner", "Do not duplicate on crash")
        with self.assertRaises(ConnectionError):
            desk.step(0)
        with store.db() as db:
            row = db.execute("SELECT handed,delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()
        self.assertIsNotNone(row["handed"])
        self.assertIsNone(row["delivered"])
        restarted = self.make_stand_in(store, clock=clock)
        restarted.begin({}, [{"id": "t1", "status": "completed", "items": [
            {"type": "userMessage", "clientId": f"shift-{restarted.row['id']}"},
            {"type": "userMessage", "clientId": f"message-{mid}"}]}])
        self.assertIsNone(restarted.log.claim())
        with store.db() as db:
            self.assertIsNotNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()["delivered"])

        # BrokenPipeError during post() failed before sending -> handed is cleared so retry does not carry AGAIN.
        store2 = self.seated_codex("broken_pipe.sqlite3")
        desk2 = self.make_stand_in(store2, clock=clock)

        def fail(_):
            raise BrokenPipeError("broken")

        desk2.child = FakeChild(on_write=fail)
        mid2 = desk2.log.add("owner", "Pipe was already dead")
        with self.assertRaises(BrokenPipeError):
            desk2.step(0)
        with store2.db() as db:
            self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (mid2,)).fetchone()["handed"])
        claimed = seat.Log(store2, "host").claim()
        self.assertEqual((claimed["id"], bool(claimed["again"])), (mid2, False))


if __name__ == "__main__":
    unittest.main()
