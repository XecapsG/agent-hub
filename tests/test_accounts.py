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

from controller import accounts, deepseek, setup
from hub import providers, usage


class AccountTests(unittest.TestCase):
    def test_codex_falls_back_to_cli_without_socket_or_with_stale_socket(self):
        codex = Path("/bin/codex")
        ok = subprocess.CompletedProcess([], 0)
        for error in (FileNotFoundError("no socket"), ConnectionRefusedError("stale socket")):
            with self.subTest(error=type(error).__name__):
                with (patch.object(accounts, "connect", side_effect=error),
                      patch.object(accounts, "installed", return_value=codex) as found,
                      patch.object(accounts.subprocess, "run", return_value=ok) as run):
                    self.assertEqual(accounts.probe("codex", None), "Signed in")
                    found.assert_called_once_with("codex")
                    self.assertEqual(run.call_args.args[0], [str(codex), "login", "status"])
        # When the caller already passed the binary, a stale socket still falls back without looking it up again.
        with (patch.object(accounts, "connect", side_effect=ConnectionRefusedError("stale socket")),
              patch.object(accounts, "installed") as found,
              patch.object(accounts.subprocess, "run", return_value=ok) as run):
            self.assertEqual(accounts.probe("codex", codex), "Signed in")
            found.assert_not_called()
            self.assertEqual(run.call_args.args[0], [str(codex), "login", "status"])
        with (patch.object(accounts, "connect", side_effect=FileNotFoundError("no socket")),
              patch.object(accounts, "installed", return_value=None),
              patch.object(accounts.subprocess, "run") as run):
            self.assertEqual(accounts.probe("codex", None), "Not confirmed")
            run.assert_not_called()

    def test_catalog_checks_every_provider_at_once_inside_page_timeout(self):
        workers = []
        real = accounts.ThreadPoolExecutor

        def tracked(*args, **kwargs):
            workers.append(kwargs.get("max_workers", args[0] if args else None))
            return real(*args, **kwargs)

        with (patch.object(accounts, "ThreadPoolExecutor", tracked),
              patch.object(accounts, "installed", return_value=Path("/bin/true")),
              patch.object(accounts, "probe", return_value="Signed in"),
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
                self.assertEqual(accounts.probe("deepseek", Path("/bin/opencode")), "Not confirmed")

            # Without usage.balance configured, a leftover cache file after deleting deepseek.key does not count as set up.
            with patch.dict(usage.PAID, {"balance": ""}):
                for data in (fresh, stale):
                    bal.write_text(json.dumps(data))
                    card = next(r for r in accounts.catalog(verify=True)["providers"] if r["id"] == "deepseek")
                    self.assertEqual((card["installed"], card["state"], card["phase"]), (True, "Signed out", accounts.OUT))
                    self.assertEqual(setup.stands(row), (accounts.OUT, None))
                bal.write_text(json.dumps(fresh))
                self.assertEqual(accounts.probe("deepseek", Path("/bin/opencode")), "Signed out")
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


if __name__ == "__main__":
    unittest.main()
