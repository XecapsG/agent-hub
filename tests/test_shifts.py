"""Standing in: returning to Claude after config changes, checking Codex sign-in, and picking an active quota window."""
from contextlib import closing, contextmanager, nullcontext, redirect_stdout
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest

from unittest.mock import patch

import ground
from controller import accounts, desk, gateway, seat
from hub import machine, closed, shifts, targets, usage
from hub.__main__ import main
from hub.store import Problem, Store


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


class LocalOwner(gateway.OwnerHandler):
    gateway = gateway.Gateway(lambda payload: iter([{"error": "offline"}]))

    def trust(self):
        pass


class ShiftTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners": ["owner"], "sign_in": "tailscale"}')
        self.lists = self.root/"config/stand-in.json"
        self.lists.write_text(json.dumps({"host": {"full": {}}}))
        self.enterContext(patch.object(closed, "LISTS", self.lists))
        self.enterContext(patch.object(shifts, "KEPT", frozenset()))
        # A switch needs the program of the other side. The computer of a stranger may have none.
        self.enterContext(patch.object(accounts, "installed", return_value=Path(__file__)))
        self.cfg = {"owners": ["owner"]}
        self.store = Store(self.root/"data/hub.sqlite3")
        self.store.cache_put(shifts.ABLE+"host", 1000, shifts.PIPES)

    def post(self, path, data):
        payload = json.dumps(data).encode()
        lines = [f"POST {path} HTTP/1.1", "Host: localhost:8190", "Tailscale-User-Login: owner",
                 "X-Hub: 1", "Content-Type: application/json", f"Content-Length: {len(payload)}"]
        sock = MemorySocket(("\r\n".join(lines)+"\r\n\r\n").encode()+payload)
        LocalOwner(sock, ("local", 0), SimpleNamespace(cfg=self.cfg, store=self.store))
        head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body)

    def codex_on(self):
        with self.store.db(True) as db:
            number = shifts.begin(db, "host", "codex", "owner", "owner", now=1000)
            db.execute("UPDATE shifts SET state='on',began=1001,told=1001 WHERE id=?", (number,))
        return number

    @unittest.skipIf(machine.WINDOWS, "Linux stand-in and peer credentials")
    def test_two_return_buttons_do_not_skip_the_brief(self):
        number = self.codex_on()
        body = {"target": "host", "op": "claude", "number": number}
        self.assertEqual(self.post("/controller/shift", body)[1]["state"], "ending")
        self.assertEqual(self.post("/controller/shift", body)[0], 409)
        self.assertEqual(shifts.mark(self.store, "host"), (number, "ending"))
        self.assertEqual(self.post("/controller/shift", dict(body, op="finish"))[1]["holder"], "claude")

    @unittest.skipIf(machine.WINDOWS, "Linux stand-in and peer credentials")
    def test_returning_to_claude_works_when_stand_in_config_breaks_or_forbids_it(self):
        good = json.dumps({"host": {"full": {}}})
        cases = (("removed", "{}", frozenset()),
                 ("bad json", "{", frozenset()),
                 ("bad schema", '{"host": {"folders": [], "files": [], "typo": 1}}', frozenset()),
                 ("claude_only", good, frozenset({"host"})))
        for name, text, kept in cases:
            with self.subTest(name), patch.object(shifts, "KEPT", kept):
                number = self.codex_on()
                self.lists.write_text(text)
                self.assertFalse(shifts.offered("host"))
                self.assertFalse(shifts.able(self.store, "host"))
                seen = shifts.view(self.store, "host", now=1005)
                self.assertEqual((seen["offered"], seen["holder"], seen["state"], seen["number"], seen["suggest"]), (True, "codex", "on", number, None))
                code, down = self.post("/controller/status", {"target": "host"})
                self.assertEqual((code, down["duty"]["offered"], down["duty"]["holder"], down["duty"]["number"]), (503, True, "codex", number))
                self.assertEqual(self.post("/controller/shift", {"target": "host", "op": "form"})[0], 400)
                code, ending = self.post("/controller/shift", {"target": "host", "op": "claude", "number": number})
                self.assertEqual((code, ending["holder"], ending["state"], ending["offered"], ending["number"]), (200, "codex", "ending", True, number))
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["shift", "host", "claude"], root=self.root), 0)
                back = json.loads(out.getvalue())
                self.assertEqual((back["holder"], back["state"], back["offered"], back["number"]), ("claude", "asked", False, number+1))
                code, down = self.post("/controller/status", {"target": "host"})
                self.assertEqual((code, down["duty"]["offered"], down["duty"]["holder"], down["duty"]["state"], down["duty"]["number"]),
                                 (503, False, "claude", "asked", number+1))
                self.assertEqual(self.post("/controller/shift", {"target": "host", "op": "codex", "number": number+1})[0], 400)
        # Cancelling while Codex is still starting also works without stand-in config, while unknown seats stay rejected.
        with self.store.db(True) as db:
            asked = shifts.begin(db, "host", "codex", "owner", "owner", now=1000)
        self.lists.write_text("{}")
        self.assertTrue(shifts.view(self.store, "host", now=1005)["offered"])
        cancelled = shifts.ask(self.store, "owner", "host", "claude", asked)
        self.assertEqual((cancelled["holder"], cancelled["offered"]), ("claude", False))
        with self.assertRaises(Problem) as told:
            shifts.ask(self.store, "owner", "unknown", "claude", 0)
        self.assertEqual(told.exception.status, 400)

    def test_shift_names_only_running_helpers_of_this_chat(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES(?,?,'worker',?,10,?)",
                           [("host", "one", "Files", None), ("host", "two", "Done", 25), ("other", "three", "Map", None)])
        self.assertEqual(shifts.form(self.store, "host", True, True, 30)["stops"], ["Files"])

    @unittest.skipIf(machine.WINDOWS, "Linux stand-in and peer credentials")
    def test_stand_in_form_checks_codex_cli_without_a_control_socket(self):
        for err in (FileNotFoundError, ConnectionRefusedError):
            with patch.object(accounts, "connect", side_effect=err), patch.object(accounts, "installed", return_value=Path("/fake/codex")) as find:
                for rc, state in ((0, "Signed in"), (1, "Signed out"), (2, "Not confirmed")):
                    with patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], rc)) as run:
                        self.assertEqual(accounts.probe("codex", None)[0], state, (err, rc))
                        self.assertEqual(run.call_args.args[0], ["/fake/codex", "login", "status"])
                self.assertTrue(find.called)
        with patch.object(seat, "alive", return_value=True), patch.object(accounts, "connect", side_effect=FileNotFoundError), \
                patch.object(accounts, "installed", return_value=Path("/fake/codex")):
            for rc, state in ((0, "Signed in"), (1, "Signed out")):
                with patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], rc)):
                    code, data = self.post("/controller/shift", {"target": "host", "op": "form"})
                    self.assertEqual((code, data["signedIn"]), (200, state))
                    self.assertEqual(data["login"], "out" if rc else "ready")
        with patch.object(accounts, "connect", side_effect=FileNotFoundError), patch.object(accounts, "installed", return_value=None), \
                patch.object(accounts.subprocess, "run") as run:
            self.assertEqual(accounts.probe("codex", None)[0], "Not confirmed")
            run.assert_not_called()
        with patch.object(accounts, "connect", side_effect=ConnectionRefusedError), patch.object(accounts, "installed") as find, \
                patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(accounts.probe("codex", Path("/given/codex"))[0], "Signed in")
            find.assert_not_called()
            self.assertEqual(run.call_args.args[0], ["/given/codex", "login", "status"])

        @contextmanager
        def live():
            yield SimpleNamespace(call=lambda method, params: {"account": {"type": "chatgpt"}})
        with patch.object(accounts, "connect", live), patch.object(accounts, "installed") as find, patch.object(accounts.subprocess, "run") as run:
            self.assertEqual(accounts.probe("codex", None)[0], "Signed in · ChatGPT")
            find.assert_not_called()
            run.assert_not_called()

    def test_suggestion_ends_when_the_reading_expires(self):
        now = 1797923000
        usage.observe_claude(self.store, {"seven_day": (98, now+86400)}, now)
        self.assertTrue(shifts.suggestion(self.store, now+1799))
        self.assertTrue(shifts.quota(self.store, "claude", now+1800)["old"])
        self.assertIsNone(shifts.suggestion(self.store, now+1800))

    def test_quota_skips_expired_windows_in_favour_of_active_ones(self):
        reset = 1797923000
        read = reset-600
        week = reset+5*86400
        windows = [{"label": "5 hours", "used": 100.0, "reset": reset}, {"label": "7 days", "used": 40.0, "reset": week}]
        usage.save_sample(self.store, {}, {"claude": windows, "codex": [dict(w) for w in windows]}, [], read)
        # Before the 5-hour window resets, it is still active and tighter than the 7-day window.
        self.assertEqual(shifts.quota(self.store, "claude", reset-300),
                         {"left": 0.0, "window": "5 hours", "reset": reset, "at": read, "old": False, "until": reset})
        # At and after its reset, the expired 5-hour window is skipped for the active 7-day window.
        for now, old in ((reset, False), (reset+300, False), (read+1800, True)):
            expected = {"left": 60.0, "window": "7 days", "reset": week, "at": read, "old": old, "until": read+1800}
            self.assertEqual(shifts.quota(self.store, "claude", now), expected, now)
        form = shifts.form(self.store, "host", True, "Signed in", now=reset+300)
        self.assertEqual((form["claude"]["window"], form["claude"]["left"], form["claude"]["old"]), ("7 days", 60.0, False))
        self.assertEqual((form["codex"]["window"], form["codex"]["left"], form["codex"]["old"]), ("7 days", 60.0, False))
        # When every window is past its reset, the tightest old window is still returned rather than nothing.
        self.assertEqual(shifts.quota(self.store, "claude", week+60),
                         {"left": 0.0, "window": "5 hours", "reset": reset, "at": read, "old": True, "until": reset})
        # A window without a reset time stays active when another window has expired.
        usage.save_sample(self.store, {}, {"claude": [{"label": "5 hours", "used": 95.0, "reset": reset}, {"label": "7 days", "used": 25.0, "reset": None}]}, [], read+60)
        self.assertEqual(shifts.quota(self.store, "claude", reset+300),
                         {"left": 75.0, "window": "7 days", "reset": None, "at": read+60, "old": False, "until": read+60+1800})

    @unittest.skipUnless(machine.SOCKETS, "The shift routes check UNIX peer credentials")
    def test_non_numeric_claude_rate_limit_reset_does_not_break_shifts_or_routes(self):
        now = 1797923000.0
        claude = desk.Desk("host", self.store)
        with patch.object(time, "time", return_value=now), patch.object(usage, "BALANCE", self.root/"no-balance.json"):
            for bad in ("2026-12-25T22:00:00Z", {"at": 1797926600}, [1797926600], True, float("nan"), float("inf"), -1, 10**13):
                with self.subTest(bad=repr(bad)):
                    claude.handle({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": bad}})
                    note = shifts.suggestion(self.store, now=now)
                    self.assertEqual((note["kind"], note["reset"]), ("quota", None))
                    json.dumps(note, allow_nan=False)
                    self.assertIsNone(usage.spent(self.store, now=now)["claude"])
            # Pre-existing poisoned cache entry is also sanitized on read and keeps all routes working.
            for bad in ("2026-12-25T22:00:00Z", float("nan"), {"at": 1}):
                with self.subTest(cached=repr(bad)):
                    self.store.cache_put(shifts.REFUSED, now-60, {"why": "quota", "reset": bad})
                    note = shifts.suggestion(self.store, now=now)
                    self.assertEqual((note["kind"], note["reset"]), ("quota", None))
                    json.dumps(note, allow_nan=False)
                    code, status = self.post("/controller/status", {"target": "host"})
                    self.assertEqual((code, status["duty"]["suggest"]["kind"], status["duty"]["suggest"]["reset"]), (503, "quota", None))
                    with patch.object(seat, "alive", return_value=True), patch.object(accounts, "probe", return_value=("Signed in", "ready")):
                        code, form = self.post("/controller/shift", {"target": "host", "op": "form"})
                        self.assertEqual((code, form["suggest"]["kind"], form["suggest"]["reset"]), (200, "quota", None))
                    with patch.object(accounts, "installed", return_value=None):
                        code, catalog = self.post("/controller/accounts", {"verify": False})
                        self.assertEqual(code, 200)
                        self.assertTrue(catalog["providers"])
            # Valid numeric resetsAt is preserved and expires once now reaches reset.
            claude.handle({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": int(now)+3600}})
            note = shifts.suggestion(self.store, now=now+60)
            self.assertEqual((note["kind"], note["reset"]), ("quota", int(now)+3600))
            self.assertIsNone(shifts.suggestion(self.store, now=now+3600))

    @unittest.skipIf(machine.WINDOWS, "Codex cannot be a controller there")
    def test_the_owner_can_allow_codex_for_a_project_that_was_for_claude_alone(self):
        settings = {"claude_only": ["host", "diary"], "codex_too": ["host"]}
        self.assertEqual(shifts.only_claude(settings), {"diary"})
        with patch.object(shifts, "KEPT", frozenset({"host"})):
            self.assertFalse(shifts.offered("host"))
        with patch.object(shifts, "KEPT", shifts.only_claude(settings)), patch.dict(targets.SETTINGS, settings):
            self.assertTrue(shifts.offered("host"))
            # Everybody else stays out: the translation, the files and the public pages still ask `claude_only`.
            self.assertTrue(targets.private(targets.BUILT_IN["host"].folder.name))

    @unittest.skipIf(machine.WINDOWS, "Linux stand-in and peer credentials")
    def test_offered_honours_claude_only_by_folder_name_and_aliases(self):
        home = self.root/"home"
        home.mkdir()
        (home/"Secret_Diary").mkdir()
        first = targets.Target("first", "controller", "First Project controller", "First Project", home/"first-project")
        self.lists.write_text(json.dumps({"first": {"full": {}}, "alpha-notes": {"full": {}}}))
        self.store.cache_put(shifts.ABLE+"first", 1000, True)
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES('alpha-notes','Alpha Notes','Secret_Diary',1,'test','opus','high',0,'open',1,'owner',1,1)")
        with targets.TARGETS.attached(self.store, home), patch.dict(targets.BUILT_IN, {"first": first}), \
                patch.dict(targets.MORE, {"Secret_Diary": "kept-group"}):
            with patch.object(shifts, "KEPT", frozenset({"unrelated-private-seat"})):
                self.assertTrue(shifts.offered("first"))
                self.assertTrue(shifts.able(self.store, "first"))
                self.assertTrue(shifts.offered("alpha-notes"))
            with patch.object(shifts, "KEPT", frozenset({"first-project"})):
                self.assertFalse(shifts.offered("first"))
                self.assertFalse(shifts.able(self.store, "first"))
                self.assertEqual(self.post("/controller/shift", {"target": "first", "op": "form"})[0], 400)
                with self.assertRaises(Problem) as refused:
                    shifts.ask(self.store, "owner", "first", "codex", 0)
                self.assertEqual(refused.exception.status, 400)
            for kept in (frozenset({"secret-diary"}), frozenset({"Secret_Diary"}), frozenset({"kept-group"}), frozenset({"alpha-notes"})):
                with self.subTest(kept=kept), patch.object(shifts, "KEPT", kept):
                    self.assertFalse(shifts.offered("alpha-notes"))

    def test_moved_private_folder(self):
        home = self.root/"home"
        home.mkdir()
        (home/"Archive").mkdir()
        ground.link(home/"Secret_Diary", home/"Archive")
        with targets.TARGETS.attached(self.store, home), patch.object(shifts, "KEPT", {"secret-diary"}):
            with self.store.db(True) as db:
                db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed) "
                           "VALUES('notes','Notes','Secret_Diary',1,'','','',0,'closed',1,'owner',1)")
            self.assertTrue(shifts.kept(targets.Target("new", "controller", "New", "New", home/"Archive")))

    def test_quota_and_suggestion_use_live_claude_readings_and_true_time(self):
        t0 = 1797923000
        five, week = t0+3*3600, t0+5*86400
        # Fresh live reading before the 5-minute sampler has run shows immediately in quota, suggestion and form.
        usage.observe_claude(self.store, {"five_hour": (94, five), "seven_day": (40, week)}, t0)
        want_quota = {"left": 6.0, "window": "5 hours", "reset": five, "at": t0, "old": False, "until": t0+1800}
        want_suggest = {"kind": "low", "left": 6.0, "window": "5 hours", "reset": five, "at": t0}
        self.assertEqual(shifts.quota(self.store, "claude", t0+10), want_quota)
        self.assertEqual(shifts.suggestion(self.store, t0+10), want_suggest)
        form = shifts.form(self.store, "host", True, "Signed in", now=t0+10)
        self.assertEqual((form["claude"], form["suggest"], form["codex"]), (want_quota, want_suggest if machine.STANDS_IN else None, None))

        # Sampler copies the reading with its own later timestamp; past 30 minutes from t0 it must still be treated as old.
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0+1500)}, [], t0+1500)
        self.assertEqual(shifts.quota(self.store, "claude", t0+1900), {**want_quota, "old": True})
        self.assertIsNone(shifts.suggestion(self.store, t0+1900))

        # After the sampler marks Claude unavailable, a new live reading takes effect right away.
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0+2100)}, [], t0+2100)
        usage.observe_claude(self.store, {"five_hour": (96, five), "seven_day": (45, week)}, t0+2110)
        self.assertEqual(shifts.quota(self.store, "claude", t0+2115),
                         {"left": 4.0, "window": "5 hours", "reset": five, "at": t0+2110, "old": False, "until": t0+2110+1800})
        self.assertEqual(shifts.suggestion(self.store, t0+2115),
                         {"kind": "low", "left": 4.0, "window": "5 hours", "reset": five, "at": t0+2110})

        # A fresh recovered reading clears an older low suggestion at once, while Codex still reads its sampled limits.
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0+2200),
                                           "codex": [{"label": "5 hours", "used": 20.0, "reset": five}]}, [], t0+2200)
        usage.observe_claude(self.store, {"five_hour": (5, five+5*3600), "seven_day": (45, week)}, t0+2210)
        self.assertIsNone(shifts.suggestion(self.store, t0+2215))
        self.assertEqual(shifts.quota(self.store, "claude", t0+2215),
                         {"left": 55.0, "window": "7 days", "reset": week, "at": t0+2210, "old": False, "until": t0+2210+1800})
        self.assertEqual(shifts.quota(self.store, "codex", t0+2215),
                         {"left": 80.0, "window": "5 hours", "reset": five, "at": t0+2200, "old": False, "until": t0+2200+1800})


