"""Focused regression tests for hub and bridge behaviors."""
import base64
import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from controller import bridge, chinese, seat
from hub import alignment, asks, briefs, client, morning, readonly, reports, todos
from hub.__main__ import main
from hub.store import Problem, Store
from hub.targets import TARGETS

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


class HubRepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root/"home"
        self.home.mkdir()
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(TARGETS.attached(self.store, self.home))
        self.cfg = {"project_root": str(self.home), "exclude": [], "projects": {}}

    def test_pinning_an_archived_task_leaves_the_rest_for_undo(self):
        from hub.ultra import profile
        cards = [dict(id=uid, revision="r", state="done", decision=False, awaitingReview=False, held=False, at=1)
                 for uid in ("A", "B")]

        def change(prefs, op, value=None):
            return profile(self.store, "owner", "host", cards, 2, dict(version=prefs["version"], op=op, value=value))

        filed = change({"version": 0}, "organize", [])
        pinned = change(filed, "pin", "A")
        self.assertEqual(pinned["undo"], {"B": "r"})
        # A profile saved by an older page can still have a pin in its undo list.
        with self.store.db(True) as db:
            db.execute("UPDATE cache SET value=json_set(value,'$.undo.A','r') WHERE name LIKE 'layout/host/%'")
        restored = change(pinned, "undo")
        self.assertEqual((restored["pins"], restored["hidden"], restored["kept"]), (["A"], {}, {"B": "r"}))

    def test_readonly_falls_back_after_sqlite_error_on_concurrent_write(self):
        path = self.root/"state.sqlite"
        real_connect = sqlite3.connect
        db = real_connect(path)
        db.execute("CREATE TABLE t(v INTEGER)")
        db.execute("INSERT INTO t VALUES (1)")
        db.commit()
        db.close()
        writers, calls = [], []

        def flaky(database, *args, **kwargs):
            calls.append(database)
            if "&immutable=1" in database:
                w = real_connect(path)
                writers.append(w)
                w.execute("PRAGMA journal_mode=WAL")
                w.execute("INSERT INTO t VALUES (2)")
                w.commit()
                raise sqlite3.DatabaseError("database disk image is malformed")
            return real_connect(database, *args, **kwargs)
        try:
            with patch.object(readonly, "restrict_sqlite_writes") as confine, patch.object(readonly.sqlite3, "connect", flaky):
                rows = readonly.read_rows(path, "SELECT v FROM t ORDER BY v")
            self.assertEqual(rows, [(1,), (2,)])
            self.assertEqual(len(calls), 2)
            self.assertIn("&immutable=1", calls[0])
            self.assertNotIn("&immutable=1", calls[1])
            confine.assert_called_once()
        finally:
            for w in writers:
                w.close()
        # A SQLite error with an unchanged database still raises without entering active_read.
        other = self.root/"other.sqlite"
        db = real_connect(other)
        db.execute("CREATE TABLE t(v INTEGER)")
        db.commit()
        db.close()
        with patch.object(readonly, "restrict_sqlite_writes") as confine, self.assertRaises(sqlite3.OperationalError):
            readonly.read_rows(other, "SELECT v FROM missing")
        confine.assert_not_called()

    def test_readonly_falls_back_on_corrupt_read_even_when_file_state_matches(self):
        path = self.root/"same-tick.sqlite"
        real_connect = sqlite3.connect
        db = real_connect(path)
        db.execute("CREATE TABLE t(v INTEGER)")
        db.execute("INSERT INTO t VALUES (1)")
        db.commit()
        db.close()
        raw = bytearray(path.read_bytes())
        page_size = int.from_bytes(raw[16:18], "big")
        raw[page_size] = 0xFF  # Corrupt table B-tree page header so SELECT raises SQLITE_CORRUPT.
        corrupt = self.root/"corrupt.sqlite"
        corrupt.write_bytes(raw)
        notadb = self.root/"notadb.sqlite"
        notadb.write_bytes(b"not a sqlite database"*10)
        for bad in (corrupt, notadb):
            with self.subTest(bad.name):
                def torn(database, *args, **kwargs):
                    if "&immutable=1" in database:
                        return real_connect(bad.as_uri()+"?mode=ro&immutable=1", *args, **kwargs)
                    return real_connect(database, *args, **kwargs)
                with patch.object(readonly, "restrict_sqlite_writes") as confine, patch.object(readonly.sqlite3, "connect", torn):
                    rows = readonly.read_rows(path, "SELECT v FROM t")
                self.assertEqual(rows, [(1,)])
                confine.assert_called_once()

    def test_morning_show_reports_problem_when_unconfigured(self):
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners": ["owner@example.com"], "sign_in": "tailscale"}')
        err = io.StringIO()
        with patch.dict(morning.SETTINGS, morning={}), contextlib.redirect_stderr(err):
            code = main(["morning", "--show"], root=self.root)
        self.assertEqual(code, 1)
        self.assertIn("morning", err.getvalue())

    def test_client_status_reports_live_bridged_sessions(self):
        now = 1700000000.0
        with patch("time.time", return_value=now):
            bridge.open_session(self.store, "owner", "host", "reviewer", "Reviewer", "gemini")
            state = lambda: {r["id"]: r["state"] for r in client.status(self.store, now)["targets"]}
            self.assertEqual(state()["reviewer"], "offline")
            bridge.tell(self.store, "reviewer", "idle")
            self.assertEqual(state()["reviewer"], "idle")
            bridge.tell(self.store, "reviewer", "busy")
            self.assertEqual(state()["reviewer"], "active")
            bridge.tell(self.store, "reviewer", "idle")
            bridge.Log(self.store, "reviewer").add("owner", "Please check this")
            self.assertEqual(state()["reviewer"], "active")
            # Silent past SILENT becomes unknown rather than idle or offline.
            with self.store.db(True) as db:
                db.execute("UPDATE bridges SET sign=? WHERE id='reviewer'", (now-bridge.SILENT-1,))
            self.assertEqual(state()["reviewer"], "unknown")
            # Bridged sessions still count as seated for gateway retry deduplication.
            self.assertTrue(seat.seated("reviewer"))
            # A bridge that closes concurrently during status() is skipped cleanly.
            with patch.object(bridge.Log, "state", side_effect=Problem(404, "closed")):
                self.assertNotIn("reviewer", state())

    def test_host_followup_message_keeps_unlinked_todo_on_requests_page(self):
        todos.add(self.store, "host", ["Check backups"])
        msg = seat.Log(self.store, "host").add("owner", "How are backups going?")
        todos.change(self.store, "host", "note", ["T1"], note="Checked", message=msg)
        page = alignment.view(self.store, self.cfg, "host")
        shown = {m["id"]: m for m in page["messages"]}
        self.assertEqual([(t["id"], t["confirmed"]) for t in shown[msg]["tasks"]], [("T1", True)])
        self.assertEqual(todos.listing(self.store)["unsorted"], [])

    def test_closing_bridged_session_keeps_answered_decisions_under_parent(self):
        todos.add(self.store, "host", ["Review design"])
        bridge.open_session(self.store, "owner", "host", "reviewer", "Reviewer", "gemini")
        bridge.tell(self.store, "reviewer", "idle")
        made = asks.add(self.store, self.cfg, "reviewer", "reviewer", "Keep this API?", tasks=["T1"])
        asks.decide(self.store, self.cfg, "owner", {"answers": [{"id": made["id"], "choice": None, "words": "Yes"}]})
        with self.store.db() as db:
            decided = db.execute("SELECT decided FROM asks WHERE id=?", (made["id"],)).fetchone()["decided"]
        asks.release(self.store, now=decided+asks.HOLD+1)
        bridge.close(self.store, "reviewer")
        self.assertEqual(asks.workspace("reviewer"), "host")
        self.assertEqual([a["question"] for a in briefs.answers(self.store, "host")], ["Keep this API?"])
        self.assertEqual([(d["id"], d["space"]) for d in asks.overview(self.store, self.cfg)["decided"]], [(made["id"], "host")])
        with self.store.db() as db:
            self.assertEqual(asks.naming(db, "host")["T1"]["state"], "answered")

    def test_hidden_or_excluded_workspace_never_reads_relative_paths_from_host(self):
        raw = base64.b64decode(PNG)
        host_dir = self.home/reports.HOST
        (host_dir/"docs").mkdir(parents=True)
        (host_dir/"docs/pic.png").write_bytes(raw)
        (host_dir/"reply.txt").write_text("from host")
        secret_dir = self.home/"secret-proj"
        (secret_dir/"docs").mkdir(parents=True)
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,made,purpose,model,effort,colour,state,note,at,actor,opened,changed) "
                       "VALUES('secret','Secret','secret-proj',0,0,'test','claude-opus-5-6','high',0,'open','',1,?,1,1)", ("owner",))
        bridge.open_session(self.store, "owner", "secret", "helper", "Helper", "gemini")
        abs_reply = self.root/"reply.txt"
        abs_reply.write_text("absolute reply")
        for cfg in ({"project_root": str(self.home), "exclude": [], "projects": {"secret-proj": {"hidden": True}}},
                    {"project_root": str(self.home), "exclude": ["secret-proj"], "projects": {}}):
            self.assertEqual(reports.load(cfg, "secret", []), [])
            with self.assertRaises(Problem) as pic_err:
                reports.load(cfg, "secret", ["docs/pic.png"])
            self.assertEqual(pic_err.exception.status, 400)
            with self.assertRaises(Problem) as txt_err:
                bridge.written(self.store, cfg, "helper", "reply.txt")
            self.assertEqual(txt_err.exception.status, 404)
            # An absolute path to an open project's picture or a reply file still works.
            self.assertEqual(reports.load(cfg, "secret", [str(host_dir/"docs/pic.png")])[0]["data"], raw)
            self.assertEqual(bridge.written(self.store, cfg, "helper", str(abs_reply)), "absolute reply")
        # When visible, relative paths resolve against the workspace itself, not host.
        visible = {"project_root": str(self.home), "exclude": [], "projects": {}}
        (secret_dir/"docs/pic.png").write_bytes(raw)
        (secret_dir/"reply.txt").write_text("from secret")
        self.assertEqual(reports.load(visible, "secret", ["docs/pic.png"])[0]["data"], raw)
        self.assertEqual(bridge.written(self.store, visible, "helper", "reply.txt"), "from secret")

    def test_morning_asked_skips_closed_bridged_sessions(self):
        bridge.open_session(self.store, "owner", "host", "reviewer", "Reviewer", "gemini")
        made = asks.add(self.store, self.cfg, "reviewer", "reviewer", "Still open?")
        self.assertEqual(morning.asked(self.store), {"host": [f"#{made['id']} Still open?"]})
        bridge.close(self.store, "reviewer")
        self.assertEqual(morning.asked(self.store), {})

    def test_chinese_cards_skip_closed_bridged_sessions(self):
        bridge.open_session(self.store, "owner", "host", "reviewer", "Reviewer", "gemini")
        asks.add(self.store, self.cfg, "reviewer", "reviewer", "Keep this option?", options=["Keep current", "Replace it"])
        self.assertEqual(len(chinese.cards(self.store, "host", ["Keep current"])), 1)
        bridge.close(self.store, "reviewer")
        self.assertEqual(chinese.cards(self.store, "host", ["Keep current"]), [])


if __name__ == "__main__":
    unittest.main()
