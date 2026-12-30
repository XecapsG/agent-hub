"""Setup, accounts, quiet starts and manual setup docs."""
from contextlib import redirect_stdout
import io
import itertools
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import accounts, deepseek, desk, seat, setup, workspaces
from hub import machine, names, providers, system, usage
from hub.store import Problem, Store

ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def test_declining_settings_shows_only_the_change_and_writes_nothing(self):
        saved = dict(owners=["Ada"], language="English", address="https://example.com", project_root="/srv/projects")
        with (patch.object(setup.machine, "SOCKETS", True), patch.object(setup, "checked_settings", return_value=saved), patch.object(setup, "shown") as show,
              patch("builtins.input", side_effect=["n"]), patch.object(setup, "write") as write):
            with self.assertRaises(setup.Stop):
                setup.settings()
            self.assertEqual(json.loads(show.call_args.args[0]), {"sign_in": "device"})
            write.assert_not_called()

    def test_setup_disk_full(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"settings"
        path.write_text("old")
        with patch("os.fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            setup.write(path, "new")
        self.assertEqual(path.read_text(), "old")
        setup.write(path, "new")
        self.assertEqual(path.read_text(), "new")

    @unittest.skipIf(machine.WINDOWS, "Windows cannot sync a folder")
    def test_setup_syncs_the_name_after_publication(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"unit"
        seen = []

        def sync(fd):
            if os.path.samestat(os.fstat(fd), path.parent.stat()):
                seen.append(path.read_text())

        with patch("os.fsync", sync):
            setup.write(path, "first", exclusive=True)
            setup.write(path, "next")
        self.assertEqual(seen, ["first", "next"])

    def test_board_disk_full(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"board"
        with patch("os.fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            workspaces.put(path, "board")
        self.assertTrue(workspaces.put(path, "complete"))
        self.assertEqual(path.read_text(), "complete")

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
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

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_https_service_with_tcp_option_is_probed_on_tcp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        units_dir, run_dir = tmp/"units", tmp/"run"
        units_dir.mkdir()
        run_dir.mkdir()
        server = socket.socket()
        self.addCleanup(server.close)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))

        def systemctl(action, *args):
            if action == "enable":
                server.listen(1)
            return int(action == "is-active")

        port = server.getsockname()[1]
        unit = units_dir/"agents-hub.service"
        unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve --tcp 127.0.0.1:{port}\n")
        https = "https://hub.example.com"
        store, buf = Store(tmp/"hub.sqlite3"), io.StringIO()
        with (patch.object(setup, "UNITS", units_dir), patch.object(names, "RUN", run_dir),
              patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(setup, "yes", return_value=True),
              patch.object(workspaces, "systemctl", side_effect=systemctl),
              patch.object(setup.time, "monotonic", side_effect=itertools.count(0, 21)), patch.object(setup.time, "sleep"),
              redirect_stdout(buf)):
            self.assertEqual(setup.endpoint("agents-hub.service", https), f"http://127.0.0.1:{port}")
            setup.begin(store, {"address": https}, services=True, ready=False)
            unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve --tcp=127.0.0.1:{port}\n")
            self.assertEqual(setup.endpoint("agents-hub.service", https), f"http://127.0.0.1:{port}")
            unit.write_text(f"[Service]\nWorkingDirectory={setup.ROOT}\nExecStart=/usr/bin/python3 -B -m hub serve\n")
            self.assertEqual(setup.endpoint("agents-hub.service", https), https)
        self.assertIn("the page is running", buf.getvalue())

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_claude_outside_service_path_does_not_start_seat_services(self):
        outside = Path("/opt/nvm/versions/node/v22/bin/claude")
        buf = io.StringIO()
        with patch.object(setup, "stands", return_value=("ready", outside)), redirect_stdout(buf):
            self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "outside")
        self.assertIn("link it into ~/.local/bin", buf.getvalue())
        with patch.object(setup, "stands", return_value=("ready", outside)), redirect_stdout(io.StringIO()) as manual:
            self.assertEqual(setup.connect(providers.BY_ID["claude"], services=False), "ready")
        self.assertNotIn("link it into ~/.local/bin", manual.getvalue())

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
              patch.object(setup, "copy_setup", wraps=setup.copy_setup) as offer,
              patch.object(setup, "yes", return_value=True), patch.object(workspaces, "systemctl", side_effect=systemctl),
              patch.object(workspaces, "quietly") as quietly, patch.object(setup, "entrance") as entrance,
              redirect_stdout(buf)):
            self.assertEqual(setup.main([]), 0)
        offer.assert_called_once_with()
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

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_manual_commands_quote_paths_with_spaces(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        spaced = Path("/srv/My Projects/agent-hub")
        store, buf = Store(tmp/"hub.sqlite3"), io.StringIO()
        with (patch.object(setup, "ROOT", spaced), patch.object(setup, "answers", return_value=False),
              patch.object(workspaces, "waits"), redirect_stdout(buf)):
            setup.by_hand(store, {"address": "http://127.0.0.1:8190"}, ["host"], [])
        self.assertNotIn("Each chat has a service", buf.getvalue())
        self.assertIn("Claude account", buf.getvalue())
        lines = [line.strip() for line in buf.getvalue().splitlines() if line.strip().startswith("cd ")]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertEqual(shlex.split(line.split("&&")[0]), ["cd", str(spaced)])
        self.assertIn("bin/hub serve", lines[0])
        self.assertIn("-m controller.desk host", lines[1])

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_linked_binary_failing_under_service_path_is_blocked_and_warns(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, nvm_bin = tmp/"home", tmp/"nvm/bin"
        local_bin = home/".local/bin"
        local_bin.mkdir(parents=True)
        nvm_bin.mkdir(parents=True)
        interp = nvm_bin/"hub_test_nvm_node"
        interp.write_text("#!/bin/sh\nexit 0\n")
        interp.chmod(0o755)
        for name in ("claude", "codex"):
            target = nvm_bin/name
            target.write_text("#!/usr/bin/env hub_test_nvm_node\n")
            target.chmod(0o755)
            (local_bin/name).symlink_to(target)

        class FakeSocket:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def call(self, method, params):
                return {"account": {"type": "chatgpt"}}

        with patch.object(Path, "home", return_value=home), patch.dict(os.environ, {"PATH": f"{nvm_bin}:/usr/bin:/bin"}):
            # In the user's shell PATH claude runs, but under seat@.service's restricted PATH it exits 127.
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "outside")
            self.assertNotIn("✓ Claude", buf.getvalue())
            self.assertIn("link node into ~/.local/bin", buf.getvalue())

            # Without systemd, the chat runs in the user's terminal where nvm is on PATH.
            buf_no = io.StringIO()
            with redirect_stdout(buf_no):
                self.assertEqual(setup.connect(providers.BY_ID["claude"], services=False), "ready")
            self.assertIn("✓ Claude", buf_no.getvalue())

            # Codex is also verified against the service PATH even when its app-server socket answers.
            buf_codex = io.StringIO()
            with patch.object(accounts, "connect", return_value=FakeSocket()), redirect_stdout(buf_codex):
                self.assertEqual(setup.connect(providers.BY_ID["codex"], services=True), "outside")
            self.assertNotIn("✓ Codex", buf_codex.getvalue())
            self.assertIn("link node into ~/.local/bin", buf_codex.getvalue())

            # Linking the interpreter into ~/.local/bin makes the service-PATH probe pass.
            (local_bin/"hub_test_nvm_node").symlink_to(interp)
            buf_ok = io.StringIO()
            with redirect_stdout(buf_ok):
                self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "ready")
            self.assertIn("✓ Claude", buf_ok.getvalue())

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_setup_check_reports_service_path_issues_when_systemd_is_active(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = tmp/"home"
        home.mkdir()
        settings = tmp/"hub.json"
        settings.write_text(json.dumps({"language": "English", "owners": ["me"], "sign_in": "device", "address": "http://127.0.0.1:8190"}))
        outside = Path("/opt/nvm/versions/node/v22/bin/claude")
        fake_stands = lambda row: ("ready", outside) if row.id == "claude" else ("missing", None)

        with patch.object(setup, "SETTINGS", settings), patch.object(setup, "stands", side_effect=fake_stands):
            buf_sys = io.StringIO()
            with (patch.object(setup, "computer", return_value=True), redirect_stdout(buf_sys),
                  patch.object(setup, "copy_check", wraps=setup.copy_check) as check):
                setup.check()
                check.assert_called_once_with(json.loads(settings.read_text()))
            self.assertNotIn("✓ Claude", buf_sys.getvalue())
            self.assertIn("not in the PATH of the services", buf_sys.getvalue())
            self.assertIn("link it into ~/.local/bin", buf_sys.getvalue())

            buf_manual = io.StringIO()
            with patch.object(setup, "computer", return_value=False), redirect_stdout(buf_manual):
                setup.check()
            self.assertIn("✓ Claude · can be a controller · ready", buf_manual.getvalue())
            self.assertNotIn("link it into ~/.local/bin", buf_manual.getvalue())

        linked = home/".local/bin/claude"
        fake_linked = lambda row: ("ready", linked) if row.id == "claude" else ("missing", None)
        with (patch.object(Path, "home", return_value=home), patch.object(setup, "SETTINGS", settings),
              patch.object(setup, "stands", side_effect=fake_linked), patch.object(setup, "computer", return_value=True),
              patch.object(accounts, "probe", return_value=("Not confirmed", "unknown"))):
            buf_node = io.StringIO()
            with redirect_stdout(buf_node):
                setup.check()
            self.assertNotIn("✓ Claude", buf_node.getvalue())
            self.assertIn("link node into ~/.local/bin", buf_node.getvalue())

    def test_provider_skips_a_non_executable_copy(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/"codex").touch()
        with patch.object(providers, "folders", return_value=[root]):
            self.assertIsNone(providers.find(providers.BY_ID["codex"], root))

    def test_hidden_gemini_quota_uses_the_maker(self):
        self.assertEqual([r["id"] for r in providers.page(["gemini"]) if r.get("quiet")], ["neon"])

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_wsl_provider_lookup_ignores_windows_drive_shims(self):
        empty = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        fake_bins = {"/mnt/c/Users/me/AppData/Roaming/npm": {"claude", "codex"}, "/mnt/d/tools": {"agy"},
                     "/opt/linux/bin": {"codex"}, "/mnt/data/bin": {"grok"}}

        def fake_which(name, path=None):
            if path == "":
                return None
            dirs = (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep)
            for folder in dirs:
                if name in fake_bins.get(folder, ()):
                    return folder+"/"+name
            return None

        with patch.object(providers, "folders", return_value=[empty]), patch.object(shutil, "which", side_effect=fake_which):
            with patch.object(providers.platform, "release", return_value="5.15.153.1-microsoft-standard-WSL2"):
                with patch.dict(os.environ, {"PATH": "/mnt/c/Users/me/AppData/Roaming/npm:/mnt/d/tools:/opt/linux/bin:/mnt/data/bin"}):
                    self.assertIsNone(providers.find(providers.BY_ID["claude"]))
                    self.assertIsNone(providers.find(providers.BY_ID["neon"]))
                    self.assertEqual(providers.find(providers.BY_ID["codex"]), Path("/opt/linux/bin/codex"))
                    self.assertEqual(providers.find(providers.BY_ID["grok"]), Path("/mnt/data/bin/grok"))
                with patch.dict(os.environ, {"PATH": "/mnt/c/Users/me/AppData/Roaming/npm"}):
                    self.assertIsNone(providers.find(providers.BY_ID["claude"]))
                with patch.object(Path, "is_file", return_value=True), patch.object(providers.os, "access", return_value=True), \
                     patch.object(Path, "resolve", return_value=Path("/mnt/c/npm/claude")), patch.dict(os.environ, {"PATH": ""}):
                    self.assertIsNone(providers.find(providers.BY_ID["claude"]))
            with patch.object(providers.platform, "release", return_value="6.8.0-generic"):
                with patch.dict(os.environ, {"PATH": "/mnt/c/Users/me/AppData/Roaming/npm"}):
                    self.assertEqual(providers.find(providers.BY_ID["claude"]), Path("/mnt/c/Users/me/AppData/Roaming/npm/claude"))

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_service_path_check_catches_exit_1_and_rechecks_after_sign_in(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, nvm_bin, sys_bin = tmp/"home", tmp/"nvm/bin", tmp/"sys/bin"
        local_bin = home/".local/bin"
        for folder in (local_bin, nvm_bin, sys_bin):
            folder.mkdir(parents=True)
        flag = tmp/"signed_in"
        nvm_node = nvm_bin/"hub_test_nvm_node"
        nvm_node.write_text(f"#!/bin/sh\n[ -f {shlex.quote(str(flag))} ] && exit 0\nexit 1\n")
        nvm_node.chmod(0o755)
        # Older system node on the service PATH always crashes with exit 1.
        sys_node = sys_bin/"hub_test_nvm_node"
        sys_node.write_text("#!/bin/sh\nexit 1\n")
        sys_node.chmod(0o755)
        target = nvm_bin/"claude"
        target.write_text("#!/usr/bin/env hub_test_nvm_node\n")
        target.chmod(0o755)
        (local_bin/"claude").symlink_to(target)
        settings = tmp/"hub.json"
        settings.write_text(json.dumps({"language": "English", "owners": ["me"], "sign_in": "device", "address": "http://127.0.0.1:8190"}))
        restricted = f"{local_bin}:{sys_bin}:/usr/bin:/bin"

        with (patch.object(Path, "home", return_value=home), patch.object(setup, "SETTINGS", settings),
              patch.object(setup, "service_path", return_value=restricted),
              patch.dict(os.environ, {"PATH": f"{nvm_bin}:{sys_bin}:/usr/bin:/bin"})):
            # Already signed in: shell PATH exits 0 (ready), service PATH crashes with exit 1 (out).
            flag.touch()
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "outside")
            self.assertNotIn("✓ Claude", buf.getvalue())
            self.assertIn("link node into ~/.local/bin", buf.getvalue())

            buf_chk = io.StringIO()
            with patch.object(setup, "computer", return_value=True), redirect_stdout(buf_chk):
                setup.check()
            self.assertNotIn("✓ Claude", buf_chk.getvalue())
            self.assertIn("link node into ~/.local/bin", buf_chk.getvalue())

            # Starts signed out, signs in during connect(), then must still be caught under service PATH.
            flag.unlink()
            buf_in = io.StringIO()
            with patch.object(setup, "sign_in", side_effect=lambda row, prog: flag.touch()), redirect_stdout(buf_in):
                self.assertEqual(setup.connect(providers.BY_ID["claude"], services=True), "outside")
            self.assertNotIn("✓ Claude", buf_in.getvalue())
            self.assertIn("link node into ~/.local/bin", buf_in.getvalue())

    @unittest.skipIf(machine.WINDOWS, "Linux service paths, WSL or UNIX sockets")
    def test_single_provider_setup_checks_service_path_when_systemd_is_active(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, nvm_bin = tmp/"home", tmp/"nvm/bin"
        local_bin = home/".local/bin"
        local_bin.mkdir(parents=True)
        nvm_bin.mkdir(parents=True)
        interp = nvm_bin/"hub_test_nvm_node"
        interp.write_text("#!/bin/sh\nexit 0\n")
        interp.chmod(0o755)
        target = nvm_bin/"claude"
        target.write_text("#!/usr/bin/env hub_test_nvm_node\n")
        target.chmod(0o755)
        (local_bin/"claude").symlink_to(target)
        settings = tmp/"hub.json"
        settings.write_text(json.dumps({"language": "English", "owners": ["me"], "sign_in": "device", "address": "http://127.0.0.1:8190"}))

        with (patch.object(Path, "home", return_value=home), patch.object(setup, "SETTINGS", settings),
              patch.object(setup.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.dict(os.environ, {"PATH": f"{nvm_bin}:/usr/bin:/bin"})):
            buf_sys = io.StringIO()
            with patch.object(setup, "managed", return_value=True), redirect_stdout(buf_sys):
                self.assertEqual(setup.main(["claude"]), 0)
            self.assertNotIn("✓ Claude", buf_sys.getvalue())
            self.assertIn("not in the PATH of the services", buf_sys.getvalue())
            self.assertIn("link node into ~/.local/bin", buf_sys.getvalue())

            buf_no = io.StringIO()
            with patch.object(setup, "managed", return_value=False), redirect_stdout(buf_no):
                self.assertEqual(setup.main(["claude"]), 0)
            self.assertIn("✓ Claude · can be a controller · ready", buf_no.getvalue())


if __name__ == "__main__":
    unittest.main()


class FirstHour(unittest.TestCase):
    def test_setup_explains_the_name_limit_and_relative_paths(self):
        for language in ("en", "zh"):
            with patch.object(setup.config, "spoken", language):
                self.assertEqual(setup.a_name("a"*80), "a"*80)
                with self.assertRaisesRegex(ValueError, "80"):
                    setup.a_name("a"*81)
                with self.assertRaises(ValueError) as problem:
                    setup.a_folder(".")
                self.assertIn("~/projects", str(problem.exception))
                self.assertNotIn("no such folder", str(problem.exception))
                self.assertNotIn("\u6ca1\u6709\u8fd9\u4e2a", str(problem.exception))

    def test_https_port_must_fit_in_a_browser(self):
        address = "https://hub.example.com:65535"
        with patch.object(machine, "SOCKETS", True):
            self.assertEqual(setup.an_address(address), address)
            with self.assertRaises(ValueError):
                setup.an_address("https://hub.example.com:65536")
        with patch.object(machine, "SOCKETS", False), self.assertRaisesRegex(ValueError, "--tcp"):
            setup.an_address(address)

    @unittest.skipIf(machine.WINDOWS, "systemd units and overrides")
    def test_last_service_override_sets_the_probe_port(self):
        units = Path(self.enterContext(tempfile.TemporaryDirectory()))
        page, address = "page.service", "https://hub.example.com"
        (units/page).write_text("ExecStart=hub serve --tcp 127.0.0.1:8100")
        folder = units/(page+".d")
        folder.mkdir()
        with patch.object(setup, "UNITS", units):
            (folder/"local.conf").write_text("ExecStart=\nExecStart=hub serve --tcp=127.0.0.1:65535")
            self.assertEqual(setup.endpoint(page, address), "http://127.0.0.1:65535")
            (folder/"local.conf").write_text("ExecStart=\nExecStart=hub serve")
            self.assertEqual(setup.endpoint(page, address), address)

    def test_project_root_cannot_be_inside_the_hub(self):
        with self.assertRaises(ValueError):
            setup.a_folder(str(ROOT/"hub"))

    def test_busy_local_address(self):
        with patch.object(machine, "free", return_value=False):
            with self.assertRaisesRegex(ValueError, "8190"):
                setup.an_address("http://127.0.0.1:8190/")
            if machine.SOCKETS:
                self.assertEqual(setup.an_address("https://hub.example.com/"), "https://hub.example.com")
            else:
                with self.assertRaisesRegex(ValueError, "Windows"):
                    setup.an_address("https://hub.example.com/")

    def test_bad_home_is_a_prompt_error(self):
        with self.assertRaises(ValueError):
            setup.a_folder("~no such user/projects")

    def test_declined_start_does_not_offer_a_dead_link(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.object(setup, "computer", return_value=True), patch.object(setup, "settings"),
              patch.object(setup, "connections", return_value={row.id: "missing" for row in providers.PROVIDERS}),
              patch.object(setup, "opened", return_value=(Store(tmp/"hub.sqlite3"), {})),
              patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(workspaces, "systemctl", return_value=1), patch.object(setup, "yes", return_value=False),
              patch.object(setup, "entrance") as entrance, redirect_stdout(io.StringIO())):
            self.assertEqual(setup.main([]), 0)
            entrance.assert_not_called()

    def test_title_before_purpose(self):
        with (patch.object(workspaces, "folders", return_value=["Lab"]),
              patch("builtins.input", side_effect=["Lab", "a"*17, "Study", "Work"]) as ask,
              patch.object(setup, "yes", side_effect=[False, False]), redirect_stdout(io.StringIO()) as output):
            setup.new_project(None, {"project_root": "/srv/projects"})
            self.assertEqual(ask.call_args_list[1], ask.call_args_list[2])
            self.assertIn("16", output.getvalue())

    def test_quoted_root(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))/"My projects"
        root.mkdir()
        with patch.object(setup, "ROOT", root/"hub"):
            for quote in ("'", '"'):
                self.assertEqual(setup.a_folder(quote+str(root)+quote), str(root.resolve()))

    def test_invalid_new_folder_before_questions(self):
        with (patch.object(workspaces, "folders", return_value=["München Lab"]),
              patch.object(setup, "ask", side_effect=["Bad Name", "München Lab", "Lab", "Study"]) as ask,
              patch.object(setup, "yes", side_effect=[False, False]), redirect_stdout(io.StringIO())):
            setup.new_project(None, {"project_root": "/srv/projects"})
            self.assertEqual(ask.call_args_list[0], ask.call_args_list[1])
            self.assertEqual(ask.call_count, 4)

    def test_demo_help_links_to_public_files(self):
        import re
        from demo import __main__ as demo
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            demo.arguments(["--help"])
        help_text = re.sub(r"-\s+", "-", buf.getvalue())
        self.assertIn("LICENSE-PICTURES.md", help_text)
        self.assertNotIn("docs/picture-origins.md", help_text)

    def test_login_explains_loopback(self):
        from controller import door
        buf = io.StringIO()
        with (patch.object(door, "WAY", "device"), patch.object(door, "ORIGIN", "http://127.0.0.1:8190"),
              patch.object(door.devices, "prepare"), patch.object(door.devices, "make_code", return_value="TEST")):
            door.command(None, {"owners": ["me"]}, SimpleNamespace(remove=None, list=False), buf)
        self.assertIn("docs/security.md", buf.getvalue())
        self.assertIn("SSH", buf.getvalue())

    def test_public_setup_covers_update_and_removal(self):
        text = (ROOT/"docs/setup.md").read_text()
        for step in ("git pull --ff-only", "systemctl --user disable --now", "list-unit-files", "data/", "restart"):
            with self.subTest(step=step):
                self.assertIn(step, text)

    def test_manual_setup_stops_on_existing_services(self):
        text = (ROOT/"docs/setup.md").read_text()
        block = text.split("3. **The services.**")[1].split("\n\n")[1]
        self.assertLess(block.index("set -eC"), block.index("cat config/units/hub.service >"))
        self.assertLess(block.index("cat config/units/seat@.service >"), block.index("systemctl"))
        self.assertNotIn("cp config/units/", block)

    def test_busy_demo_retry_chooses_a_free_port(self):
        from contextlib import redirect_stderr
        from demo import __main__ as demo, web
        args = SimpleNamespace(port=8191, address="", owners=[], lang="en")
        buf = io.StringIO()
        with (patch.object(demo, "begin"), patch.object(web, "Server", side_effect=OSError),
              redirect_stderr(buf)):
            self.assertEqual(demo.play(args, Path("/srv/demo/home"), None), 1)
        self.assertIn(machine.HUB+" demo --port 0", buf.getvalue())

    def test_first_message_and_device_limits_are_visible(self):
        docs = ROOT/"docs"
        readme = ((docs/"public/README.md") if (docs/"public").is_dir() else ROOT/"README.md").read_text()
        self.assertIn("400 days", readme)
        self.assertIn("127.0.0.1", readme.split("### On the phone")[1].split("## Use it")[0])
        self.assertIn("first message", (docs/"setup.md").read_text())


class FirstDay(unittest.TestCase):
    def test_bad_saved_address_before_setup_or_check(self):
        data = dict(language="English", owners=["Sam"], project_root="/srv/projects",
                    address="http://example.com", sign_in="device")
        with (patch.object(setup, "given", return_value=data), patch.object(setup, "computer"),
              patch.object(setup, "providers", PROVIDERS=[]), redirect_stdout(io.StringIO())):
            for run in (setup.settings, setup.check):
                with self.subTest(run=run), self.assertRaisesRegex(ValueError, "127.0.0.1"):
                    run()

    def test_port_number_in_place_of_address(self):
        with (patch.object(setup, "given", return_value={"address": 8190, "owners": ["Sam"], "language": "English",
                                                       "sign_in": "device", "project_root": "/srv/projects"}),
              self.assertRaisesRegex(ValueError, "127.0.0.1"), redirect_stdout(io.StringIO())):
            setup.settings()

    def test_busy_saved_port_before_service_start(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(tmp/"hub.sqlite3")
        with (patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(setup, "yes", return_value=True), patch.object(machine, "free", return_value=False),
              patch.object(workspaces, "systemctl", side_effect=lambda *a: int(a[0] == "is-active")) as run,
              patch.object(setup, "answers", return_value=True), redirect_stdout(io.StringIO())):
            with self.assertRaisesRegex(setup.Stop, "8190.*config/hub.json"):
                setup.begin(store, {"address": "http://127.0.0.1:8190"}, services=True, ready=False)
            self.assertFalse(any(call.args[0] == "enable" for call in run.call_args_list))

    @unittest.skipIf(machine.WINDOWS, "systemd units and overrides")
    def test_busy_proxy_port_stops_before_start(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        page = "agents-hub.service"
        (tmp/page).write_text("ExecStart=hub serve --tcp 127.0.0.1:8190")
        with (patch.object(setup, "UNITS", tmp), patch.object(setup, "units", return_value=page),
              patch.object(setup, "yes", return_value=True), patch.object(machine, "free", return_value=False),
              patch.object(workspaces, "systemctl", side_effect=lambda *a: int(a[0] == "is-active")) as run,
              patch.object(setup, "answers", return_value=True), redirect_stdout(io.StringIO())):
            with self.assertRaisesRegex(setup.Stop, "8190.*--tcp"):
                setup.begin(Store(tmp/"test.db"), {"address": "https://hub.example.com"}, services=True, ready=False)
            self.assertFalse(any(call.args[0] == "enable" for call in run.call_args_list))

    @unittest.skipIf(machine.WINDOWS, "systemd units and overrides")
    def test_another_setup_finished_while_the_question_was_open(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        page = tmp/(names.SLUG+"-hub.service")

        def accepted(question):
            page.write_text("WorkingDirectory=/srv/other\n")
            return True

        with (patch.object(setup, "UNITS", tmp), patch.object(setup, "yes", accepted),
              patch.object(workspaces, "systemctl") as run, redirect_stdout(io.StringIO())):
            run.return_value = 0
            with self.assertRaises(FileExistsError):
                setup.units()
            self.assertEqual(page.read_text(), "WorkingDirectory=/srv/other\n")
            run.assert_not_called()

    @unittest.skipIf(machine.WINDOWS, "systemd units and overrides")
    def test_reload_failure_stops_before_start(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (patch.object(setup, "UNITS", tmp), patch.object(setup, "yes", return_value=True),
              patch.object(workspaces, "systemctl", return_value=1) as run, redirect_stdout(io.StringIO())):
            with self.assertRaisesRegex(setup.Stop, "systemctl --user daemon-reload.*bin/hub setup"):
                setup.units()
            run.assert_called_once_with("daemon-reload")

    def test_running_page_disabled_at_login(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(tmp/"hub.sqlite3")
        page = "lab-hub.service"
        (tmp/page).write_text("[Install]\nWantedBy=default.target\n")
        enabled = set()

        def systemctl(action, *args):
            self.assertEqual(args[-1], page)
            if action == "is-enabled":
                return int(page not in enabled)
            if action == "enable":
                self.assertIn("WantedBy=default.target", (tmp/page).read_text())
                enabled.add(page)
            else:
                self.assertEqual(action, "is-active")
            return 0

        with (patch.object(setup, "units", return_value=page), patch.object(setup, "copy_setup"),
              patch.object(setup, "yes", side_effect=[False, True]) as ask,
              patch.object(workspaces, "systemctl", side_effect=systemctl), redirect_stdout(io.StringIO())):
            for expected in (False, True, True):
                self.assertTrue(setup.begin(store, {}, services=True, ready=False))
                self.assertEqual(page in enabled, expected)
            self.assertEqual(ask.call_count, 2)

    def test_no_boot_promise_without_linger(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(setup, "yes", return_value=False), patch.object(setup, "lingers", return_value=False),
              patch.object(workspaces, "systemctl", return_value=1), redirect_stdout(io.StringIO()) as out):
            setup.begin(Store(tmp/"hub.sqlite3"), {}, services=True, ready=False)
        self.assertIn("when you sign in", out.getvalue())

    def test_service_timeout_has_a_next_step(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.object(setup, "computer", return_value=True), patch.object(setup, "settings"),
              patch.object(setup, "connections", return_value={"claude": "missing"}),
              patch.object(setup, "opened", return_value=(Store(tmp/"hub.sqlite3"), {})),
              patch.object(setup, "units", return_value="agents-hub.service"),
              patch.object(workspaces, "systemctl", side_effect=subprocess.TimeoutExpired(["systemctl"], 120)),
              redirect_stdout(io.StringIO()) as out):
            self.assertEqual(setup.main([]), 1)
        self.assertIn("systemctl --user", out.getvalue())

    def test_login_command_with_spaces(self):
        row = providers.BY_ID["claude"]
        for path in (Path("/srv/My Tools/claude"), Path("/srv/home/My Tools/claude")):
            with patch.object(Path, "home", return_value=Path("/srv/home")):
                line = accounts.command(row, path)
            if machine.WINDOWS:
                self.assertEqual(line, f'& "{path}" auth login')
                continue
            self.assertEqual(shlex.split(line.replace("~/", "/srv/home/")), [str(path), "auth", "login"])

    def test_without_a_terminal_it_says_how_to_look(self):
        with patch("sys.stdin", io.StringIO()), redirect_stdout(io.StringIO()) as out, patch.object(setup, "linux"):
            self.assertEqual(setup.main([]), 1)
        self.assertRegex(out.getvalue(), r"terminal\. Nothing started\..* bin.hub(\.cmd)? setup --check\n$")

    def test_local_login_outside_terminal_path(self):
        with (patch.object(Path, "home", return_value=Path("/srv/home")),
              patch.dict(os.environ, {"PATH": "/srv/bin"}), patch.object(setup, "yes", return_value=False),
              redirect_stdout(io.StringIO()) as out):
            setup.sign_in(providers.BY_ID["claude"], Path("/srv/home/.local/bin/claude"))
        expected = machine.typed(Path("/srv/home/.local/bin/claude")) if machine.WINDOWS else "~/.local/bin/claude"
        self.assertIn(expected+" auth login", out.getvalue())

    def test_first_day_instructions(self):
        docs = ROOT/"docs"
        readme = docs/"public/README.md" if (docs/"public").is_dir() else ROOT/"README.md"
        for path in (readme, docs/"setup.md"):
            intro = path.read_text().split("\nbin/hub setup\n" if path == readme else "    bin/hub setup\n")[1][:650]
            self.assertIn("Claude", intro)
            self.assertIn("terminal", intro)
        guide = (docs/"setup.md").read_text()
        self.assertIn("controller.desk host", guide)
        self.assertIn("first task", guide)

    def test_chat_start_reports_user_service(self):
        lines = []
        workspaces.start("garden", lines.append, lambda *args: 0)
        self.assertIn("when you sign in", lines[-1])
