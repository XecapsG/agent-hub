"""Tests for controller decisions, target pagination, Remote Control terminal and hooks."""
import base64
from collections import deque
import io
import json
import os
from pathlib import Path
import runpy
import select
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from controller import continuity, decisions, desk, hook, seat, session, stand_in, targets, terminal
from controller.context_stats import digest
from hub import machine, contexts, engines, shifts
from hub.store import Store

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
RULE = "─" * 20


def box(*lines):
    return "\n".join([RULE, *lines, RULE])


class DecisionsTests(unittest.TestCase):
    def test_a_server_event_precedes_a_buffered_answer(self):
        reader = Mock()
        req = decisions.Requests("th", lambda: "th", stdin=reader)
        client = Mock()
        client.next_event.return_value = {"method": "serverRequest/resolved"}
        for pending, ready in ((True, True), (False, True), (False, False)):
            client.pending = pending
            reader.ready.return_value = ready
            with patch.object(select, "select", return_value=([client.sock], [], [])) as poll:
                self.assertEqual(req.next(client, "turn"), client.next_event.return_value)
                self.assertEqual(poll.called, not pending)
        reader.take.assert_not_called()
        client.send.assert_not_called()

    @unittest.skipIf(machine.WINDOWS, "Windows select cannot poll a pipe")
    def test_buffered_stdin_does_not_strand_second_answer(self):
        req = decisions.Requests("th", lambda: "th")
        first = req.add({"id": 1, "method": "item/commandExecution/requestApproval",
                         "params": {"threadId": "th", "turnId": "t1", "itemId": "i1", "command": "ls", "cwd": "/srv/demo"}})
        second = req.add({"id": 2, "method": "item/permissions/requestApproval",
                          "params": {"threadId": "th", "turnId": "t1", "itemId": "i2",
                                     "permissions": {"network": {"enabled": True}}}})
        k1, k2 = first["request"]["key"], second["request"]["key"]
        sock_a, sock_b = socket.socketpair()
        self.addCleanup(sock_a.close)
        self.addCleanup(sock_b.close)
        client = Mock(sock=sock_a, pending=deque())
        r_fd, w_fd = os.pipe()
        reader = io.TextIOWrapper(os.fdopen(r_fd, "rb"))
        writer = os.fdopen(w_fd, "wb")
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        writer.write(json.dumps({"key": k1, "value": "accept"}).encode() + b"\n"
                     + json.dumps({"key": k2, "value": "decline"}).encode() + b"\n")
        writer.flush()
        real_select = select.select
        client.next_event.return_value = {"method": "ping"}
        with patch.object(sys, "stdin", reader), \
             patch.object(decisions.select, "select", side_effect=lambda r, w, x, _t=None: real_select(r, w, x, 0)):
            got1 = req.next(client, "t1")
            sock_b.send(b"x")
            sock_evt = req.next(client, "t1")
            sock_a.recv(1)
            got2 = req.next(client, "t1")
            writer.close()
            closed = req.next(client, "t1")
        self.assertEqual(got1, {"answerResult": {"submitted": k1}})
        self.assertEqual(sock_evt, {"method": "ping"})
        self.assertEqual(got2, {"answerResult": {"submitted": k2}})
        self.assertEqual(closed, {"method": "thread/closed", "params": {"threadId": "th"}})
        self.assertEqual([c.args[0] for c in client.send.call_args_list], [
            {"id": 1, "result": {"decision": "accept"}},
            {"id": 2, "result": {"permissions": {}, "scope": "turn"}}])

    @unittest.skipIf(machine.WINDOWS, "Windows select cannot poll a pipe")
    def test_main_reads_stdin_in_chunks_without_stranding_next_line(self):
        class CountingRaw(io.RawIOBase):
            def __init__(self, inner):
                self.inner, self.calls = inner, 0
            def readable(self):
                return True
            def fileno(self):
                return self.inner.fileno()
            def read(self, size=-1):
                self.calls += 1
                return self.inner.read(size)
            def close(self):
                self.inner.close()
                super().close()

        r_fd, w_fd = os.pipe()
        counting = CountingRaw(os.fdopen(r_fd, "rb", buffering=0))
        reader = io.TextIOWrapper(io.BufferedReader(counting))
        writer = os.fdopen(w_fd, "wb")
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        sock_a, sock_b = socket.socketpair()
        self.addCleanup(sock_a.close)
        self.addCleanup(sock_b.close)
        req = decisions.Requests("th", lambda: "th")
        added = req.add({"id": 1, "method": "item/commandExecution/requestApproval",
                         "params": {"threadId": "th", "turnId": "t1", "itemId": "i1", "command": "ls", "cwd": "/srv/demo"}})
        key = added["request"]["key"]
        writer.write(json.dumps({"action": "watch", "pad": "x" * 16000}).encode() + b"\n"
                     + json.dumps({"key": key, "value": "accept"}).encode() + b"\n")
        writer.flush()
        out = io.TextIOWrapper(io.BytesIO())
        seen = {}

        def fake_exchange(payload, **kwargs):
            seen["pad"] = len(payload["pad"])
            seen["calls"] = counting.calls
            req.stdin = kwargs["stdin"]
            seen["second"] = req.next(Mock(sock=sock_a, pending=deque()), "t1")
            yield {"ok": True}

        with patch("signal.signal"), patch.object(session, "exchange", side_effect=fake_exchange), \
             patch.object(sys, "stdin", reader), patch.object(sys, "stdout", out):
            runpy.run_module("controller", run_name="__main__")
        self.assertEqual(seen["pad"], 16000)
        self.assertLessEqual(seen["calls"], 4)
        self.assertEqual(seen["second"], {"answerResult": {"submitted": key}})
        self.assertEqual(json.loads(out.buffer.getvalue()), {"ok": True})

    def test_chinese_text_is_not_flagged_as_secret(self):
        long_zh = "\u4e2d\u6587\u6d4b\u8bd5" * 11
        self.assertGreaterEqual(len(long_zh), 40)
        self.assertTrue(decisions.safe(long_zh))
        self.assertTrue(decisions.safe("$\u4e2d\u6587 \u6d4b\u8bd5=\u4e2d\u6587"))
        self.assertFalse(decisions.safe("a" * 40))
        self.assertFalse(decisions.safe("\u4e2d\u6587.env\u6587\u4ef6"))
        self.assertFalse(decisions.safe("\u4e2d\u6587KEY=\u6587\u4ef6"))
        params = {"threadId": "th", "turnId": "t1", "itemId": "i1",
                  "questions": [{"id": "q1", "question": long_zh, "isOther": True,
                                 "options": [{"label": long_zh, "description": long_zh}]}]}
        card = decisions.describe("item/tool/requestUserInput", params)
        self.assertEqual(card["kind"], "input")
        self.assertEqual(decisions.answer(card, params, [long_zh]), {"answers": {"q1": {"answers": [long_zh]}}})
        req = decisions.Requests("th", lambda: "th")
        added = req.add({"id": 7, "method": "item/tool/requestUserInput", "params": params})
        client = Mock()
        res = req.respond(client, {"key": added["request"]["key"], "value": [long_zh]}, "t1")
        self.assertEqual(res, {"submitted": added["request"]["key"]})
        client.send.assert_called_once_with({"id": 7, "result": {"answers": {"q1": {"answers": [long_zh]}}}})


