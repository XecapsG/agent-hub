"""Short-lived Codex consultations: workspace routing, slot cleanup, sweep resilience and lock scope."""
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from controller import english, temporary, windows
from controller.temporary import Consultations
from hub import targets
from hub.store import Problem, Store
from hub.targets import Target


def hex_id(number):
    return f"{number:032x}"


def ask_body(number, *, room=None, req=None, text="Hello"):
    return {"op": "ask", "room": room or hex_id(number), "request": req or hex_id(1000+number),
            "model": windows.ASTRA, "text": text}


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeTimer:
    def __init__(self, interval, function):
        self.interval, self.function, self.daemon, self.started, self.cancelled = interval, function, False, False, False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class FakeClient:
    def __init__(self, factory):
        self.factory = factory
        self.thread_id = ""
        self.events = []
        self.on_unsubscribe = None
        self.on_exit = None
        self.capture = False
        self.calls = []
        self.exits = 0
        self.turn = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exits += 1
        if self.on_exit:
            self.on_exit()
        return False

    def call(self, method, params):
        self.calls.append((method, params))
        if method == "account/read":
            return {"account": {"type": "chatgpt"}}
        if method == "model/list":
            return {"data": [{"model": windows.ASTRA, "hidden": False, "inputModalities": ["text"]}]}
        if method == "thread/start":
            self.factory.serial += 1
            self.thread_id = f"thread-{self.factory.serial}"
            spec = self.factory.specs.pop(0) if self.factory.specs else {}
            events = spec.get("events")
            self.events = list(events(self.thread_id) if callable(events) else (events or []))
            self.on_unsubscribe = spec.get("on_unsubscribe")
            self.on_exit = spec.get("on_exit")
            self.factory.rooms.append(self)
            self.factory.starts.append(params)
            return {"thread": {"id": self.thread_id, "ephemeral": True, "archived": False, "parentThreadId": None,
                               "cwd": params["cwd"], "status": {"type": "idle"}},
                    "model": params["model"], "approvalsReviewer": "auto_review", "approvalPolicy": "on-request",
                    "sandbox": {"type": "readOnly", "networkAccess": False}}
        if method == "turn/start":
            self.turn += 1
            return {"turn": {"id": f"turn-{self.turn}"}}
        if method == "thread/unsubscribe":
            if self.on_unsubscribe:
                return self.on_unsubscribe(params)
            return {"status": "unsubscribed"}
        raise AssertionError(f"unexpected call {method}")

    def next_event(self, timeout):
        if self.events:
            item = self.events.pop(0)
            if callable(item):
                return item()
            if isinstance(item, BaseException):
                raise item
            return item
        turn = f"turn-{self.turn}"
        self.events.append({"method": "turn/completed", "params": {"threadId": self.thread_id, "turn": {"id": turn, "status": "completed"}}})
        return {"method": "item/completed", "params": {"threadId": self.thread_id, "turnId": turn,
                                                      "item": {"type": "agentMessage", "text": "Answer"}}}


class Factory:
    def __init__(self, specs=()):
        self.specs = list(specs)
        self.rooms = []
        self.starts = []
        self.serial = 0

    def __call__(self, *, experimental=False):
        return FakeClient(self)


class TemporaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(threading, "Timer", FakeTimer))
        self.enterContext(patch.dict(english.SETTINGS, claude_only=[]))
        self.clock = Clock()
        self.factory = Factory()
        self.consult = Consultations(factory=self.factory, clock=self.clock, timeout=1800)

    def test_ordinary_built_in_workspace_uses_its_folder_and_worker_window(self):
        folder = self.root/"first-project"
        ordinary = Target("first", "controller", "First Project controller", "First Project", folder)
        with patch.dict(targets.BUILT_IN, {"first": ordinary}):
            self.assertNotIn("first", windows.TARGETS)
            reply = self.consult.call("owner", "first", ask_body(1))
            self.assertEqual(reply, {"text": "Answer", "state": "answered", "model": windows.ASTRA})
            started = self.factory.starts[-1]
            self.assertEqual(started["cwd"], str(folder))
            self.assertEqual({k: started["config"][k] for k in ("model_context_window", "model_auto_compact_token_limit")},
                             windows.settings("host", "worker"))
        host_reply = self.consult.call("owner", "host", ask_body(2))
        self.assertEqual(host_reply["state"], "answered")
        self.assertEqual(self.factory.starts[-1]["cwd"], str(targets.TARGETS["host"].folder))

    def test_uncertain_failures_close_channels_and_do_not_exhaust_slots(self):
        store = Store(self.root/"uncertain.sqlite3")
        timeout = lambda: (self.clock.advance(200), None)[1]
        permission = lambda tid: [{"id": 1, "method": "item/commandExecution/requestApproval", "params": {"threadId": tid}}]
        failures = [
            ({"events": [timeout]}, 503),
            ({"events": permission}, 409),
            ({"events": [OSError("disconnected")]}, 503),
            ({"events": [timeout]}, 503),
            ({"events": permission}, 409),
            ({"events": [OSError("disconnected")]}, 503),
            ({"events": [timeout]}, 503),
            ({"events": permission}, 409),
        ]
        self.factory.specs.extend(spec for spec, _ in failures)
        for n, (_, status) in enumerate(failures, 1):
            rid = hex_id(n)
            with self.assertRaises(Problem) as raised:
                self.consult.call("owner", "host", ask_body(n, room=rid, req=hex_id(100+n)), store)
            self.assertEqual(raised.exception.status, status)
            client = self.factory.rooms[-1]
            self.assertEqual(client.exits, 1)
            self.assertFalse(any(method == "thread/unsubscribe" for method, _ in client.calls))
            room = self.consult.rooms[("owner", "host", rid)]
            self.assertIsNone(room.client)
            self.assertIsNone(room.channel)
            self.assertEqual(room.thread, "")
            self.assertTrue(room.uncertain)
            self.assertFalse(room.busy)
            self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": rid}), {"state": "unknown"})
            for req in (hex_id(100+n), hex_id(200+n)):
                with self.assertRaises(Problem) as again:
                    self.consult.call("owner", "host", ask_body(n, room=rid, req=req), store)
                self.assertEqual(again.exception.status, 409)
            with self.assertRaises(Problem) as rel:
                self.consult.call("owner", "host", {"op": "release", "room": rid}, store)
            self.assertEqual(rel.exception.status, 409)
            with self.assertRaises(Problem) as res:
                self.consult.call("owner", "host", {"op": "restore", "room": rid}, store)
            self.assertEqual(res.exception.status, 400)
            _, meta = store.cache(temporary.prefix("owner", "host")+rid)
            self.assertEqual(meta["state"], "unknown")
        # All eight failures released their slots, so a ninth quick question works.
        reply = self.consult.call("owner", "host", ask_body(9), store)
        self.assertEqual(reply, {"text": "Answer", "state": "answered", "model": windows.ASTRA})
        # Replay and unknown guards also hold when store is None.
        self.factory.specs.append({"events": [timeout]})
        rid = hex_id(10)
        with self.assertRaises(Problem) as nostore:
            self.consult.call("owner", "host", ask_body(10, room=rid, req=hex_id(110)))
        self.assertEqual((nostore.exception.status, self.factory.rooms[-1].exits), (503, 1))
        self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": rid}), {"state": "unknown"})
        with self.assertRaises(Problem) as replay:
            self.consult.call("owner", "host", ask_body(10, room=rid, req=hex_id(110)))
        self.assertEqual(replay.exception.status, 409)

    def test_sweep_survives_sqlite_and_close_errors_and_reschedules(self):
        with self.subTest("sqlite_busy"):
            store = Store(self.root/"sweep-db.sqlite3")
            clock, factory = Clock(), Factory()
            consult = Consultations(factory=factory, clock=clock, timeout=1800)
            r1, r2, r3 = hex_id(1), hex_id(2), hex_id(3)
            consult.call("owner", "host", ask_body(1, room=r1), store)
            consult.call("owner", "host", ask_body(2, room=r2), store)
            clock.advance(1000)
            consult.call("owner", "host", ask_body(3, room=r3), store)
            first_timer = consult.timer
            self.assertIsNotNone(first_timer)
            clock.advance(800)
            real_put, calls = store.cache_put, []

            def fail_once(name, at, value):
                calls.append(name)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("database is locked")
                return real_put(name, at, value)

            with patch.object(store, "cache_put", side_effect=fail_once):
                consult.sweep()
            self.assertEqual((factory.rooms[0].exits, factory.rooms[1].exits, factory.rooms[2].exits), (1, 1, 0))
            self.assertIsNone(consult.rooms[("owner", "host", r1)].client)
            self.assertFalse(consult.rooms[("owner", "host", r1)].busy)
            self.assertTrue(consult.rooms[("owner", "host", r1)].dirty)
            self.assertIsNone(consult.rooms[("owner", "host", r2)].client)
            self.assertFalse(consult.rooms[("owner", "host", r2)].busy)
            self.assertIsNotNone(consult.rooms[("owner", "host", r3)].client)
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "answered")
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r2)[1]["state"], "released")
            # Before SQLite recovers, op="index" overlays the in-memory state instead of serving stale "answered".
            indexed = {item["room"]: item["state"] for item in consult.call("owner", "host", {"op": "index"}, store)["items"]}
            self.assertEqual(indexed[r1], "released")
            self.assertIsNotNone(consult.timer)
            self.assertIsNot(consult.timer, first_timer)
            self.assertTrue(consult.timer.started)
            # Once SQLite recovers, the next sweep flushes r1 without holding the lock.
            locked = []
            def track_flush(name, at, value):
                locked.append(consult.lock.locked())
                return real_put(name, at, value)
            with patch.object(store, "cache_put", side_effect=track_flush):
                consult.sweep()
            self.assertEqual(locked, [False])
            self.assertFalse(consult.rooms[("owner", "host", r1)].dirty)
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "released")

        with self.subTest("sqlite_busy_last_and_uncertain_room"):
            def fail_unsub(params):
                raise OSError("lost")

            for uncertain in (False, True):
                store = Store(self.root/f"sweep-only-{uncertain}.sqlite3")
                clock = Clock()
                spec = [{"on_unsubscribe": fail_unsub}] if uncertain else []
                consult = Consultations(factory=Factory(spec), clock=clock, timeout=1800)
                r1 = hex_id(1)
                consult.call("owner", "host", ask_body(1, room=r1), store)
                first_timer = consult.timer
                clock.advance(1800)
                with patch.object(store, "cache_put", side_effect=sqlite3.OperationalError("database is locked")):
                    consult.sweep()
                expected = "unknown" if uncertain else "released"
                self.assertTrue(consult.rooms[("owner", "host", r1)].dirty)
                self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "answered")
                self.assertEqual(consult.call("owner", "host", {"op": "index"}, store)["items"][0]["state"], expected)
                # Even with no active rooms left (and even when uncertain), sweep reschedules to flush the dirty row.
                self.assertIsNotNone(consult.timer)
                self.assertIsNot(consult.timer, first_timer)
                self.assertTrue(consult.timer.started)
                consult.sweep()
                self.assertFalse(consult.rooms[("owner", "host", r1)].dirty)
                self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], expected)
                self.assertIsNone(consult.timer)
                # After a restart, a flushed released room is not turned into "detached" and can still be archived.
                restarted = Consultations(factory=Factory(), clock=Clock(), timeout=1800)
                self.assertEqual(restarted.call("owner", "host", {"op": "index"}, store)["items"][0]["state"], expected)
                if not uncertain:
                    self.assertEqual(restarted.call("owner", "host", {"op": "release", "room": r1}, store), {"state": "closed"})
                    self.assertTrue(store.cache(temporary.prefix("owner", "host")+r1)[1]["archived"])

        with self.subTest("close_oserror"):
            store = Store(self.root/"sweep-close.sqlite3")
            clock = Clock()

            def fail_close():
                raise OSError("bad fd")

            factory = Factory([{"on_exit": fail_close}])
            consult = Consultations(factory=factory, clock=clock, timeout=1800)
            r1, r2, r3 = hex_id(1), hex_id(2), hex_id(3)
            consult.call("owner", "host", ask_body(1, room=r1), store)
            consult.call("owner", "host", ask_body(2, room=r2), store)
            clock.advance(1000)
            consult.call("owner", "host", ask_body(3, room=r3), store)
            first_timer = consult.timer
            clock.advance(800)
            consult.sweep()
            room1 = consult.rooms[("owner", "host", r1)]
            self.assertIsNone(room1.client)
            self.assertIsNone(room1.channel)
            self.assertEqual(room1.thread, "")
            self.assertFalse(room1.busy)
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "released")
            self.assertEqual(factory.rooms[1].exits, 1)
            self.assertIsNone(consult.rooms[("owner", "host", r2)].client)
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r2)[1]["state"], "released")
            self.assertIsNotNone(consult.rooms[("owner", "host", r3)].client)
            self.assertIsNotNone(consult.timer)
            self.assertIsNot(consult.timer, first_timer)
            self.assertTrue(consult.timer.started)

    def test_release_does_not_hold_lock_during_rpc_or_sqlite_and_writes_once(self):
        store = Store(self.root/"lock-release.sqlite3")
        entered_rpc, proceed_rpc = threading.Event(), threading.Event()
        entered_db, proceed_db = threading.Event(), threading.Event()

        def slow_unsub(params):
            entered_rpc.set()
            proceed_rpc.wait(5)
            return {"status": "unsubscribed"}

        self.factory.specs.append({"on_unsubscribe": slow_unsub})
        r1, r2 = hex_id(1), hex_id(2)
        self.consult.call("owner", "host", ask_body(1, room=r1), store)
        self.consult.call("owner", "host", ask_body(2, room=r2), store)
        r1_key = temporary.prefix("owner", "host")+r1
        real_put = store.cache_put
        r1_writes, locked_during_put = [], []

        def tracked_put(name, at, value):
            locked_during_put.append((name, self.consult.lock.locked()))
            if name == r1_key:
                r1_writes.append(dict(value))
                entered_db.set()
                proceed_db.wait(5)
            return real_put(name, at, value)

        outcome = {}

        def run_release():
            try:
                outcome["result"] = self.consult.call("owner", "host", {"op": "release", "room": r1}, store)
            except BaseException as exc:
                outcome["error"] = exc

        with patch.object(store, "cache_put", side_effect=tracked_put):
            worker = threading.Thread(target=run_release)
            worker.start()
            try:
                self.assertTrue(entered_rpc.wait(5))
                self.assertFalse(self.consult.lock.locked())
                self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r1}), {"state": "busy"})
                self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r2}), {"state": "active"})
                self.assertEqual(len(self.consult.call("owner", "host", {"op": "index"}, store)["items"]), 2)
                with self.assertRaises(Problem) as busy:
                    self.consult.call("owner", "host", {"op": "release", "room": r1}, store)
                self.assertEqual(busy.exception.status, 409)
                self.assertEqual(self.consult.call("owner", "host", ask_body(2, room=r2, req=hex_id(50)), store)["state"], "answered")
                proceed_rpc.set()
                self.assertTrue(entered_db.wait(5))
                self.assertFalse(self.consult.lock.locked())
                self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r1}), {"state": "busy"})
                self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r2}), {"state": "active"})
                self.assertEqual(len(self.consult.call("owner", "host", {"op": "index"}, store)["items"]), 2)
            finally:
                proceed_rpc.set()
                proceed_db.set()
                worker.join(5)
        self.assertNotIn("error", outcome)
        self.assertEqual(outcome["result"], {"state": "closed"})
        self.assertEqual(len(r1_writes), 1)
        self.assertEqual((r1_writes[0]["state"], r1_writes[0]["archived"]), ("released", True))
        self.assertFalse(any(held for _, held in locked_during_put))
        self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r1}), {"state": "closed"})

    def test_sweep_does_not_hold_lock_and_keeps_refreshed_room_open(self):
        store = Store(self.root/"lock-sweep.sqlite3")
        entered_rpc, proceed_rpc = threading.Event(), threading.Event()
        locked_during_db = []
        real_put, real_claim = store.cache_put, store.claim_index

        def checked_put(name, at, value):
            locked_during_db.append(self.consult.lock.locked())
            return real_put(name, at, value)

        def checked_claim(name, value):
            locked_during_db.append(self.consult.lock.locked())
            return real_claim(name, value)

        def slow_unsub(params):
            entered_rpc.set()
            proceed_rpc.wait(5)
            return {"status": "unsubscribed"}

        self.factory.specs.append({"on_unsubscribe": slow_unsub})
        r1, r2 = hex_id(1), hex_id(2)
        with patch.object(store, "cache_put", side_effect=checked_put), patch.object(store, "claim_index", side_effect=checked_claim):
            self.consult.call("owner", "host", ask_body(1, room=r1), store)
            self.consult.call("owner", "host", ask_body(2, room=r2), store)
            self.clock.advance(1800)
            sweeper = threading.Thread(target=self.consult.sweep)
            sweeper.start()
            try:
                self.assertTrue(entered_rpc.wait(5))
                self.assertFalse(self.consult.lock.locked())
                self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r2}), {"state": "active"})
                self.assertEqual(len(self.consult.call("owner", "host", {"op": "index"}, store)["items"]), 2)
                # Using r2 refreshes its timestamp, so sweep must leave it open once r1 finishes.
                self.assertEqual(self.consult.call("owner", "host", ask_body(2, room=r2, req=hex_id(60)), store)["state"], "answered")
            finally:
                proceed_rpc.set()
                sweeper.join(5)
            self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r1}), {"state": "closed"})
            self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r2}), {"state": "active"})
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["archived"], False)
            # An already-swept room can still be archived and restored without holding the lock across SQLite.
            self.assertEqual(self.consult.call("owner", "host", {"op": "release", "room": r1}, store), {"state": "closed"})
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["archived"], True)
            self.assertEqual(self.consult.call("owner", "host", {"op": "restore", "room": r1}, store), {"state": "closed"})
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["archived"], False)
        self.assertFalse(any(locked_during_db))
        # After a restart, reusing a stored room id is rejected without overwriting the stored record.
        fresh = Consultations(factory=Factory(), clock=Clock(), timeout=1800)
        with self.assertRaises(Problem) as dup:
            fresh.call("owner", "host", ask_body(1, room=r1, req=hex_id(70)), store)
        self.assertEqual(dup.exception.status, 409)
        self.assertNotIn(("owner", "host", r1), fresh.rooms)
        self.assertNotIn(("owner", "host", r1), fresh.requests)
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "released")
        self.assertEqual(fresh.call("owner", "host", {"op": "release", "room": r1}, store), {"state": "closed"})
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["archived"], True)

    def test_failed_followup_cache_write_preserves_dirty_answered_state(self):
        store = Store(self.root/"followup-dirty.sqlite3")
        r1 = hex_id(1)
        with patch.object(store, "cache_put", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.OperationalError):
                self.consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(101)), store)
            room = self.consult.rooms[("owner", "host", r1)]
            self.assertTrue(room.dirty)
            self.assertFalse(room.busy)
            self.assertEqual(room.metadata["state"], "answered")
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "busy")
            self.assertEqual(self.consult.call("owner", "host", {"op": "index"}, store)["items"][0]["state"], "answered")
            # A follow-up whose pre-ask cache_put also fails must not clobber room.metadata to "busy".
            with self.assertRaises(sqlite3.OperationalError):
                self.consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(102)), store)
            self.assertTrue(room.dirty)
            self.assertFalse(room.busy)
            self.assertEqual(room.metadata["state"], "answered")
            self.assertEqual(self.consult.call("owner", "host", {"op": "index"}, store)["items"][0]["state"], "answered")
            self.assertEqual(self.consult.call("owner", "host", {"op": "status", "room": r1}), {"state": "active"})
        # Once SQLite recovers, sweep flushes "answered" (not "busy") and the rolled-back follow-up can be retried.
        self.consult.sweep()
        self.assertFalse(room.dirty)
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "answered")
        self.assertEqual(self.consult.call("owner", "host", {"op": "index"}, store)["items"][0]["state"], "answered")
        reply = self.consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(102)), store)
        self.assertEqual(reply, {"text": "Answer", "state": "answered", "model": windows.ASTRA})


if __name__ == "__main__":
    unittest.main()
