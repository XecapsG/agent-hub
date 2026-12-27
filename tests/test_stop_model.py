"""Small event walks with the real message table and a fake child."""
from contextlib import contextmanager, redirect_stderr
import io
from pathlib import Path
import random
import sqlite3
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from controller import desk, hook, seat, stand_in
from hub import shifts
from hub.store import Store


class Model(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.taken = set()
        self.locked = False
        self.enterContext(patch.object(Store, "db", lambda store, write=False: self.connection(write)))
        self.store = shifts.Seated(root/"test.db", "host")
        self.db.commit()
        self.enterContext(patch.object(seat, "pin", lambda target: root/"pin"))
        self.enterContext(patch.object(hook, "catch_up", lambda *args: None))
        self.enterContext(patch.object(desk.mcp, "heard", lambda *args: None))
        self.enterContext(patch.object(desk.Desk, "remind", lambda d: None))

    @contextmanager
    def connection(self, write):
        if write and self.locked:
            self.locked = False
            error = sqlite3.OperationalError("busy")
            error.sqlite_errorname = "SQLITE_BUSY"
            raise error
        if write:
            self.db.execute("BEGIN IMMEDIATE")
            with self.db:
                yield self.db
        else:
            yield self.db

    def restart(self):
        row = self.store.take()
        cls = stand_in.StandIn if row["holder"] == "codex" else desk.Desk
        d = self.d = cls("host", self.store)
        d.sid = str(uuid.UUID(int=1))
        d.child = type("Child", (), {"stdin": io.StringIO()})()
        d.record = lambda event, at=None: hook.handle(self.db, "host", event, at)
        d.wanted = lambda: (d.applied, d.engine)
        d.log.replace_stop(None)
        send = d.send

        def checked(item):
            if item["id"] in self.taken:
                self.assertTrue(item["again"], "duplicate without uncertainty")
            send(item)

        d.send = checked
        if cls is stand_in.StandIn:
            d.row = row
            d.once("began", stand_in.BEGUN)
            d.call = lambda method, **kw: {"turn": {"id": kw.get("clientUserMessageId")}}
            # A resumed Codex turn with a receipt still owes the owner an answer.
            if not d.log.open() and d.log.state()["state"] == "active":
                d.say_to(stand_in.CONTINUE, "resume")
        else:
            d.interrupted()

    def walk(self, path, rng=random):
        for table in ("seat_messages", "cache", "shifts"):
            self.db.execute("DELETE FROM "+table)
        self.locked = False
        self.store.take()
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        self.restart()
        self.taken.clear()
        numbers, stopped = [], set()
        other_tab = None
        taps = 0
        dead = answered = False
        last_tap = -1
        ended = 0

        def step(event=None):
            d = self.d
            if event:
                d.events.put((d.child, event))
            was = d.halted
            try:
                d.step(0)
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorname != "SQLITE_BUSY":
                    raise
            if d.halted and not was:
                if d.halted_turn in d.heard or (
                        not d.heard and list(d.waiting.values()) == [d.halted_turn] and not d.shown and not d.pending):
                    stopped.add(d.halted_turn)
                self.assertEqual(last_tap, ended, history)
            self.assertFalse(stopped.intersection(d.waiting.values()) - before, history)
            if d.busy and d.reported and d.reported[-1]:
                self.assertEqual(d.log.state()["state"], "active", history)

        def choices():
            d = self.d
            actions = []
            if len(numbers) < 3:
                actions.append("s")
            if numbers and taps < 2:
                actions.append("x")
                if other_tab:
                    actions.append("y")
            if dead:
                return actions + ["r"]
            if numbers:
                actions += ["p", "d", "h"]
                if "b" not in history:
                    actions.append("b")
            if d.waiting:
                if not d.halted:
                    actions.append("t")
                if not d.turn and not isinstance(d, stand_in.StandIn):
                    actions.append("i")
            if d.turn or getattr(d, "active", None):
                if answered or d.halted or (isinstance(d, stand_in.StandIn) and d.waiting and not d.turn):
                    actions.append("e")
                if not d.halted and (d.heard or not d.waiting):
                    actions.append("a")
            return actions

        # s send, x Stop, y second tab, p poll, b busy poll, d death, r restart,
        # h change shift, i init, t take, a answer, e end. Drain each prefix to rest.
        history = ""
        length = rng.randrange(12, 40) if path is None else len(path)
        for index in range(length+24):
            d = self.d
            before = set(d.waiting.values())
            if index == length:
                path = history
                more = choices()
            if index < length:
                action = rng.choice(choices()) if path is None else path[index]
            elif dead:
                action = "r"
            elif d.halted:
                action = "e"
            elif d.waiting:
                action = "t"
            elif d.turn or getattr(d, "active", None):
                action = "e" if answered else "a"
            elif d.log.open() or self.store.cache(seat.STOP+"host")[1] or d.busy or d.log.marks:
                action = "p"
            else:
                break
            history += action
            # A reply before the last steering message is only progress.
            if action in "trhe":
                answered = False
            elif action == "a":
                answered = True
            codex = isinstance(d, stand_in.StandIn)
            if action == "s":
                numbers.append(seat.Log(self.store).add("owner", "Check"))
            elif action in "xy":
                taps += 1
                turn = other_tab if action == "y" else d.log.state()["activeTurn"]
                other_tab = turn
                if turn and d.log.stop(turn).get("stopped"):
                    last_tap = ended
                    number = int(turn[1:])
                    if d.log.waiting(number):
                        stopped.add(number)
            elif action == "d":
                dead = True
            elif action in "rh":
                if action == "h":
                    shifts.begin(self.db, "host", "claude" if codex else "codex", "test", "owner")
                self.restart()
                dead = False
                ended += 1
            elif action == "i":
                step({"type": "system", "subtype": "init"})
            elif action == "t":
                uid, number = next(iter(d.waiting.items()))
                self.assertNotIn(number, stopped, history)
                if codex:
                    step({"method": "turn/started", "params": {"turn": {"id": d.active}}})
                    step({"method": "item/completed", "params": {"item": {"type": "userMessage", "clientId": uid}}})
                else:
                    if not d.turn:
                        step({"type": "system", "subtype": "init"})
                    step({"type": "user", "isReplay": True, "uuid": uid})
                self.taken.add(number)
            elif action == "a":
                step({"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "Done"}}}
                     if codex else {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done"}]}})
            elif action == "e":
                ended += 1
                step({"method": "turn/completed", "params": {"turn": {"id": d.active, "status": "interrupted" if d.halted else "completed"}}}
                     if codex else {"type": "result", "terminal_reason": "aborted" if d.halted else "success",
                                    "message_undelivered": d.halted and not d.heard and not d.pending and not d.shown})
            else:
                self.locked = action == "b"
                step()
                self.locked = False
        else:
            self.fail("stuck "+path)
        self.d.report()
        rows = self.d.log.reached()
        for number in numbers:
            if rows[number]["step"] != "stopped":
                self.assertIn(number, self.taken, path)
                self.assertEqual(rows[number]["step"], "seen", path)
        self.assertFalse(self.d.busy or self.d.waiting or self.d.heard, path)
        self.assertFalse(self.d.log.open(), path)
        self.assertTrue(self.d.log.more()["canStop"], path)
        self.assertEqual(self.d.log.state()["state"], "idle", path)
        return more

    def test_restart_after_interrupt(self):
        for path in ("spixpdr", "sptxpdr", "shpxpdr"):
            with self.subTest(path=path):
                self.walk(path)

    def test_turn_after_a_crossed_answer(self):
        self.restart()
        d = self.d
        number = d.log.add("owner", "Next")
        d.log.add("agent", "Previous answer")
        time.sleep(.02)  # Python 3.12 counts time in steps of 16 ms on Windows.
        d.step(0)
        d.step(0)
        self.assertEqual(d.log.state()["activeTurn"], f"m{number}")

        d.log.arrived(number)
        self.assertTrue(d.log.cancel(d.log.add("owner", "Later")))
        self.assertEqual(d.log.state()["activeTurn"], f"m{number}")

    def test_old_desk_receipt_across_an_answer(self):
        log = seat.Log(self.store)
        with patch.object(time, "time", return_value=1000):
            note = log.add("owner", "During")
            order = log.add("owner", "Next")
            log.add("agent", "Previous answer")
        # Old desks mark delivery without an answer id. A note read during the turn ends with it.
        self.db.execute("UPDATE seat_messages SET delivered=1001,steered=(id=?) WHERE role='owner'", (note,))
        with patch.object(time, "time", return_value=1002):
            self.assertEqual(log.state()["activeTurn"], f"m{order}")
            self.assertTrue(log.unanswered())
            self.assertEqual(desk.handover.unanswered(log, 1002), "> Next")
            self.restart()
            self.assertFalse(log.unanswered())
            self.assertIsNone(log.state()["activeTurn"])

    def test_restart_after_crossed_answer(self):
        self.restart()
        d = self.d
        number = d.log.add("owner", "Next")
        d.log.add("agent", "Previous answer")
        time.sleep(.02)  # Python 3.12 counts time in steps of 16 ms on Windows.
        d.step(0)
        d.log.arrived(number)
        self.restart()
        self.restart()
        self.assertEqual(self.db.execute("SELECT count(*) FROM seat_messages WHERE author='hub'").fetchone()[0], 1)

    def test_restart_after_clock_correction(self):
        self.restart()
        with patch.object(time, "time", return_value=time.time()+3600):
            number = self.d.log.add("owner", "Check")
            self.d.step(0)
            self.d.log.arrived(number)
        self.d.log.add("agent", "Done")
        self.restart()
        self.assertFalse(self.d.log.rows("m.author='hub'", (), "DESC", 1))

    def test_daily_note_does_not_take_the_owners_stop(self):
        self.restart()
        d = self.d
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        owner = d.log.add("owner", "Cancel this")
        note = d.log.add("owner", "Daily check")
        self.db.execute("UPDATE seat_messages SET author='hub' WHERE id=?", (note,))
        self.assertEqual(d.log.stop(d.log.state()["activeTurn"]), {"stopped": True})
        d.step(0)
        self.assertEqual(d.log.reached()[owner]["step"], "stopped")
        self.assertEqual(list(d.waiting.values()), [note])

    def test_daily_note_during_crossed_turn(self):
        self.restart()
        d = self.d
        owner = d.log.add("owner", "Continue")
        d.log.add("agent", "Previous answer")
        time.sleep(.02)  # Python 3.12 counts time in steps of 16 ms on Windows.
        d.step(0)
        d.step(0)
        d.log.arrived(owner)
        note = d.log.add("owner", "Daily check")
        self.db.execute("UPDATE seat_messages SET author='hub' WHERE id=?", (note,))
        self.assertEqual(d.log.state()["activeTurn"], f"m{owner}")
        d.log.add("agent", "Done")
        self.assertFalse(d.log.unanswered())

    def test_restart_after_daily_note(self):
        self.restart()
        number = self.d.log.add("owner", "Daily check")
        self.db.execute("UPDATE seat_messages SET author='hub' WHERE id=?", (number,))
        self.d.step(0)
        self.d.log.arrived(number)
        self.restart()
        self.assertFalse(self.d.log.rows("m.role='agent'", (), "DESC", 1))

    def test_forced_exit_ends_local_helpers(self):
        d, second = self.pending_interrupt()
        d.help([hook.helper("abc123", title="Review")])
        d.eof = True
        with patch.object(d, "close"):
            d.leave()
        self.assertEqual(self.db.execute("SELECT count(*) FROM helpers WHERE ended IS NULL").fetchone()[0], 0)
        self.assertEqual(d.log.waiting(), second)

    def pending_interrupt(self):
        self.restart()
        d = self.d
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        first = d.log.add("owner", "First")
        d.step(0)
        d.handle({"type": "system", "subtype": "init"})
        d.handle({"type": "user", "isReplay": True, "uuid": next(iter(d.waiting))})
        d.handle({"type": "assistant", "message": {}})
        d.log.stop(f"m{first}")
        d.step(0)
        second = d.log.add("owner", "Next")
        d.step(0)
        self.assertTrue(d.halted)
        self.assertEqual(d.log.waiting(), second)
        return d, second

    def test_silent_interrupt_leaves_for_service_restart(self):
        d, second = self.pending_interrupt()
        with patch.object(time, "monotonic", return_value=time.monotonic()+desk.SILENT+1):
            with self.assertRaises(ConnectionError):
                d.step(0)
        self.restart()
        self.d.step(0)
        self.assertEqual(list(self.d.waiting.values()), [second])

    def test_child_exit_records_stop_before_restart(self):
        d, second = self.pending_interrupt()
        d.eof = True
        with patch.object(d, "close"):
            d.leave()
        self.assertTrue(d.log.rows("m.author='hub' AND m.text=?", (desk.STOPPED,), "DESC", 1))
        self.assertEqual(d.log.waiting(), second)

    def test_finished_during_interrupt(self):
        d, second = self.pending_interrupt()
        d.handle({"type": "result", "terminal_reason": "completed"})
        d.step(0)
        self.assertEqual(list(d.waiting.values()), [second])
        self.assertFalse(d.log.rows("m.author='hub' AND m.text=?", (desk.STOPPED,), "DESC", 1))

    def test_new_send_during_interrupt(self):
        d, second = self.pending_interrupt()
        d.handle({"type": "result", "terminal_reason": "aborted", "message_undelivered": True})
        d.step(0)
        self.assertEqual(list(d.waiting.values()), [second])

    def test_restart_with_stop_receipt_waiting_for_sqlite(self):
        self.restart()
        d = self.d
        self.store.cache_put(seat.STOPS+"host", time.time(), True)
        number = d.log.add("owner", "Check")
        d.step(0)
        d.handle({"type": "system", "subtype": "init"})
        d.log.stop(f"m{number}")
        d.asked_to_stop()
        self.locked = True
        d.handle({"type": "result", "terminal_reason": "aborted", "message_undelivered": True})
        d.asked_to_stop()
        self.restart()
        self.assertEqual(self.d.log.reached()[number]["step"], "stopped")

    def test_retry_busy_report(self):
        self.restart()
        d = self.d
        d.busy = True
        d.report()
        d.busy = False
        self.locked = True
        d.report()
        d.report()
        self.assertEqual(d.log.state()["state"], "idle")

    def test_restart_keeps_the_next_unconfirmed_message_stoppable(self):
        self.restart()
        log = self.d.log
        log.arrived(log.add("owner", "First"))
        next_id = log.add("owner", "Next")
        log.claim()
        self.restart()
        self.assertEqual(self.d.log.state()["activeTurn"], f"m{next_id}")

    def test_a_forgotten_message_does_not_hide_a_fresh_one(self):
        log = seat.Log(self.store)
        log.arrived(log.add("owner", "Never answered"))
        self.db.execute("UPDATE seat_messages SET at=at-?", (seat.WAIT+60,))
        self.assertEqual(log.state()["state"], "idle")
        fresh = log.add("owner", "Next")
        self.assertEqual((log.state()["state"], log.state()["activeTurn"]), ("active", f"m{fresh}"))

    def test_restart_between_replay_and_receipt(self):
        log = seat.Log(self.store)
        number = log.add("owner", "Already answered")
        log.claim()
        hook.add(self.db, "host", "agent", desk.ANSWERED, time.time(), True, f"answered/{number}", "hub")
        again = seat.Log(self.store)
        self.assertFalse(again.open() or again.unanswered() or again.handed() or again.cancel(number) or again.claim())
        self.assertIsNone(again.state()["activeTurn"])

    def test_orders_across_an_answer(self):
        # The same prompt can be sent before the last answer and taken on either side of it.
        for delta in (0, .016, -1):
            for order in ("sha", "shax", "sxha", "shxa", "sxhaf", "shas", "shasu", "shasc", "shap", "shastf"):
                with self.subTest(delta=delta, order=order), patch.object(time, "time", lambda: now):
                    self.db.execute("DELETE FROM seat_messages")
                    log = seat.Log(self.store)
                    now = 1000
                    for up, event in enumerate(order, 1):
                        if event == "s":
                            latest = log.add("owner", "Work")
                        elif event == "h":
                            first = log.claim()["id"]
                        elif event == "a":
                            log.arrived(first)
                        elif event == "u":
                            log.add("owner", "Daily")
                            self.db.execute("UPDATE seat_messages SET author='hub' WHERE text='Daily'")
                        elif event == "c":
                            self.assertTrue(log.cancel(latest))
                        elif event == "t":
                            log.submitted(log.claim()["id"], now, True, up)
                        elif event == "p":
                            hook.add(self.db, "host", "agent", desk.STOPPED, now, True, author="hub")
                        else:
                            log.add("agent", "Done")
                            hook.arrived(self.db, "host", True, now, up)
                        now += delta
                    cut = order[-1] not in "xfp"
                    self.assertEqual(log.state()["activeTurn"], f"m{first}" if cut else None)
                    self.assertEqual(desk.handover.unanswered(log, max(1000, now)), "> Work" if cut else "")
                    self.restart()
                    self.restart()
                    self.assertEqual(sum(row["text"].endswith(desk.RESTARTED) for row in log.rows("1", (), "ASC", 10)), int(cut))

    def test_orders(self):
        paths = [""]
        for _ in range(5):
            paths = [p+c for p in paths for c in self.walk(p)]
        rng = random.Random(12345)
        for _ in range(100):
            self.walk(None, rng)
