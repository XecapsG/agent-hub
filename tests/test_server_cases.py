"""Server regressions with local fixtures only."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hub import machine
from controller import windows


class ServerCases(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_newest_gemini_workspace_wins_in_either_mirror(self):
        from hub import projects
        folders = [{"name": name, "path": "/srv/"+name} for name in ("one", "two")]
        old = [("a", '["file:///srv/one"]', 10)]
        new = [("a", '["file:///srv/two"]', 20)]
        for mirrors in ((new, old), (old, new)):
            with patch.object(projects, "read_rows", side_effect=mirrors):
                result = projects.gemini_sessions(folders, self.root)
            self.assertEqual(result, {"one": {"count": 0, "latest": None}, "two": {"count": 1, "latest": 20}})

    def test_gzip_with_zero_weight_after_a_tab(self):
        from hub import server
        self.assertFalse(server.accepts_gzip("br, gzip;\tq=0.000"))
        self.assertTrue(server.accepts_gzip("br,\tGZIP; q=0.5"))

    def test_chunks_preserve_the_last_bytes_and_close_the_file(self):
        from hub import server
        for source in (b"abcdefg", io.BytesIO(b"abcdefg")):
            self.assertEqual(list(server.blocks(source, 3)), [b"abc", b"def", b"g"])
        self.assertTrue(source.closed)

    def test_old_task_link_uses_the_selected_page_only(self):
        from hub import server
        self.assertEqual(server.entry("/tasks", {"ultra_default": True}), server.ASSETS["/ultra"])
        self.assertIsNone(server.entry("/tasks", {}))
        self.assertEqual(server.entry("/boot.js", {"ultra_default": True}), server.ASSETS["/boot.js"])

    def test_page_version_tracks_each_asset(self):
        from hub import server
        with patch.multiple(server, STATIC=self.root, OWN=self.root/"private"):
            first = server.code()
            page = self.root/"page.css"
            page.write_text("a")
            second = server.code()
            self.assertNotEqual(first, second)
            page.write_text("ab")
            third = server.code()
            self.assertNotEqual(second, third)
            server.OWN.mkdir()
            (server.OWN/"notes.txt").write_text("skip")
            self.assertEqual(third, server.code())
            (server.OWN/"extra.js").write_text("a")
            self.assertNotEqual(third, server.code())

    def test_empty_task_fields_skip_text_processing(self):
        from hub import work
        with patch.object(work.re, "sub", side_effect=AssertionError("nothing to clean")):
            self.assertEqual(work.plain(""), "")

    def test_one_asset_scan_per_response(self):
        from hub import dashboard, server, usage
        from hub.config import DEFAULTS
        from hub.store import Store
        store = Store(self.root/"test.db")
        with patch.object(usage, "balance", return_value=None), patch.object(server, "code", side_effect=["a", "b"]) as scan:
            data = dashboard.web_dashboard(store, DEFAULTS, "owner", short=True)
            self.assertEqual((data["code"], scan.call_count), ("a", 1))
        with patch.object(server, "code", return_value="a"):
            self.assertEqual(data["build"], server.build())
        with patch.object(server, "code", wraps=server.code) as scan:
            server.versioned(b"<html >")
            self.assertEqual(scan.call_count, 1)

    def test_dashboard_reuses_one_read_connection(self):
        import sqlite3
        from hub import dashboard, server, usage
        from hub.config import DEFAULTS
        from hub.store import Store
        store = Store(self.root/"test.db")
        with patch.object(usage, "balance", return_value=None), patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
            result = dashboard.web_dashboard(store, DEFAULTS, "owner", short=True)
            self.assertEqual(result["opening"], [])
            self.assertEqual(connect.call_count, 1)
            cfg = {**DEFAULTS, "project_root": str(self.root)}
            for path in ("/api/contexts", "/api/brief/host"):
                with self.subTest(path=path):
                    connect.reset_mock()
                    self.assertTrue(server.api(store, cfg, "owner", "GET", path, {}))
                    self.assertEqual(connect.call_count, 1)

    def test_host_worker_plan(self):
        folder = self.root/"job"
        folder.mkdir()
        (self.root/"ops").mkdir()
        (self.root/windows.LIST).write_text("archive\n")
        (self.root/"archive").mkdir()
        args = ["codex-window", "host", "worker", "--workspace-only", "--folder", str(folder)]
        with (patch("sys.argv", args), patch.object(windows, "saved", return_value=(None, None)),
              patch.object(windows, "root_of", return_value=self.root), patch.object(windows, "no_tools", return_value={}),
              patch.object(windows, "connect") as connect, contextlib.redirect_stdout(io.StringIO()) as output):
            self.assertEqual(windows.main(), 0)
        connect.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["closed"], {"places": 1, "list": 1})

    def test_worker_plan_prunes_the_task_and_node_modules(self):
        for name in ("job", "node_modules", "nested"):
            (self.root/name).mkdir()
            (self.root/name/"fake.PEM").touch()
        self.assertEqual(windows.keys(self.root, self.root/"job"), [self.root/"nested/fake.PEM"])

    def test_bad_gemini_workspace_keeps_other_projects_fresh(self):
        from hub import projects
        rows = [("a", '{"path":"old"}', 1), ("b", '["file://["]', 2), ("c", '["file:///srv/demo"]', 3)]
        with patch.object(projects, "read_rows", return_value=rows):
            result = projects.gemini_sessions([{"name": "demo", "path": "/srv/demo"}], self.root)
        self.assertEqual(result["demo"], {"count": 1, "latest": 3})

    def test_recent_work_does_not_scan_chat_history(self):
        from controller import hook
        from hub import alignment
        from hub.store import Store
        store = Store(self.root/"hub.sqlite3")
        with store.db(True) as db:
            db.execute("""WITH RECURSIVE messages(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM messages WHERE i<10000)
                          INSERT INTO seat_messages(seat,role,text,at,final,steered,delivered)
                          SELECT 'demo','owner','old',i,1,i%10=0,i FROM messages""")
            db.execute("""INSERT INTO seat_messages(seat,role,text,at,final,steered,delivered) VALUES
                          ('demo','owner','first',10000,1,1,10001), ('demo','owner','second',10002,1,1,NULL)""")
            tasks = [{"id": "one", "created": 10000}, {"id": "two", "created": 10001}, {"id": "past", "created": .5}]
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1), 100)
            with self.subTest(step="hook"):
                hook.began(db, "demo", hook.MARK+"first "+hook.MARK+"second", 10001, 10004)
                self.assertLess(len(ticks), 20)
            ticks.clear()
            with self.subTest(step="tasks"), patch.object(alignment, "listed", return_value=tasks):
                linked = alignment.linked(store, {}, "demo", 10004)
                self.assertEqual(linked[10001], tasks[:2])
                self.assertEqual(linked[None], tasks[2:])
                self.assertLess(len(ticks), 20)
            db.set_progress_handler(None, 0)
            self.assertEqual([tuple(r) for r in db.execute("SELECT steered,delivered FROM seat_messages WHERE id>10000 ORDER BY id")],
                             [(0, 10004), (0, 10004)])

    @unittest.skipIf(machine.WINDOWS, "Requires invalid UTF-8 file names and Linux process links")
    def test_unreadable_names_leave_the_other_projects_in_the_snapshot(self):
        import os
        from hub import dashboard, projects, system
        from hub.store import Store
        home, proc = self.root/"home", self.root/"proc"
        home.mkdir()
        good = home/"-quotes'\"\n\U0001f4dd"
        good.mkdir()
        cfg = dict(project_root=str(home), projects={}, exclude=[])
        odd = os.fsdecode(b"bad-\xff")
        (home/odd).mkdir()
        (home/"alias").symlink_to(good)
        (home/"gone").mkdir()
        store = Store(self.root/"db")
        with self.subTest(source="names"):
            sampler = dashboard.Sampler(store, cfg, lambda cfg, at: {"projects": system.discover(cfg)}, lambda _: (12, []))
            sampler.sample()
            sampler.size_pass()
            self.assertIn(good.name, store.sizes())
            self.assertNotIn(odd, store.sizes())
        with self.subTest(source="stat"):
            is_dir = Path.is_dir

            def readable(path):
                if path.name == "gone":
                    raise PermissionError
                return is_dir(path)

            with patch.object(Path, "is_dir", readable):
                self.assertEqual([p["name"] for p in system.discover(cfg)], [good.name])
        with self.subTest(source="process"):
            (proc/"12").mkdir(parents=True)
            (proc/"12/cmdline").write_bytes(b"codex\0")
            (proc/"12/stat").write_text("12 (codex) S 1 "+"0 "*20)
            (proc/"12/cwd").symlink_to(good/odd)
            groups, _, _ = projects.processes([{"path": str(good), "name": good.name}], 1000, proc)
            store.cache_put("overview", 1000, groups)
            self.assertEqual(store.cache("overview")[1][good.name][0]["pid"], 12)

    def test_gemini_counts_only_its_own_chat_folder(self):
        from hub import projects
        base = self.root/".gemini/tmp"
        source = base/"original"
        (source/"chats").mkdir(parents=True)
        (source/"chats/session.json").touch()
        (source/".project_root").write_text("/srv/work\n")
        linked = base/"copy"
        linked.mkdir()
        (linked/"chats").symlink_to(source/"chats")
        (linked/".project_root").write_text("/srv/work\n")
        alias = base/"alias"
        (alias/"chats").mkdir(parents=True)
        (alias/"chats/session.json").touch()
        (alias/".project_root").symlink_to(source/".project_root")
        (base/"other").symlink_to(source)
        with patch.object(projects, "read_text", wraps=projects.read_text) as read:
            rows = projects.gemini_sessions([{"path": "/srv/work", "name": "work"}], self.root)
        self.assertEqual(rows["work"]["count"], 1)
        self.assertNotIn(base/"other/.project_root", [call.args[0] for call in read.call_args_list])
