"""Short-lived Codex consultations: workspace routing, slot cleanup, sweep resilience and lock scope."""
import io
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import door, english, gateway, stand_in, temporary, windows
from controller.temporary import Consultations
from hub import machine, devices, plugins, targets
from hub.server import STATIC
from hub.store import Problem
from empty_db import fresh_store
from hub.targets import Target
from page_words import page_words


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


class MemorySocket:
    family = socket.AF_UNIX if machine.SOCKETS else None

    def getsockopt(self, *_):
        return struct.pack("3i", 0, os.getuid(), 0)

    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def settimeout(self, value):
        pass

    def makefile(self, mode, size):
        return self.request

    def sendall(self, value):
        self.response.extend(value)


def post_http(handler_cls, path, data, store, headers=(), *, renew=True):
    if renew and data.get("op") == "ask" and "ticket" not in data:
        code, grant = post_http(handler_cls, path, {"target": data["target"], "op": "ticket"}, store, headers)
        if code != 200:
            return code, grant
        data = {**data, "ticket": grant["ticket"]}
    payload = json.dumps(data).encode()
    lines = [f"POST {path} HTTP/1.1", "Host: localhost:8190", "Tailscale-User-Login: owner",
             "X-Hub: 1", "Content-Type: application/json", f"Content-Length: {len(payload)}", *headers]
    sock = MemorySocket(("\r\n".join(lines)+"\r\n\r\n").encode()+payload)
    handler_cls(sock, ("local", 0), SimpleNamespace(cfg={"owners": ["owner"]}, store=store))
    head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
    return int(head.split()[1]), json.loads(body)


def mcp_status_from_flags(args):
    disabled = set()
    for i, part in enumerate(args or ()):
        if part == "-c" and i+1 < len(args) and args[i+1].startswith("mcp_servers="):
            for name, row in tomllib.loads(args[i+1]).get("mcp_servers", {}).items():
                if isinstance(row, dict) and row.get("enabled") is False:
                    disabled.add(name)
    rows = []
    for name in stand_in.connectors():
        if name in disabled:
            rows.append({"name": name, "serverInfo": None, "serverCapabilities": None, "tools": {},
                         "toolsError": None, "resources": [], "resourceTemplates": []})
        else:
            rows.append({"name": name, "serverInfo": {"name": name}, "serverCapabilities": {},
                         "tools": {"run": {}}, "toolsError": None, "resources": [], "resourceTemplates": []})
    return {"data": rows, "nextCursor": None}


class FakeClient:
    def __init__(self, factory, flags=None):
        self.factory = factory
        self.flags = flags
        self.thread_id = ""
        self.events = []
        self.on_unsubscribe = None
        self.on_exit = None
        self.on_account = None
        self.capture = False
        self.calls = []
        self.exits = 0
        self.turn = 0
        self.spec = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exits += 1
        if self.on_exit:
            self.on_exit()
        return False

    def _spec(self):
        if self.spec is None:
            self.spec = self.factory.specs.pop(0) if self.factory.specs else {}
        return self.spec

    def call(self, method, params):
        self.calls.append((method, params))
        if method == "account/read":
            if self.on_account:
                return self.on_account()
            return {"account": {"type": "chatgpt"}}
        if method == "model/list":
            return {"data": [{"model": windows.ASTRA, "hidden": False, "inputModalities": ["text"]}]}
        if method == "mcpServerStatus/list":
            self.factory.rooms.append(self)
            spec = self._spec()
            return spec["mcp"] if "mcp" in spec else mcp_status_from_flags(self.flags)
        if method == "thread/start":
            self.factory.serial += 1
            self.thread_id = f"thread-{self.factory.serial}"
            spec = self._spec()
            if "start_error" in spec:
                raise spec["start_error"]
            events = spec.get("events")
            self.events = list(events(self.thread_id) if callable(events) else (events or []))
            self.on_unsubscribe = spec.get("on_unsubscribe")
            self.on_exit = spec.get("on_exit")
            self.on_account = spec.get("on_account")
            if self not in self.factory.rooms:
                self.factory.rooms.append(self)
            self.factory.starts.append(params)
            reply = {"thread": {"id": self.thread_id, "ephemeral": True, "archived": False, "parentThreadId": None,
                                "cwd": params["cwd"], "status": {"type": "idle"}},
                     "model": params["model"],
                     "activePermissionProfile": {"id": params.get("permissions")},
                     "approvalPolicy": params.get("approvalPolicy"),
                     "sandbox": {"type": "readOnly", "networkAccess": False}}
            if "start_reply" in spec:
                reply.update(spec["start_reply"])
            return reply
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
        self.launches = []
        self.serial = 0

    def __call__(self, *, experimental=False, flags=None):
        if flags is not None:
            self.launches.append(flags)
        return FakeClient(self, flags=flags)