class TargetsTests(unittest.TestCase):
    def test_loaded_and_resolve_paginate_next_cursor(self):
        root = Path(__file__).resolve().parent/"demo"
        studio = {"demo": (root, "Demo controller")}

        def meta(ident):
            return {"thread": {"id": ident, "cwd": str(root), "name": "Demo controller", "status": {"type": "idle"}}}

        # Single match on page 2 is found.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"], "nextCursor": None},
            meta("t2")]
        with patch.dict(targets.STUDIOS, studio, clear=True), \
             patch.object(targets, "read_rows", return_value=[("t2", str(root))]):
            self.assertEqual(targets.resolve(client, "demo"), "t2")
        self.assertEqual([c.args for c in client.call.call_args_list[:2]], [
            ("thread/loaded/list", {"limit": 100}),
            ("thread/loaded/list", {"limit": 100, "cursor": "p2"})])

        # Duplicate match across pages is rejected.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"]},
            meta("t1"),
            meta("t2")]
        with patch.dict(targets.STUDIOS, studio, clear=True), \
             patch.object(targets, "read_rows", return_value=[("t1", str(root)), ("t2", str(root))]):
            self.assertIsNone(targets.resolve(client, "demo"))

        # session.current() also sees threads beyond page 1.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"]},
            {"thread": {"id": "t2", "cwd": str(session.ROOT), "status": {"type": "idle"}}}]
        self.assertEqual(session.current(client, "t2"), "idle")

        # Repeated cursor raises ValueError.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "loop"},
            {"data": ["t2"], "nextCursor": "loop"}]
        with self.assertRaises(ValueError):
            targets.loaded(client)

    def test_continuity_reconnect_paginates_loaded_threads(self):
        pin = digest("t2")
        # Already loaded on page 2: returns pin without calling thread/resume.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"]}]
        self.assertEqual(continuity.reconnect(client, "host", "t2", session.ROOT, read_pin=lambda _t: pin), pin)
        self.assertEqual([c.args for c in client.call.call_args_list], [
            ("thread/loaded/list", {"limit": 100}),
            ("thread/loaded/list", {"limit": 100, "cursor": "p2"})])

        # Unloaded pinned thread with >100 other loaded threads resumes instead of failing.
        client = Mock()
        client.call.side_effect = [
            {"data": ["a"], "nextCursor": "p2"},
            {"data": ["b"]},
            {"thread": {"id": "t2", "cwd": str(session.ROOT), "status": {"type": "notLoaded"}}},
            {"thread": {"id": "t2", "cwd": str(session.ROOT), "status": {"type": "idle"}}}]
        self.assertEqual(continuity.reconnect(client, "host", "t2", session.ROOT, read_pin=lambda _t: pin), pin)
        self.assertEqual(client.call.call_args_list[-1].args[0], "thread/resume")

        # Full status exchange succeeds when pinned thread sits on page 2.
        client = Mock()
        client.call.side_effect = [
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"]},
            {"data": ["t1"], "nextCursor": "p2"},
            {"data": ["t2"]},
            {"thread": {"id": "t2", "cwd": str(session.ROOT), "status": {"type": "idle"}}},
            {"data": []}]
        with patch.object(session, "duty", return_value="t2"), patch.object(session, "connect") as conn:
            conn.return_value.__enter__.return_value = client
            recover = lambda c, t, h, r: continuity.reconnect(c, t, h, r, read_pin=lambda _t: pin)
            status, = session.exchange({}, recover=recover, read_pin=lambda _t: pin)
        self.assertEqual((status["thread"], status["state"]), ("t2", "idle"))


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root / "hub.sqlite3")
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root / "run")}))
        self.enterContext(patch.object(machine, "passing", return_value=self.root / "run"))
        self.enterContext(patch.object(seat, "INBOX", self.root / "inbox"))
        self.enterContext(patch.object(terminal, "PROC", self.root / "proc"))
        (self.root / "proc").mkdir()

    def test_field_parses_sgr_colors_and_dim_hints(self):
        self.assertEqual(terminal.field(box("\x1b[38;2;153;153;153m❯\x1b[0m \x1b[38;2;255;255;255m[WEB PAGE] hi\x1b[0m")),
                         "[WEB PAGE] hi")
        self.assertEqual(terminal.field(box("\x1b[48;2;2;2;2m❯ [WEB PAGE] hi\x1b[0m")), "[WEB PAGE] hi")
        self.assertEqual(terminal.field(box("\x1b[38;5;2m❯\x1b[0m \x1b[48;5;2mhello\x1b[0m")), "hello")
        self.assertEqual(terminal.field(box("\x1b[58;5;2m❯\x1b[0m words")), "words")
        self.assertEqual(terminal.field(box("\x1b[2m❯\x1b[22m [WEB PAGE] hi")), "[WEB PAGE] hi")
        self.assertEqual(terminal.field(box("\x1b[2m❯\x1b[0mhi")), "hi")
        self.assertEqual(terminal.field(box("❯ [WEB PAGE] hi\x1b[2m autocomplete\x1b[0m")), "[WEB PAGE] hi")
        self.assertEqual(terminal.field(box('\x1b[2m❯ Try "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box('❯ \x1b[2mTry "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box('\x1b[2;38;2;0;22;0m❯ Try "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box('\x1b[38;2;100;100;100;2m❯ Try "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box('❯ \x1b[7mT\x1b[0;2mry "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box('❯ \x1b[7mT\x1b[27;2mry "fix"\x1b[0m')), "")
        self.assertEqual(terminal.field(box("❯ hel\x1b[7ml\x1b[0;2mo world\x1b[0m")), "hel")
        self.assertEqual(terminal.field(box("❯ hell\x1b[7mo\x1b[27m")), "hello")
        self.assertEqual(terminal.field(box("❯ he\x1b[7ml\x1b[27mlo")), "hello")
        self.assertEqual(terminal.field(box("❯ \x1b[7m[Pasted text #1]\x1b[0;2m hint\x1b[0m")), "[Pasted text #1]")
        self.assertEqual(terminal.field(box("❯ \x1b[38;5;7mhello\x1b[2m hint\x1b[0m")), "hello")
        self.assertEqual(terminal.field(box("\x1b[38;2;200;200;200m❯ line 1\x1b[0m", "  line 2")), "line 1\n  line 2")

    def test_write_accepts_truecolor_box_without_retrying(self):
        screens = iter([
            box('\x1b[38;2;120;120;120m❯ \x1b[7mp\x1b[0;2mlaceholder\x1b[0m'),
            box("\x1b[38;2;120;120;120m❯\x1b[0m \x1b[38;2;255;255;255m[WEB PAGE] hi\x1b[0m"),
            box('\x1b[38;2;120;120;120m❯ \x1b[7mp\x1b[27;2mlaceholder\x1b[0m')])
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd[3:], kwargs.get("input")))
            return subprocess.CompletedProcess(cmd, 0, stdout=next(screens) if cmd[3] == "capture-pane" else "")

        term = terminal.Terminal("host", self.store, run=fake_run)
        self.assertTrue(term.write("hi"))
        self.assertEqual([c[0][0] for c in calls if c[0][0] in ("paste-buffer", "send-keys")],
                         ["paste-buffer", "send-keys"])

    def test_return_from_codex_to_fresh_claude_announces_handover(self):
        with self.store.db(True) as db:
            codex_id = shifts.begin(db, "host", "codex", "owner", "me", now=100)
            db.execute("UPDATE shifts SET state='on', began=101, told=101 WHERE id=?", (codex_id,))
            claude_id = shifts.begin(db, "host", "claude", "owner", "me", now=200, brief="Codex summary")
        seated = shifts.Seated(self.store.path, "host")
        contexts.observe(seated, "host", 123456, 400000, False, now=190)
        screens = iter([
            box("❯ "),
            None,  # Show the full paste, as a prefix is not enough to submit.
            box("❯ ")])
        pasted = []

        def fake_run(cmd, **kwargs):
            if cmd[3] == "load-buffer":
                pasted.append(kwargs.get("input"))
            return subprocess.CompletedProcess(cmd, 0, stdout=(next(screens) or box("❯ "+pasted[-1])) if cmd[3] == "capture-pane" else "")

        term = terminal.Terminal("host", seated, run=fake_run)
        with patch.object(seat, "pin", return_value=self.root / "session"), \
             patch.object(desk, "folder", return_value=self.root / "claude-proj"), \
             patch.object(stand_in, "ACTING", self.root / "acting"):
            term.start()
            self.assertIsNotNone(term.owed)
            self.assertEqual(term.owed["id"], claude_id)
            self.assertIsNone(contexts.live(seated, "host")["used"])
            term.step(wait=0)
        self.assertIsNone(term.owed)
        self.assertEqual(len(pasted), 1)
        note_file = self.root / "inbox" / f"host-shift-{claude_id}.md"
        self.assertTrue(note_file.is_file())
        self.assertIn("Codex summary", note_file.read_text())
        self.assertIn(str(note_file), pasted[0])
        with seated.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "Taken over."})
            row = shifts.current(db, "host")
        self.assertEqual(row["state"], "on")
        self.assertIsNotNone(row["told"])

    def test_model_change_waits_for_running_helpers(self):
        fake_run = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="")
        term = terminal.Terminal("host", self.store, run=fake_run)
        term.applied, term.engine, term.beat = 500000, engines.DEFAULT, time.monotonic() + 100
        contexts.observe(self.store, "host", 1000, 500000, False)
        with self.store.db(True) as db:
            hook.helpers(db, "host", 100, changed=[hook.helper("h1", "Explore", "reading", run=True)])
        engines.save(self.store, "me", "host", "claude-sonnet-5-6", "high")
        with patch.object(term, "close") as close, patch.object(term, "start") as start:
            term.step(wait=0)
            close.assert_not_called()
            start.assert_not_called()
            with self.store.db(True) as db:
                hook.helpers(db, "host", 110, changed=[hook.helper("h1", "Explore", "reading", run=False)])
                hook.helpers(db, "other", 110, changed=[hook.helper("h2", "Explore", "other", run=True)])
            term.step(wait=0)
            close.assert_called_once()
            start.assert_called_once()

    def test_step_recovers_when_live_cache_row_is_missing(self):
        fake_run = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="")
        term = terminal.Terminal("host", self.store, run=fake_run)
        term.applied, term.engine, term.beat = 500000, engines.DEFAULT, time.monotonic() + 100
        self.assertIsNone(contexts.live(self.store, "host"))
        blocker = sqlite3.connect(self.store.path)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with patch.object(self.store, "patience", 0):
                term.step(wait=0)
        finally:
            blocker.rollback()
        self.assertIsNone(contexts.live(self.store, "host"))
        term.step(wait=0)
        live = contexts.live(self.store, "host")
        self.assertIsNotNone(live)
        self.assertEqual((live["busy"], live["size"]), (False, 500000))

    def test_old_prompts_cannot_reopen_a_turn_after_window_restart(self):
        term = terminal.Terminal("host", self.store, run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=""))
        def keep():
            with self.store.db(True):
                hook.store(self.store.path, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "old"}, patience=0)
        with patch.object(term, "session", return_value=("session", False)), patch.object(term, "clear", side_effect=keep):
            term.start()
        term.step(wait=0)
        self.assertFalse(contexts.live(self.store, "host")["busy"])
        self.assertEqual([r["text"] for r in term.log.rows("1", (), "ASC", 9)], ["old"])
        # Heartbeats do not stop a new prompt from taking effect when stored late.
        keep()
        contexts.touch(self.store, "host")
        term.step(wait=0)
        self.assertTrue(contexts.live(self.store, "host")["busy"])
        keep()
        contexts.idle(self.store, "host")
        hook.catch_up(self.store.path, "host")
        self.assertFalse(contexts.live(self.store, "host")["busy"])

    def test_old_hook_without_boot_time_stays_idle_after_a_reset(self):
        contexts.observe(self.store, "host", None, 500000, False, now=500)
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit"}, now=400, ref="kept/old")
        self.assertFalse(contexts.live(self.store, "host")["busy"])
        # Resetting the window is no proof of delivery.
        msg = seat.Log(self.store, "host")
        ident = msg.add("owner", "waiting")
        msg.submitted(ident, 499, False)
        self.assertEqual(msg.handed(), [ident])

    def test_start_retries_live_reset_and_clears_pre_reboot_uptime(self):
        # Clean shutdown removes turned_up so a reboot cannot inherit pre-reboot uptime.
        contexts.observe(self.store, "host", 1000, 500000, True, now=100)
        with self.store.db(True) as db:
            hook.busy(db, "host", True, 100, up=500000)
        self.assertEqual(contexts.live(self.store, "host", now=100)["turned_up"], 500000)
        contexts.idle(self.store, "host")
        after_idle = contexts.live(self.store, "host", now=100)
        self.assertFalse(after_idle["busy"])
        self.assertNotIn("turned_up", after_idle)

        # Unclean reboot leaves busy=True, turned_up=500000, and stale Codex used=99999; start() hits SQLITE_BUSY.
        with self.store.db(True) as db:
            codex_id = shifts.begin(db, "host", "codex", "owner", "me", now=100)
            db.execute("UPDATE shifts SET state='on', began=101, told=101 WHERE id=?", (codex_id,))
            shifts.begin(db, "host", "claude", "owner", "me", now=200, brief="summary")
        seated = shifts.Seated(self.store.path, "host")
        contexts.observe(seated, "host", 99999, 400000, True, now=100)
        with seated.db(True) as db:
            hook.busy(db, "host", True, 100, up=500000)
        blocker = sqlite3.connect(self.store.path)
        self.addCleanup(blocker.close)
        real_observe = contexts.observe

        def busy_once(*args, **kwargs):
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with patch.object(seated, "patience", 0):
                    return real_observe(*args, **kwargs)
            finally:
                blocker.rollback()

        fake_run = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="")
        term = terminal.Terminal("host", seated, run=fake_run)
        with patch.object(seat, "pin", return_value=self.root / "session"), \
             patch.object(desk, "folder", return_value=self.root / "claude-proj"), \
             patch.object(contexts, "observe", side_effect=busy_once):
            term.start()
        self.assertEqual(term.initial, (None,))
        self.assertEqual(contexts.live(seated, "host", now=100)["turned_up"], 500000)
        term.owed = None
        term.beat = time.monotonic() + 100

        # While still locked, step() returns early without acting on pre-reboot cache.
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with patch.object(seated, "patience", 0), patch.object(hook, "uptime", return_value=10.0):
                term.step(wait=0)
        finally:
            blocker.rollback()
        self.assertEqual(term.initial, (None,))

        # Once unlocked, step() resets context/live, clearing pre-reboot turned_up, stale busy, and Codex's used.
        with patch.object(hook, "uptime", return_value=10.0):
            term.step(wait=0)
        self.assertIsNone(term.initial)
        live = contexts.live(seated, "host")
        self.assertEqual((live["busy"], live["used"], live["size"]), (False, None, 500000))
        self.assertNotIn("turned_up", live)

        # Even when initial is None, step() resets a row whose turned_up exceeds current uptime.
        with seated.db(True) as db:
            hook.busy(db, "host", False, 302, up=500000.0)
        with patch.object(hook, "uptime", return_value=15.0):
            term.step(wait=0)
        self.assertNotIn("turned_up", contexts.live(seated, "host"))

        # Hooks and submitted() now work normally with post-reboot uptime instead of freezing or faking delivery.
        log = seat.Log(seated, "host")
        msg_id = log.add("owner", "after reboot")
        log.submitted(msg_id, at=300, steered=False, up=11.0)
        with seated.db() as db:
            self.assertIsNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (msg_id,)).fetchone()[0])
        with seated.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "hi"}, now=301, up=12.0)
        self.assertTrue(contexts.live(seated, "host", now=301)["busy"])

    def test_a_second_try_uses_the_same_file_and_old_ones_stay(self):
        inbox = self.root / "inbox"
        inbox.mkdir()
        old = inbox / "host-old-0.png"
        old.write_bytes(PNG)
        os.utime(old, (0, 0))
        log = seat.Log(self.store, "host")
        msg_id = log.add("owner", "look", images=[PNG])
        fake_run = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=box("❯ "))
        term = terminal.Terminal("host", self.store, run=fake_run)
        now = time.time()
        term.applied, term.engine, term.beat = 500000, engines.DEFAULT, time.monotonic() + 100
        contexts.observe(self.store, "host", None, 500000, False, now=now)
        with patch.object(term, "until", return_value=False):
            for later in (0, 10):
                with patch.object(time, "time", return_value=now + later):
                    term.step(wait=0)
        self.assertEqual(sorted(p.name for p in inbox.iterdir()), sorted(["host-old-0.png", f"host-{msg_id}-0.png"]))


class HookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root / "hub.sqlite3")
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root / "run")}))
        self.enterContext(patch.object(machine, "passing", return_value=self.root / "run"))

    def test_spool_and_handle_do_not_grow_sys_path(self):
        before = list(sys.path)
        self.addCleanup(sys.path.__setitem__, slice(None), before)
        sys.path[:] = [p for p in before if p != hook.ROOT]
        hook.spool(self.store.path, "host")
        count = len(sys.path)
        self.assertEqual(sys.path.count(hook.ROOT), 1)
        for _ in range(10):
            hook.spool(self.store.path, "host")
            hook.catch_up(self.store.path, "host")
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "StopFailure", "error": "rate_limit"}, now=100)
            hook.handle(db, "host", {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}, now=101)
        self.assertEqual(len(sys.path), count)
        self.assertEqual(sys.path.count(hook.ROOT), 1)

    def test_delayed_mark_uses_the_boot_clock_even_for_partial_answers(self):
        contexts.observe(self.store, "host", None, 500000, False)
        log = seat.Log(self.store, "host")
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "old"}, now=3000, up=50)
        first = log.add("owner", "one")
        log.claim()
        log.submitted(first, at=2000, steered=False, up=60)
        self.assertIn(first, log.handed())
        second = log.add("owner", "two")
        log.claim()
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "MessageDisplay", "message_id": "m", "index": 0,
                                     "delta": "working", "final": False}, now=1000, up=80)
        log.submitted(second, at=2000, steered=False, up=70)
        self.assertEqual(log.handed(), [])

    def test_backward_clock_jump_does_not_freeze_busy_delivery_or_handover(self):
        contexts.observe(self.store, "host", 1000, 500000, False, now=2000)
        log = seat.Log(self.store, "host")
        m1 = log.add("owner", "first")
        m2 = log.add("owner", "second")
        m3 = log.add("owner", "later")
        m4 = log.add("owner", "delayed mark")
        log.submitted(m1, at=2000, steered=False, up=100)
        log.submitted(m2, at=2000, steered=True, up=101)
        log.submitted(m3, at=2000, steered=False, up=120)

        with self.store.db(True) as db:
            s1 = shifts.begin(db, "host", "claude", "owner", "me", now=1900)
            hook.expect(db, "host", s1, at=2000, steered=False, up=100)
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "hi"}, now=2000, up=100)
        self.assertTrue(contexts.live(self.store, "host", now=2000)["busy"])

        # Wall clock jumps backward from 2000 to 1000 while CLOCK_BOOTTIME advances.
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "MessageDisplay", "message_id": "m", "index": 0,
                                     "delta": "working", "final": True}, now=1000, up=105)
            d1, d2, d3 = [db.execute("SELECT delivered FROM seat_messages WHERE id=?", (i,)).fetchone()[0] for i in (m1, m2, m3)]
            s1_row = db.execute("SELECT state, told FROM shifts WHERE id=?", (s1,)).fetchone()
        self.assertEqual(d1, 2000)
        self.assertIsNone(d2)
        self.assertIsNone(d3)
        self.assertEqual((s1_row["state"], s1_row["told"]), ("on", 1000))

        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "done"}, now=1000, up=110)
            d2, d3 = [db.execute("SELECT delivered FROM seat_messages WHERE id=?", (i,)).fetchone()[0] for i in (m2, m3)]
        live = contexts.live(self.store, "host", now=1000)
        self.assertEqual((live["busy"], live["fresh"]), (False, True))
        self.assertEqual(d2, 1000)
        self.assertIsNone(d3)

        # Delayed submitted() and expect() still see the turn that already ended after the backward jump.
        log.submitted(m4, at=2000, steered=False, up=108)
        with self.store.db(True) as db:
            self.assertEqual(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (m4,)).fetchone()[0], 2000)
            s2 = shifts.begin(db, "host", "claude", "owner", "me", now=1950)
            hook.expect(db, "host", s2, at=2000, steered=False, up=108)
            self.assertEqual(db.execute("SELECT state, told FROM shifts WHERE id=?", (s2,)).fetchone()["state"], "on")

        # Spooled late UserPromptSubmit (up 100) must stay a 2-element array for old seats and must not undo Stop (up 110).
        with self.store.db(True), patch.object(hook.time, "time_ns", return_value=1):
            hook.store(self.store.path, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "stale"},
                       patience=0, now=2000, up=100)
        spooled = list(hook.spool(self.store.path, "host").glob("*.json"))
        self.assertEqual(len(spooled), 1)
        old_now, old_event = json.loads(spooled[0].read_text())
        self.assertEqual((old_now, old_event["_up"]), (2000, 100))
        hook.catch_up(self.store.path, "host")
        live = contexts.live(self.store, "host", now=1000)
        self.assertEqual((live["busy"], live["turned_up"]), (False, 110))

        # Separately, a spooled late Stop (up 115) must not deliver m3 (handed_up 120) even though wall time 2005 >= 2000.
        with self.store.db(True), patch.object(hook.time, "time_ns", return_value=2):
            hook.store(self.store.path, "host", {"hook_event_name": "Stop", "last_assistant_message": "older"},
                       patience=0, now=2005, up=115)
        hook.catch_up(self.store.path, "host")
        with self.store.db() as db:
            self.assertIsNone(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (m3,)).fetchone()[0])

        # StopFailure and Interrupt also clear busy after a backward clock jump.
        for i, event in enumerate(({"hook_event_name": "StopFailure", "error": "server_error"}, {"hook_event_name": "Interrupt"})):
            with self.store.db(True) as db:
                hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "hi"}, now=3000, up=130 + i * 20)
                self.assertTrue(contexts.live(self.store, "host", now=3000)["busy"])
                hook.handle(db, "host", event, now=1500, up=140 + i * 20)
            self.assertFalse(contexts.live(self.store, "host", now=1500)["busy"])


if __name__ == "__main__":
    unittest.main()
