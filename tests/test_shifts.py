"""Standing in: returning to Claude after config changes, checking Codex sign-in, and picking an active quota window."""
from contextlib import contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import accounts, gateway, seat
from hub import closed, shifts, usage
from hub.__main__ import main
from hub.store import Problem, Store


class MemorySocket:
    family = socket.AF_UNIX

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
        self.lists.write_text(json.dumps({"host": {"folders": [], "files": []}}))
        self.enterContext(patch.object(closed, "LISTS", self.lists))
        self.enterContext(patch.object(shifts, "KEPT", frozenset()))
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

    def test_returning_to_claude_works_when_stand_in_config_breaks_or_forbids_it(self):
        good = json.dumps({"host": {"folders": [], "files": []}})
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

    def test_stand_in_form_checks_codex_cli_without_a_control_socket(self):
        for err in (FileNotFoundError, ConnectionRefusedError):
            with patch.object(accounts, "connect", side_effect=err), patch.object(accounts, "installed", return_value=Path("/fake/codex")) as find:
                for rc, state in ((0, "Signed in"), (1, "Signed out"), (2, "Not confirmed")):
                    with patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], rc)) as run:
                        self.assertEqual(accounts.probe("codex", None), state, (err, rc))
                        self.assertEqual(run.call_args.args[0], ["/fake/codex", "login", "status"])
                self.assertTrue(find.called)
        with patch.object(seat, "alive", return_value=True), patch.object(accounts, "connect", side_effect=FileNotFoundError), \
                patch.object(accounts, "installed", return_value=Path("/fake/codex")):
            for rc, state in ((0, "Signed in"), (1, "Signed out")):
                with patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], rc)):
                    code, data = self.post("/controller/shift", {"target": "host", "op": "form"})
                    self.assertEqual((code, data["signedIn"]), (200, state))
        with patch.object(accounts, "connect", side_effect=FileNotFoundError), patch.object(accounts, "installed", return_value=None), \
                patch.object(accounts.subprocess, "run") as run:
            self.assertEqual(accounts.probe("codex", None), "Not confirmed")
            run.assert_not_called()
        with patch.object(accounts, "connect", side_effect=ConnectionRefusedError), patch.object(accounts, "installed") as find, \
                patch.object(accounts.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(accounts.probe("codex", Path("/given/codex")), "Signed in")
            find.assert_not_called()
            self.assertEqual(run.call_args.args[0], ["/given/codex", "login", "status"])

        @contextmanager
        def live():
            yield SimpleNamespace(call=lambda method, params: {"account": {"type": "chatgpt"}})
        with patch.object(accounts, "connect", live), patch.object(accounts, "installed") as find, patch.object(accounts.subprocess, "run") as run:
            self.assertEqual(accounts.probe("codex", None), "Signed in · ChatGPT")
            find.assert_not_called()
            run.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
