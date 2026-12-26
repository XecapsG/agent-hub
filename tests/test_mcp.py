"""The page of MCP servers: settings files full of secrets in a temporary home folder. Only names and kinds may come out."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from hub import files, machine, mcp, targets
from hub.store import Store

S = "SECRET-MARKER"


class RunningTests(unittest.TestCase):
    def test_unchanged_chat_refreshes_after_five_minutes_or_clock_rollback(self):
        for now, refresh in ((999, True), (1299, False), (1300, True)):
            store = mock.Mock()
            store.cache.return_value = (1000, [])
            with mock.patch.dict(targets.SETTINGS, claude_only=[]):
                mcp.heard(store, "host", {}, now)
            self.assertEqual(store.cache_put.called, refresh, now)

    def test_private_folder_stays_out_even_when_the_seat_has_another_name(self):
        seat = targets.Target("one", "agent", "One", "One", Path("/srv/Diary"), parent="team")
        for private in ("Diary", "team"):
            store = mock.Mock()
            store.cache.return_value = (None, None)
            with mock.patch.dict(targets.BUILT_IN, one=seat), mock.patch.dict(targets.SETTINGS, claude_only=[private]):
                mcp.heard(store, "one", {}, 100)
            store.cache.assert_not_called()
            store.cache_put.assert_not_called()

    def test_only_local_chats_of_the_same_folder_are_listed(self):
        folder = Path("/srv/one")
        home = targets.Target("one", "controller", "One", "One", folder)
        guest = targets.Target("guest", "agent", "Guest", "Guest", folder, parent="one", ai="gemini")
        store = mock.Mock()
        store.cache.return_value = (10, [])
        with mock.patch.dict(targets.BUILT_IN, one=home, guest=guest):
            self.assertEqual(mcp.running(store, "one", "/srv/old"), [])
            rows = mcp.running(store, "one", str(folder))
        self.assertEqual(rows, [{"title": "One", "at": 10, "controller": True, "servers": []}])
        store.cache.assert_called_once_with("mcp/one")

    def test_workspace_closed_while_listing_chats(self):
        seat = targets.Target("one", "controller", "One", "One", Path("/srv/one"))
        store = mock.Mock()
        with mock.patch.object(targets, "shown", return_value=[seat]), mock.patch.object(targets, "TARGETS", {}):
            self.assertEqual(mcp.running(store, "one", "/srv/one"), [])
        store.cache.assert_not_called()


class McpTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.object(mcp, "kept", files.Kept()))
        self.store = Store(self.home/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        for name in ("one", "Diary"):
            (self.home/name).mkdir()
        self.cfg = {"project_root": str(self.home), "exclude": [], "projects": {"one": {}, "Diary": {}}, "home": str(self.home)}

    def put(self, name, value):
        path = self.home/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))

    def see(self):
        mcp.kept.rows.clear()
        got = mcp.view(self.store, self.cfg)
        while got["reading"]:
            time.sleep(.02)
            got = mcp.view(self.store, self.cfg)
        self.assertNotIn(S, json.dumps(got))
        self.assertNotIn(S, repr(mcp.kept.rows))
        return got

    def rows(self, name="one"):
        found = next(p for p in self.see()["projects"] if p["title"] == name)["servers"]
        return found and {row["name"]: row["kind"] for row in found}

    def test_names_and_kinds_of_a_project(self):
        self.put("one/.mcp.json", {"other": S, "mcpServers": {
            "local": {"command": S, "args": [S, {"x": S}], "env": {"KEY": S}}, "url": {"type": "http", "url": "https://x/"+S, "headers": {"Authorization": S}},
            "old": {"type": "sse", "url": S}, "bare": {"url": S}, "table": {"type": {"x": S}}, "list": {"type": [S], "command": [S]}, "word": {"type": S}, "no": 7}})
        self.assertEqual(self.rows(), {"local": "stdio", "url": "http", "old": "sse", "bare": "http", "table": "", "list": "", "word": ""})

    def test_no_settings_file_is_opened(self):
        for name in (".claude.json", ".claude/settings.json", ".claude/plugins/installed_plugins.json", "one/.claude/settings.json", "one/.claude/settings.local.json"):
            self.put(name, {"mcpServers": {"mail": {"command": S}}})
        for name in (".codex/config.toml", "one/.codex/config.toml"):
            self.put(name, '[mcp_servers.mail]\ncommand="x"\n')
        seen, real = [], os.open
        with mock.patch.object(os, "open", lambda name, *a, **k: seen.append(str(name)) or real(name, *a, **k)), \
                mock.patch("builtins.open", side_effect=AssertionError):
            got = mcp.look(self.cfg)
        # The Hub's own database is opened for its stamp, see hub/store.py. On Windows the whole way is opened in one step.
        self.assertEqual({name for name in seen if not name.endswith("hub.sqlite3")}, {str(self.home/name) for name in ("one/.mcp.json", "Diary/.mcp.json")} if machine.WINDOWS else
                         {".mcp.json", str(self.home/"one"), str(self.home/"Diary")})
        self.assertEqual(list(got.values()), [[], []])

    def test_a_broken_project_leaves_the_others_whole(self):
        self.put("Diary/.mcp.json", {"mcpServers": {"fine": {"command": "x"}}})
        for value in ("{", "[1]", "true", "7", "null", "{}", '{"mcpServers": true}', '{"mcpServers": [1]}', '{"mcpServers": 7}', "["*100000, "1"*9999,
                      json.dumps({"mcpServers": {"a": {"command": "x"*(256 << 10)}}})):
            self.put("one/.mcp.json", value)
            self.assertEqual((self.rows(), self.rows("Diary")), (None, {"fine": "stdio"}), value[:40])
        (self.home/"one/.mcp.json").unlink()
        (self.home/"one/.mcp.json").symlink_to(self.home/"Diary/.mcp.json")
        self.assertIsNone(self.rows())

    def test_names_that_say_too_much(self):
        for name in ("me@example.com", "sk-abc", "x ghp_1", "gho_1", "github_pat_1", "AIzaX", "AKIAX", "xoxb-1", "eyJhb", "https://x", "a1"*10, "abcdefghijklmnopqrs1",
                     "-".join(("0a1b2c3d", "0a1b", "0a1b", "0a1b", "0a1b2c3d4e5f")), "a\nb", "x"*81, "", None, 7, ["x"]):
            self.assertEqual(mcp.clean(name), "?", name)
        for name in ("claude.ai Gmail", "plugin:claude-platform:docs", "notion-link-meeting-note-to-calendar-event", "context7", "get_api_v2_endpoint_list", "task-runner"):
            self.assertEqual(mcp.clean(name), name)

    def test_nothing_is_started(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.see()

    def test_a_project_of_claude_alone_is_not_read(self):
        self.put("Diary/.mcp.json", {"mcpServers": {"d": {"command": "x"}}})
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]), mock.patch.object(mcp, "brought", wraps=mcp.brought) as read:
            got = self.see()
        read.assert_called_once_with(str(self.home/"one"))
        row = next(p for p in got["projects"] if p["title"] == "Diary")
        self.assertEqual((row["private"], "servers" in row, "running" in row), (True, False, False))

    def test_what_a_chat_reports(self):
        event = {"type": "system", "subtype": "init", "cwd": S, "session_id": S, "apiKeySource": S,
                 "mcp_servers": [{"name": "claude.ai Mail", "status": "connected", "url": S}, {"name": "plugin:a:docs", "status": S}, {"name": 7}, 7],
                 "tools": ["Bash", "mcp__claude_ai_Mail__send", "mcp__claude_ai_Mail__read", "mcp__plugin_a_docs__find", 7]}
        mcp.heard(self.store, "host", event, 1000)
        at, rows = self.store.cache("mcp/host")
        self.assertEqual(rows, [{"name": "claude.ai Mail", "state": "connected", "tools": ["read", "send"]}, {"name": "plugin:a:docs", "state": "", "tools": ["find"]}])
        mcp.heard(self.store, "host", event, 1010)
        self.assertEqual(self.store.cache("mcp/host")[0], 1000)
        mcp.heard(self.store, "host", {**event, "mcp_servers": None, "tools": None}, 1020)
        self.assertEqual(self.store.cache("mcp/host"), (1020, []))
        for odd in (True, 7, "x", {"a": 1}, [True, None, [1], {"name": ["x"]}, {"name": {}}]):
            mcp.heard(self.store, "host", {"mcp_servers": odd, "tools": odd}, 1020)
        mcp.heard(self.store, "host", {"mcp_servers": [{"name": "a", "status": ["x"]}, {"name": "b", "status": {}}], "tools": []}, 1020)
        self.assertEqual({row["state"] for row in self.store.cache("mcp/host")[1]}, {""})
        mcp.heard(self.store, "host", {}, 1020)
        mcp.heard(self.store, "nobody", event, 1000)
        with mock.patch.dict(targets.SETTINGS, claude_only=["host"]):
            mcp.heard(self.store, "host", event, 2000)
        self.assertEqual((self.store.cache("mcp/nobody"), self.store.cache("mcp/host")[0]), ((None, None), 1020))


if __name__ == "__main__":
    unittest.main()
