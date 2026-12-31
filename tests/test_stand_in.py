"""Codex stand-in, Desk event handling, and handover return prompts. Temporary stores only."""
import contextlib
import io
import json
from pathlib import Path
import queue
import sqlite3
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from controller import handover, hook, seat, stand_in
from controller.desk import Desk
from controller.stand_in import StandIn
from hub import machine, contexts, shifts
from hub.store import Store
from empty_db import fresh, fresh_store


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


@unittest.skipUnless(machine.STANDS_IN, "Codex cannot stand in without the Linux sandbox")
class StandInTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(hook, "spool", side_effect=lambda path, target: self.folder/"spool"/target))
        self.enterContext(patch.object(stand_in, "ACTING", self.folder/"acting"))

    def seated_codex(self, name="test.sqlite3", state="on", began=1010.0, at=1000.0):
        path = self.folder/name
        store = shifts.Seated(fresh(path), "host")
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

    def test_receipt_on_or_just_after_completion_prevents_resend(self):
        for late in (False, True):
            with self.subTest(late=late):
                d = self.make_stand_in(self.seated_codex(f"{late}.db"))
                number = d.log.add("owner", "/read")
                with patch.object(d, "call", return_value={"turn": {"id": "a"}}):
                    d.send(d.log.claim())
                item = {"type": "userMessage", "clientId": f"message-{number}"}
                d.heed("Done")
                d.completed({"id": "a", "status": "completed", "items": [] if late else [item]})
                if late:
                    d.handle({"method": "item/completed", "params": {"threadId": d.thread, "turnId": "a", "item": item}})
                self.assertIsNone(d.log.claim())
                self.assertFalse(d.log.unanswered())

    def test_receipt_on_next_poll_prevents_a_second_turn(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        with patch.object(d, "call", return_value={"turn": {"id": "a"}}) as send:
            d.step(0)
            d.events.put((d.child, {"method": "turn/completed", "params": {"turn": {"id": "a", "status": "completed"}}}))
            d.step(0)
            item = {"type": "userMessage", "clientId": f"message-{number}"}
            d.events.put((d.child, {"method": "item/completed", "params": {"turnId": "a", "item": item}}))
            d.step(0)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(d.log.reached()[number]["step"], "seen")

    def test_a_silent_controller_after_receipt_shows_a_next_step(self):
        d = self.make_stand_in(self.seated_codex())
        with patch("time.time", return_value=time.time()-61):
            number = d.log.add("owner", "Check")
            d.log.arrived(number)
        d.busy = True
        d.report()
        self.assertEqual(d.log.more()["deliveryWait"], "working")
        d.busy = False
        d.report()
        self.assertEqual(d.log.more()["deliveryWait"], "unanswered")
        d.log.add("agent", "Done")
        self.assertIsNone(d.log.more()["deliveryWait"])

    def test_persisted_receipt_beats_a_missing_live_event(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        item = {"type": "userMessage", "clientId": f"message-{number}"}
        def call(method, **kw):
            if method == "thread/read":
                return {"thread": {"id": d.thread, "turns": [{"id": "a", "items": [item]}]}}
            return {"turn": {"id": "a"}}
        with patch.object(d, "call", side_effect=call) as send:
            d.step(0)
            d.heed("Done")
            d.events.put((d.child, {"method": "turn/completed", "params": {"turn": {"id": "a", "status": "completed"}}}))
            for _ in range(3):
                d.step(0)
        self.assertEqual([c.args[0] for c in send.call_args_list], ["turn/start", "thread/read"])
        self.assertEqual(d.log.reached()[number]["step"], "seen")
        self.assertFalse(d.log.unanswered())

    def test_incomplete_history_cannot_trigger_a_second_send(self):
        cases = ([], [{"items": None}], [{"items": [None]}], [{"items": []}],
                 [{"items": [{"type": "userMessage", "clientId": []}]}])
        for i, turns in enumerate(cases):
            with self.subTest(turns=turns):
                d = self.make_stand_in(self.seated_codex(f"{i}.db"))
                number = d.log.add("owner", "Check")
                reply = {"turn": {"id": "a"}, "thread": {"id": d.thread, "turns": turns}}
                with patch.object(d, "call", return_value=reply) as post:
                    d.step(0)
                    d.completed({"id": "a", "status": "completed"})
                    for _ in range(3):
                        d.step(0)
                self.assertEqual([c.args[0] for c in post.call_args_list], ["turn/start", "thread/read"])
                self.assertEqual(d.blocked, (number, "receipt"))

    def test_an_incomplete_history_holds_a_message_for_a_minute_only(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        clock, reply = [1000.0], {"turn": {"id": "a"}, "thread": {"id": d.thread, "turns": []}}
        with patch.object(stand_in.time, "monotonic", side_effect=lambda: clock[0]), patch.object(d, "call", return_value=reply) as post:
            d.step(0)
            d.completed({"id": "a", "status": "completed"})
            for _ in range(3):
                d.step(0)
            self.assertEqual(d.blocked, (number, "receipt"))
            clock[0] += 61
            for _ in range(3):
                d.step(0)
        sent = [c for c in post.call_args_list if c.args[0] == "turn/start"]
        self.assertEqual(len(sent), 2)
        self.assertIn(seat.AGAIN.strip(), sent[1].kwargs["input"][-1]["text"])
        self.assertIsNone(d.blocked)

    def test_partial_history_confirms_only_the_matching_receipt(self):
        d = self.make_stand_in(self.seated_codex())
        first, second = [d.log.add("owner", text) for text in ("First", "Second")]
        with patch.object(d, "call", return_value={"turn": {"id": "a"}}):
            d.step(0)
            d.step(0)
        d.completed({"id": "a", "status": "completed"})
        item = {"type": "userMessage", "clientId": f"message-{first}"}
        thread = {"id": d.thread, "turns": [None, {"items": [item]}]}
        with patch.object(d, "call", return_value={"thread": thread}):
            self.assertFalse(d.claimable())  # Drain late events.
            self.assertFalse(d.claimable())
        self.assertEqual(d.log.reached()[first]["step"], "seen")
        self.assertEqual(d.blocked, (second, "receipt"))

    def test_silent_codex_never_invents_receipt(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "/read")
        with patch.object(d, "call", return_value={"turn": {"id": "a"}}) as send:
            d.step(0)
            d.sent -= 601
            d.step(0)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(d.log.handed(), [number])

    def test_restart_reads_all_receipts_beyond_fifty(self):
        d = self.make_stand_in(self.seated_codex())
        items = [{"type": "userMessage", "clientId": f"shift-{d.row['id']}"}]
        for n in range(51):
            number = d.log.add("owner", str(n))
            d.log.claim()
            items.append({"type": "userMessage", "clientId": f"message-{number}"})
        next_desk = self.make_stand_in(d.store)
        next_desk.begin({}, [{"id": "a", "status": "completed", "items": items}])
        self.assertIsNone(next_desk.log.claim())

    def test_handover_compaction_and_receipt_waits(self):
        d = self.make_stand_in(self.seated_codex(state="asked", began=None))
        with patch("time.time", return_value=time.time()-65):
            number = d.log.add("owner", "Check")
        self.assertEqual(d.log.more()["deliveryWait"], "handover")
        d.store.note(state="on")
        d.active, d.turn, d.busy = "a", True, True
        item = {"id": "c", "type": "contextCompaction"}
        with patch.object(d, "call", return_value={"turnId": "a"}) as send:
            d.events.put((d.child, {"method": "item/started", "params": {"turnId": "a", "item": item}}))
            d.step(0)
            self.assertEqual(d.log.more()["deliveryWait"], "compact")
            send.assert_not_called()
            d.events.put((d.child, {"method": "item/completed", "params": {"turnId": "a", "item": item}}))
            d.step(0)
            self.assertEqual(d.log.more()["deliveryWait"], "turn")
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.kwargs["clientUserMessageId"], f"message-{number}")
        d.store.note(state="ending")
        self.assertEqual(d.log.more()["deliveryWait"], "handover")

    def test_quota_error_never_starts_a_second_turn(self):
        d = self.make_stand_in(self.seated_codex())
        d.active, d.turn, d.busy = "a", True, True
        with patch("time.time", return_value=time.time()-65):
            number = d.log.add("owner", "Check")
        error = {"data": {"codexErrorInfo": "usageLimitExceeded"}}
        d.child = FakeChild(on_write=lambda m: d.events.put((d.child, {"id": m["id"], "error": error})))
        d.step(0)
        d.step(0)
        self.assertEqual([m["method"] for m in d.child.written], ["turn/steer"])
        self.assertEqual(d.log.waiting(), number)
        self.assertEqual(d.log.more()["deliveryWait"], "quota")
        restarted = self.make_stand_in(d.store)
        with patch.object(restarted, "call", side_effect=[{"account": {"type": "chatgpt"}}, {"ordinaryUsageAllowed": True}]) as post:
            restarted.step(0)
            post.assert_not_called()
            self.assertTrue(restarted.log.cancel(number))
            self.assertFalse(restarted.claimable())
            restarted.retry = 0
            self.assertTrue(restarted.claimable())
            self.assertEqual([c.args[0] for c in post.call_args_list], ["account/read", "account/rateLimits/read"])

    def test_quota_hold_covers_every_missing_receipt_in_a_failed_turn(self):
        d = self.make_stand_in(self.seated_codex())
        first, second = [d.log.add("owner", text) for text in ("First", "Second")]
        with patch.object(d, "call", return_value={"turn": {"id": "a"}}):
            d.step(0)
            d.step(0)
        d.completed({"id": "a", "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}})
        self.assertTrue(d.log.cancel(first))
        restarted = self.make_stand_in(d.store)
        self.assertFalse(restarted.claimable())
        self.assertEqual(restarted.blocked, (second, "quota"))
        self.assertTrue(restarted.log.cancel(second))
        self.assertFalse(restarted.claimable())
        restarted.retry = 0
        with patch.object(restarted, "check_account") as check:
            self.assertTrue(restarted.claimable())
            check.assert_called_once()

    def test_existing_delay_hold_lasts_until_stop(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        d.log.delay("refused", number)
        restarted = self.make_stand_in(d.store)
        self.assertFalse(restarted.claimable())
        self.assertTrue(restarted.log.cancel(number))
        self.assertTrue(restarted.claimable())

    def test_a_held_message_goes_out_by_itself(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        clock = [1000.0]
        with patch.object(stand_in.time, "monotonic", side_effect=lambda: clock[0]):
            with patch.object(d, "call", side_effect=stand_in.Refused(stand_in.WRONG["usageLimitExceeded"])) as call:
                d.step(0)
                self.assertEqual(d.blocked, (number, "quota"))
                self.assertFalse(d.claimable())
                self.assertEqual(call.call_count, 1)
                for wait in (60, 180, 600, 600, 600, 600, 600, 600):  # The quota is still used up: asked for, no turn, and no last time.
                    clock[0] += wait+1
                    call.reset_mock()
                    self.assertFalse(d.claimable())
                    self.assertEqual([c.args[0] for c in call.call_args_list], ["account/read"])
                    self.assertFalse(d.claimable())
            clock[0] += 601
            with patch.object(d, "call", side_effect=[{"account": {"type": "chatgpt"}}, {"ordinaryUsageAllowed": True},
                                                       {"turn": {"id": "b"}}]) as call:
                self.assertTrue(d.claimable())
                d.step(0)
            self.assertEqual([c.args[0] for c in call.call_args_list][-1], "turn/start")
            self.assertIsNone(d.blocked)
            self.assertFalse(self.make_stand_in(d.store).holds)

    def test_a_message_refused_again_and_again_waits_for_the_owner(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        clock = [1000.0]
        with patch.object(stand_in.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(d, "call", side_effect=stand_in.Refused("no")) as call:
            for _ in range(20):
                d.step(0)
                clock[0] += 601
            self.assertEqual(sum(c.args[0] == "turn/start" for c in call.call_args_list), stand_in.HOPES+1)
            self.assertEqual(d.blocked, (number, "refused"))
            self.assertTrue(d.log.cancel(number))
            self.assertTrue(d.claimable())

    def test_a_message_that_the_conversation_has_is_not_sent_again(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        clock = [1000.0]
        with patch.object(stand_in.time, "monotonic", side_effect=lambda: clock[0]):
            with patch.object(d, "call", return_value={"turn": {"id": "a"}}):
                d.step(0)
            d.completed({"id": "a", "status": "failed", "error": {"codexErrorInfo": "serverOverloaded"}})
            self.assertEqual(d.blocked, (number, "receipt"))
            d.thread = "sample"
            d.drain_receipts = False
            clock[0] += 61
            saved = {"thread": {"id": "sample", "turns": [{"id": "a", "items": [{"type": "userMessage", "clientId": f"message-{number}"}]}]}}
            with patch.object(d, "call", return_value=saved) as call:
                d.claimable()
                self.assertEqual({c.args[0] for c in call.call_args_list}, {"thread/read"})
            self.assertFalse(d.log.waiting(number))

    def test_refusal_survives_busy_database_and_seat_exit(self):
        d = self.make_stand_in(self.seated_codex())
        number = d.log.add("owner", "Check")
        item = d.log.claim()
        connect = sqlite3.connect
        with patch.object(hook, "spool", return_value=self.folder/"queue"):
            with (d.store.db(True), patch("sys.stderr"),
                  patch("sqlite3.connect", lambda path, **kw: connect(path, **{**kw, "timeout": 0})),
                  patch.object(d, "call", side_effect=stand_in.Refused("busy"))):
                d.send(item)
            restarted = self.make_stand_in(d.store)
            with patch.object(restarted, "call", return_value={"turn": {"id": "b"}}) as post:
                restarted.step(0)
                post.assert_not_called()
            self.assertEqual(restarted.blocked, (number, "refused"))

    def test_opening_and_first_reply_survive_a_busy_start(self):
        stand = self.make_stand_in(self.seated_codex(state="asked", began=None))
        stand.limit = time.monotonic()+60
        with patch.object(handover, "opening", return_value="Read this"), patch.object(stand, "say_to") as send:
            stand.begin({}, [])
            send.assert_called_once_with("Read this", f"shift-{stand.row['id']}")
        stand.later.append({"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "Here"}}})
        error = sqlite3.OperationalError()
        error.sqlite_errorname = "SQLITE_BUSY"
        with patch.object(stand.store, "note", side_effect=error):
            stand.catch()
        self.assertTrue(stand.begun)
        with patch.object(Desk, "step"):
            stand.step(0)
        self.assertEqual(stand.store.duty()["state"], "on")
        stand.say(stand.pending, False)
        stand.completed({"id": "start", "status": "completed"})
        rows = stand.log.rows("m.role='agent'", (), "ASC", 5)
        self.assertEqual([(r["text"], r["final"]) for r in rows], [(stand_in.BEGUN, 1), ("Here", 1)])

    def test_stop_clears_unfinished_command(self):
        desk = self.make_stand_in(self.seated_codex())
        desk.active, desk.halted = "new", True
        desk.work_item("item/started", {"type": "commandExecution", "id": "build"})
        desk.completed({"id": "old", "status": "completed"})
        self.assertEqual(desk.tasks, ["build"])
        desk.completed({"id": "new", "status": "interrupted"})
        self.assertEqual(desk.tasks, [])

    def test_full_role_first_turn_uses_the_remaining_start_time(self):
        clock = [1000.0]
        store = self.seated_codex(state="asked", began=None)
        stand = self.make_stand_in(store, clock=clock, step=1)
        stand.limit = clock[0]+30
        for _ in range(24):
            stand.events.put((stand.child, {"method": "thread/tokenUsage/updated", "params": {}}))
        stand.events.put((stand.child, {"id": 1, "result": {"turn": {"id": "opening"}}}))
        with patch.object(time, "monotonic", side_effect=lambda: clock[0]):
            self.assertEqual(stand.say_to("Start", "shift-1"), "opening")
        self.assertEqual(len(stand.child.written), 1)
        self.assertEqual(store.duty()["state"], "asked")  # No sign of work yet.

    def test_full_role_first_turn_stops_at_the_start_deadline(self):
        clock = [1000.0]
        stand = self.make_stand_in(self.seated_codex(state="asked", began=None), clock=clock)
        stand.limit = clock[0]+3
        with patch.object(time, "monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(TimeoutError):
                stand.say_to("Start", "shift-1")
        self.assertEqual(clock[0], stand.limit)
        self.assertEqual(len(stand.child.written), 1)

    def test_full_role_expired_start_sends_nothing(self):
        clock = [1000.0]
        stand = self.make_stand_in(self.seated_codex(state="asked", began=None), clock=clock)
        stand.limit = clock[0]-1
        with patch.object(time, "monotonic", side_effect=lambda: clock[0]), self.assertRaises(TimeoutError):
            stand.say_to("Start", "shift-1")
        self.assertEqual(stand.child.written, [])

    def test_full_role_stop_interrupts_a_slow_first_turn(self):
        clock = [1000.0]
        stand = self.make_stand_in(self.seated_codex(state="asked", began=None), clock=clock)
        stand.limit = clock[0]+30
        stand.child = FakeChild(on_write=lambda _: setattr(stand, "stopping", True))
        with patch.object(time, "monotonic", side_effect=lambda: clock[0]), self.assertRaises(OSError):
            stand.say_to("Start", "shift-1")
        self.assertLessEqual(clock[0], 1001)
        self.assertEqual(stand.store.duty()["state"], "asked")

    def test_silent_start_returns_duty(self):
        stand = self.make_stand_in(self.seated_codex(state="asked", began=None))
        stand.limit = time.monotonic()-1
        with patch.object(Desk, "step"), self.assertRaises(shifts.Relieved):
            stand.step(0)
        self.assertEqual(stand.store.take()["holder"], "claude")

    def test_unconfirmed_message_after_refusal_stop_and_crash(self):
        stand = self.make_stand_in(self.seated_codex())
        number = stand.log.add("owner", "Check files")
        with patch.object(stand, "call", side_effect=stand_in.Refused("busy")):
            stand.send(stand.log.claim())
        self.assertFalse(stand.busy)
        for stop in (False, True):
            item = stand.log.claim()
            self.assertEqual((item["id"], bool(item["again"])), (number, stop))
            with patch.object(stand, "call", return_value={"turn": {"id": "one"}}):
                stand.send(item)
            stand.halted = stop
            stand.completed({"id": "one", "status": "interrupted"})
        self.assertIsNone(self.make_stand_in(stand.store).log.claim())

    def test_only_the_acting_model_is_offered(self):
        store = self.seated_codex()
        log = seat.Log(store)
        self.assertEqual(seat.choices(seat.engine(log)), {"codex": {"label": "codex", "levels": []}})
        store.note(model="example", effort="high")
        self.assertEqual(seat.choices(seat.engine(log)), {"example": {"label": "example", "levels": ["high"]}})

    def test_a_failed_start_returns_the_reason_once(self):
        store = self.seated_codex(state="asked", began=None)
        stand = self.make_stand_in(store)
        with self.assertRaises(shifts.Relieved):
            stand.give_back("No space")
        row = store.take()
        self.assertEqual((row["holder"], row["why"]), ("claude", "No space"))
        notes = seat.Log(store).rows("m.author='hub'", (), "ASC", 2)
        self.assertEqual([r["text"] for r in notes], [stand_in.FAILED.format("No space")])

    def test_question_and_result_keep_the_same_host_task_without_extra_cards(self):
        from hub import todos
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        task = todos.add(store,"fixture",["Measure a private sample."],message=0)[0]["id"]
        question = dict(question="Which sample should we use?", options=["First","Second"],tasks=[task])
        result = dict(title="Sample measured",summary="The numbers match.",tasks=[task])
        with patch.object(stand_in,"load_config",return_value={"owners":["owner"],"project_root":str(self.folder)}):
            self.assertTrue(stand.tool("ask_owner",question)["success"])
            self.assertIn("Entered as number 1.",stand.tool("ask_owner",question)["contentItems"][0]["text"])  # The same card.
            todos.change(store,"fixture","wait",[task])
            self.assertTrue(stand.tool("report_to_owner",result)["success"])
            self.assertFalse(stand.tool("report_to_owner",result)["success"])
            told = dict(title="Understood",summary="Nothing is rendering.")
            for more in ({},{"links":"chat/host"},{"pictures":[1]}):
                answer = stand.tool("report_to_owner",{**told,**more})
                self.assertFalse(answer["success"])
                self.assertIn("belongs in the chat",answer["contentItems"][0]["text"])
            self.assertTrue(stand.tool("report_to_owner",{**told,"links":["Page=https://a.example"]})["success"])
            for bad in (["T99999"],["../private"],[task,task],task,[True],None):
                self.assertFalse(stand.tool("ask_owner",dict(question,tasks=bad))["success"])
            stand.target = "trial"
            self.assertFalse(stand.tool("ask_owner",dict(question,question="Another sample?"))["success"])
        with store.db() as db:
            row, = db.execute("SELECT tasks,decided FROM asks").fetchall()
            self.assertIsNone(row["decided"])
            report = db.execute("SELECT tasks,link FROM reports ORDER BY id").fetchone()
            self.assertEqual(json.loads(row["tasks"])[0]["id"],task)
            self.assertEqual(row["tasks"],report["tasks"])
            self.assertEqual(report["link"],"task/host/"+task)
        for enabled in (True,False):
            for spec in stand_in.tools("English", task_links=enabled):
                self.assertEqual("tasks" in spec["inputSchema"]["properties"],enabled)

    def test_decision_kind_is_optional_for_codex(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        schema = stand_in.tools("English")[0]["inputSchema"]
        self.assertIn("kind", schema["properties"])
        self.assertNotIn("kind", schema["required"])
        with patch.object(stand_in, "load_config", return_value={"project_root": str(self.folder)}):
            old = stand.tool("ask_owner", {"question": "Which cover?"})
            self.assertTrue(old["success"])
            self.assertIn("decide it yourself", old["contentItems"][0]["text"])
            self.assertTrue(stand.tool("ask_owner", {"question": "Release it?", "kind": "public"})["success"])
        with store.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT kind,public,decided FROM asks ORDER BY id")],
                             [("", 0, None), ("public", 1, None)])

    def test_native_question_that_is_open_already_keeps_one_card(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        facts = {"questions": [{"id": "one", "question": "Which cover?"}, {"id": "two", "question": "Which color?"}]}
        with patch.object(stand_in, "load_config", return_value={"project_root": str(self.folder)}), patch.object(stand, "post") as post:
            self.assertTrue(stand.tool("ask_owner", {"question": "Which cover?", "kind": "choice"})["success"])
            stand.request(10, "item/tool/requestUserInput", facts)
            answers = post.call_args.kwargs["result"]["answers"]
            for name in ("one", "two"):
                self.assertIn("in the owner's list", answers[name]["answers"][0])
        with store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM asks WHERE decided IS NULL").fetchone()[0], 2)

    def test_questions_keep_their_choices_and_report_a_failed_save(self):
        stand = self.make_stand_in(self.seated_codex())
        facts = {"questions": [{"id": "one", "question": "Which page?", "options": ["Home", "News"]}]}
        with patch.object(stand, "post") as post, patch.object(stand, "tool") as tool:
            for saved in (True, False):
                tool.return_value = {"success": saved}
                stand.request(10, "item/tool/requestUserInput", facts)
                tool.assert_called_with("ask_owner", {"question": "Which page?", "options": ["Home", "News"]})
                answer = post.call_args.kwargs["result"]["answers"]["one"]["answers"][0]
                self.assertEqual("in the owner's list" in answer, saved)

    def test_foreign_turn_and_late_receipt_leave_this_message_waiting(self):
        stand = self.make_stand_in(self.seated_codex())
        number = stand.log.add("owner", "Check the page")
        stand.log.claim()
        cid = f"message-{number}"
        stand.waiting[cid], stand.into[cid] = number, "current"
        event = {"method": "item/completed", "params": {"threadId": "other", "item": {"type": "userMessage", "clientId": cid}}}
        stand.handle(event)
        stand.completed({"id": "previous", "status": "completed"})
        self.assertEqual(stand.log.handed(), [number])
        self.assertEqual(stand.waiting, {cid: number})
        event["params"]["threadId"] = stand.thread
        stand.handle(event)
        self.assertEqual(stand.log.reached()[number]["step"], "seen")
        self.assertEqual((stand.waiting, stand.into), ({}, {}))

    def test_return_keeps_a_receipt_delayed_by_a_busy_database(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Check files")
        self.assertEqual(stand.log.claim()["id"], number)
        store.note(state="ending")
        with patch.object(stand.log, "settle", return_value=False):
            stand.log.arrived(number)
        stand.say("Checked", True)
        stand.briefed = True
        with self.assertRaises(shifts.Relieved):
            stand.finish()
        store.take()
        self.assertFalse(stand.log.open())
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "")

    def test_restart_after_stop_before_receipt_keeps_work_closed(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Stop this task")
        self.assertEqual(stand.log.claim()["id"], number)
        store.note(state="ending")
        with patch.object(stand.log, "settle", return_value=False):
            stand.log.arrived(number)
        stand.say("Checking", False)
        stand.tell(stand_in.STOPPED, author="hub")
        turns = [{"status": "interrupted", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "commentary", "text": "Checking"}]}]
        self.make_stand_in(store).begin({}, turns)
        self.assertFalse(stand.log.open())
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "")

    def test_restart_after_answer_before_receipt_keeps_work_closed(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Check files")
        self.assertEqual(stand.log.claim()["id"], number)
        store.note(state="ending")
        with patch.object(stand.log, "settle", return_value=False):
            stand.log.arrived(number)
        stand.say("Checked", True)
        turns = [{"status": "completed", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "final_answer", "text": "Checked"}]}]
        self.make_stand_in(store).begin({}, turns)
        self.assertFalse(stand.log.open())
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "")

    def test_restart_after_steer_crossed_previous_answer_keeps_progress_open(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Review next")
        self.assertEqual(stand.log.claim()["id"], number)
        store.note(state="ending")
        # The old turn finished while turn/steer was in flight. A new turn took the order.
        stand.say("Previous done", True)
        stand.say("Reading", False)
        turns = [{"status": "interrupted", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "commentary", "text": "Reading"}]}]
        self.make_stand_in(store).begin({}, turns)
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Review next")

    def test_answer_and_return_brief_can_have_the_same_words(self):
        store = self.seated_codex(state="ending")
        stand = self.make_stand_in(store)
        stand.log.arrived(stand.log.add("owner", "Check tests"))
        stand.say("All passed", True)
        stand.final = ""
        stand.heed("All passed")
        stand.completed({"status": "completed"})
        with self.assertRaises(shifts.Relieved):
            stand.give_back(brief=stand.final)
        self.assertNotIn("These messages were taken and not answered", handover.returning(store, "host", store.take()))

    def test_progress_is_not_a_return_brief_even_after_restart(self):
        for status in ("completed", "interrupted", "failed"):
            with self.subTest(status=status):
                store = self.seated_codex(status+".db", state="ending")
                stand = self.make_stand_in(store)
                stand.final = ""
                stand.active = "brief"
                stand.handle({"method": "item/completed", "params": {"item": {
                    "type": "agentMessage", "phase": "commentary", "text": "Reading the log"}}})
                stand.completed({"id": "brief", "status": status})
                restarted = self.make_stand_in(store)
                restarted.begin({}, [])
                self.assertFalse(restarted.final)
                self.assertFalse(stand.final)
                self.assertEqual(stand.log.rows("m.text='Reading the log'", (), "ASC", 1)[0]["final"], 0)

    def test_saved_brief_survives_restart_without_answering_the_owner(self):
        store = self.seated_codex(state="ending")
        stand = self.make_stand_in(store)
        stand.log.arrived(stand.log.add("owner", "Finish the review"))
        stand.final = ""
        stand.heed("Tests pending")
        stand.completed({"status": "completed"})
        # The seat dies between posting the brief and changing duty.
        restarted = self.make_stand_in(store)
        restarted.begin({}, [])
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Finish the review")
        self.assertEqual(restarted.final, "Tests pending")
        with self.assertRaises(shifts.Relieved):
            restarted.finish()
        self.assertFalse(restarted.child.written)
        self.assertEqual(store.take()["brief"], "Tests pending")

    def test_restart_after_quota_failure_shows_failure_once(self):
        store = self.seated_codex(state="ending")
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Check files")
        stand.log.arrived(number)
        stand.say("Checking", False)
        turns = [{"status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}, "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "commentary", "text": "Checking"}]}]
        for _ in range(2):
            self.make_stand_in(store).begin({}, turns)
        rows = stand.log.rows("m.author='codex'", (), "ASC", 5)
        self.assertEqual(sum(hook.LIMIT_REACHED in row["text"] for row in rows), 1)
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Check files")

    def test_all_short_voice_orders_in_one_turn_reach_the_next_controller(self):
        log = self.make_stand_in(self.seated_codex()).log
        orders = [f"Review part {n}" for n in range(12)]
        for text in orders:
            log.arrived(log.add("owner", text))
        self.assertEqual(handover.unanswered(log, time.time()+1).splitlines()[::2], ["> "+s for s in orders])

    def test_restarted_stand_in_warns_of_possible_redelivery(self):
        desk = self.make_stand_in(self.seated_codex())
        with patch.object(desk, "say_to", return_value="turn") as send:
            desk.send({"id": 5, "text": "Once", "again": True, "files": []})
        send.assert_called_once_with("Once"+seat.AGAIN, "message-5", [])

    def test_user_echo_is_not_proof_the_stand_in_began_work(self):
        desk = self.make_stand_in(self.seated_codex(state="asked", began=None))
        desk.limit = 200
        desk.handle({"method": "item/started", "params": {"item": {"type": "userMessage"}}})
        self.assertFalse(desk.begun)
        self.assertFalse(desk.claimable())

    def test_only_the_confirmed_message_leaves_the_queue(self):
        desk = self.make_stand_in(self.seated_codex())
        first, second = (desk.log.add("owner", text) for text in ("First", "Second"))
        desk.waiting = {"one": first, "two": second}
        desk.into = {"one": "turn", "two": "turn"}
        desk.handle({"method": "item/completed", "params": {"item": {"type": "userMessage", "clientId": "one"}}})
        self.assertEqual(desk.log.waiting(), second)
        self.assertEqual((desk.waiting, desk.into), ({"two": second}, {"two": "turn"}))

    def test_restart_skips_bad_receipt_ids_without_losing_the_next_answer(self):
        self.assertEqual(stand_in.newest_message([{"clientId": f"message-{2**63-1}"}]), 2**63-1)
        for index, bad in enumerate(({}, [], "message-²", "message-"+"9"*5000, f"message-{2**63}")):
            with self.subTest(index=index):
                store = self.seated_codex(f"receipt-{index}.sqlite3")
                stand = self.make_stand_in(store)
                number = stand.log.add("owner", "Check files")
                stand.log.claim()
                stand.tell(stand_in.STOPPED, author="hub")
                stand.begin({}, [{"status": "interrupted", "items": [
                    {"type": "userMessage", "clientId": f"shift-{store.number}"},
                    {"type": "userMessage", "clientId": bad},
                    {"type": "userMessage", "clientId": f"message-{number}"},
                    {"type": "agentMessage", "text": "Checked"}]}])
                self.assertFalse(stand.log.open())
                self.assertEqual(len(stand.log.rows("m.text='Checked'", (), "ASC", 2)), 1)
                self.assertEqual(stand.child.written, [])

    def test_restart_records_receipt_before_recovered_answer(self):
        store = self.seated_codex()
        log = seat.Log(store)
        number = log.add("owner", "Check files")
        self.assertEqual(log.claim()["id"], number)
        turns = [{"status": "completed", "items": [
            {"type": "userMessage", "clientId": f"shift-{store.number}"},
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "text": "Checked"}]}]
        start = int(time.time())+1
        with patch.object(time, "time", side_effect=iter(range(start, start+100))):
            self.make_stand_in(store).begin({}, turns)
            self.make_stand_in(store).begin({}, turns)
        self.assertFalse(log.open())
        self.assertEqual(len(log.rows("m.text='Checked'", (), "ASC", 2)), 1)
        self.assertEqual(handover.unanswered(log, start+100), "")

    def test_restart_matches_old_public_cut(self):
        store = self.seated_codex()
        stand = self.make_stand_in(store)
        text = "x"*(hook.LIMIT+1)
        old = text[:hook.LIMIT-20]+"\n(cut here, the text was too long)"
        number = stand.log.add("owner", "Review")
        stand.log.arrived(number)
        stand.say("Progress", False)
        with store.db(True) as db:
            db.execute("UPDATE seat_messages SET text=? WHERE ref=?", (old, stand.shown))
        turn = {"status": "completed", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "final_answer", "text": text}]}
        stand.recover([turn])
        rows = stand.log.rows("m.role='agent'", (), "ASC", 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], old)
        self.assertTrue(rows[0]["final"])

    def test_restart_finishes_an_answer_already_shown_before_exit(self):
        store = self.seated_codex(state="ending")
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Check files")
        stand.log.arrived(number)
        stand.say("Checked", False)
        turns = [{"status": "completed", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "final_answer", "text": "Checked"}]}]
        for _ in range(2):
            self.make_stand_in(store).begin({}, turns)
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "")
        self.assertEqual([r["final"] for r in stand.log.rows("m.text='Checked'", (), "ASC", 2)], [1])

    def test_restart_recovers_a_final_that_repeats_earlier_progress(self):
        store = self.seated_codex(state="ending")
        stand = self.make_stand_in(store)
        number = stand.log.add("owner", "Check both files")
        stand.log.arrived(number)
        items = [{"type": "userMessage", "clientId": f"message-{number}"}]
        for text in ("Both match", "Checking again"):
            stand.say(text, False)
            items.append({"type": "agentMessage", "phase": "commentary", "text": text})
        items.append({"type": "agentMessage", "phase": "final_answer", "text": "Both match"})
        for _ in range(2):
            self.make_stand_in(store).begin({}, [{"status": "interrupted", "items": items}])
        rows = stand.log.rows("m.role='agent'", (), "ASC", 10)
        self.assertEqual([(r["text"], r["final"]) for r in rows],
                         [("Both match", 0), ("Checking again", 0), ("Both match", 1)])
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "")

    def test_restart_does_not_finish_progress_from_an_interrupted_turn(self):
        stand = self.make_stand_in(self.seated_codex(state="ending"))
        number = stand.log.add("owner", "Check files")
        stand.log.arrived(number)
        stand.begin({}, [{"status": "interrupted", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "commentary", "text": "Checking"}]},
            {"status": "completed", "items": []}])
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Check files")

    def test_recovery_keeps_next_interrupted_request_open(self):
        store = self.seated_codex(state="ending")
        log = seat.Log(store)
        turns = []
        for text, status in (("First", "completed"), ("Second", "interrupted")):
            number = log.add("owner", text)
            self.assertEqual(log.claim()["id"], number)
            turns.append({"status": status, "items": [{"type": "userMessage", "clientId": f"message-{number}"}]})
        turns[0]["items"].append({"type": "agentMessage", "text": "First done"})
        self.make_stand_in(store).begin({}, turns)
        self.assertEqual(handover.unanswered(log, time.time()+1), "> Second")

    def test_recovered_commentary_after_stop_cannot_close_a_new_request(self):
        stand = self.make_stand_in(self.seated_codex(state="ending"))
        number = stand.log.add("owner", "First")
        stand.log.arrived(number)
        stand.tell(stand_in.STOPPED, author="hub")
        stand.log.arrived(stand.log.add("owner", "Next"))
        stand.begin({}, [{"status": "interrupted", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"},
            {"type": "agentMessage", "phase": "commentary", "text": "Checking"}]}])
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Next")
        self.assertEqual(stand.log.rows("m.text='Checking'", (), "ASC", 1)[0]["final"], 0)

    def test_stop_before_first_word_survives_handover(self):
        stand = self.make_stand_in(self.seated_codex())
        stand.log.arrived(stand.log.add("owner", "Stop this task"))
        stand.active, stand.halted = "t", True
        stand.completed({"id": "t", "status": "interrupted"})
        stand.log.arrived(stand.log.add("owner", "Next task"))
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Next task")

    def test_completed_commentary_is_not_an_answer(self):
        stand = self.make_stand_in(self.seated_codex())
        stand.log.arrived(stand.log.add("owner", "Check files"))
        stand.active = "t"
        stand.handle({"method": "item/completed", "params": {"item": {
            "type": "agentMessage", "phase": "commentary", "text": "Checking"}}})
        stand.completed({"id": "t", "status": "completed"})
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Check files")
        self.assertEqual(stand.log.rows("m.text='Checking'", (), "ASC", 1)[0]["final"], 0)

    def test_interrupted_commentary_is_not_an_answer(self):
        stand = self.make_stand_in(self.seated_codex(state="ending"))
        stand.log.arrived(stand.log.add("owner", "Check files"))
        stand.active = "t"
        stand.handle({"method": "item/completed", "params": {"item": {
            "type": "agentMessage", "phase": "commentary", "text": "Checking"}}})
        stand.completed({"id": "t", "status": "interrupted"})
        self.assertEqual(handover.unanswered(stand.log, time.time()+1), "> Check files")
        self.assertEqual(stand.log.rows("m.text='Checking'", (), "ASC", 1)[0]["final"], 0)

    def test_progress_and_hub_notes_do_not_settle_owner_work(self):
        log = seat.Log(fresh_store(self.folder/"chat.sqlite3"))
        with log.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(role,text,at,final,delivered,author) VALUES(?,?,?,?,?,?)",
                           [("owner", "Check files", 10, 1, 10, None), ("agent", "Reading", 11, 0, None, "claude"),
                            ("owner", "Reminder", 12, 1, 12, "hub")])
        self.assertEqual(handover.unanswered(log, 20), "> Check files")

    def test_opening_distinguishes_stopped_helpers_from_independent_workers(self):
        store = fresh_store(self.folder/"helpers.sqlite3")
        with store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES(?,?,'worker',?,10,25)",
                           [("host", "one", "Files"), ("other", "two", "Private")])
        place = {"files": self.folder, "home": self.folder, "base": "-", "widened": False}
        with patch.object(handover, "brief", return_value="One question is open."):
            note = handover.opening(store, "host", {"id": 1, "at": 20}, place)
        self.assertIn("1 helper still at work: Files. They stopped too", note)
        self.assertNotIn("Private", note)
        self.assertIn("One question is open.", note)

    def test_return_names_only_helpers_of_this_chat(self):
        store = fresh_store(self.folder/"chat.sqlite3")
        with store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES(?,?,'worker',?,10,25)",
                           [("host", "one", "Files"), ("other", "two", "Private")])
        text = handover.stopped(store, "host", {"at": 20}, 30)
        self.assertIn("Files (one)", text)
        self.assertNotIn("Private", text)

    def test_idle_controller_does_not_consume_reminders_or_write_claude_json(self):
        store = self.seated_codex()
        with store.db(True) as db:
            db.execute("INSERT INTO brief_reminders VALUES('host',900,'[HUB] Renew brief',NULL)")
            db.execute("INSERT INTO wait_reminders VALUES('host',900,'[HUB] Unclear task',NULL)")
        desk = self.make_stand_in(store)
        desk.remind()
        self.assertEqual(desk.child.written, [])
        with store.db() as db:
            self.assertIsNone(db.execute("SELECT sent FROM brief_reminders WHERE space='host'").fetchone()["sent"])
            self.assertIsNone(db.execute("SELECT sent FROM wait_reminders WHERE space='host'").fetchone()["sent"])

    def test_a_shortened_context_brings_the_duty_back_once_in_the_running_turn(self):
        from hub import briefs
        store = self.seated_codex()
        d = self.make_stand_in(store)
        item = {"id": "c", "type": "contextCompaction"}
        with patch.object(briefs, "reminder", return_value="[HUB] Duty and tasks"), patch.object(d, "call") as call:
            d.active, d.turn, d.busy = "a", True, True
            for method in ("item/started", "item/completed"):
                d.handle({"method": method, "params": {"threadId": "thr-1", "turnId": "a", "item": item}})
            call.side_effect = stand_in.Refused("turn ended")
            d.remind()
            call.side_effect = None
            d.active = None
            d.remind()  # No turn, no reminder.
            self.assertEqual(call.call_count, 1)
            d.active = "b"
            d.remind()
            d.remind()
            self.assertEqual(call.call_count, 2)
            self.assertEqual((call.call_args.args[0], call.call_args.kwargs["input"]), ("turn/steer", [{"type": "text", "text": "[HUB] Duty and tasks"}]))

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
        plain = fresh_store(self.folder/"claude.sqlite3")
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

        # A refusal without a turn end must not start a second turn.
        store3 = self.seated_codex("refused.sqlite3")
        desk3 = self.make_stand_in(store3, clock=clock)
        desk3.active, desk3.busy, desk3.turn = "t1", True, True
        desk3.child = FakeChild(on_write=lambda m: desk3.events.put((desk3.child, {"id": m["id"], "error": {"code": -1, "message": "no"}})))
        mid3 = desk3.log.add("owner", "Refused message")
        desk3.step(0)
        desk3.step(0)
        self.assertEqual([m["method"] for m in desk3.child.written], ["turn/steer"])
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

        plain = fresh_store(self.folder/"claude_bad.sqlite3")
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
        store = fresh_store(self.folder/"handover_clean.sqlite3")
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
        store2 = fresh_store(self.folder/"handover_unanswered.sqlite3")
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
        store3 = fresh_store(self.folder/"handover_never_began.sqlite3")
        with store3.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,handed,delivered) VALUES('host','owner','Fix the parser',100,1,100,101)")
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host','h1','worker','Old helper',150,250)")
            shifts.begin(db, "host", "codex", "owner", "me", now=200.0)
            s2 = shifts.begin(db, "host", "claude", "Selected controller did not start", "hub", now=300.0)
            row2 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s2,)).fetchone())
        prompt3 = handover.returning(store3, "host", row2)
        self.assertIn("You were stopped before you finished with these messages:", prompt3)
        self.assertIn("> Fix the parser", prompt3)
        self.assertIn("Old helper (h1)", prompt3)

    def test_handover_prompts_exclude_or_mark_stopped_messages(self):
        store = fresh_store(self.folder/"handover_stopped.sqlite3")
        with store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,handed,delivered) VALUES('host','owner','Keep going',100,1,100,101)")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,stopped) VALUES('host','owner','Cancelled before shift',110,1,111)")
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','Still waiting',120,1)")
            s1 = shifts.begin(db, "host", "codex", "owner", "me", now=200.0)
            row1 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s1,)).fetchone())
        place = {"files": self.folder, "home": self.folder, "base": "-", "widened": False}
        opened = handover.opening(store, "host", row1, place)
        self.assertNotIn("Cancelled before shift", opened)
        self.assertIn("> Keep going", opened)
        self.assertIn("Take care of them first", opened)
        self.assertIn("no commit so far", opened)
        self.assertIn("There is no AGENTS.md or CLAUDE.md", opened)
        (self.folder/"AGENTS.md").touch()
        (self.folder/"docs").mkdir()
        (self.folder/"docs/open-work.md").touch()
        with patch.object(handover, "NOTES", {"host": ("docs/open-work.md", "docs/progress.md")}):  # A public copy names none.
            rules = handover.rules("host", place)
        self.assertIn(str(self.folder/"AGENTS.md"), rules)
        self.assertNotIn("CLAUDE.md", rules)
        self.assertIn("docs/open-work.md", rules)
        self.assertNotIn("docs/progress.md", rules)
        self.assertIn(", not delivered yet: it will be sent to you by itself:\n> Still waiting", opened)

        with store.db(True) as db:
            db.execute("UPDATE shifts SET state='on',began=210.0,told=210.0 WHERE id=?", (s1,))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,stopped) VALUES('host','owner','Stopped on Codex',250,1,251)")
            s2 = shifts.begin(db, "host", "claude", "owner", "me", now=300.0, brief="All clear.")
            row2 = dict(db.execute("SELECT * FROM shifts WHERE id=?", (s2,)).fetchone())
        returned = handover.returning(store, "host", row2)
        self.assertIn(", stopped by the owner before delivery:\n> Stopped on Codex", returned)
        self.assertNotIn("will be sent to you by itself:\n> Stopped on Codex", returned)

    def test_step_does_not_drop_201st_queued_event(self):
        # Claude: 201 queued events leave #201 in the queue for the next pass instead of dropping it.
        plain = fresh_store(self.folder/"burst_claude.sqlite3")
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

    def test_sigterm_during_startup_or_drain_preserves_shift(self):
        # Stopping already set before start() leaves the asked shift untouched without burning tries.
        store = self.seated_codex("sigterm_before.sqlite3", state="asked", began=None)
        desk = StandIn("host", store)
        desk.stopping = True
        with patch.object(stand_in, "prepare", side_effect=AssertionError("should not prepare")):
            desk.start()
        with Store(store.path).db() as db:
            rows = db.execute("SELECT holder,state,tries FROM shifts ORDER BY id").fetchall()
            self.assertEqual([(r["holder"], r["state"], r["tries"]) for r in rows], [("codex", "asked", 0)])
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages").fetchone()[0], 0)

        # SIGTERM during prepare() on an asked shift must neither cancel takeover nor burn tries.
        store2 = self.seated_codex("sigterm_asked.sqlite3", state="asked", began=None)
        desk2 = StandIn("host", store2)

        def killed_prepare(*_):
            desk2.stopping = True
            raise stand_in.Refused("the project could not be opened")

        with patch.object(stand_in, "prepare", side_effect=killed_prepare):
            desk2.start()
        with Store(store2.path).db() as db:
            rows2 = db.execute("SELECT holder,state,tries FROM shifts ORDER BY id").fetchall()
            self.assertEqual([(r["holder"], r["state"], r["tries"]) for r in rows2], [("codex", "asked", 0)])
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE role='agent'").fetchone()[0], 0)

        # SIGTERM returning early at tries == TRIES - 1 rolls tries back so the next start can still run.
        store2.note(tries=stand_in.TRIES-1)
        desk2b = StandIn("host", store2)

        def stopped_prepare(*_):
            desk2b.stopping = True
            return {"files": self.folder/"files", "tmp": self.folder/"tmp"}

        with patch.object(stand_in, "prepare", side_effect=stopped_prepare), \
             patch.object(desk2b, "proof", side_effect=AssertionError("should stop before proof")):
            desk2b.start()
        self.assertEqual(store2.duty()["tries"], stand_in.TRIES-1)

        # SIGTERM during startup RPC on an ending shift must preserve ending so the next start still collects the brief.
        store3 = self.seated_codex("sigterm_ending.sqlite3", state="ending", began=900.0)
        desk3 = StandIn("host", store3, spawn=lambda *a, **kw: FakeChild())
        place = {"files": self.folder/"files", "tmp": self.folder/"tmp"}

        def killed_rpc(*a, **kw):
            desk3.stopping = True
            raise ConnectionError("session ended")

        with patch.object(stand_in, "current_role"), patch.object(stand_in, "prepare", return_value=place), \
             patch.object(desk3, "command", return_value=[*stand_in.TIED, "codex", "app-server"]), \
             patch.object(desk3, "proof"), patch.object(desk3, "call", side_effect=killed_rpc):
            desk3.start()
        with Store(store3.path).db() as db:
            rows3 = db.execute("SELECT holder,state,brief FROM shifts ORDER BY id").fetchall()
            self.assertEqual([(r["holder"], r["state"], r["brief"]) for r in rows3], [("codex", "ending", None)])

        # Draining a failed turn/completed on shutdown while self.limit is set must not abort the asked shift.
        store4 = self.seated_codex("sigterm_drain.sqlite3", state="asked", began=None)
        store4.note(thread="thr-1")
        desk4 = self.make_stand_in(store4)
        desk4.active, desk4.busy, desk4.turn, desk4.limit, desk4.stopping = "t-open", True, True, 1060.0, True
        desk4.later = [{"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {
            "id": "t-open", "status": "failed", "error": {"codexErrorInfo": "serverOverloaded"}}}}]
        desk4.events.put((desk4.child, None))
        desk4.drain()
        with Store(store4.path).db() as db:
            rows4 = db.execute("SELECT holder,state FROM shifts ORDER BY id").fetchall()
            self.assertEqual([(r["holder"], r["state"]) for r in rows4], [("codex", "asked")])
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE role='agent'").fetchone()[0], 0)

        # Restarting after that SIGTERM drain recovers without calling give_back() and sends CONTINUE instead.
        opening = f"shift-{store4.duty()['id']}"
        failed_turn = {"id": "t-open", "status": "failed", "error": {"codexErrorInfo": "serverOverloaded"},
                       "items": [{"type": "userMessage", "clientId": opening}]}
        desk5 = self.make_stand_in(store4)
        desk5.limit = time.monotonic()+60
        desk5.child = FakeChild(on_write=lambda m: desk5.events.put((desk5.child, {"id": m["id"], "result": {"turn": {"id": "t-retry"}}})))
        desk5.begin({}, [failed_turn])
        self.assertEqual([m["method"] for m in desk5.child.written], ["turn/start"])
        self.assertEqual(desk5.child.written[0]["params"]["input"][0]["text"], stand_in.CONTINUE)
        with Store(store4.path).db() as db:
            rows5 = db.execute("SELECT holder,state FROM shifts ORDER BY id").fetchall()
            self.assertEqual([(r["holder"], r["state"]) for r in rows5], [("codex", "asked")])
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE role='agent'").fetchone()[0], 0)

    def test_busy_sqlite_during_handover_keeps_brief_and_does_not_repeat_last(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Busy SQLite in listen()'s duty check does not abort listen() or interrupt the brief turn.
        store = self.seated_codex("busy_listen.sqlite3", state="ending", began=900.0)
        stand = self.make_stand_in(store, clock=clock)

        def reply_brief(desk, text):
            def on_write(msg):
                if msg["method"] == "turn/start":
                    desk.events.put((desk.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                    desk.events.put((desk.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": text}}}))
                    desk.events.put((desk.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))
            return on_write

        def locked_error():
            path = self.folder/"locked.sqlite3"
            a = sqlite3.connect(path, isolation_level=None)
            b = sqlite3.connect(path, timeout=0, isolation_level=None)
            try:
                a.execute("CREATE TABLE IF NOT EXISTS t(x)")
                a.execute("BEGIN IMMEDIATE")
                b.execute("BEGIN IMMEDIATE")
                raise AssertionError("expected SQLITE_BUSY")
            except sqlite3.OperationalError as exc:
                return exc
            finally:
                b.close()
                a.close()

        stand.child = FakeChild(on_write=lambda m: stand.events.put((stand.child, {"id": m["id"], "result": {"turn": {"id": "t-brief"}}})))
        real_duty = store.duty
        calls = 0

        def flaky_duty():
            nonlocal calls
            calls += 1
            if calls == 3:
                raise locked_error()
            if calls == 4:
                stand.events.put((stand.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Brief from Codex."}}}))
                stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))
                raise locked_error()
            return real_duty()

        with contextlib.redirect_stderr(io.StringIO()), patch.object(store, "duty", side_effect=flaky_duty), \
             self.assertRaises(shifts.Relieved):
            stand.step(0)
        self.assertEqual(calls, 4)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/start"])
        with Store(store.path).db() as db:
            row = shifts.current(db, "host")
            self.assertEqual((row["holder"], row["brief"]), ("claude", "Brief from Codex."))

        # Real 10 s SQLITE_BUSY during listen(10) on an active turn still drains turn/completed and sends LAST.
        clock[0] = 1000.0
        store4 = self.seated_codex("busy_interrupt_events.sqlite3", state="ending", began=900.0)
        stand4 = self.make_stand_in(store4, clock=clock)
        stand4.active, stand4.busy, stand4.turn = "t1", True, True

        def reply_interrupt_then_brief(msg):
            if msg["method"] == "turn/interrupt":
                stand4.events.put((stand4.child, {"id": msg["id"], "result": {}}))
            elif msg["method"] == "turn/start":
                stand4.events.put((stand4.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand4.events.put((stand4.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Brief after 10s lock."}}}))
                stand4.events.put((stand4.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))

        stand4.child = FakeChild(on_write=reply_interrupt_then_brief)
        real_duty4, calls4 = store4.duty, 0

        def slow_busy_duty4():
            nonlocal calls4
            calls4 += 1
            if calls4 == 3:
                clock[0] += store4.patience
                stand4.events.put((stand4.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Finished t1."}}}))
                stand4.events.put((stand4.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "interrupted"}}}))
                raise locked_error()
            return real_duty4()

        with contextlib.redirect_stderr(io.StringIO()), patch.object(store4, "duty", side_effect=slow_busy_duty4), \
             self.assertRaises(shifts.Relieved):
            stand4.step(0)
        self.assertEqual(calls4, 3)
        self.assertEqual([m["method"] for m in stand4.child.written], ["turn/interrupt", "turn/start"])
        with Store(store4.path).db() as db:
            row4 = shifts.current(db, "host")
            self.assertEqual((row4["holder"], row4["brief"]), ("claude", "Brief after 10s lock."))
            saved4 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
            self.assertIn("Finished t1.", saved4)

        # Buffered events in self.later from turn/interrupt are drained before store.duty() can exhaust listen(10).
        clock[0] = 1000.0
        store5 = self.seated_codex("busy_interrupt_later.sqlite3", state="ending", began=900.0)
        stand5 = self.make_stand_in(store5, clock=clock)
        stand5.active, stand5.busy, stand5.turn = "t1", True, True

        def reply_later_then_brief(msg):
            if msg["method"] == "turn/interrupt":
                stand5.events.put((stand5.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Buffered t1."}}}))
                stand5.events.put((stand5.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "interrupted"}}}))
                stand5.events.put((stand5.child, {"id": msg["id"], "result": {}}))
            elif msg["method"] == "turn/start":
                stand5.events.put((stand5.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand5.events.put((stand5.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Brief from later."}}}))
                stand5.events.put((stand5.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))

        stand5.child = FakeChild(on_write=reply_later_then_brief)
        real_duty5, calls5 = store5.duty, 0

        def slow_busy_duty5():
            nonlocal calls5
            calls5 += 1
            if calls5 >= 3:
                clock[0] += store5.patience
                raise locked_error()
            return real_duty5()

        with contextlib.redirect_stderr(io.StringIO()), patch.object(store5, "duty", side_effect=slow_busy_duty5), \
             self.assertRaises(shifts.Relieved):
            stand5.step(0)
        self.assertEqual([m["method"] for m in stand5.child.written], ["turn/interrupt", "turn/start"])
        with Store(store5.path).db() as db:
            row5 = shifts.current(db, "host")
            self.assertEqual((row5["holder"], row5["brief"]), ("claude", "Brief from later."))
            saved5 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex' AND final=1")]
            self.assertIn("Buffered t1.", saved5)

        # Busy or full SQLite in give_back() keeps the finished brief and does not send LAST again on retry.
        store2 = self.seated_codex("busy_giveback.sqlite3", state="ending", began=900.0)
        stand2 = self.make_stand_in(store2, clock=clock)
        stand2.child = FakeChild(on_write=reply_brief(stand2, "Completed brief."))
        real_begin = shifts.begin
        attempts = 0

        def flaky_begin(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise locked_error()
            return real_begin(*args, **kwargs)

        with patch.object(shifts, "begin", side_effect=flaky_begin):
            with self.assertRaises(sqlite3.OperationalError):
                stand2.step(0)
            with self.assertRaises(shifts.Relieved):
                stand2.step(0)
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/start"])
        with Store(store2.path).db() as db:
            row2 = shifts.current(db, "host")
            self.assertEqual((row2["holder"], row2["brief"]), ("claude", "Completed brief."))
            codex_msgs = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex'")]
            self.assertEqual(codex_msgs, ["Completed brief."])

        # Retry after an OperationalError mid-brief resumes waiting instead of interrupting its own brief turn.
        store3 = self.seated_codex("retry_mid_brief.sqlite3", state="ending", began=900.0)
        stand3 = self.make_stand_in(store3, clock=clock)
        stand3.child = FakeChild(on_write=lambda m: stand3.events.put((stand3.child, {"id": m["id"], "result": {"turn": {"id": "t-brief"}}})))
        real_listen = StandIn.listen
        listens = 0

        def flaky_listen(patience, done):
            nonlocal listens
            listens += 1
            if listens == 1:
                raise locked_error()
            stand3.events.put((stand3.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Resumed brief."}}}))
            stand3.events.put((stand3.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t-brief", "status": "completed"}}}))
            return real_listen(stand3, patience, done)

        with patch.object(stand3, "listen", side_effect=flaky_listen):
            with self.assertRaises(sqlite3.OperationalError):
                stand3.step(0)
            with self.assertRaises(shifts.Relieved):
                stand3.step(0)
        self.assertEqual([m["method"] for m in stand3.child.written], ["turn/start"])
        with Store(store3.path).db() as db:
            self.assertEqual(shifts.current(db, "host")["brief"], "Resumed brief.")

    def test_failed_handover_brief_omits_banner_and_stores_no_hub_error_as_brief(self):
        clock = [1000.0]
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: clock[0]))

        # Failed brief with no agentMessage stores brief=None and does not post a stale switch to Claude prompt.
        store = self.seated_codex("failed_brief.sqlite3", state="ending", began=900.0)
        stand = self.make_stand_in(store, clock=clock)

        def fail_brief(msg):
            if msg["method"] == "turn/start":
                stand.events.put((stand.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {
                    "id": "t-brief", "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}}}}))

        stand.child = FakeChild(on_write=fail_brief)
        with self.assertRaises(shifts.Relieved):
            stand.step(0)
        plain = Store(store.path)
        with plain.db() as db:
            row = shifts.current(db, "host")
            self.assertEqual((row["holder"], row["brief"]), ("claude", None))
            self.assertEqual(db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex'").fetchall(), [])
        prompt = handover.returning(plain, "host", row)
        self.assertIn("(It wrote nothing. Only the script's facts below are certain.)", prompt)
        self.assertNotIn("Switch to Claude", prompt)
        self.assertNotIn(hook.BROKEN, prompt)

        # Failed brief after an agentMessage keeps only what Codex wrote without the switch to Claude banner.
        store2 = self.seated_codex("failed_brief_partial.sqlite3", state="ending", began=900.0)
        stand2 = self.make_stand_in(store2, clock=clock)

        def fail_after_text(msg):
            if msg["method"] == "turn/start":
                stand2.events.put((stand2.child, {"id": msg["id"], "result": {"turn": {"id": "t-brief"}}}))
                stand2.events.put((stand2.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Partial summary."}}}))
                stand2.events.put((stand2.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {
                    "id": "t-brief", "status": "failed", "error": {"codexErrorInfo": "serverOverloaded"}}}}))

        stand2.child = FakeChild(on_write=fail_after_text)
        with self.assertRaises(shifts.Relieved):
            stand2.step(0)
        with Store(store2.path).db() as db:
            self.assertEqual(shifts.current(db, "host")["brief"], "Partial summary.")
            msgs2 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex'")]
            self.assertEqual(msgs2, ["Partial summary."])

        # A failed turn while on duty shows the quota notice, separate from a handover.
        store3 = self.seated_codex("failed_normal.sqlite3", state="on", began=900.0)
        stand3 = self.make_stand_in(store3, clock=clock)
        stand3.active, stand3.busy, stand3.turn = "t1", True, True
        stand3.handle({"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {
            "id": "t1", "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}}}})
        with store3.db() as db:
            msgs3 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='codex'")]
        self.assertEqual(len(msgs3), 1)
        self.assertIn(hook.BROKEN, msgs3[0])
        self.assertEqual(msgs3[0], hook.LIMIT_REACHED)
        stand3.heed("x"*hook.LIMIT)
        stand3.completed({"status": "failed"})
        text = stand3.log.rows("m.author='codex'", (), "DESC", 1)[0]["text"]
        self.assertLessEqual(len(text), hook.LIMIT)
        self.assertTrue(hook.BROKEN in text)

    def test_stop_with_queued_message_keeps_next_turn_stoppable(self):
        boot, mono = [100.0], [1000.0]
        self.enterContext(patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]))
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: mono[0]))

        # Stop during T1 with M2 queued waits for T1's completion before starting T2, so T2 stays stoppable.
        store = self.seated_codex("stop_queued.sqlite3")
        stand = self.make_stand_in(store, clock=mono)

        def on_write(msg):
            method = msg["method"]
            if method == "turn/interrupt" and msg["params"]["turnId"] == "t1":
                stand.events.put((stand.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "interrupted"}}}))
                stand.events.put((stand.child, {"id": msg["id"], "result": {}}))
            elif method == "turn/steer":
                stand.events.put((stand.child, {"id": msg["id"], "error": {"code": -1, "message": "ended"}}))
            elif method == "turn/start":
                stand.events.put((stand.child, {"id": msg["id"], "result": {"turn": {"id": "t2"}}}))
            elif method == "turn/interrupt":
                stand.events.put((stand.child, {"id": msg["id"], "result": {}}))

        stand.child = FakeChild(on_write=on_write)
        stand.active, stand.busy, stand.turn, stand.rested = "t1", True, True, 50.0
        stand.log.add("owner", "Second task")
        store.cache_put(seat.STOP+"host", 1000.0, 90.0)
        stand.step(0)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt"])
        boot[0] = 110.0
        stand.step(0)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt", "turn/start"])
        self.assertEqual((stand.active, stand.halted), ("t2", False))
        with store.db() as db:
            hub_msgs = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='hub'")]
        self.assertIn("Stopped by you.", hub_msgs)
        boot[0] = 120.0
        store.cache_put(seat.STOP+"host", 1010.0, 115.0)
        stand.step(0)
        self.assertTrue(stand.halted)
        self.assertEqual([m["method"] for m in stand.child.written], ["turn/interrupt", "turn/start", "turn/interrupt"])
        self.assertEqual(stand.child.written[-1]["params"]["turnId"], "t2")

        # Natural end of T1 right before send(M2) falls back to turn/start still updates rested so a stale Stop ignores T2.
        store2 = self.seated_codex("natural_end_steer.sqlite3")
        stand2 = self.make_stand_in(store2, clock=mono)

        def on_write2(msg):
            if msg["method"] == "turn/steer":
                stand2.events.put((stand2.child, {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "Answer 1"}}}))
                stand2.events.put((stand2.child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "t1", "status": "completed"}}}))
                stand2.events.put((stand2.child, {"id": msg["id"], "error": {"code": -1, "message": "ended"}}))
            elif msg["method"] == "turn/start":
                stand2.events.put((stand2.child, {"id": msg["id"], "result": {"turn": {"id": "t2"}}}))
            elif msg["method"] == "turn/interrupt":
                stand2.events.put((stand2.child, {"id": msg["id"], "result": {}}))

        stand2.child = FakeChild(on_write=on_write2)
        stand2.active, stand2.busy, stand2.turn, stand2.rested = "t1", True, True, 50.0
        stand2.log.add("owner", "Next question")
        boot[0] = 200.0
        stand2.step(0)
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/steer", "turn/start"])
        self.assertEqual((stand2.active, stand2.busy, stand2.rested), ("t2", True, 200.0))
        boot[0] = 205.0
        store2.cache_put(seat.STOP+"host", 1020.0, 190.0)
        stand2.step(0)
        self.assertFalse(stand2.halted)
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/steer", "turn/start"])

        # A halted prior turn's late turn/completed still runs ended() even if active already moved to T2.
        store3 = self.seated_codex("halted_prior.sqlite3")
        stand3 = self.make_stand_in(store3, clock=mono)
        stand3.child = FakeChild(on_write=lambda m: stand3.events.put((stand3.child, {"id": m["id"], "result": {}})))
        stand3.active, stand3.busy, stand3.turn, stand3.halted = "t1", True, True, True
        stand3.halt()
        stand3.active = "t2"
        stand3.completed({"id": "t1", "status": "interrupted"})
        self.assertEqual((stand3.active, stand3.halted, stand3.halting), ("t2", False, None))
        with store3.db() as db:
            hub_msgs3 = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent' AND author='hub'")]
        self.assertIn("Stopped by you.", hub_msgs3)

    def test_restart_after_stop_does_not_resume_interrupted_turn(self):
        # Codex calls both "interrupted": a turn that the owner stopped and one that a crash cut off. The Hub's note tells them apart.
        store = self.seated_codex("restart_interrupted.sqlite3", state="on", began=1010.0)
        store.note(told=1010.0)
        stand = self.make_stand_in(store)
        opening = f"shift-{stand.row['id']}"
        stand.tell("Stopped by you.", author="hub")
        stand.begin({}, [{"id": "t1", "status": "interrupted", "items": [
            {"type": "userMessage", "clientId": opening},
            {"type": "agentMessage", "text": "Stopped halfway."}]}])
        self.assertEqual(stand.child.written, [])
        with store.db() as db:
            rows = [(r["text"], r["final"]) for r in db.execute("SELECT text,final FROM seat_messages WHERE role='agent' AND author='codex'")]
        self.assertEqual(rows, [("Stopped halfway.", 1)])

        # Without that note, or with one from before the newest message, it was cut off and goes on.
        for number, (note, message) in enumerate(((False, False), (True, True))):
            store1 = self.seated_codex(f"restart_cut_{number}.sqlite3", state="on", began=1010.0)
            store1.note(told=1010.0)
            stand1 = self.make_stand_in(store1)
            stand1.child = FakeChild(on_write=lambda m, one=stand1: one.events.put((one.child, {"id": m["id"], "result": {"turn": {"id": "t2"}}})))
            if note:
                stand1.tell("Stopped by you.", author="hub")
            ident = stand1.log.add("owner", "go on") if message else 0
            stand1.begin({}, [{"id": "t1", "status": "interrupted", "items": [
                {"type": "userMessage", "clientId": f"message-{ident}" if message else f"shift-{stand1.row['id']}"},
                {"type": "userMessage", "clientId": f"shift-{stand1.row['id']}"}]}])
            self.assertEqual([m["method"] for m in stand1.child.written], ["turn/start"], (note, message))

        # A genuinely cut-off turn (inProgress) still gets CONTINUE on restart.
        store2 = self.seated_codex("restart_inprogress.sqlite3", state="on", began=1010.0)
        store2.note(told=1010.0)
        stand2 = self.make_stand_in(store2)
        stand2.child = FakeChild(on_write=lambda m: stand2.events.put((stand2.child, {"id": m["id"], "result": {"turn": {"id": "t2"}}})))
        opening2 = f"shift-{stand2.row['id']}"
        stand2.begin({}, [{"id": "t1", "status": "inProgress", "items": [{"type": "userMessage", "clientId": opening2}]}])
        self.assertEqual([m["method"] for m in stand2.child.written], ["turn/start"])
        self.assertEqual(stand2.child.written[0]["params"]["input"][0]["text"], stand_in.CONTINUE)


if __name__ == "__main__":
    unittest.main()
