"""Unattended seat lifecycle, pin durability, reader EOF, Stop clock and shutdown."""
import contextlib
import errno
import io
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from controller import desk, seat, stand_in
from hub import engines, shifts
from hub.store import Store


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
        self.store = Store(self.tmp/"hub.sqlite3")
        self.pin = self.tmp/"seat/session"
        self.projects = self.tmp/"claude-projects"
        self.enterContext(patch.object(seat, "pin", return_value=self.pin))
        self.enterContext(patch.object(desk, "folder", return_value=self.projects))
        self.enterContext(patch.object(seat, "LOCKS", self.tmp/"locks"))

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
        with patch.object(stand_in, "prepare", return_value=place), \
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

        with patch.object(seat, "own_store", return_value=seated), patch.object(desk.signal, "signal"):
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


if __name__ == "__main__":
    unittest.main()