class ShiftBoundaries(unittest.TestCase):
    def test_shift_requires_one_holder_name(self):
        with self.assertRaises(Problem) as error:
            shifts.ask(None, "owner", "host", [], 0)
        self.assertEqual(error.exception.status, 400)

    def test_old_tab_cannot_end_a_later_shift(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.execute("CREATE TABLE shifts(id, seat, holder, state)")
            db.execute("INSERT INTO shifts VALUES(8, 'host', 'codex', 'on')")
            store = SimpleNamespace(db=lambda write=False: nullcontext(db))
            with patch.object(shifts, "view"), self.assertRaises(Problem) as error:
                shifts.ask(store, "owner", "host", "claude", 6)
            self.assertEqual(error.exception.status, 409)
            self.assertEqual(shifts.mark(store, "host"), (8, "on"))

    def test_refusal_after_clock_change(self):
        store = SimpleNamespace(cache=lambda key: (1031, {"why": "login"}))
        with patch.object(shifts, "limits", return_value=None):
            self.assertIsNone(shifts.suggestion(store, now=1000))
            self.assertEqual(shifts.suggestion(store, now=1001)["kind"], "login")

    def test_refusal_expires_at_six_hours(self):
        store = SimpleNamespace(cache=lambda key: (100, {"why": "quota"}))
        with patch.object(shifts, "limits", return_value=None):
            self.assertIsNone(shifts.suggestion(store, now=100+6*3600))

    def test_tightest_quota_outside_the_next_hour(self):
        windows = [{"used": 96, "label": "week", "reset": 9000},
                   {"used": 99, "label": "day", "reset": 4600},
                   {"used": 100, "label": "hour", "reset": 4599}]
        with patch.object(shifts, "limits", return_value={"at": 1000, "windows": windows}):
            self.assertEqual(shifts.suggestion(SimpleNamespace(cache=lambda key: (None, None)), now=1000)["window"], "day")


if __name__ == "__main__":
    unittest.main()
