"""Account verification, DeepSeek balance-only setups, and single-provider setup checks."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import accounts, deepseek, seat, setup
from hub import machine, providers, usage


class AccountTests(unittest.TestCase):
    def test_unknown_codex_reply_does_not_claim_a_sign_in_or_sign_out(self):
        with patch.object(accounts, "connect") as conn:
            read = conn.return_value.__enter__.return_value.call
            for reply in ({}, {"account": {}}, {"account": {"type": "new"}}):
                read.return_value = reply
                self.assertEqual(accounts.phase(accounts.probe("codex", None)), accounts.UNKNOWN)
            read.return_value = {"account": None}
            self.assertEqual(accounts.phase(accounts.probe("codex", None)), accounts.OUT)

    def test_sign_in_is_separate_from_words_and_empty_quota(self):
        with (patch.object(accounts, "installed", return_value=Path("/srv/client")),
              patch.object(accounts, "start", return_value=[]),
              patch.object(accounts, "probe", return_value=("Access confirmed", "ready")),
              patch.object(usage, "spent", return_value={"claude": 123})):
            rows = accounts.catalog(True, object())["providers"]
        self.assertEqual(rows[1]["phase"], "empty")
        self.assertEqual(rows[1].get("login"), "ready")
        self.assertEqual(rows[0]["phase"], "ready")


    def test_codex_falls_back_to_cli_without_socket_or_with_stale_socket(self):
        codex = Path("/bin/codex")
        ok = subprocess.CompletedProcess([], 0)
        for error in (FileNotFoundError("no socket"), ConnectionRefusedError("stale socket")):
            with self.subTest(error=type(error).__name__):
                with (patch.object(accounts, "connect", side_effect=error),
                      patch.object(accounts, "installed", return_value=codex) as found,
                      patch.object(accounts.subprocess, "run", return_value=ok) as run):
                    self.assertEqual(accounts.probe("codex", None)[0], "Signed in")
                    found.assert_called_once_with("codex")
                    self.assertEqual(run.call_args.args[0], [str(codex), "login", "status"])
        # When the caller already passed the binary, a stale socket still falls back without looking it up again.
        with (patch.object(accounts, "connect", side_effect=ConnectionRefusedError("stale socket")),
              patch.object(accounts, "installed") as found,
              patch.object(accounts.subprocess, "run", return_value=ok) as run):
            self.assertEqual(accounts.probe("codex", codex)[0], "Signed in")
            found.assert_not_called()
            self.assertEqual(run.call_args.args[0], [str(codex), "login", "status"])
        with (patch.object(accounts, "connect", side_effect=FileNotFoundError("no socket")),
              patch.object(accounts, "installed", return_value=None),
              patch.object(accounts.subprocess, "run") as run):
            self.assertEqual(accounts.probe("codex", None)[0], "Not confirmed")
            run.assert_not_called()

    def test_catalog_checks_every_provider_at_once_inside_page_timeout(self):
        workers = []
        real = accounts.ThreadPoolExecutor

        def tracked(*args, **kwargs):
            workers.append(kwargs.get("max_workers", args[0] if args else None))
            return real(*args, **kwargs)

        with (patch.object(accounts, "ThreadPoolExecutor", tracked),
              patch.object(accounts, "installed", return_value=Path("/bin/true")),
              patch.object(accounts, "probe", return_value=("Signed in", "ready")),
              patch.object(accounts.deepseek, "kept", return_value=False)):
            result = accounts.catalog(verify=True)
        self.assertEqual(len(result["providers"]), len(providers.PROVIDERS))
        self.assertEqual(workers, [len(providers.PROVIDERS)])

        seen = []

        def fake_run(cmd, **kwargs):
            seen.append(kwargs["timeout"])
            return subprocess.CompletedProcess(cmd, deepseek.FINE)

        self.assertEqual(deepseek.look(run=fake_run), deepseek.FINE)
        self.assertLessEqual(seen[0], 10)

        class Opener:
            def open(self, call, timeout=None):
                seen.append(timeout)
                raise OSError("offline")

        with patch.object(deepseek.request, "build_opener", return_value=Opener()), self.assertRaises(OSError):
            deepseek.ask("x"*20)
        self.assertLessEqual(seen[1], 8)

    def test_balance_only_deepseek_is_checked_without_opencode(self):
        now = 1797923000
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bal = folder/"balance.json"
        fresh = {"at": now-60, "currency": "USD", "total": 12.5}
        stale = {"at": now-usage.RENEWED-60, "currency": "USD", "total": 12.5}
        row = providers.BY_ID["deepseek"]

        with (patch.object(usage, "BALANCE", bal),
              patch.object(usage.time, "time", return_value=now),
              patch.object(accounts, "installed", return_value=None),
              patch.object(providers, "find", return_value=None),
              patch.object(deepseek, "kept", return_value=False)):
            with patch.dict(usage.PAID, {"balance": "project/balance.json"}):
                card = next(r for r in accounts.catalog(verify=True)["providers"] if r["id"] == "deepseek")
                self.assertEqual((card["installed"], card["state"], card["phase"]), (True, "Signed out", accounts.OUT))  # It needs a key and no program.
                self.assertEqual(setup.stands(row), (accounts.OUT, None))

                bal.write_text(json.dumps(fresh))
                card = next(r for r in accounts.catalog(verify=True)["providers"] if r["id"] == "deepseek")
                self.assertEqual((card["installed"], card["state"], card["phase"]), (True, "Set up · API", accounts.READY))
                self.assertEqual(setup.stands(row), (accounts.READY, None))

                bal.write_text(json.dumps(stale))
                card = next(r for r in accounts.catalog(verify=True)["providers"] if r["id"] == "deepseek")
                self.assertEqual((card["installed"], card["state"], card["phase"]), (True, "Not confirmed", accounts.UNKNOWN))
                self.assertEqual(setup.stands(row), (accounts.UNKNOWN, None))
                self.assertEqual(accounts.probe("deepseek", Path("/bin/opencode"))[0], "Not confirmed")

            # Without usage.balance configured, a leftover cache file after deleting deepseek.key does not count as set up.
            with patch.dict(usage.PAID, {"balance": ""}):
                for data in (fresh, stale):
                    bal.write_text(json.dumps(data))
                    card = next(r for r in accounts.catalog(verify=True)["providers"] if r["id"] == "deepseek")
                    self.assertEqual((card["installed"], card["state"], card["phase"]), (True, "Signed out", accounts.OUT))
                    self.assertEqual(setup.stands(row), (accounts.OUT, None))
                bal.write_text(json.dumps(fresh))
                self.assertEqual(accounts.probe("deepseek", Path("/bin/opencode"))[0], "Signed out")
                asked = []
                with patch.object(setup, "yes", side_effect=lambda q, default=True: (asked.append(q), False)[1]), redirect_stdout(io.StringIO()):
                    self.assertEqual(setup.connect(row), accounts.OUT)
                self.assertEqual(asked, ["Enter a DeepSeek key now?"])

    def test_single_provider_setup_strips_shell_api_keys(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        seen, asked, out = [], [], io.StringIO()

        def fake_status(cmd, **kwargs):
            seen.append(kwargs["env"])
            return subprocess.CompletedProcess(cmd, 0 if "ANTHROPIC_API_KEY" in kwargs["env"] else 1)

        with (patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test", "OPENAI_API_KEY": "sk-test"}),
              patch.object(setup, "SETTINGS", folder/"hub.json"),
              patch.object(setup.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.object(providers, "find", return_value=Path("/usr/bin/claude")),
              patch.object(accounts.subprocess, "run", side_effect=fake_status),
              patch.object(setup, "yes", side_effect=lambda q, default=True: (asked.append(q), False)[1]),
              redirect_stdout(out)):
            self.assertEqual(setup.main(["claude"]), 0)
            self.assertTrue(all(name not in os.environ for name in setup.HIDDEN))
        self.assertTrue(seen)
        self.assertTrue(all("ANTHROPIC_API_KEY" not in env and "OPENAI_API_KEY" not in env for env in seen))
        self.assertTrue(asked)
        self.assertIn("not signed in", out.getvalue())
        self.assertIn("ANTHROPIC_API_KEY", out.getvalue())

    @unittest.skipIf(machine.WINDOWS, "Linux service commands and POSIX shell syntax")
    def test_gemini_sign_in_command_forces_file_token_storage(self):
        neon = providers.BY_ID["neon"]
        want = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 agy login --no-browser"
        self.assertEqual(accounts.command(neon, None), want)
        self.assertEqual(accounts.command(neon, Path("/usr/local/bin/agy")), want)
        self.assertEqual(accounts.command(neon, Path("/opt/agy/agy")), "AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 /opt/agy/agy login --no-browser")
        self.assertEqual(accounts.command(providers.BY_ID["claude"], Path("/usr/bin/claude")), "claude auth login")
        with patch.object(accounts, "installed", return_value=None), patch.object(setup, "managed", return_value=True):
            card = next(r for r in accounts.catalog(verify=False)["providers"] if r["id"] == "neon")
        self.assertEqual(card["command"], want)

        asked, buf = [], io.StringIO()
        with patch.object(setup, "yes", side_effect=lambda q, default=True: (asked.append(q), False)[1]), redirect_stdout(buf):
            setup.sign_in(neon, Path("/usr/local/bin/agy"))
        self.assertTrue(asked and want in asked[0])
        self.assertIn("You can run it later: "+want, buf.getvalue())

        buf = io.StringIO()
        with patch.object(setup, "stands", return_value=("unknown", Path("/usr/local/bin/agy"))), redirect_stdout(buf):
            setup.connect(neon, services=False)
        self.assertIn("To sign in, run: "+want, buf.getvalue())

        root = Path(__file__).resolve().parents[1]
        for doc in ("docs/providers.md", "README.md", "README.zh.md"):
            text = (root/doc).read_text() if (root/doc).is_file() else ""
            if doc.startswith("docs") or "agy login" in text:  # A README may send the reader to the table instead.
                self.assertIn(f"`{want}`", text, doc)

    @unittest.skipIf(machine.WINDOWS, "Linux service commands and POSIX shell syntax")
    def test_accounts_start_and_seat_offline_use_manual_command_without_systemd(self):
        self.enterContext(patch.object(seat, "OPUS_HUB", Path(self.enterContext(tempfile.TemporaryDirectory()))/"none", create=True))
        spaced = Path("/srv/My Hub/agent-hub")
        want_host = "cd '/srv/My Hub/agent-hub' && /usr/bin/python3 -B -m controller.desk host"
        with patch.object(setup, "managed", return_value=False), patch.object(seat, "ROOT", spaced):
            starts = accounts.start()
            self.assertTrue(starts)
            self.assertTrue(all("systemctl" not in line for line in starts), starts)
            self.assertIn(want_host, starts)
            msg = seat.offline("host")
            self.assertNotIn("systemctl", msg)
            self.assertIn(f"If that does not help, run {want_host} in a terminal on the server.", msg)
            self.assertIn(f"If that does not help, run {want_host} in a terminal on the server.", setup.config.english(msg))

        with patch.object(setup, "managed", return_value=True):
            starts = accounts.start()
            self.assertTrue(starts and all(line.startswith("systemctl --user enable --now ") for line in starts), starts)
            self.assertIn("systemctl --user enable --now ", seat.offline("host"))

    @unittest.skipIf(machine.WINDOWS, "Linux service commands and POSIX shell syntax")
    def test_managed_caches_checks_systemd_dir_and_catalog_runs_start_in_pool(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # Without /run/systemd/system, managed() returns False without running systemctl.
        with (patch.object(setup, "_MANAGED", None),
              patch.object(setup, "SYSTEMD", tmp/"no-systemd"),
              patch.object(setup.subprocess, "run", side_effect=AssertionError("called systemctl"))):
            self.assertFalse(setup.managed())

        # With /run/systemd/system present, managed() uses a short timeout and caches for 60s.
        boot = tmp/"systemd"
        boot.mkdir()
        clock, timeouts, codes = [100.0], [], iter([0, 1])

        def fake_run(cmd, **kwargs):
            timeouts.append(kwargs["timeout"])
            return subprocess.CompletedProcess(cmd, next(codes))

        with (patch.object(setup, "_MANAGED", None),
              patch.object(setup, "SYSTEMD", boot),
              patch.object(setup.time, "monotonic", side_effect=lambda: clock[0]),
              patch.object(setup.subprocess, "run", side_effect=fake_run)):
            self.assertTrue(setup.managed())
            self.assertEqual(len(timeouts), 1)
            self.assertLessEqual(timeouts[0], 3)
            clock[0] = 130.0
            self.assertTrue(setup.managed())
            self.assertEqual(len(timeouts), 1)
            clock[0] = 161.0
            self.assertFalse(setup.managed())
            self.assertEqual(len(timeouts), 2)

        # accounts.catalog() runs start() inside its ThreadPoolExecutor rather than serially afterward.
        active, in_pool = [False], []
        real_pool = accounts.ThreadPoolExecutor

        class TrackedPool(real_pool):
            def __enter__(self):
                active[0] = True
                return super().__enter__()

            def __exit__(self, *exc):
                active[0] = False
                return super().__exit__(*exc)

        with (patch.object(accounts, "ThreadPoolExecutor", TrackedPool),
              patch.object(accounts, "installed", return_value=Path("/bin/true")),
              patch.object(accounts, "probe", return_value=("Signed in", "ready")),
              patch.object(accounts, "start", side_effect=lambda: (in_pool.append(active[0]), ["ok"])[1])):
            result = accounts.catalog(verify=True)
        self.assertEqual(in_pool, [True])
        self.assertEqual(result["start"], ["ok"])


if __name__ == "__main__":
    unittest.main()
