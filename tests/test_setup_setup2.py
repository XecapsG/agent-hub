"""Setup, accounts, quiet starts and manual setup docs."""
from contextlib import redirect_stdout
import io
import itertools
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import accounts, deepseek, desk, seat, setup, workspaces
from hub import names, providers, system, usage
from hub.store import Problem, Store

ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def test_https_address_checks_the_unix_socket(self):
        run = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        https = "https://box.example.ts.net:8443"
        with patch.object(names, "RUN", run):
            self.assertFalse(setup.answers(https))
            server = socket.socket(socket.AF_UNIX)
            self.addCleanup(server.close)
            server.bind(str(run/"hub.sock"))
            server.listen(1)
            self.assertTrue(setup.answers(https))
            server.close()
            self.assertFalse(setup.answers(https))
            store, buf = Store(run/"hub.sqlite3"), io.StringIO()
            with redirect_stdout(buf):
                setup.begin(store, {"address": https}, services=False, ready=False)
            self.assertIn("bin/hub serve", buf.getvalue())
            self.assertNotIn("everything is running", buf.getvalue())

    def test_https_service_with_tcp_option_is_probed_on_tcp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        units_dir, run_dir = tmp/"units", tmp/"run"
        units_dir.mkdir()
        run_dir.mkdir()
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        unit = units_dir/"agents-hub.service"
        unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve --tcp 127.0.0.1:{port}\n")
        https = "https://hub.example.com"
        store, buf = Store(tmp/"hub.sqlite3"), io.StringIO()
        with (patch.object(setup, "UNITS", units_dir), patch.object(names, "RUN", run_dir),
              patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(setup, "yes", return_value=True),
              patch.object(workspaces, "systemctl", side_effect=lambda *a: 1 if a[:1] == ("is-active",) else 0),
              patch.object(setup.time, "monotonic", side_effect=itertools.count(0, 21)), patch.object(setup.time, "sleep"),
              redirect_stdout(buf)):
            self.assertEqual(setup.endpoint("agents-hub.service", https), f"http://127.0.0.1:{port}")
            setup.begin(store, {"address": https}, services=True, ready=False)
            unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve --tcp=127.0.0.1:{port}\n")
            self.assertEqual(setup.endpoint("agents-hub.service", https), f"http://127.0.0.1:{port}")
            unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve\n")
            self.assertEqual(setup.endpoint("agents-hub.service", https), https)
        self.assertIn("the page is running", buf.getvalue())

    def test_claude_outside_service_path_does_not_start_seat_services(self):
        outside = Path("/opt/nvm/versions/node/v22/bin/claude")
        buf = io.StringIO()
        with patch.object(setup, "stands", return_value=("ready", outside)), redirect_stdout(buf):
            self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "outside")
            self.assertEqual(setup.connect(providers.BY_ID["claude"], services=False), "ready")
        self.assertIn("link it into ~/.local/bin", buf.getvalue())

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store, cfg = Store(tmp/"hub.sqlite3"), {"address": "https://box.example.ts.net:8443", "sign_in": "device", "project_root": str(tmp)}
        calls, buf = [], io.StringIO()

        def systemctl(*args):
            calls.append(args)
            return 1 if args[:1] == ("is-active",) else 0

        def fake_stands(row):
            if row.id == "claude":
                return "ready", outside
            return ("ready", None) if row.id == "deepseek" else ("missing", None)

        with (patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.object(setup, "computer", return_value=True), patch.object(setup, "settings"),
              patch.object(setup, "stands", side_effect=fake_stands), patch.object(setup, "opened", return_value=(store, cfg)),
              patch.object(setup, "units", return_value="agents-hub.service"), patch.object(setup, "answers", return_value=True),
              patch.object(setup, "yes", return_value=True), patch.object(workspaces, "systemctl", side_effect=systemctl),
              patch.object(workspaces, "quietly") as quietly, patch.object(setup, "entrance") as entrance,
              redirect_stdout(buf)):
            self.assertEqual(setup.main([]), 0)
        quietly.assert_not_called()
        entrance.assert_called_once_with(store, cfg)
        self.assertIn(("enable", "--now", "agents-hub.service"), calls)
        self.assertFalse(any("seat@" in " ".join(c) for c in calls))
        self.assertIn("link Claude into ~/.local/bin", buf.getvalue())

    def test_quietly_disables_unit_when_service_never_stays_alive(self):
        calls = []
        run = lambda *args: (calls.append(args), 0)[1]
        with patch.object(seat, "alive", return_value=False), patch.object(workspaces, "waits"):
            with self.assertRaises(Problem):
                workspaces.quietly("host", lambda text: None, run, patience=0)
        self.assertIn(("enable", "--now", workspaces.unit("host")), calls)
        self.assertIn(("disable", "--now", workspaces.unit("host")), calls)

    def test_host_honors_seats_quiet_file_and_setup_doc_names_host(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = Store(tmp/"hub.sqlite3")
        child = SimpleNamespace(stdin=io.StringIO(), stdout=iter(()))
        with (patch.object(seat, "ROOT", tmp), patch.object(seat, "PINS", {"host": tmp/".work/opus-handoff/verified"}),
              patch.object(desk, "folder", lambda root: tmp/"claude"),
              patch.object(desk.hook, "spool", lambda path, target: tmp/"spool"/target)):
            d = desk.Desk("host", store, spawn=lambda *args, **kwargs: child)
            self.assertFalse(d.quiet())
            marker = tmp/".work/seats/host/quiet"
            marker.parent.mkdir(parents=True)
            marker.touch()
            self.assertTrue(d.quiet())
            d.start()
            self.assertEqual(child.stdin.getvalue(), "")
            self.assertTrue(d.first)
            marker.unlink()
            handoff = tmp/".work/opus-handoff/quiet"
            handoff.parent.mkdir(parents=True, exist_ok=True)
            handoff.touch()
            self.assertTrue(d.quiet())
        self.assertIn(".work/seats/host/quiet", (ROOT/"docs/setup.md").read_text())

    def test_setup_doc_explains_project_root_for_subfolders(self):
        doc = (ROOT/"docs/setup.md").read_text()
        self.assertIn("it ends with `/code` then", doc)
        for page in ("Files", "Git", "MCP", "Load", "Storage", "Usage"):
            self.assertIn(page, doc)
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (home/"code/first-project").mkdir(parents=True)
        self.assertEqual([p["name"] for p in system.discover({"project_root": str(home), "exclude": [], "projects": {}})], ["code"])
        self.assertEqual([p["name"] for p in system.discover({"project_root": str(home/"code"), "exclude": [], "projects": {}})], ["first-project"])

    def test_deepseek_uses_setup_command_without_requiring_opencode(self):
        row = providers.BY_ID["deepseek"]
        self.assertEqual(accounts.command(row, None), "bin/hub setup deepseek")
        self.assertEqual(accounts.command(row, Path("/usr/local/bin/opencode")), "bin/hub setup deepseek")

        def deepseek_card(binary, kept=False, balance=None, looked=deepseek.FINE):
            with (patch.object(accounts, "installed", side_effect=lambda key: binary if key == "deepseek" else None),
                  patch.object(deepseek, "kept", return_value=kept),
                  patch.object(deepseek, "look", return_value=looked),
                  patch.dict(usage.PAID, {"balance": "project/balance.json"}),
                  patch.object(usage, "balance", return_value=balance)):
                return next(item for item in accounts.catalog(verify=True)["providers"] if item["id"] == "deepseek")

        without = deepseek_card(None)
        self.assertEqual((without["installed"], without["state"], without["phase"], without["command"]),
                         (True, "Signed out", accounts.OUT, "bin/hub setup deepseek"))
        with_opencode = deepseek_card(Path("/usr/local/bin/opencode"))
        self.assertEqual((with_opencode["state"], with_opencode["phase"], with_opencode["command"]),
                         ("Signed out", accounts.OUT, "bin/hub setup deepseek"))
        with_key = deepseek_card(None, kept=True, looked=deepseek.FINE)
        self.assertEqual((with_key["state"], with_key["phase"]), ("Set up · API", accounts.READY))
        with_balance = deepseek_card(None, kept=False, balance={"old": False, "total": 5.0})
        self.assertEqual((with_balance["state"], with_balance["phase"]), ("Set up · API", accounts.READY))

        asked, buf = [], io.StringIO()
        with (patch.object(providers, "find", return_value=None),
              patch.object(deepseek, "kept", return_value=False),
              patch.object(usage, "balance", return_value=None),
              patch.object(setup, "yes", side_effect=lambda q, default=True: (asked.append((q, default)), False)[1]),
              redirect_stdout(buf)):
            setup.connections(row)
            setup.connect(row)
        self.assertNotIn("not installed", buf.getvalue())
        self.assertIn("not signed in", buf.getvalue())
        self.assertEqual(asked, [("Enter a DeepSeek key now?", True), ("Enter a DeepSeek key now?", False)])

        for kept, balance, looked in ((True, None, deepseek.FINE), (True, None, deepseek.SILENT), (False, {"old": False, "total": 5.0}, deepseek.NONE)):
            asked, buf = [], io.StringIO()
            with (patch.object(providers, "find", return_value=None),
                  patch.object(deepseek, "kept", return_value=kept),
                  patch.object(deepseek, "look", return_value=looked),
                  patch.dict(usage.PAID, {"balance": "project/balance.json"}),
                  patch.object(usage, "balance", return_value=balance),
                  patch.object(setup, "yes", side_effect=lambda q, default=True: (asked.append((q, default)), False)[1]),
                  redirect_stdout(buf)):
                setup.connections(row)
                setup.connect(row)
            self.assertEqual(asked, [("Enter a DeepSeek key now?", True)], (kept, balance, looked))

    def test_non_linux_is_rejected_before_writing_anything(self):
        buf = io.StringIO()
        with patch.object(sys, "platform", "darwin"), patch.object(setup, "settings") as settings, redirect_stdout(buf):
            with self.assertRaises(setup.Stop) as exc:
                setup.computer()
            self.assertIn("macOS", str(exc.exception))
            self.assertEqual(setup.main([]), 1)
            settings.assert_not_called()
        self.assertIn("macOS", buf.getvalue())

    def test_manual_commands_quote_paths_with_spaces(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        spaced = Path("/srv/My Projects/agent-hub")
        store, buf = Store(tmp/"hub.sqlite3"), io.StringIO()
        with (patch.object(setup, "ROOT", spaced), patch.object(setup, "answers", return_value=False),
              patch.object(workspaces, "waits"), patch.object(setup, "rules"), redirect_stdout(buf)):
            setup.by_hand(store, {"address": "http://127.0.0.1:8190"}, ["host"], [])
        lines = [line.strip() for line in buf.getvalue().splitlines() if line.strip().startswith("cd ")]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertEqual(shlex.split(line.split("&&")[0]), ["cd", str(spaced)])
        self.assertIn("bin/hub serve", lines[0])
        self.assertIn("-m controller.desk host", lines[1])


if __name__ == "__main__":
    unittest.main()
