"""Unattended seat lifecycle, pin durability, reader EOF, Stop clock and shutdown."""
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from controller import desk, seat, stand_in
from hub import engines, shifts, todos
from empty_db import fresh_store


class FakeChild:
    def __init__(self, stdout=None, *, close_error=None, waits=()):
        self.stdin = io.StringIO()
        if close_error is not None:
            orig_close = self.stdin.close

            def broken_close():
                orig_close()
                raise close_error
            self.stdin.close = broken_close
        self.stdout = stdout if stdout is not None else io.StringIO("")
        self.waits = list(waits)
        self.actions = []

    def wait(self, timeout=None):
        self.actions.append(("wait", timeout))
        if self.waits:
            outcome = self.waits.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return 0

    def terminate(self):
        self.actions.append(("terminate", None))

    def kill(self):
        self.actions.append(("kill", None))


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.tmp/"hub.sqlite3")
        self.pin = self.tmp/"seat/session"
        self.projects = self.tmp/"claude-projects"
        self.enterContext(patch.object(seat, "pin", return_value=self.pin))
        self.enterContext(patch.object(desk, "folder", return_value=self.projects))
        self.enterContext(patch.object(seat, "LOCKS", self.tmp/"locks"))
        self.enterContext(patch("controller.startup.renew"))  # New instructions for a resumed session: test_address.py.

    def test_only_a_new_session_needs_the_workspace_brief_on_return(self):
        d = desk.Desk("host", self.store)
        with patch.object(desk.handover, "brief", return_value="Open work"):
            self.assertEqual(d.return_note(shifts.FIRST), "You are on duty in this chat.")
            d.counted(str(uuid.uuid4()), False)
            self.assertEqual(d.return_note(shifts.FIRST), "You are on duty in this chat.\n\nOpen work")
            d.counted(str(uuid.uuid4()), True)
            self.assertEqual(d.return_note(shifts.FIRST), "You are on duty in this chat.")

    def test_quiet_seat_resumes_after_first_delivery(self):
        d = desk.Desk("host", self.store)
        sid, _ = d.session()
        self.projects.mkdir()
        (self.projects/(sid+".jsonl")).touch()
        self.pin.with_name("quiet").touch()
        number = d.log.add("owner", "Hello")
        self.assertFalse(d.spoken())
        d.log.arrived(number)
        self.assertEqual(d.session(), (sid, True))

    def test_resumed_child_gets_queued_input_before_first_wait(self):
        child = FakeChild()
        d = desk.Desk("host", self.store, spawn=lambda *a, **kw: child)
        sid, _ = d.session()
        self.projects.mkdir()
        (self.projects/(sid+".jsonl")).touch()
        number = d.log.add("owner", "Hello")
        # The child says nothing until it gets input. Record waits without a clock.
        with patch.object(d, "read"), patch.object(d.events, "get", side_effect=desk.queue.Empty) as get:
            d.start()
            d.step()
            self.assertEqual(list(d.waiting.values()), [number])
            d.step()
        self.assertEqual([call.kwargs["timeout"] for call in get.call_args_list], [0, 1])
        self.assertEqual(json.loads(child.stdin.getvalue())["message"]["content"][-1]["text"], "Hello")

    def test_old_desk_cannot_post_after_a_change_of_duty(self):
        d = desk.Desk("host", shifts.Seated(self.store.path, "host"))
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "owner", "owner", now=20)
        with patch.object(desk.hook, "spool", return_value=None):
            d.tell("Before", at=19)
            d.tell("After", at=20)
        self.assertEqual([r["text"] for r in d.log.rows("1", (), "ASC", 3)], ["Before"])

    def test_two_parts_keep_the_first_as_progress(self):
        d = desk.Desk("host", self.store)
        with patch.object(d, "tell") as tell:
            d.heed("Checking")
            d.heed("Done")
            d.handle({"type": "result"})
        self.assertEqual([call.args for call in tell.call_args_list], [("Checking", False), ("Done", True)])

    def test_stop_spares_the_next_unacknowledged_message(self):
        d = desk.Desk("host", self.store)
        first, second = (d.log.add("owner", text) for text in ("First", "Next"))
        d.heard, d.waiting = [first], {"next": second}
        d.missed(halted=True)
        self.assertEqual(d.waiting, {"next": second})
        self.assertEqual(d.log.waiting(), second)

    def test_drain_ignores_eof_from_an_older_process(self):
        d = desk.Desk("host", self.store)
        d.child = FakeChild()
        d.events.put((object(), None))
        d.events.put((d.child, {"type": "result"}))
        d.events.put((d.child, None))
        with patch.object(d, "handle") as handle:
            d.drain()
        handle.assert_called_once_with({"type": "result"})

    def test_leave_skips_drain_wait_when_unstarted_or_eof_already_seen(self):
        def missing(*args, **kwargs):
            raise FileNotFoundError("no claude")

        d = desk.Desk("host", self.store, spawn=missing)
        with patch.object(d.events, "get", side_effect=AssertionError("drain blocked without child")):
            with self.assertRaises(FileNotFoundError):
                d.run()

        d2 = desk.Desk("host", self.store)
        d2.sid = str(uuid.uuid4())
        d2.prepare()
        child = FakeChild()
        d2.child = child
        d2.pending = "partial before crash"
        d2.events.put((child, None))
        with self.assertRaises(ConnectionError):
            d2.step(0)
        with patch.object(d2.events, "get", side_effect=AssertionError("drain blocked after eof")):
            d2.leave()
        self.assertIsNone(d2.pending)
        with self.store.db() as db:
            texts = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE seat='host' AND role='agent'")]
        self.assertIn("partial before crash", texts)

    def test_mid_turn_message_keeps_waiting_after_long_turn(self):
        clock = [100.0]
        child = FakeChild()
        with patch.object(desk.time, "monotonic", side_effect=lambda: clock[0]):
            d = desk.Desk("host", self.store)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = child
            d.busy = d.turn = True
            msg_id = d.log.add("owner", "follow up")
            d.send(d.log.claim())
            self.assertIn(msg_id, d.waiting.values())
            # Settings change queued while Turn 1 runs past SILENT.
            engines.save(self.store, "owner", "host", d.engine[0], "low")
            clock[0] = 100.0 + desk.SILENT + 60.0
            d.events.put((child, {"type": "result", "is_error": False}))
            with patch.object(d, "close") as close, patch.object(d, "start") as start:
                d.step(0)
                close.assert_not_called()
                start.assert_not_called()
            self.assertEqual(list(d.waiting.values()), [msg_id])
            self.assertTrue(d.busy)
            self.assertFalse(d.turn)
            self.assertEqual(d.sent, clock[0])
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (msg_id,)).fetchone()["delivered"])
            # Expires only after a fresh SILENT window once Turn 1 has finished.
            clock[0] += desk.SILENT + 1.0
            with contextlib.redirect_stderr(io.StringIO()), patch.object(d, "close") as close, patch.object(d, "start") as start:
                d.step(0)
                close.assert_called_once()
                start.assert_called_once()
            self.assertEqual(d.waiting, {})
            with self.store.db() as db:
                self.assertIsNotNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (msg_id,)).fetchone()["delivered"])

    def test_invalid_utf8_and_reader_errors_do_not_hang_seat(self):
        raw = b'\xff\xfe bad bytes\n{"type":"result","is_error":false}\n'
        seen_kw = {}

        def fake_spawn(cmd, **kw):
            seen_kw.update(kw)
            stream = io.TextIOWrapper(io.BytesIO(raw), encoding=kw.get("encoding", "utf-8"), errors=kw.get("errors", "strict"))
            return FakeChild(stdout=stream)

        d = desk.Desk("host", self.store, spawn=fake_spawn)
        d.start()
        self.assertEqual((seen_kw.get("encoding"), seen_kw.get("errors")), ("utf-8", "replace"))
        self.assertEqual(d.events.get(timeout=5), (d.child, {"type": "result", "is_error": False}))
        self.assertEqual(d.events.get(timeout=5), (d.child, None))

        # Direct reader errors still post the EOF sentinel so step() sees session exit.
        for exc in (OSError("broken pipe"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")):
            class BrokenOut:
                def __iter__(self):
                    return self

                def __next__(self):
                    raise exc
            d2 = desk.Desk("host", self.store)
            d2.child = FakeChild(stdout=BrokenOut())
            d2.read(d2.child)
            self.assertEqual(d2.events.get_nowait(), (d2.child, None))
            d2.events.put((d2.child, None))
            with self.assertRaises(ConnectionError):
                d2.step(0)

        # StandIn.start() also spawns with encoding="utf-8", errors="replace".
        codex_kw = {}

        def codex_spawn(cmd, **kw):
            codex_kw.update(kw)
            stream = io.TextIOWrapper(io.BytesIO(raw), encoding=kw.get("encoding", "utf-8"), errors=kw.get("errors", "strict"))
            return FakeChild(stdout=stream)

        seated = shifts.Seated(self.store.path, "host")
        s = stand_in.StandIn("host", seated, spawn=codex_spawn)
        place = {"files": self.tmp, "tmp": self.tmp}
        with patch.object(stand_in, "current_role"), patch.object(stand_in, "prepare", return_value=place), \
             patch.object(s, "command", return_value=[*stand_in.TIED, "codex", "app-server"]), \
             patch.object(s, "proof"), patch.object(s, "call", return_value={}), \
             patch.object(s, "keep", return_value=True), patch.object(s, "check_account"), patch.object(s, "check_connectors"), patch.object(s, "open", return_value=[]), patch.object(s, "begin"):
            s.start()
            self.assertEqual((codex_kw.get("encoding"), codex_kw.get("errors")), ("utf-8", "replace"))
            self.assertEqual(s.events.get(timeout=5), (s.child, {"type": "result", "is_error": False}))
            self.assertEqual(s.events.get(timeout=5), (s.child, None))

    def test_full_disk_does_not_leave_empty_pin_file(self):
        real_open = io.open

        def full_disk(file, mode="r", *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if "w" in mode:
                class Full:
                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        handle.close()

                    def write(self, data):
                        raise OSError(errno.ENOSPC, "No space left on device")

                    def flush(self):
                        pass

                    def fileno(self):
                        return handle.fileno()
                return Full()
            return handle

        d = desk.Desk("host", self.store)
        with patch.object(io, "open", side_effect=full_disk):
            with self.assertRaises(OSError):
                d.session()
        self.assertFalse(self.pin.exists())
        self.assertEqual(list(self.pin.parent.iterdir()), [])
        sid, known = d.session()
        self.assertFalse(known)
        self.assertEqual(self.pin.read_text(), sid)
        self.assertEqual(self.pin.stat().st_mode & 0o777, 0o600)

        # Quiet chat replacing a known unspoken pin on a full disk keeps the existing valid pin.
        self.projects.mkdir(parents=True, exist_ok=True)
        (self.projects/(sid+".jsonl")).write_text("{}\n")
        self.pin.with_name("quiet").touch()
        with patch.object(io, "open", side_effect=full_disk):
            with self.assertRaises(OSError):
                d.session()
        self.assertEqual(self.pin.read_text(), sid)
        self.assertEqual(sorted(p.name for p in self.pin.parent.iterdir()), ["quiet", "session"])
        with patch.object(desk.os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(OSError):
                d.session()
        self.assertEqual(self.pin.read_text(), sid)
        self.assertEqual(sorted(p.name for p in self.pin.parent.iterdir()), ["quiet", "session"])
        new_sid, known = d.session()
        self.assertFalse(known)
        self.assertNotEqual(new_sid, sid)
        self.assertEqual(self.pin.read_text(), new_sid)

    def test_close_waits_after_terminate_and_escalates_to_kill(self):
        d = desk.Desk("host", self.store)
        d.prepare()

        c1 = FakeChild(waits=[subprocess.TimeoutExpired("claude", 15), 0])
        d.child = c1
        d.close()
        self.assertEqual(c1.actions, [("wait", 15), ("terminate", None), ("wait", 5)])
        self.assertIs(d.child, c1)

        c2 = FakeChild(waits=[subprocess.TimeoutExpired("claude", 15), subprocess.TimeoutExpired("claude", 5), -9])
        d.child = c2
        d.close()
        self.assertEqual(c2.actions, [("wait", 15), ("terminate", None), ("wait", 5), ("kill", None), ("wait", 5)])
        self.assertIs(d.child, c2)

        c3 = FakeChild(close_error=BrokenPipeError(), waits=[subprocess.TimeoutExpired("claude", 5), subprocess.TimeoutExpired("claude", 5)])
        d.child = c3
        engines.save(self.store, "owner", "host", d.engine[0], "low")
        with patch.object(d, "start") as start:
            with self.assertRaises(OSError):
                d.step(0)
            start.assert_not_called()
        self.assertEqual(c3.actions, [("terminate", None), ("wait", 5), ("kill", None), ("wait", 5)])

    def test_stop_survives_backward_clock_jump_and_ignores_stale_requests(self):
        wall, boot = [1000.0], [100.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]):
            d = desk.Desk("host", self.store)
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            wall[0], boot[0] = 1010.0, 110.0
            d.ended(False)
            # Wall clock jumps backward by 5 minutes before Turn 2.
            wall[0], boot[0] = 700.0, 115.0
            msg_id = d.log.add("owner", "run turn 2")
            d.busy = d.turn = True
            wall[0], boot[0] = 705.0, 120.0
            self.assertEqual(d.log.stop(f"m{msg_id}"), {"stopped": True})
            wall[0], boot[0] = 706.0, 121.0
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_called_once()
            self.assertTrue(d.halted)

            # A Stop from before the turn ended is still dropped.
            d.ended(False)
            d.busy = d.turn = True
            self.store.cache_put(seat.STOP+"host", wall[0], 120.0)
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_not_called()
            self.assertFalse(d.halted)

            # A stale pre-reboot Stop ahead of current boottime is dropped and cleared.
            self.store.cache_put(seat.STOP+"host", wall[0], 500000.0)
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_not_called()
            self.assertFalse(d.halted)
            self.assertIsNone(self.store.cache(seat.STOP+"host")[1])

        # work() clears any stale STOP request on seat start.
        self.store.cache_put(seat.STOP+"host", 1000.0, 500000.0)
        seated = shifts.Seated(self.store.path, "host")

        class Once(desk.Desk):
            def run(self):
                return

        with patch.object(seat, "own_store", return_value=seated), patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__)):
            desk.work("host", Once)
        self.assertIsNone(self.store.cache(seat.STOP+"host")[1])

    def test_stop_accepts_legacy_hub_boolean_during_rolling_restart(self):
        wall, boot = [1000.0], [100.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]):
            d = desk.Desk("host", self.store)
            d.child = FakeChild()
            wall[0], boot[0] = 1010.0, 110.0
            d.ended(False)

            # Older Hub Stop written before the turn ended is still dropped.
            d.busy = d.turn = True
            self.store.cache_put(seat.STOP+"host", 1009.0, True)
            wall[0], boot[0] = 1015.0, 115.0
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_not_called()
            self.assertFalse(d.halted)

            # Older Hub Stop written during the running turn halts it.
            self.store.cache_put(seat.STOP+"host", 1016.0, True)
            wall[0], boot[0] = 1017.0, 117.0
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_called_once()
            self.assertTrue(d.halted)

            # Queued result event ends the turn before wish fires -> next turn is not halted.
            wall[0], boot[0] = 1020.0, 120.0
            d.ended(False)
            d.busy = d.turn = True
            self.store.cache_put(seat.STOP+"host", 1021.0, True)
            d.events.put((d.child, {"type": "result", "is_error": False}))
            wall[0], boot[0] = 1022.0, 122.0
            with patch.object(d, "halt") as halt:
                d.asked_to_stop()
                halt.assert_not_called()
                wall[0], boot[0] = 1023.0, 123.0
                d.handle(d.events.get_nowait()[1])
                d.busy = d.turn = True
                d.asked_to_stop()
                halt.assert_not_called()
            self.assertFalse(d.halted)

    def test_leave_mid_turn_does_not_remind_on_closed_pipe(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO brief_reminders VALUES('host', ?, '[HUB] renew brief', NULL)", (time.time(),))
            db.execute("INSERT INTO wait_reminders VALUES('host', ?, '[HUB] task waits', NULL)", (time.time(),))
        d = desk.Desk("host", self.store)
        d.prepare()
        child = FakeChild()
        d.child = child
        d.busy = d.turn = True
        d.events.put((child, None))
        d.leave()
        self.assertFalse(d.busy)
        self.assertFalse(d.turn)
        self.assertTrue(child.stdin.closed)
        with self.store.db() as db:
            self.assertIsNone(db.execute("SELECT sent FROM brief_reminders WHERE space='host'").fetchone()["sent"])
            self.assertIsNone(db.execute("SELECT sent FROM wait_reminders WHERE space='host'").fetchone()["sent"])

    def test_immediate_stop_before_claim_halts_message_in_desk_and_stand_in(self):
        wall, boot, mono = [1000.0], [100.0], [500.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(time, "monotonic", side_effect=lambda: mono[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            # Desk (Claude): owner sends on idle chat, taps Stop before step() claims it -> cancelled without sending.
            d = desk.Desk("host", self.store)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            msg_id = d.log.add("owner", "stop me at once")
            wall[0], boot[0] = 1001.0, 101.0
            self.assertEqual(d.log.stop(f"m{msg_id}"), {"stopped": True})
            wall[0], boot[0] = 1002.0, 102.0
            d.step(0)
            self.assertFalse(d.busy)
            self.assertIsNone(d.wish)
            self.assertIsNone(self.store.cache(seat.STOP+"host")[1])
            self.assertEqual(d.child.stdin.getvalue(), "")
            self.assertEqual(d.log.state()["state"], "idle")
            with self.store.db() as db:
                row = db.execute("SELECT delivered,stopped FROM seat_messages WHERE id=?", (msg_id,)).fetchone()
                self.assertIsNone(row["delivered"])
                self.assertIsNotNone(row["stopped"])
                self.assertEqual([r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent'")], [desk.STOPPED])
            d.log.held.clear()
            self.assertIsNone(d.log.claim())

            # A Stop while truly idle (no waiting message) is still cleared and does not cancel a later message.
            self.store.cache_put(seat.STOP+"host", 1004.0, 104.0)
            wall[0], boot[0] = 1004.5, 104.5
            d.step(0)
            self.assertIsNone(d.wish)
            self.assertIsNone(self.store.cache(seat.STOP+"host")[1])
            later_id = d.log.add("owner", "normal later message")
            wall[0], boot[0] = 1005.0, 105.0
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [later_id])
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.step(0)
            self.assertFalse(d.halted)

            # StandIn (Codex): immediate Stop before claim cancels directly without calling turn/start.
            codex_store = shifts.Seated(self.tmp/"codex_stop.sqlite3", "host")
            with codex_store.db(True) as db:
                shifts.begin(db, "host", "codex", "owner", "me", now=1000.0)
            codex_store.take()
            codex_store.note(state="on", began=1000.0, told=1000.0)
            codex_store.cache_put(seat.STOPS+"host", wall[0], True)
            s = stand_in.StandIn("host", codex_store)
            s.thread, s.row, s.engine = "thr-1", codex_store.duty(), ("codex", "")
            rpc = []
            child = FakeChild()
            orig_write = child.stdin.write

            def on_codex_write(data):
                orig_write(data)
                for line in data.splitlines():
                    if line:
                        msg = json.loads(line)
                        rpc.append(msg)
                        if msg.get("method") == "turn/start":
                            s.events.put((child, {"id": msg["id"], "result": {"turn": {"id": f"t-{len(rpc)}"}}}))
                        elif msg.get("method") == "turn/interrupt":
                            s.events.put((child, {"id": msg["id"], "result": {}}))
                return len(data)

            child.stdin.write = on_codex_write
            s.child = child
            codex_msg = s.log.add("owner", "stop codex at once")
            wall[0], boot[0] = 1006.0, 106.0
            self.assertEqual(s.log.stop(f"m{codex_msg}"), {"stopped": True})
            wall[0], boot[0] = 1007.0, 107.0
            s.step(0)
            self.assertFalse(s.busy)
            self.assertEqual(rpc, [])
            with codex_store.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (codex_msg,)).fetchone()["stopped"])

            # StandIn (Codex): Stop after turn/start but before userMessage confirmation must not re-send on turn/completed(interrupted).
            codex_msg2 = s.log.add("owner", "stop codex mid-start")
            wall[0], boot[0] = 1008.0, 108.0
            s.step(0)
            self.assertEqual([m["method"] for m in rpc], ["turn/start"])
            tid = s.active
            self.assertEqual(list(s.waiting.values()), [codex_msg2])
            wall[0], boot[0] = 1009.0, 109.0
            self.assertEqual(s.log.stop(f"m{codex_msg2}"), {"stopped": True})
            wall[0], boot[0] = 1010.0, 110.0
            s.step(0)
            self.assertTrue(s.halted)
            self.assertEqual([m["method"] for m in rpc], ["turn/start", "turn/interrupt"])
            s.events.put((child, {"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": tid, "status": "interrupted"}}}))
            wall[0], boot[0] = 1011.0, 111.0
            s.step(0)
            self.assertFalse(s.busy)
            self.assertEqual(s.waiting, {})
            self.assertEqual([m["method"] for m in rpc], ["turn/start", "turn/interrupt"])
            with codex_store.db() as db:
                row = db.execute("SELECT delivered,stopped FROM seat_messages WHERE id=?", (codex_msg2,)).fetchone()
                self.assertIsNone(row["delivered"])
                self.assertIsNotNone(row["stopped"])
            s.log.held.clear()
            s.step(0)
            self.assertEqual([m["method"] for m in rpc], ["turn/start", "turn/interrupt"])

    def test_immediate_stop_survives_busy_sqlite_and_codex_refused(self):
        wall, boot, mono = [1000.0], [100.0], [500.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(time, "monotonic", side_effect=lambda: mono[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            # Busy SQLite makes Log.claim() return None -> Stop stays pending and cancels the message on the next pass.
            d = desk.Desk("host", self.store)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            m1 = d.log.add("owner", "wait on lock")
            wall[0], boot[0] = 1001.0, 101.0
            self.assertEqual(d.log.stop(f"m{m1}"), {"stopped": True})
            wall[0], boot[0] = 1002.0, 102.0
            with patch.object(d.log, "settle", return_value=False):
                d.step(0)
            self.assertEqual(d.wish, 101.0)
            self.assertEqual(d.child.stdin.getvalue(), "")
            d.step(0)
            self.assertIsNone(d.wish)
            self.assertFalse(d.busy)
            self.assertEqual(d.child.stdin.getvalue(), "")
            with self.store.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m1,)).fetchone()["stopped"])
            # Stopped messages on host are excluded from the host controller's unsorted todo queue.
            kept = d.log.add("owner", "keep this todo")
            self.assertEqual([r["id"] for r in todos.listing(self.store)["unsorted"]], [kept])

            # Transient Refused in StandIn.send() releases the message -> Stop on the next pass still cancels it cleanly.
            codex_store = shifts.Seated(self.tmp/"codex_refused.sqlite3", "host")
            with codex_store.db(True) as db:
                shifts.begin(db, "host", "codex", "owner", "me", now=1000.0)
            codex_store.take()
            codex_store.note(state="on", began=1000.0, told=1000.0)
            codex_store.cache_put(seat.STOPS+"host", wall[0], True)
            s = stand_in.StandIn("host", codex_store)
            s.thread, s.row, s.engine = "thr-1", codex_store.duty(), ("codex", "")
            rpc = []
            child = FakeChild()
            orig_write = child.stdin.write

            def refuse_once(data):
                orig_write(data)
                for line in data.splitlines():
                    if line:
                        msg = json.loads(line)
                        rpc.append(msg)
                        wall[0], boot[0] = 1004.0, 104.0
                        self.assertEqual(s.log.stop(f"m{m2}"), {"stopped": True})
                        s.events.put((child, {"id": msg["id"], "error": {"code": -1, "message": "busy"}}))
                return len(data)

            child.stdin.write = refuse_once
            s.child = child
            m2 = s.log.add("owner", "refused then stopped")
            wall[0], boot[0] = 1003.0, 103.0
            s.step(0)
            self.assertFalse(s.busy)
            self.assertEqual(len(rpc), 1)
            wall[0], boot[0] = 1005.0, 105.0
            s.step(0)
            self.assertFalse(s.busy)
            self.assertEqual(len(rpc), 1)
            with codex_store.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m2,)).fetchone()["stopped"])

    def test_stopping_unacknowledged_undelivered_turn_clears_waiting_and_busy(self):
        wall, boot, mono = [1000.0], [100.0], [500.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(time, "monotonic", side_effect=lambda: mono[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            spawned = []
            d = desk.Desk("host", self.store, spawn=lambda *a, **kw: (spawned.append(FakeChild()), spawned[-1])[1])
            d.sid = str(uuid.uuid4())
            self.pin.parent.mkdir(parents=True, exist_ok=True)
            self.pin.write_text(d.sid)
            self.projects.mkdir(parents=True, exist_ok=True)
            (self.projects/(d.sid+".jsonl")).write_text("{}\n")
            d.prepare()
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            msg_id = d.log.add("owner", "abort before replay")
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [msg_id])
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            wall[0], boot[0] = 1001.0, 101.0
            d.step(0)
            self.assertTrue(d.turn)
            self.assertEqual(d.log.stop(f"m{msg_id}"), {"stopped": True})
            wall[0], boot[0] = 1002.0, 102.0
            d.step(0)
            self.assertTrue(d.halted)
            # Claude aborts before replaying the user message.
            d.events.put((d.child, {"type": "result", "terminal_reason": "aborted_streaming", "message_undelivered": True}))
            wall[0], boot[0] = 1003.0, 103.0
            d.step(0)
            self.assertEqual(d.waiting, {})
            self.assertFalse(d.busy)
            self.assertEqual(d.log.state()["state"], "idle")
            with self.store.db() as db:
                row = db.execute("SELECT delivered,stopped FROM seat_messages WHERE id=?", (msg_id,)).fetchone()
                self.assertIsNone(row["delivered"])
                self.assertIsNotNone(row["stopped"])
                said = [r["text"] for r in db.execute("SELECT text FROM seat_messages WHERE role='agent'")]
                self.assertEqual(said, [desk.STOPPED])
            # Advancing past SILENT does not falsely mark the stopped message delivered, and a real restart
            # for a model/effort change (which clears self.log.held) does not re-send the stopped message.
            mono[0] += desk.SILENT + 60.0
            engines.save(self.store, "owner", "host", d.engine[0], "low")
            d.step(0)
            self.assertEqual(len(spawned), 1)
            self.assertEqual(d.engine[1], "low")
            self.assertEqual(spawned[0].stdin.getvalue(), "")
            self.assertFalse(d.busy)
            self.assertIsNone(seat.Log(self.store, "host").claim())
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (msg_id,)).fetchone()["delivered"])

            # If a second message was queued while the first turn was running, only the stopped turn's message is dropped.
            store2 = fresh_store(self.tmp/"hub2.sqlite3")
            d2 = desk.Desk("host", store2)
            d2.sid = str(uuid.uuid4())
            d2.prepare()
            d2.child = FakeChild()
            m1 = d2.log.add("owner", "first")
            m2 = d2.log.add("owner", "second")
            d2.send(d2.log.claim())
            d2.send(d2.log.claim())
            d2.turn = d2.halted = True
            d2.handle({"type": "result", "terminal_reason": "aborted_streaming", "message_undelivered": True})
            self.assertEqual(list(d2.waiting.values()), [m2])
            self.assertTrue(d2.busy)
            with store2.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m1,)).fetchone()["stopped"])
                self.assertIsNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m2,)).fetchone()["stopped"])

    def test_undelivered_first_brief_retries_once_before_owner_words(self):
        d = desk.Desk("host", self.store)
        d.sid = str(uuid.uuid4())
        d.prepare()
        d.child = FakeChild()
        d.first = "Brief"
        number = d.log.add("owner", "Wait for the brief")
        d.step(0)
        for _ in range(2):
            d.events.put((d.child, {"type": "result", "message_undelivered": True}))
            d.step(0)
        sent = [json.loads(line) for line in d.child.stdin.getvalue().splitlines()]
        self.assertEqual([m["message"]["content"][0]["text"] for m in sent], ["Brief", "Brief"])
        self.assertEqual(sent[0]["uuid"], sent[1]["uuid"])
        self.assertEqual(d.tried, number)

    def test_undelivered_return_handover_retries_and_precedes_later_messages(self):
        def make_return(name):
            path = self.tmp/name
            base = fresh_store(path)
            with base.db(True) as db:
                s1 = shifts.begin(db, "host", "codex", "owner", "me", now=1000.0)
                db.execute("UPDATE shifts SET state='on',began=1010.0,told=1010.0 WHERE id=?", (s1,))
                shifts.begin(db, "host", "claude", "owner", "me", now=1020.0, brief="Codex summary.")
            seated = shifts.Seated(path, "host")
            d = desk.Desk("host", seated)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = FakeChild()
            return seated, d

        with patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target), \
             patch.object(stand_in, "ACTING", self.tmp/"acting"):
            # Transient undelivered failure on return retries SHIFT alone without pipelining a waiting owner message.
            seated, d = make_return("shift_transient.sqlite3")
            self.assertTrue(d.returned())
            shift_uid = next(iter(d.waiting))
            m0 = d.log.add("owner", "wait for handover")
            d.events.put((d.child, {"type": "result", "is_error": True, "result": "transient", "message_undelivered": True}))
            d.step(0)
            self.assertTrue(d.busy)
            self.assertEqual(d.waiting, {shift_uid: desk.SHIFT})
            written = [json.loads(line) for line in d.child.stdin.getvalue().splitlines()]
            self.assertEqual([m["uuid"] for m in written], [shift_uid, shift_uid])
            self.assertIn("Codex summary.", written[1]["message"]["content"][0]["text"])
            with seated.db() as db:
                self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (m0,)).fetchone()["handed"])
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.events.put((d.child, {"type": "user", "isReplay": True, "uuid": shift_uid}))
            d.events.put((d.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Back on duty."}]}}))
            d.events.put((d.child, {"type": "result", "is_error": False}))
            d.step(0)
            row = seated.duty()
            self.assertEqual(row["state"], "on")
            self.assertIsNotNone(row["told"])
            self.assertFalse(d.back)
            # Only after SHIFT succeeded is m0 claimed and sent.
            self.assertEqual(list(d.waiting.values()), [m0])
            written = [json.loads(line) for line in d.child.stdin.getvalue().splitlines()]
            self.assertEqual(len(written), 3)
            self.assertEqual(written[2]["message"]["content"][0]["text"], "wait for handover")

            # Persistent failure stops auto-retrying after one retry, never pipelines owner messages behind SHIFT,
            # gates retries to once per newest waiting message, and delivers owner messages only after SHIFT succeeds.
            seated2, d2 = make_return("shift_persistent.sqlite3")
            self.assertTrue(d2.returned())
            shift_uid2 = next(iter(d2.waiting))
            d2.events.put((d2.child, {"type": "result", "is_error": True, "result": "quota", "message_undelivered": True}))
            d2.step(0)
            self.assertEqual(d2.waiting, {shift_uid2: desk.SHIFT})
            d2.events.put((d2.child, {"type": "result", "is_error": True, "result": "quota", "message_undelivered": True}))
            d2.step(0)
            self.assertFalse(d2.busy)
            self.assertEqual(d2.waiting, {})
            self.assertTrue(d2.back)
            self.assertEqual(seated2.duty()["state"], "asked")
            self.assertIsNone(seated2.duty()["told"])
            count_before = len(d2.child.stdin.getvalue().splitlines())
            d2.step(0)
            self.assertEqual(len(d2.child.stdin.getvalue().splitlines()), count_before)
            msg_id = d2.log.add("owner", "check Codex branch")
            d2.step(0)
            new_lines = [json.loads(line) for line in d2.child.stdin.getvalue().splitlines()[count_before:]]
            self.assertEqual(len(new_lines), 1)
            self.assertEqual(new_lines[0]["uuid"], shift_uid2)
            self.assertIn("Codex summary.", new_lines[0]["message"]["content"][0]["text"])
            self.assertEqual(list(d2.waiting.values()), [desk.SHIFT])
            with seated2.db() as db:
                self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (msg_id,)).fetchone()["handed"])
            # If that retried SHIFT also fails, msg_id is still not sent without handover and step() does not loop.
            d2.events.put((d2.child, {"type": "result", "is_error": True, "result": "quota", "message_undelivered": True}))
            d2.step(0)
            self.assertFalse(d2.busy)
            self.assertTrue(d2.back)
            count_after = len(d2.child.stdin.getvalue().splitlines())
            d2.step(0)
            self.assertEqual(len(d2.child.stdin.getvalue().splitlines()), count_after)
            # A newer owner message triggers a fresh SHIFT attempt; once SHIFT succeeds, both messages follow in order.
            msg_id2 = d2.log.add("owner", "are you back?")
            d2.step(0)
            self.assertEqual(len(d2.child.stdin.getvalue().splitlines()), count_after+1)
            self.assertEqual(list(d2.waiting.values()), [desk.SHIFT])
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            d2.events.put((d2.child, {"type": "user", "isReplay": True, "uuid": shift_uid2}))
            d2.events.put((d2.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Got handover."}]}}))
            d2.events.put((d2.child, {"type": "result", "is_error": False}))
            d2.step(0)
            self.assertEqual(seated2.duty()["state"], "on")
            self.assertIsNotNone(seated2.duty()["told"])
            self.assertEqual(list(d2.waiting.values()), [msg_id])
            msg_uid = next(iter(d2.waiting))
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            d2.events.put((d2.child, {"type": "user", "isReplay": True, "uuid": msg_uid}))
            d2.events.put((d2.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Checked branch."}]}}))
            d2.events.put((d2.child, {"type": "result", "is_error": False}))
            d2.step(0)
            self.assertEqual(list(d2.waiting.values()), [msg_id2])
            msg_uid2 = next(iter(d2.waiting))
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            d2.events.put((d2.child, {"type": "user", "isReplay": True, "uuid": msg_uid2}))
            d2.events.put((d2.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Yes."}]}}))
            d2.events.put((d2.child, {"type": "result", "is_error": False}))
            d2.step(0)
            self.assertFalse(d2.busy)
            with seated2.db() as db:
                for mid in (msg_id, msg_id2):
                    self.assertIsNotNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (mid,)).fetchone()["delivered"])

            # Stopped return handover does not auto-retry; immediate Stop on a new message cancels it without running
            # either SHIFT or the stopped message; a later unstopped message gets SHIFT first, then itself.
            wall, boot = [1000.0], [100.0]
            with patch.object(time, "time", side_effect=lambda: wall[0]), \
                 patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]):
                seated3, d3 = make_return("shift_halted.sqlite3")
                seated3.cache_put(seat.STOPS+"host", wall[0], True)
                self.assertTrue(d3.returned())
                shift_uid3 = next(iter(d3.waiting))
                d3.turn = d3.halted = True
                d3.events.put((d3.child, {"type": "result", "terminal_reason": "aborted_streaming", "message_undelivered": True}))
                wall[0], boot[0] = 1001.0, 101.0
                d3.step(0)
                self.assertFalse(d3.busy)
                self.assertEqual(d3.waiting, {})
                self.assertTrue(d3.back)
                self.assertEqual(len(d3.child.stdin.getvalue().splitlines()), 1)
                cancelled = d3.log.add("owner", "cancel this")
                wall[0], boot[0] = 1002.0, 102.0
                self.assertEqual(d3.log.stop(f"m{cancelled}"), {"stopped": True})
                wall[0], boot[0] = 1003.0, 103.0
                d3.step(0)
                self.assertFalse(d3.busy)
                self.assertTrue(d3.back)
                self.assertEqual(len(d3.child.stdin.getvalue().splitlines()), 1)
                later = d3.log.add("owner", "continue now")
                d3.step(0)
                lines3 = [json.loads(line) for line in d3.child.stdin.getvalue().splitlines()]
                self.assertEqual(len(lines3), 2)
                self.assertEqual(lines3[1]["uuid"], shift_uid3)
                d3.events.put((d3.child, {"type": "system", "subtype": "init"}))
                d3.events.put((d3.child, {"type": "user", "isReplay": True, "uuid": shift_uid3}))
                d3.events.put((d3.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Back."}]}}))
                d3.events.put((d3.child, {"type": "result", "is_error": False}))
                d3.step(0)
                lines3 = [json.loads(line) for line in d3.child.stdin.getvalue().splitlines()]
                self.assertEqual(len(lines3), 3)
                self.assertEqual(lines3[2]["message"]["content"][0]["text"], "continue now")
                self.assertEqual(list(d3.waiting.values()), [later])

    def test_quiet_chat_first_brief_not_pipelined_and_immediate_stop_keeps_brief(self):
        wall, boot = [1000.0], [100.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            self.pin.parent.mkdir(parents=True, exist_ok=True)
            self.pin.with_name("quiet").touch()
            d = desk.Desk("host", self.store, spawn=lambda *a, **kw: FakeChild())
            with patch.object(d, "read"):
                d.start()
            self.assertFalse(d.busy)
            self.assertTrue(d.first)
            self.assertEqual(d.child.stdin.getvalue(), "")
            self.store.cache_put(seat.STOPS+"host", wall[0], True)

            # Immediate Stop on the first message cancels it without sending the initial brief or the message.
            m1 = d.log.add("owner", "cancel first")
            wall[0], boot[0] = 1001.0, 101.0
            self.assertEqual(d.log.stop(f"m{m1}"), {"stopped": True})
            wall[0], boot[0] = 1002.0, 102.0
            d.step(0)
            self.assertFalse(d.busy)
            self.assertTrue(d.first)
            self.assertEqual(d.child.stdin.getvalue(), "")
            with self.store.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m1,)).fetchone()["stopped"])

            # Sending an unstopped message writes ONLY FIRST and keeps m2 unclaimed even after assistant output mid-brief.
            m2 = d.log.add("owner", "real first")
            d.step(0)
            lines = [json.loads(line) for line in d.child.stdin.getvalue().splitlines()]
            self.assertEqual(len(lines), 1)
            self.assertTrue(lines[0]["message"]["content"][0]["text"].startswith("[HOST CONTROLLER]"))
            first_uid = next(iter(d.waiting))
            self.assertEqual((d.waiting, d.preamble), ({first_uid: desk.FIRST}, desk.FIRST))
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.events.put((d.child, {"type": "user", "isReplay": True, "uuid": first_uid}))
            d.events.put((d.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Reading project."}]}}))
            wall[0], boot[0] = 1003.0, 103.0
            d.step(0)
            self.assertEqual((d.waiting, d.heard, d.preamble), ({}, [], desk.FIRST))
            self.assertEqual(len(d.child.stdin.getvalue().splitlines()), 1)
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (m2,)).fetchone()["handed"])

            # Stopping mid-brief (FIRST already delivered, no message_undelivered) stops m2 instead of running it after result.
            self.assertEqual(d.log.stop(f"m{m2}"), {"stopped": True})
            wall[0], boot[0] = 1004.0, 104.0
            d.step(0)
            self.assertTrue(d.halted)
            d.events.put((d.child, {"type": "result", "terminal_reason": "aborted_streaming"}))
            wall[0], boot[0] = 1005.0, 105.0
            d.step(0)
            self.assertFalse(d.busy)
            self.assertIsNone(d.preamble)
            self.assertEqual(d.waiting, {})
            with self.store.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m2,)).fetchone()["stopped"])
            # Next owner message runs directly now that FIRST already entered the conversation.
            m3 = d.log.add("owner", "go ahead")
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [m3])

            # Stopping FIRST while undelivered restores self.first, cancels the stopped owner message, and resends FIRST for the next one.
            store2 = fresh_store(self.tmp/"quiet2.sqlite3")
            d2 = desk.Desk("host", store2, spawn=lambda *a, **kw: FakeChild())
            with patch.object(d2, "read"):
                d2.start()
            store2.cache_put(seat.STOPS+"host", wall[0], True)
            q1 = d2.log.add("owner", "abort before replay")
            d2.step(0)
            uid2 = next(iter(d2.waiting))
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            wall[0], boot[0] = 1006.0, 106.0
            d2.step(0)
            self.assertEqual(d2.log.stop(f"m{q1}"), {"stopped": True})
            wall[0], boot[0] = 1007.0, 107.0
            d2.step(0)
            d2.events.put((d2.child, {"type": "result", "terminal_reason": "aborted_streaming", "message_undelivered": True}))
            wall[0], boot[0] = 1008.0, 108.0
            d2.step(0)
            self.assertFalse(d2.busy)
            self.assertTrue(d2.first)
            with store2.db() as db:
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (q1,)).fetchone()["stopped"])
            q2 = d2.log.add("owner", "real after stop")
            d2.step(0)
            self.assertEqual(d2.waiting, {uid2: desk.FIRST})
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            d2.events.put((d2.child, {"type": "user", "isReplay": True, "uuid": uid2}))
            d2.events.put((d2.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Ready."}]}}))
            d2.events.put((d2.child, {"type": "result", "is_error": False}))
            d2.step(0)
            self.assertEqual(list(d2.waiting.values()), [q2])

    def test_busy_db_during_return_handover_does_not_deadlock(self):
        path = self.tmp/"shift_busy_db.sqlite3"
        base = fresh_store(path)
        with base.db(True) as db:
            s1 = shifts.begin(db, "host", "codex", "owner", "me", now=1000.0)
            db.execute("UPDATE shifts SET state='on',began=1010.0,told=1010.0 WHERE id=?", (s1,))
            shifts.begin(db, "host", "claude", "owner", "me", now=1020.0, brief="Codex summary.")
        seated = shifts.Seated(path, "host")
        d = desk.Desk("host", seated)
        d.sid = str(uuid.uuid4())
        d.prepare()
        d.child = FakeChild()
        with patch.object(desk.hook, "spool", side_effect=lambda p, t: self.tmp/"spool"/t), \
             patch.object(stand_in, "ACTING", self.tmp/"acting"):
            self.assertTrue(d.returned())
            shift_uid = next(iter(d.waiting))
            m1 = d.log.add("owner", "after busy db")
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.events.put((d.child, {"type": "user", "isReplay": True, "uuid": shift_uid}))
            d.events.put((d.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Back."}]}}))
            d.events.put((d.child, {"type": "result", "is_error": False}))
            with patch.object(seated, "note", side_effect=sqlite3.OperationalError("database is locked")):
                d.step(0)
            self.assertEqual((d.busy, d.turn, d.heard), (False, False, [desk.SHIFT]))
            self.assertEqual(seated.duty()["state"], "asked")
            with seated.db() as db:
                self.assertIsNone(db.execute("SELECT handed FROM seat_messages WHERE id=?", (m1,)).fetchone()["handed"])
            # Next idle pass retries arrive(), marks shift on, and unblocks claiming m1.
            d.step(0)
            self.assertEqual(d.heard, [])
            self.assertEqual(seated.duty()["state"], "on")
            self.assertIsNotNone(seated.duty()["told"])
            self.assertEqual(list(d.waiting.values()), [m1])

    def test_stop_during_ack_wait_survives_restart(self):
        d = desk.Desk("host", self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = d.log.add("owner", "Stop before acknowledgement")
        self.assertEqual(d.log.claim()["id"], first)
        d.busy = True
        self.assertEqual(d.log.stop(f"m{first}"), {"stopped": True})
        d.asked_to_stop()
        self.assertIsNotNone(d.wish)
        next_id = d.log.add("owner", "Keep this")
        restarted = seat.Log(self.store)
        restarted.replace_stop(None)
        self.assertEqual(restarted.claim(check_stop=True)["id"], next_id)
        self.assertEqual(restarted.reached()[first]["step"], "stopped")

    def test_second_stop_and_restart_keep_first_unconfirmed_message_stopped(self):
        log = seat.Log(self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = log.add("owner", "First")
        self.assertEqual(log.claim()["id"], first)
        self.assertEqual(log.stop(f"m{first}"), {"stopped": True})
        second = log.add("owner", "Second")
        self.assertEqual(log.stop(f"m{second}"), {"stopped": True})
        restarted = seat.Log(self.store)
        restarted.replace_stop(None)
        self.assertIsNone(restarted.waiting())

    def test_slow_first_tab_cannot_replace_a_newer_stop(self):
        d = desk.Desk("host", self.store)
        other = seat.Log(self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = d.log.add("owner", "First")
        d.log.arrived(first)

        def crossed():
            state = other.state()
            d.ended(False)
            second = other.add("owner", "Next")
            other.arrived(second)
            d.busy = d.turn = True
            self.assertEqual(other.stop(f"m{second}"), {"stopped": True})
            return state

        with patch.object(d.log, "state", crossed), patch.object(d, "halt") as halt:
            d.log.stop(f"m{first}")
            d.asked_to_stop()
            halt.assert_called_once()

    def test_stop_check_crosses_turn_end(self):
        d = desk.Desk("host", self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = d.log.add("owner", "First")
        d.log.arrived(first)
        read = d.log.state

        def crossed():
            state = read()
            d.ended(False)
            second = d.log.add("owner", "Next")
            d.log.arrived(second)
            d.busy = d.turn = True
            return state

        with patch.object(d.log, "state", crossed), patch.object(d, "halt") as halt:
            d.log.stop(f"m{first}")
            d.asked_to_stop()
            halt.assert_not_called()

    def test_two_stops_before_the_next_poll(self):
        d = desk.Desk("host", self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        for title in ("First", "Second"):
            number = d.log.add("owner", title)
            self.assertEqual(d.log.stop(f"m{number}"), {"stopped": True})
        d.asked_to_stop()
        self.assertIsNone(d.log.waiting())

    def test_a_later_stop_survives_clearing_the_last_one(self):
        d = desk.Desk("host", self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = d.log.add("owner", "First")
        d.log.arrived(first)
        self.assertEqual(d.log.stop(f"m{first}"), {"stopped": True})
        read = self.store.cache

        def crossed(name):
            previous = read(name)
            if name == seat.STOP+"host":
                second = d.log.add("owner", "Second")
                self.assertEqual(d.log.stop(f"m{second}"), {"stopped": True})
            return previous

        with patch.object(self.store, "cache", crossed):
            d.asked_to_stop()
        d.asked_to_stop()
        self.assertIsNone(d.log.waiting())

    def test_restart_keeps_stop_for_the_named_queued_message(self):
        sent = []
        class Once(desk.Desk):
            def run(self):
                while item := self.log.claim(check_stop=True):
                    sent.append(item["id"])
                    self.log.arrived(item["id"])

        log = seat.Log(self.store)
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = log.add("owner", "Keep this")
        cancelled = log.add("owner", "Cancel this")
        self.assertEqual(log.stop(f"m{cancelled}"), {"stopped": True})
        # The desk saw Stop but could not yet get the write lock for cancellation.
        running = desk.Desk("host", self.store)
        with patch.object(running.log, "settle", return_value=False):
            running.asked_to_stop()
        last = log.add("owner", "Keep this too")
        with (patch.object(seat, "own_store", return_value=shifts.Seated(self.store.path, "host")),
              patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__)), patch.object(time, "clock_gettime", return_value=1)):
            desk.work("host", Once)
        self.assertEqual(sent, [first, last])
        self.assertEqual(log.reached()[cancelled]["step"], "stopped")

    def test_stop_after_poll_precedes_claim(self):
        d = desk.Desk("host", self.store)
        d.sid = str(uuid.uuid4())
        d.prepare()
        d.child = FakeChild()
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        number = d.log.add("owner", "stop before claim")
        with patch.object(d, "report", side_effect=lambda: d.log.stop(f"m{number}")):
            d.step(0)
        self.assertEqual(d.log.waiting(), number)
        d.step(0)
        self.assertIsNone(d.log.waiting())
        self.assertEqual(d.child.stdin.getvalue(), "")
        self.assertEqual(d.log.state()["state"], "idle")

    def test_stop_received_with_final_brief_result_still_cancels_waiting_message(self):
        d = desk.Desk("host", self.store)
        d.sid = str(uuid.uuid4())
        d.prepare()
        d.child = FakeChild()
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        number = d.log.add("owner", "cancel while reading the brief")
        d.busy = d.turn = True
        d.preamble = desk.FIRST
        d.waiting["brief"] = desk.FIRST
        self.assertEqual(d.log.stop(f"m{number}"), {"stopped": True})
        d.events.put((d.child, {"type": "result", "is_error": False}))
        d.step(0)
        self.assertFalse(d.busy)
        self.assertFalse(d.waiting)
        self.assertEqual(d.child.stdin.getvalue(), "")
        with self.store.db() as db:
            row = db.execute("SELECT stopped,handed FROM seat_messages WHERE id=?", (number,)).fetchone()
            self.assertIsNotNone(row["stopped"])
            self.assertIsNone(row["handed"])

    def test_immediate_stop_targets_active_turn_only(self):
        wall, boot = [1000.0], [100.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            # Case A: two unclaimed messages wait -> Stop on activeTurn m2 cancels m2 and runs m1, not vice versa.
            d = desk.Desk("host", self.store)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            m1 = d.log.add("owner", "keep first")
            m2 = d.log.add("owner", "cancel second")
            wall[0], boot[0] = 1001.0, 101.0
            self.assertEqual(d.log.stop(f"m{m2}"), {"stopped": True})
            wall[0], boot[0] = 1002.0, 102.0
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [m1])
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m1,)).fetchone()["stopped"])
                self.assertIsNotNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m2,)).fetchone()["stopped"])
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.events.put((d.child, {"type": "user", "isReplay": True, "uuid": next(iter(d.waiting))}))
            d.events.put((d.child, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done m1."}]}}))
            d.events.put((d.child, {"type": "result", "is_error": False}))
            wall[0], boot[0] = 1003.0, 103.0
            d.step(0)
            self.assertFalse(d.busy)
            self.assertEqual(d.waiting, {})

            # Case B: late Stop targeting already-delivered m1 does not cancel a brand-new m3.
            m3 = d.log.add("owner", "brand new")
            self.store.cache_put(seat.STOP+"host", 1004.0, {"at": 104.0, "turn": f"m{m1}"})
            wall[0], boot[0] = 1004.5, 104.5
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [m3])
            with self.store.db() as db:
                self.assertIsNone(db.execute("SELECT stopped FROM seat_messages WHERE id=?", (m3,)).fetchone()["stopped"])

    def test_stale_stop_cleared_after_replay_without_turn_or_silent_timeout(self):
        wall, boot, mono = [1000.0], [100.0], [500.0]
        with patch.object(time, "time", side_effect=lambda: wall[0]), \
             patch.object(time, "clock_gettime", side_effect=lambda clk: boot[0]), \
             patch.object(time, "monotonic", side_effect=lambda: mono[0]), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            # Case A: post-restart isReplay without turn clears busy and discards stale Stop before claiming m2.
            d = desk.Desk("host", self.store)
            d.sid = str(uuid.uuid4())
            d.prepare()
            d.child = FakeChild()
            self.store.cache_put(seat.STOPS+"host", wall[0], True)
            m1 = d.log.add("owner", "answered before restart")
            d.step(0)
            u1 = next(iter(d.waiting))
            wall[0], boot[0] = 1001.0, 101.0
            self.assertEqual(d.log.stop(f"m{m1}"), {"stopped": True})
            d.step(0)
            self.assertEqual(d.wish, 101.0)
            m2 = d.log.add("owner", "fresh after replay")
            d.events.put((d.child, {"type": "user", "isReplay": True, "uuid": u1}))
            wall[0], boot[0] = 1002.0, 102.0
            d.step(0)
            self.assertIsNone(d.wish)
            self.assertEqual(list(d.waiting.values()), [m2])
            d.events.put((d.child, {"type": "system", "subtype": "init"}))
            d.step(0)
            self.assertFalse(d.halted)

            # Case B: SILENT timeout clears busy and discards stale Stop before claiming the next message.
            store2 = fresh_store(self.tmp/"silent_stop.sqlite3")
            d2 = desk.Desk("host", store2)
            d2.sid = str(uuid.uuid4())
            d2.prepare()
            d2.child = FakeChild()
            store2.cache_put(seat.STOPS+"host", wall[0], True)
            s1 = d2.log.add("owner", "silent msg")
            d2.step(0)
            wall[0], boot[0] = 1003.0, 103.0
            self.assertEqual(d2.log.stop(f"m{s1}"), {"stopped": True})
            d2.step(0)
            self.assertEqual(d2.wish, 103.0)
            s2 = d2.log.add("owner", "fresh after silent")
            mono[0] += desk.SILENT + 1.0
            wall[0], boot[0] = 1004.0, 104.0
            with contextlib.redirect_stderr(io.StringIO()):
                d2.step(0)
            self.assertIsNone(d2.wish)
            self.assertEqual(list(d2.waiting.values()), [s2])
            d2.events.put((d2.child, {"type": "system", "subtype": "init"}))
            d2.step(0)
            self.assertFalse(d2.halted)

    def test_desk_start_sets_agy_file_token_storage_env(self):
        seen = {}

        def fake_spawn(cmd, **kw):
            seen.update(kw)
            return FakeChild()

        clean = {k: v for k, v in os.environ.items() if k != "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"}
        clean["HUB_KEEP_ENV"] = "yes"
        with patch.dict(os.environ, clean, clear=True), \
             patch.object(desk.hook, "spool", side_effect=lambda path, target: self.tmp/"spool"/target):
            d = desk.Desk("host", self.store, spawn=fake_spawn)
            d.start()
        self.assertEqual(seen["env"]["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "1")
        self.assertEqual(seen["env"]["HUB_KEEP_ENV"], "yes")


if __name__ == "__main__":
    unittest.main()
