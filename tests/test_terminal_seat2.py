"""App-mode terminal seat: helper tracking, missing live row recovery, and window process matching."""
import json
import os
from pathlib import Path
import shlex
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from controller import desk, hook, seat, terminal
from hub import machine, contexts, engines
from hub.store import Store


def ok(*_args, **_kwargs):
    return SimpleNamespace(returncode=0, stdout="")


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root/"run")}))

    def test_step_waits_for_running_helpers_before_restarting(self):
        term = terminal.Terminal("host", self.store, run=ok)
        term.applied, term.engine = term.wanted()
        contexts.observe(self.store, "host", 1000, term.applied, False)
        hook.write(self.store.path, "host", {"hook_event_name": "Helpers", "changed": [hook.helper("h1", "Explore", "reading", run=True)]}, 1000.0)
        engines.save(self.store, "owner", "host", "claude-sonnet-5-6", "high")
        term.close, term.start = Mock(), Mock()
        term.step(wait=0)
        term.close.assert_not_called()
        term.start.assert_not_called()
        # Context size change also waits while the helper runs.
        engines.save(self.store, "owner", "host", *term.engine)
        contexts.save(self.store, "owner", "host", "manager", "claude", 400000)
        term.step(wait=0)
        term.close.assert_not_called()
        term.start.assert_not_called()
        # Once this seat's helper ends, another seat's helper does not block restart.
        hook.write(self.store.path, "host", {"hook_event_name": "Helpers", "changed": [hook.helper("h1", "Explore", "reading", run=False)]}, 1001.0)
        hook.write(self.store.path, "other", {"hook_event_name": "Helpers", "changed": [hook.helper("h2", "Explore", "other", run=True)]}, 1001.0)
        term.step(wait=0)
        term.close.assert_called_once()
        term.start.assert_called_once()

    def test_step_recreates_missing_live_row_without_crashing(self):
        term = terminal.Terminal("host", self.store, run=ok)
        term.applied, term.engine = term.wanted()
        self.assertIsNone(contexts.live(self.store, "host"))
        term.step(wait=0)
        live = contexts.live(self.store, "host")
        self.assertIsNotNone(live)
        self.assertEqual((live["used"], live["size"], live["busy"]), (None, term.applied, False))

    @unittest.skipIf(machine.WINDOWS, "tmux and Linux process links")
    def test_windows_finds_node_bun_shell_and_symlinked_claude_only(self):
        proc = self.root/"proc"
        real = self.root/"pkg/claude-code/cli.js"
        link = self.root/"bin/claude"
        real.parent.mkdir(parents=True)
        real.write_text("")
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        term = terminal.Terminal("host", self.store, run=ok)
        settings = json.dumps(term.settings())
        other_hook = shlex.join([f"{terminal.HERE}/hook.py", str(self.store.path), "host2"])
        other_settings = json.dumps({"hooks": {"Stop": [{"hooks": [{"command": f"/usr/bin/python3 -B {other_hook}"}]}]}})

        def add(pid, words):
            folder = proc/str(pid)
            folder.mkdir(parents=True)
            (folder/"cmdline").write_bytes(b"\0".join(w.encode() for w in words))

        add(101, [str(link), "--resume", "s", "--settings", settings])
        add(102, ["node", str(link), "--resume", "s", "--settings", settings])
        add(103, ["/usr/bin/nodejs", str(real), "--resume", "s", "--settings", settings])
        add(104, ["/srv/u/.bun/bin/bun", "--smol", str(link), "--settings", settings])
        add(105, ["/usr/bin/env", "node", str(link), "--settings", settings])
        add(106, ["/bin/sh", str(link), "--settings", settings])
        add(107, ["/bin/bash", str(link), "--settings", settings])
        add(108, ["/usr/bin/python3", "-B", str(link), "--settings", settings])
        add(201, ["/usr/bin/tmux", "-L", "agents-seat-host", "new-session", "-d", str(link), "--settings", settings])
        add(202, ["/usr/bin/node", "/tmp/other.js", "--settings", settings])
        add(203, ["node", str(link), "--settings", other_settings])
        add(204, [""])
        with patch.object(terminal, "PROC", proc), patch.object(terminal, "CLAUDE", link):
            self.assertEqual(sorted(term.windows()), [101, 102, 103, 104, 105, 106, 107, 108])

    def test_terminal_start_sets_agy_file_token_storage_env(self):
        seen = []

        def fake_run(cmd, **kw):
            seen.append((cmd, kw))
            return SimpleNamespace(returncode=0, stdout="")

        clean = {k: v for k, v in os.environ.items() if k != "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"}
        clean["HUB_KEEP_ENV"] = "yes"
        with patch.dict(os.environ, clean, clear=True), \
             patch.object(seat, "pin", return_value=self.root/"seat/session"), \
             patch.object(desk, "folder", return_value=self.root/"claude-projects"):
            term = terminal.Terminal("host", self.store, run=fake_run)
            with patch.object(term, "clear"):
                term.start()
        self.assertEqual(len(seen), 1)
        self.assertIn("new-session", seen[0][0])
        self.assertEqual(seen[0][1]["env"]["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "1")
        self.assertEqual(seen[0][1]["env"]["HUB_KEEP_ENV"], "yes")


if __name__ == "__main__":
    unittest.main()