class TemporaryTests(unittest.TestCase):
    def test_model_change_during_start_stops_before_the_question(self):
        self.factory.specs.append({"start_reply":{"model":"other"}})
        with self.assertRaises(Problem):
            self.consult.call("owner", "host", ask_body(1))
        self.assertEqual(self.factory.rooms[-1].turn, 0)

    def test_consultation_requires_empty_readable_roots(self):
        box = {"type":"readOnly", "networkAccess":False, "readableRoots":["/srv/project"]}
        self.factory.specs.append({"start_reply":{"sandbox":box}})
        with self.assertRaises(Problem):
            self.consult.call("owner", "host", ask_body(1))
        self.assertEqual(self.factory.rooms[-1].turn, 0)

    def test_consultation_ignores_another_room_and_previous_turn(self):
        def events(thread):
            for source, turn in (("other", "turn-1"), (thread, "old")):
                yield {"method":"item/completed", "params":{"threadId":source, "turnId":turn,
                       "item":{"type":"agentMessage", "text":"wrong"}}}
            yield {"method":"turn/completed", "params":{"threadId":thread, "turn":{"id":"old", "status":"failed"}}}
        self.factory.specs.append({"events":events})
        self.assertEqual(self.consult.call("owner", "host", ask_body(1))["text"], "Answer")

    def test_failed_turn_never_returns_partial_text_as_an_answer(self):
        def events(thread):
            yield {"method":"item/completed", "params":{"threadId":thread, "turnId":"turn-1",
                   "item":{"type":"agentMessage", "text":"partial"}}}
            yield {"method":"turn/completed", "params":{"threadId":thread, "turn":{"id":"turn-1", "status":"failed"}}}
        self.factory.specs.append({"events":events})
        with self.assertRaises(Problem) as caught:
            self.consult.call("owner", "host", ask_body(1))
        self.assertEqual(caught.exception.status, 503)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.codex_home = self.root/"codex"
        self.enterContext(patch.object(threading, "Timer", FakeTimer))
        self.enterContext(patch.dict(english.SETTINGS, claude_only=[], as_is=[]))
        self.enterContext(patch.object(stand_in, "reserved", lambda top=Path("/etc"): []))
        self.enterContext(patch.object(stand_in, "SYSTEM_SETTINGS", ()))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home)}))
        self.clock = Clock()
        self.factory = Factory()
        self.consult = Consultations(factory=self.factory, clock=self.clock, timeout=1800)

    def test_raw_private_folder_name_prevents_consultation_under_an_alias(self):
        project = Target("other", "controller", "Other controller", "Other", Path("/srv/Kept_Project"))
        with patch.dict(targets.BUILT_IN, {"other": project}), patch.dict(english.SETTINGS, claude_only=["Kept_Project"]):
            self.assertTrue(self.consult.call("owner", "other", {"op": "models"})["private"])
            with self.assertRaises(Problem):
                self.consult.call("owner", "other", ask_body(1))
            self.assertFalse(self.factory.starts)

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

    def test_rejected_turn_can_be_archived_but_a_bad_reply_stays_unknown(self):
        store = fresh_store(self.root/"turn.sqlite3")
        original = FakeClient.call
        for i, (response, uncertain) in enumerate((({"error": {"code": -1}}, False), ({"result": None}, True)), 1):
            def rpc(client, method, params):
                if method != "turn/start":
                    return original(client, method, params)
                pipe = object.__new__(temporary.PipeClient)
                pipe.serial, pipe.send, pipe.patience = 0, lambda obj: None, 1
                pipe.lines = temporary.queue.Queue()
                pipe.lines.put({"id": 1, **response})
                return pipe.call(method, params)

            with self.subTest(reply=response), patch.object(FakeClient, "call", rpc):
                with self.assertRaises(Problem) as exc:
                    self.consult.call("owner", "host", ask_body(i), store)
                self.assertEqual(exc.exception.extra["uncertain"], uncertain)
                release = {"op": "release", "room": hex_id(i)}
                if uncertain:
                    with self.assertRaises(Problem):
                        self.consult.call("owner", "host", release, store)
                else:
                    self.assertEqual(self.consult.call("owner", "host", release, store), {"state": "closed"})

    def test_uncertain_failures_close_channels_and_do_not_exhaust_slots(self):
        store = fresh_store(self.root/"uncertain.sqlite3")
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
            store = fresh_store(self.root/"sweep-db.sqlite3")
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
                store = fresh_store(self.root/f"sweep-only-{uncertain}.sqlite3")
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
            store = fresh_store(self.root/"sweep-close.sqlite3")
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
        store = fresh_store(self.root/"lock-release.sqlite3")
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
        store = fresh_store(self.root/"lock-sweep.sqlite3")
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
        store = fresh_store(self.root/"followup-dirty.sqlite3")
        r1 = hex_id(1)
        with patch.object(store, "cache_put", side_effect=sqlite3.OperationalError("database is locked")):
            first = self.consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(101)), store)
            self.assertEqual(first, {"text": "Answer", "state": "answered", "model": windows.ASTRA})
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

    def test_start_locks_down_permissions_features_and_mcp_servers(self):
        self.codex_home.mkdir()
        cfg_file = self.codex_home/"config.toml"
        cfg_file.write_text('[mcp_servers.plain]\ncommand="x"\n[mcp_servers."docs.example"]\ncommand="x"\n')
        host_root = str(targets.TARGETS["host"].folder)
        with patch.object(stand_in, "reserved", lambda top=Path("/etc"): ["/etc/shadow-copy"]):
            reply = self.consult.call("owner", "host", ask_body(1))
        self.assertEqual(reply, {"text": "Answer", "state": "answered", "model": windows.ASTRA})
        started = self.factory.starts[-1]
        self.assertNotIn("sandbox", started)
        self.assertNotIn("approvalsReviewer", started)
        self.assertEqual(started["permissions"], temporary.PROFILE)
        self.assertEqual(started["approvalPolicy"], "never")
        cfg = started["config"]
        self.assertEqual(cfg["default_permissions"], temporary.PROFILE)
        fs = cfg["permissions"][temporary.PROFILE]["filesystem"]
        self.assertEqual(fs, {":minimal": "read", "/etc/shadow-copy": "deny"})
        self.assertNotIn(host_root, fs)
        self.assertNotIn(str(Path.home()), fs)
        self.assertEqual(cfg["permissions"][temporary.PROFILE]["network"], {"enabled": False})
        self.assertEqual(cfg["projects"], {host_root: {"trust_level": "untrusted"}})
        self.assertEqual(cfg["web_search"], "disabled")
        for name in ("shell_tool", "apps", "plugins", "browser_use", "browser_use_external", "computer_use"):
            self.assertIs(cfg[f"features.{name}"], False)
        self.assertEqual(cfg["mcp_servers"], {"docs.example": {"enabled": False}, "plain": {"enabled": False}})
        self.assertEqual([m for m, _ in self.factory.rooms[-1].calls][:3],
                         ["mcpServerStatus/list", "thread/start", "account/read"])
        # Verify the launch -c flags disable all connectors, features, network, and open only :minimal.
        cli = self.factory.launches[-1]
        self.assertEqual(cli[::2], ["-c"]*(len(cli)//2))
        parsed = tomllib.loads("\n".join(cli[1::2]))
        self.assertEqual(parsed["default_permissions"], temporary.PROFILE)
        self.assertEqual(parsed["approval_policy"], "never")
        self.assertEqual(parsed["web_search"], "disabled")
        self.assertIs(parsed["check_for_update_on_startup"], False)
        self.assertEqual(parsed["shell_environment_policy"], {"inherit": "core"})
        self.assertEqual(parsed["features"], {name: False for name in temporary.DISABLED})
        self.assertEqual(parsed["mcp_servers"], {"docs.example": {"enabled": False}, "plain": {"enabled": False}})
        self.assertEqual(parsed["permissions"][temporary.PROFILE]["filesystem"], {":minimal": "read", "/etc/shadow-copy": "deny"})
        self.assertEqual(parsed["permissions"][temporary.PROFILE]["network"], {"enabled": False})
        self.assertEqual(parsed["projects"], {host_root: {"trust_level": "untrusted"}})
        # Without launch -c flags (as on the shared daemon), configured connectors show active and fail closed.
        self.assertTrue(any(row["tools"] for row in mcp_status_from_flags(None)["data"]))

        # Switched-off MCP server entries are accepted; active, errored, paginated or malformed ones fail closed before thread/start.
        off = {"name": "docs.example", "serverInfo": None, "serverCapabilities": None, "tools": {},
               "toolsError": None, "resources": [], "resourceTemplates": []}
        self.factory.specs.append({"mcp": {"data": [off], "nextCursor": None}})
        self.assertEqual(self.consult.call("owner", "host", ask_body(2))["state"], "answered")
        bad_mcp = ({"data": [{**off, "tools": {"read_file": {}}}]}, {"data": [{**off, "serverInfo": {"name": "x"}}]},
                   {"data": [{**off, "toolsError": "failed"}]}, {"data": [], "nextCursor": "p2"}, {}, {"data": None}, {"data": [{}]})
        for n, listed in enumerate(bad_mcp, 10):
            before = len(self.factory.starts)
            self.factory.specs.append({"mcp": listed})
            with self.assertRaises(Problem) as err:
                self.consult.call("owner", "host", ask_body(n))
            self.assertEqual((err.exception.status, len(self.factory.starts), self.factory.rooms[-1].exits), (409, before, 1))

        # Unconfirmed profile, approvalPolicy, sandbox type, network, writableRoots or fullAccess fail closed.
        relaxed = ({"activePermissionProfile": None}, {"activePermissionProfile": {"id": "other"}},
                   {"approvalPolicy": "on-request"}, {"sandbox": {"type": "workspaceWrite", "networkAccess": False}},
                   {"sandbox": {"type": "readOnly", "networkAccess": True}},
                   {"sandbox": {"type": "readOnly", "networkAccess": False, "writableRoots": ["/tmp"]}},
                   {"sandbox": {"type": "readOnly", "networkAccess": False, "access": {"type": "restricted", "readableRoots": ["/srv/project"]}}},
                   {"sandbox": {"type": "readOnly", "networkAccess": False, "access": {"type": "fullAccess"}}})
        for n, override in enumerate(relaxed, 20):
            self.factory.specs.append({"start_reply": override})
            with self.assertRaises(Problem) as err:
                self.consult.call("owner", "host", ask_body(n))
            self.assertEqual((err.exception.status, self.factory.rooms[-1].exits), (409, 1))

        # Unreadable/malformed Codex settings fail closed without opening a thread.
        cfg_file.write_text("[[broken")
        before = len(self.factory.starts)
        with self.assertRaises(Problem) as broken:
            self.consult.call("owner", "host", ask_body(30))
        self.assertEqual((broken.exception.status, len(self.factory.starts)), (409, before))

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_launch_spawns_isolated_codex_subprocess_with_disabled_connectors(self):
        self.assertIs(Consultations().runner, temporary.launch)
        self.codex_home.mkdir()
        (self.codex_home/"config.toml").write_text('[mcp_servers."docs.example"]\ncommand="x"\n')
        spawned = []

        class FakeSubprocess:
            def __init__(self, command, cwd, env, mcp_override=None):
                self.command, self.cwd, self.env = command, cwd, env
                self.mcp_override = mcp_override
                self.methods = []
                self.out = queue.Queue()
                self.stdin_closed = self.terminated = self.waited = False
                self._code = None
                self.stdin = self

            def write(self, line):
                msg = json.loads(line)
                method = msg["method"]
                self.methods.append(method)
                if "id" not in msg:
                    return len(line)
                rid, params = msg["id"], msg.get("params") or {}
                if method == "initialize":
                    res = {}
                elif method == "mcpServerStatus/list":
                    res = self.mcp_override if self.mcp_override is not None else mcp_status_from_flags(self.command)
                elif method == "thread/start":
                    res = {"thread": {"id": "iso-thread-1", "ephemeral": True, "archived": False, "parentThreadId": None,
                                      "cwd": params["cwd"], "status": {"type": "idle"}},
                           "model": params["model"],
                           "activePermissionProfile": {"id": params.get("permissions")},
                           "approvalPolicy": params.get("approvalPolicy"),
                           "sandbox": {"type": "readOnly", "networkAccess": False}}
                elif method == "account/read":
                    res = {"account": {"type": "chatgpt"}}
                elif method == "turn/start":
                    self.out.put(json.dumps({"id": rid, "result": {"turn": {"id": "iso-turn-1"}}})+"\n")
                    self.out.put(json.dumps({"method": "item/completed", "params": {
                        "threadId": "iso-thread-1", "turnId": "iso-turn-1",
                        "item": {"type": "agentMessage", "text": "Isolated answer"}}})+"\n")
                    self.out.put(json.dumps({"method": "turn/completed", "params": {
                        "threadId": "iso-thread-1", "turn": {"id": "iso-turn-1", "status": "completed"}}})+"\n")
                    return len(line)
                elif method == "thread/unsubscribe":
                    res = {"status": "unsubscribed"}
                else:
                    raise AssertionError(f"unexpected subprocess RPC {method}")
                self.out.put(json.dumps({"id": rid, "result": res})+"\n")
                return len(line)

            def flush(self):
                pass

            def close(self):
                self.stdin_closed = True
                self.out.put(None)

            @property
            def stdout(self):
                out_q = self.out
                class Out:
                    def __iter__(_):
                        while (item := out_q.get()) is not None:
                            yield item

                    def close(_):
                        out_q.put(None)
                return Out()

            def poll(self):
                return self._code

            def terminate(self):
                self.terminated = True
                self._code = 0
                self.out.put(None)

            def kill(self):
                self.terminate()

            def wait(self, timeout=None):
                self.waited = True
                self._code = 0
                return 0

        overrides = [None, {"data": [{"name": "docs.example", "toolsError": "still active"}], "nextCursor": None}]

        def fake_spawn(command, **kwargs):
            child = FakeSubprocess(command, kwargs["cwd"], kwargs["env"], overrides.pop(0))
            spawned.append(child)
            return child

        consult = Consultations(factory=self.factory, clock=self.clock, timeout=1800,
                                runner=lambda root, cli: temporary.launch(root, cli, spawn=fake_spawn))
        r1 = hex_id(1)
        reply = consult.call("owner", "host", ask_body(1, room=r1))
        self.assertEqual(reply, {"text": "Isolated answer", "state": "answered", "model": windows.ASTRA})
        proc = spawned[0]
        self.assertEqual(proc.command[:len(stand_in.TIED)+2], [*stand_in.TIED, str(stand_in.CODEX), "app-server"])
        self.assertEqual((proc.cwd, proc.env["CODEX_HOME"]), (str(targets.TARGETS["host"].folder), str(self.codex_home)))
        self.assertEqual(proc.methods, ["initialize", "initialized", "mcpServerStatus/list", "thread/start", "account/read", "turn/start"])
        self.assertEqual(consult.call("owner", "host", {"op": "release", "room": r1}), {"state": "closed"})
        self.assertEqual(proc.methods[-1], "thread/unsubscribe")
        self.assertEqual((proc.stdin_closed, proc.terminated, proc.waited), (True, True, True))

        # Active/errored MCP server in the subprocess still fails closed with 409 and reaps the subprocess before thread/start.
        with self.assertRaises(Problem) as blocked:
            consult.call("owner", "host", ask_body(2))
        self.assertEqual(blocked.exception.status, 409)
        bad_proc = spawned[1]
        self.assertEqual(bad_proc.methods, ["initialize", "initialized", "mcpServerStatus/list"])
        self.assertEqual((bad_proc.stdin_closed, bad_proc.terminated, bad_proc.waited), (True, True, True))

    @unittest.skipUnless(stand_in.TIED and Path(stand_in.TIED[0]).exists(), "needs setpriv")
    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_real_setpriv_subprocess_survives_request_thread_exit(self):
        fake_codex = self.root/"fake-codex"
        fake_codex.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    if not line.strip(): continue\n"
            "    msg = json.loads(line)\n"
            "    if 'id' not in msg: continue\n"
            "    rid, method, p = msg['id'], msg['method'], msg.get('params') or {}\n"
            "    if method == 'initialize': res = {}\n"
            "    elif method == 'mcpServerStatus/list': res = {'data': [], 'nextCursor': None}\n"
            "    elif method == 'thread/start':\n"
            "        res = {'thread': {'id': 'real-t1', 'ephemeral': True, 'archived': False, 'parentThreadId': None,\n"
            "                          'cwd': p['cwd'], 'status': {'type': 'idle'}},\n"
            "               'model': p['model'], 'activePermissionProfile': {'id': p.get('permissions')},\n"
            "               'approvalPolicy': p.get('approvalPolicy'), 'sandbox': {'type': 'readOnly', 'networkAccess': False}}\n"
            "    elif method == 'account/read': res = {'account': {'type': 'chatgpt'}}\n"
            "    elif method == 'turn/start':\n"
            "        tid = f'turn-{rid}'\n"
            "        print(json.dumps({'id': rid, 'result': {'turn': {'id': tid}}}), flush=True)\n"
            "        print(json.dumps({'method': 'item/completed', 'params': {'threadId': 'real-t1', 'turnId': tid,\n"
            "                          'item': {'type': 'agentMessage', 'text': 'Reply: '+p['input'][0]['text']}}}), flush=True)\n"
            "        print(json.dumps({'method': 'turn/completed', 'params': {'threadId': 'real-t1', 'turn': {'id': tid, 'status': 'completed'}}}), flush=True)\n"
            "        continue\n"
            "    elif method == 'thread/unsubscribe': res = {'status': 'unsubscribed'}\n"
            "    else: res = {}\n"
            "    print(json.dumps({'id': rid, 'result': res}), flush=True)\n"
        )
        fake_codex.chmod(0o755)
        store = fresh_store(self.root/"real-proc.sqlite3")
        consult = Consultations(factory=self.factory, clock=self.clock, timeout=1800, runner=temporary.launch)
        r1 = hex_id(1)
        out1, out2 = {}, {}

        def turn1():
            out1["tid"] = threading.get_native_id()
            try:
                out1["reply"] = consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(101), text="First"), store)
            except BaseException as exc:
                out1["error"] = exc

        def turn2():
            try:
                out2["reply"] = consult.call("owner", "host", ask_body(1, room=r1, req=hex_id(102), text="Second"), store)
                out2["release"] = consult.call("owner", "host", {"op": "release", "room": r1}, store)
            except BaseException as exc:
                out2["error"] = exc

        with patch.object(stand_in, "CODEX", fake_codex):
            t1 = threading.Thread(target=turn1)
            t1.start()
            t1.join(10)
            self.assertNotIn("error", out1)
            self.assertEqual(out1["reply"], {"text": "Reply: First", "state": "answered", "model": windows.ASTRA})
            room = consult.rooms[("owner", "host", r1)]
            child, channel = room.client.child, room.channel
            try:
                # Wait until the kernel has finished tearing down t1 (when PR_SET_PDEATHSIG would fire if tied to t1).
                task = Path("/proc/self/task")/str(out1["tid"])
                if Path("/proc/self/task").is_dir():
                    for _ in range(500):
                        if not task.exists():
                            break
                        time.sleep(0.002)
                self.assertIsNone(child.poll())
                t2 = threading.Thread(target=turn2)
                t2.start()
                t2.join(10)
            finally:
                if room.channel is channel:
                    channel.__exit__(None, None, None)
        self.assertNotIn("error", out2)
        self.assertEqual(out2["reply"], {"text": "Reply: Second", "state": "answered", "model": windows.ASTRA})
        self.assertEqual(out2["release"], {"state": "closed"})
        self.assertIsNotNone(child.poll())
        _, meta = store.cache(temporary.prefix("owner", "host")+r1)
        self.assertEqual((meta["state"], meta["archived"]), ("released", True))

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_post_start_pre_send_and_turn_failures_close_subprocess_and_allow_archiving(self):
        store = fresh_store(self.root/"post-start-fail.sqlite3")
        consult = self.consult

        class LocalOwner(gateway.OwnerHandler):
            gateway = gateway.Gateway(lambda payload: iter([{"error": "offline"}]))
            consultations = consult

            def trust(self):
                pass

        # 1. Follow-up fails in account/read (dead subprocess) before turn/start: closes channel, frees slot, release returns 200.
        r1 = hex_id(1)
        checks = [0]
        def fail_second_account():
            checks[0] += 1
            if checks[0] == 1:
                return {"account": {"type": "chatgpt"}}
            raise OSError("disconnected")
        self.factory.specs.append({"on_account": fail_second_account})
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(101))}, store)[0], 200)
        client1 = self.factory.rooms[-1]
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(102))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (503, False, True))
        room1 = consult.rooms[("owner", "host", r1)]
        self.assertEqual((client1.exits, room1.client, room1.uncertain), (1, None, False))
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "released")
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r1}, store),
                         (200, {"state": "closed"}))

        # 2. First turn fails in subscribed(client) (409) after start(): closes channel, records state='failed', archivable.
        r2 = hex_id(2)
        self.factory.specs.append({"on_account": lambda: {"account": None}})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(2, room=r2, req=hex_id(103))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (409, False, True))
        client2 = self.factory.rooms[-1]
        self.assertEqual((client2.exits, consult.rooms[("owner", "host", r2)].client), (1, None))
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r2)[1]["state"], "failed")
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r2}, store),
                         (200, {"state": "closed"}))

        # 3. First turn completes with status='failed' (503, uncertain=False): closes channel, records state='failed', archivable.
        r3 = hex_id(3)
        self.factory.specs.append({"events": lambda tid: [{"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": "turn-1", "status": "failed"}}}]})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(3, room=r3, req=hex_id(104))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (503, False, True))
        client3 = self.factory.rooms[-1]
        self.assertEqual((client3.exits, consult.rooms[("owner", "host", r3)].client), (1, None))
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r3)[1]["state"], "failed")
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r3}, store),
                         (200, {"state": "closed"}))

    def test_device_handler_sqlite_lock_marks_consult_not_uncertain(self):
        store = fresh_store(self.root/"device-lock.sqlite3")
        devices.prepare(store)
        key = devices.redeem(store, devices.make_code(store), "test", ())
        gate_door = door.Door(store, "http://127.0.0.1:8190")
        consult = self.consult

        class LocalDevice(door.DeviceHandler):
            door = gate_door
            consultations = consult

        def post_device(path, data):
            payload = json.dumps(data).encode()
            lines = [f"POST {path} HTTP/1.1", "Host: 127.0.0.1:8190", "Origin: http://127.0.0.1:8190",
                     "Sec-Fetch-Site: same-origin", "X-Hub: 1", f"Cookie: {gate_door.cookie}={key}",
                     "Content-Type: application/json", f"Content-Length: {len(payload)}"]
            sock = MemorySocket(("\r\n".join(lines)+"\r\n\r\n").encode()+payload)
            LocalDevice(sock, ("local", 0), SimpleNamespace(cfg={"owners": ["owner"]}, store=store))
            head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
            return int(head.split()[1]), json.loads(body)

        # 1. SQLite lock during DeviceHandler.parse_request() -> door.known().
        with patch.object(devices, "find", side_effect=sqlite3.OperationalError("database is locked")):
            code, body = post_device("/controller/consult", {"target": "host", **ask_body(1, room=hex_id(1), req=hex_id(101))})
            self.assertEqual((code, body), (503, {"error": door.BUSY, "uncertain": False, "recorded": False}))
            code, other = post_device("/controller/plugins", {"id": "language", "parts": {"prompts": True, "shown": False}})
            self.assertEqual((code, other), (503, {"error": door.BUSY}))

        # 2. SQLite lock during Body.read() after parse_request() succeeded.
        real_find = devices.find
        for path, data, expected in (
            ("/controller/consult", {"target": "host", **ask_body(1, room=hex_id(1), req=hex_id(101))},
             {"error": door.BUSY, "uncertain": False, "recorded": False}),
            ("/controller/plugins", {"id": "language", "parts": {"prompts": True, "shown": False}},
             {"error": door.BUSY}),
        ):
            seen = [0]
            def fail_on_body(*args, real=real_find, count=seen):
                count[0] += 1
                if count[0] == 2:
                    raise sqlite3.OperationalError("database is locked")
                return real(*args)
            with patch.object(devices, "find", side_effect=fail_on_body):
                self.assertEqual(post_device(path, data), (503, expected))

        # 3. Once unlocked, the same DeviceHandler answers /controller/consult normally.
        code, grant = post_device("/controller/consult", {"target": "host", "op": "ticket"})
        self.assertEqual(code, 200)
        self.assertEqual(post_device("/controller/consult", {"target": "host", **grant, **ask_body(2, room=hex_id(2), req=hex_id(102))}),
                         (200, {"text": "Answer", "state": "answered", "model": windows.ASTRA}))

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_consult_error_flags_and_pre_send_archiving(self):
        store = fresh_store(self.root/"error-flags.sqlite3")
        consult = self.consult

        class LocalOwner(gateway.OwnerHandler):
            gateway = gateway.Gateway(lambda payload: iter([{"error": "offline"}]))
            consultations = consult

            def trust(self):
                pass

        # 1. Pre-send 409 from start() (active MCP server): uncertain=False, recorded=True, archivable via op="release".
        r1 = hex_id(1)
        self.factory.specs.append({"mcp": {"data": [{"name": "srv", "tools": {"t": {}}}], "nextCursor": None}})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(101))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (409, False, True))
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r1}, store),
                         (200, {"state": "closed"}))

        # 2. Pre-send 503 from start() RPC/socket error before turn/start: uncertain=False, recorded=True, archivable.
        r2 = hex_id(2)
        self.factory.specs.append({"start_error": OSError("spawn failed")})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(2, room=r2, req=hex_id(102))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (503, False, True))
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r2}, store),
                         (200, {"state": "closed"}))

        # 3. Pre-send 503 from SQLite lock on pre-ask claim_index: uncertain=False, recorded=False.
        r3 = hex_id(3)
        with patch.object(store, "claim_index", side_effect=sqlite3.OperationalError("database is locked")):
            code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(3, room=r3, req=hex_id(103))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (503, False, False))

        # 4. Pre-send 409 on follow-up to an idle-closed room: uncertain=False, recorded=True, archivable.
        r4 = hex_id(4)
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(4, room=r4, req=hex_id(104))}, store)[0], 200)
        self.clock.advance(1800)
        consult.sweep()
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(4, room=r4, req=hex_id(105))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (409, False, True))
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r4}, store),
                         (200, {"state": "closed"}))

        # 5. Pre-send 409 on claim_index duplicate across restart: uncertain=False, recorded=False.
        restarted = Consultations(factory=Factory(), clock=Clock(), timeout=1800)
        class RestartedOwner(LocalOwner):
            consultations = restarted
        code, body = post_http(RestartedOwner, "/controller/consult", {"target": "host", **ask_body(4, room=r4, req=hex_id(106))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (409, False, False))

        # 6. Mid-turn 409 (permission request) and mid-turn 503 (timeout): uncertain=True, recorded=True, release refused.
        r5, r6 = hex_id(5), hex_id(6)
        self.factory.specs.append({"events": lambda tid: [{"id": 1, "method": "item/commandExecution/requestApproval", "params": {"threadId": tid}}]})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(5, room=r5, req=hex_id(107))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (409, True, True))
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r5}, store)[0], 409)

        self.factory.specs.append({"events": [lambda: (self.clock.advance(200), None)[1]]})
        code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(6, room=r6, req=hex_id(108))}, store)
        self.assertEqual((code, body["uncertain"], body["recorded"]), (503, True, True))
        self.assertEqual(post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r6}, store)[0], 409)

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_offline_draft_ticket_only_admits_speech_and_its_own_translation(self):
        store = fresh_store(self.root/"draft.sqlite3")
        class Offline(gateway.OwnerHandler):
            gateway = gateway.Gateway(lambda payload: self.fail("asked for a live seat"))

        def post(path, body, headers=("Origin: http://localhost:8190",)):
            return post_http(Offline, "/controller/"+path, {"target": "host", **body}, store, headers)

        with (patch.object(gateway, "HOST", "localhost:8190"), patch.object(gateway, "ORIGIN", "http://localhost:8190"),
              patch.object(gateway.plugins, "language", return_value="en"),
              patch.object(gateway.speech, "transcribe", return_value="Hello") as local,
              patch.object(english, "prompt", return_value={"text": "Hello"}) as translate):
            self.assertEqual(post("status", {"voice": "new project"}, ())[0], 403)
            for about in ("host", "new project", "unknown"):
                code, data = post("status", {"voice": about})
                self.assertEqual(code, 200)
                key = data["ticket"]
                with self.assertRaises(Problem):
                    Offline.gateway.admit("owner", key)
                self.assertNotIn(key, Offline.gateway.consult_grants)
                audio = {"ticket": key, "audio": "AAAA"}
                with self.assertRaises(Problem):
                    Offline.gateway.voice("other", audio)
                self.assertEqual(post("voice", audio), (200, {"text": "Hello"}))
                words = {"ticket": key, "text": "Hello", "about": about}
                self.assertEqual(post("voice", {**words, "about": "other"})[0], 409)
                self.assertEqual(post("voice", words)[0], 200)
                self.assertEqual(translate.call_args.args[1], about != "host")
                with patch.object(gateway.time, "monotonic", return_value=10**12):
                    with self.assertRaises(Problem):
                        Offline.gateway.voice("owner", audio)
            self.assertEqual((local.call_count, translate.call_count), (3, 3))

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_consult_tickets_work_without_a_controller_seat(self):
        store = fresh_store(self.root/"no-claude.sqlite3")
        consult = self.consult

        class OfflineSeat(gateway.OwnerHandler):
            gateway = gateway.Gateway(lambda payload: iter([{"error": "offline"}]))
            consultations = consult

        with patch.object(gateway, "HOST", "localhost:8190"), patch.object(gateway, "ORIGIN", "http://localhost:8190"):
            good_headers = ("Origin: http://localhost:8190", "Sec-Fetch-Site: same-origin")
            # Controller seat is offline, so /controller/status returns 503.
            code, down = post_http(OfflineSeat, "/controller/status", {"target": "host", "renew": True}, store, good_headers)
            self.assertEqual(code, 503)
            # The quick question has its own ticket even when the seat is offline.
            code, catalog = post_http(OfflineSeat, "/controller/consult", {"target": "host", "op": "models"}, store, good_headers)
            self.assertEqual((code, catalog["models"]), (200, [windows.ASTRA]))
            r1 = hex_id(1)
            code, reply = post_http(OfflineSeat, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(101))},
                                    store, good_headers)
            self.assertEqual((code, reply), (200, {"text": "Answer", "state": "answered", "model": windows.ASTRA}))
            # Replay with the same request id is still rejected with 409.
            code, _ = post_http(OfflineSeat, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(101))},
                                store, good_headers)
            self.assertEqual(code, 409)
            # Ticket checks still apply when the seat is offline.
            followup = {"target": "host", **ask_body(1, room=r1, req=hex_id(102))}
            self.assertEqual(post_http(OfflineSeat, "/controller/consult", followup, store, good_headers, renew=False)[0], 400)
            self.assertEqual(post_http(OfflineSeat, "/controller/consult", {**followup, "ticket": "old-ticket"}, store, good_headers)[0], 409)
            def ticket():
                code, data = post_http(OfflineSeat, "/controller/consult", {"target": "host", "op": "ticket"}, store, good_headers)
                self.assertEqual(code, 200)
                return data["ticket"]
            valid = ticket()
            with self.assertRaises(Problem):
                OfflineSeat.gateway.admit("owner", valid)
            with self.assertRaises(Problem):
                OfflineSeat.gateway.voice("owner", {"ticket": valid, "audio": "AAAA"})
            with self.assertRaises(Problem):
                OfflineSeat.gateway.voice("other", {"ticket": valid, "text": "Hello", "about": "host"})
            code, follow = post_http(OfflineSeat, "/controller/consult",
                                     {"target": "host", "ticket": valid, **ask_body(1, room=r1, req=hex_id(102))},
                                     store, good_headers)
            self.assertEqual((code, follow["state"]), (200, "answered"))
            again = {**followup, "request": hex_id(120), "ticket": valid}
            self.assertEqual(post_http(OfflineSeat, "/controller/consult", again, store, good_headers)[0], 409)
            code, _ = post_http(OfflineSeat, "/controller/consult",
                                {"target": "host", "ticket": 123, **ask_body(1, room=r1, req=hex_id(103))},
                                store, good_headers)
            self.assertEqual(code, 400)
            # Untrusted origin is still refused by OwnerHandler.trust().
            code, _ = post_http(OfflineSeat, "/controller/consult", {"target": "host", **ask_body(2, room=hex_id(2), req=hex_id(104))},
                                store, ("Origin: https://evil.example", "Sec-Fetch-Site: cross-site"), renew=False)
            self.assertEqual(code, 403)
            # Chinese-to-English /controller/voice translation works with a scoped ticket while Claude is offline.
            plugins.save(store, "owner", {"id": "language", "parts": {"prompts": True, "shown": False}})
            with patch.object(gateway.english, "prompt", return_value={"text": "English question", "by": "DeepSeek"}) as turn:
                text = {"target": "host", "text": "Hello", "about": "host"}
                self.assertEqual(post_http(OfflineSeat, "/controller/voice", text, store, good_headers)[0], 400)
                code, voice = post_http(OfflineSeat, "/controller/voice", {**text, "ticket": ticket()},
                                        store, good_headers)
                self.assertEqual((code, voice), (200, {"text": "English question", "by": "DeepSeek"}))
                self.assertEqual(turn.call_args.args[:3], ("Hello", False, False))
                # Bad ticket or ticketless audio remain rejected.
                code, _ = post_http(OfflineSeat, "/controller/voice", {"target": "host", "ticket": "bad", "text": "Hello", "about": "host"},
                                    store, good_headers)
                self.assertEqual(code, 409)
                code, _ = post_http(OfflineSeat, "/controller/voice", {"target": "host", "audio": "AAAA"}, store, good_headers)
                self.assertEqual(code, 400)
            code, closed = post_http(OfflineSeat, "/controller/consult", {"target": "host", "op": "release", "room": r1},
                                     store, good_headers)
            self.assertEqual((code, closed), (200, {"state": "closed"}))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_ultra_consult_sends_without_controller_status_and_allows_archiving_pre_send_errors(self):
        source = (STATIC/"ultra.js").read_text()
        post_start = source.index("async function post(")
        post_block = source[post_start:source.index("\nconst requests=", post_start)]
        own_start = source.index("function ownWords(")
        own_block = source[own_start:source.index("\nasync function chooseAgent()", own_start)]
        rel_start = source.index("async function release(t){")
        consult_block = source[rel_start:source.index("\nconst former=", source.index("function consult(t){", rel_start))]
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder/"package.json").write_text('{"type":"module"}')
        for name in ("ui.js", "prompts.js", "lang.js"):
            shutil.copy(STATIC/name, folder/name)
        page_words(folder)
        (folder/"shown.js").write_text("export const asIs=()=>false,chineseView=false;")
        script = f"""
globalThis.document = {{
  documentElement: {{lang: "en", dataset: {{hub: "test", prompts: "en"}}}},
  createElement: () => ({{type: "", className: "", textContent: "", title: "", setAttribute() {{}}}}),
}};
globalThis.addEventListener = () => {{}};
if (globalThis.AbortSignal) Object.defineProperty(AbortSignal, "timeout", {{configurable: true, writable: true, value: () => undefined}});
const realSetTimeout = globalThis.setTimeout, pauses = [];
globalThis.setTimeout = (fn, ms = 0, ...args) => {{
  if (ms <= 10000) {{ pauses.push(ms); return realSetTimeout(fn, 0, ...args); }}
  return realSetTimeout(fn, ms, ...args);
}};
const {{tr, say}} = await import("./lang.js");
const {{answer, patience, reach}} = await import("./ui.js"), serverNow = () => Date.now();
const {{gate, promptSwitch, tongue}} = await import("./prompts.js");

const calls = [], toasts = [];
let mode = "ok", space = "host", current = "", draftEl = null;
const esc = s => String(s ?? ""), when = () => "now", face = () => "", empty = s => s;
const topic = () => {{}}, menu = () => ({{querySelector: () => ({{}})}}), sheet = {{close() {{}}}}, rail = () => {{}};
const askedAt = t => "consult/" + t.space + "/" + t.id;
const whenShown = () => {{}}, richText = () => {{}}, other = () => "";
const askNew = () => {{}}, propose = () => {{}}, go = () => {{}}, chatPath = s => "chat/" + s;
const sendKeys = () => {{}}, stayAsked = () => {{}}, uid = () => "b".repeat(32);
const guarded = fn => fn, toast = msg => toasts.push(msg);
const makeDraftEl = (value = "") => {{
  const listeners = [];
  return {{
    value, maxLength: 4000, readOnly: false, oninput: null,
    addEventListener(k, fn) {{ if (k === "input") listeners.push(fn); }},
    dispatchEvent(ev) {{ if (ev.type === "input") {{ for (const fn of listeners) fn(ev); this.oninput?.(ev); }} }},
    focus() {{}},
  }};
}};
const view = {{
  _html: "",
  get innerHTML() {{ return this._html; }},
  set innerHTML(v) {{
    this._html = v;
    const m = /<textarea[^>]*id="draft"[^>]*>([^<]*)<\\/textarea>/.exec(v);
    draftEl = m ? makeDraftEl(m[1]) : null;
  }},
  querySelectorAll: () => [],
}};
const flow = {{scrollTop: 0, scrollHeight: 0}}, form = {{onsubmit: null}};
const swapEl = {{hidden: true, textContent: "", onclick: null}}, hintEl = {{textContent: ""}};
const underEl = {{querySelector: sel => sel === ".c-swap" ? swapEl : hintEl}}, tongueEl = {{replaceWith() {{}}}};
const $ = sel => ({{
  "#flow": flow, "#compose": form, "#draft": draftEl,
  ".c-under": underEl, ".c-tongue": tongueEl,
}})[sel] ?? null;

const resp = (status, body) => ({{
  ok: status >= 200 && status < 300, status,
  headers: {{get: k => k.toLowerCase() === "content-type" ? "application/json" : null}},
  json: async () => body,
}});
globalThis.fetch = async (url, opts) => {{
  const body = JSON.parse(opts.body);
  calls.push({{url, body}});
  if (url === "/controller/status") return resp(503, {{error: "Claude seat offline"}});
  if (url === "/controller/consult" && body.op === "ticket") return resp(200, {{ticket: "quick"}});
  if (url === "/controller/voice") {{
    if (body.ticket !== "quick") return resp(409, {{error: "Please connect again"}});
    return resp(200, {{text: "Translated question"}});
  }}
  if (url === "/controller/consult" && body.op === "ask") {{
    if (mode === "409-pre") return resp(409, {{error: "Limits not confirmed. Nothing was sent.", uncertain: false, recorded: true}});
    if (mode === "503-pre") return resp(503, {{error: "Busy", uncertain: false, recorded: false}});
    if (mode === "401") return resp(401, {{error: "Sign in again"}});
    if (mode === "400") return resp(400, {{error: "All quick questions are in use"}});
    if (mode === "409-mid") return resp(409, {{error: "Permission request", uncertain: true, recorded: true}});
    if (mode === "503-mid") return resp(503, {{error: "Connection lost", uncertain: true, recorded: true}});
    if (mode === "net") throw new TypeError("network down");
    return resp(200, {{text: "Codex answer", state: "answered", model: body.model}});
  }}
  if (url === "/controller/consult" && body.op === "release") return resp(200, {{state: "closed"}});
  throw new Error("unexpected " + url);
}};
{post_block}
{own_block}
{consult_block}

const makeRoom = (n, draft = "Question " + n) => ({{
  id: String(n).padStart(32, "0"), space: "host", model: "gpt-6.3-astra",
  title: "New question", messages: [], draft, status: "No helper started",
}});
const runAsk = async (t, nextMode) => {{
  calls.length = 0; pauses.length = 0; mode = nextMode;
  current = askedAt(t);
  consult(t);
  await form.onsubmit({{preventDefault() {{}}}});
  return {{
    status: t.status, uncertain: !!t.uncertain, closed: !!t.closed, started: !!t.started,
    problem: t.problem || "", messages: t.messages.map(m => m.text),
    calls: [...calls], pauses: [...pauses],
  }};
}};
const tryRelease = async t => {{
  const before = calls.length;
  try {{
    await release(t);
    return {{ok: true, archived: !!t.archived, status: t.status, serverCalled: calls.length > before, lastOp: calls.at(-1)?.body?.op || ""}};
  }} catch (err) {{
    return {{ok: false, error: err.message}};
  }}
}};

// 1. Chinese quick question while Claude seat is offline uses a scoped ticket for translation and another one to ask.
const t1 = makeRoom(1, "\\u8fd9\\u662f\\u4ec0\\u4e48\\u610f\\u601d");
const zhOk = await runAsk(t1, "ok");
const zhRel = await tryRelease(t1);

// 2. Pre-send 409 (uncertain=false, recorded=true): not locked, release() archives the recorded row on the server.
const t2 = makeRoom(2);
const pre409 = await runAsk(t2, "409-pre");
const rel409 = await tryRelease(t2);

// 3. Pre-send 503 from SQLite lock (uncertain=false, recorded=false): not locked, release() archives locally.
const t3 = makeRoom(3);
const pre503 = await runAsk(t3, "503-pre");
const rel503 = await tryRelease(t3);

// 4. HTTP 401 from removed device (no uncertain/recorded): not locked, release() archives locally.
const t4 = makeRoom(4);
const pre401 = await runAsk(t4, "401");
const rel401 = await tryRelease(t4);

// 5. HTTP 400 on fresh room and on already-started follow-up.
const t5 = makeRoom(5);
const pre400 = await runAsk(t5, "400");
const rel400 = await tryRelease(t5);
const t6 = {{...makeRoom(6), started: true, status: "Answered", messages: [{{sender: "You", text: "Hi"}}, {{sender: "gpt-6.3-astra", text: "Hello", model: true}}]}};
const follow400 = await runAsk(t6, "400");
const relFollow400 = await tryRelease(t6);

// 6. Mid-turn 409, mid-turn 503, and network drop remain uncertain and refuse release().
const t7 = makeRoom(7), mid409 = await runAsk(t7, "409-mid"), relMid409 = await tryRelease(t7);
const t8 = makeRoom(8), mid503 = await runAsk(t8, "503-mid"), relMid503 = await tryRelease(t8);
const t9 = makeRoom(9), netDrop = await runAsk(t9, "net"), relNet = await tryRelease(t9);

console.log(JSON.stringify({{zhOk, zhRel, pre409, rel409, pre503, rel503, pre401, rel401, pre400, rel400, follow400, relFollow400,
  mid409, relMid409, mid503, relMid503, netDrop, relNet}}));
process.exit(0);
"""
        (folder/"run.mjs").write_text(script)
        run = subprocess.run([shutil.which("node"), "run.mjs"], cwd=folder, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)

        self.assertEqual((out["zhOk"]["status"], out["zhOk"]["uncertain"], out["zhOk"]["closed"], out["zhOk"]["started"]),
                         ("Answered", False, False, True))
        self.assertEqual(out["zhOk"]["pauses"], [])
        calls = out["zhOk"]["calls"]
        self.assertEqual([c["url"] for c in calls], ["/controller/consult", "/controller/voice", "/controller/consult", "/controller/consult"])
        self.assertEqual([c["body"].get("op") for c in calls], ["ticket", None, "ticket", "ask"])
        self.assertEqual([calls[i]["body"]["ticket"] for i in (1, 3)], ["quick", "quick"])
        self.assertEqual(calls[3]["body"]["text"], "Translated question")
        self.assertEqual(out["zhOk"]["messages"], ["Translated question", "Codex answer"])
        self.assertEqual(out["zhRel"], {"ok": True, "archived": True, "status": "Ended", "serverCalled": True, "lastOp": "release"})

        self.assertEqual((out["pre409"]["status"], out["pre409"]["uncertain"], out["pre409"]["closed"], out["pre409"]["started"]),
                         ("Not started", False, True, True))
        self.assertEqual(out["rel409"], {"ok": True, "archived": True, "status": "Ended", "serverCalled": True, "lastOp": "release"})

        self.assertEqual((out["pre503"]["status"], out["pre503"]["uncertain"], out["pre503"]["closed"], out["pre503"]["started"]),
                         ("Not started", False, True, False))
        self.assertEqual(out["rel503"], {"ok": True, "archived": True, "status": "No helper started", "serverCalled": False, "lastOp": "ask"})

        self.assertEqual((out["pre401"]["status"], out["pre401"]["uncertain"], out["pre401"]["closed"], out["pre401"]["started"]),
                         ("Not started", False, True, False))
        self.assertEqual(out["rel401"], {"ok": True, "archived": True, "status": "No helper started", "serverCalled": False, "lastOp": "ask"})

        self.assertEqual((out["pre400"]["status"], out["pre400"]["uncertain"], out["pre400"]["closed"], out["pre400"]["started"]),
                         ("Not started", False, True, False))
        self.assertEqual(out["rel400"], {"ok": True, "archived": True, "status": "No helper started", "serverCalled": False, "lastOp": "ask"})

        self.assertEqual((out["follow400"]["status"], out["follow400"]["uncertain"], out["follow400"]["closed"], out["follow400"]["started"]),
                         ("Answered", False, True, True))
        self.assertEqual(out["relFollow400"], {"ok": True, "archived": True, "status": "Ended", "serverCalled": True, "lastOp": "release"})

        for name, rel in (("mid409", "relMid409"), ("mid503", "relMid503"), ("netDrop", "relNet")):
            self.assertEqual((out[name]["status"], out[name]["uncertain"], out[name]["closed"], out[name]["started"]),
                             ("Result not confirmed", True, True, True), name)
            self.assertFalse(out[rel]["ok"], name)
            self.assertIn("cannot be closed", out[rel]["error"], name)

    @unittest.skipIf(machine.WINDOWS, "Linux child lifetime or UNIX peer credentials")
    def test_sqlite_lock_on_post_ask_metadata_keeps_answer_and_flushes_later(self):
        store = fresh_store(self.root/"locked-meta.sqlite3")
        consult = self.consult

        class LocalOwner(gateway.OwnerHandler):
            gateway = gateway.Gateway(lambda payload: iter([{"error": "offline"}]))
            consultations = consult

            def trust(self):
                pass

        r1, r2 = hex_id(1), hex_id(2)
        with patch.object(store, "cache_put", side_effect=sqlite3.OperationalError("database is locked")):
            code, body = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(101))}, store)
            self.assertEqual((code, body), (200, {"text": "Answer", "state": "answered", "model": windows.ASTRA}))
            room1 = consult.rooms[("owner", "host", r1)]
            self.assertEqual((room1.dirty, room1.busy, room1.uncertain, room1.metadata["state"]), (True, False, False, "answered"))
            self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "busy")
            self.assertIsNotNone(consult.timer)
            self.assertTrue(consult.timer.started)
            code, listed = post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "index"}, store)
            self.assertEqual((code, listed["items"][0]["state"]), (200, "answered"))

            # When ask() itself raises Problem while cache_put is locked, the original 409 is preserved instead of turning into 503.
            self.factory.specs.append({"events": lambda tid: [{"id": 1, "method": "item/commandExecution/requestApproval", "params": {"threadId": tid}}]})
            code, _ = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(2, room=r2, req=hex_id(102))}, store)
            self.assertEqual(code, 409)
            room2 = consult.rooms[("owner", "host", r2)]
            self.assertEqual((room2.dirty, room2.busy, room2.uncertain, room2.metadata["state"]), (True, False, True, "unknown"))

        # After SQLite unlocks, sweep flushes both dirty rows and follow-up + archive both work on r1.
        consult.sweep()
        self.assertEqual((room1.dirty, room2.dirty), (False, False))
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r1)[1]["state"], "answered")
        self.assertEqual(store.cache(temporary.prefix("owner", "host")+r2)[1]["state"], "unknown")
        code, follow = post_http(LocalOwner, "/controller/consult", {"target": "host", **ask_body(1, room=r1, req=hex_id(103))}, store)
        self.assertEqual((code, follow), (200, {"text": "Answer", "state": "answered", "model": windows.ASTRA}))
        code, closed = post_http(LocalOwner, "/controller/consult", {"target": "host", "op": "release", "room": r1}, store)
        self.assertEqual((code, closed), (200, {"state": "closed"}))


if __name__ == "__main__":
    unittest.main()
