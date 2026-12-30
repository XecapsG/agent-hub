"""Controller commands on disposable data. Check the work done, independent of CPU speed."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from hub.__main__ import main
from hub.store import Problem, Store


class Commands(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["test"],"sign_in":"tailscale"}')
        self.store = Store(self.root/"data/hub.sqlite3")

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(list(args), self.root), 0, err.getvalue())
        return json.loads(out.getvalue())

    def test_plain_commands_do_not_start_the_page_or_collectors(self):
        # Start fresh even if another test imported the server.
        program = """
import sys
from pathlib import Path
from hub import config
root = Path(sys.argv[1])
config.FOLDER = root/"config"
from hub.__main__ import main
for args in (["todo","list"], ["usage"], ["engine","host"]):
    assert main(args,root) == 0
print(sorted(set(sys.modules) & {"hub.server","hub.dashboard","hub.metering","hub.cloud",
                                  "hub.rules","hub.asks","hub.reports","hub.thumbnails","controller.seat"}))
"""
        result = subprocess.run([sys.executable, "-B", "-c", program, str(self.root)],
                                env={"HOME": str(self.root), "TMPDIR": str(self.root)}, text=True, capture_output=True,
                                cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "[]")

    def test_ready_database_needs_no_ddl_but_upgrades_still_run(self):
        statements = []
        connect = sqlite3.connect

        def trace(*args, **options):
            db = connect(*args, **options)
            db.set_trace_callback(statements.append)
            return db

        with patch.object(sqlite3, "connect", trace):
            Store(self.store.path)
        self.assertEqual(sum(sql.lstrip().startswith("CREATE ") for sql in statements), 0)
        with self.store.db() as db:
            db.execute("DROP INDEX seat_voice_at")
            db.execute("DROP INDEX asks_named")
            db.execute("ALTER TABLE reports DROP COLUMN links")
        with Store(self.store.path).db() as db:
            db.execute("SELECT links FROM reports LIMIT 0")
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE type='index' "
                                        "AND name IN ('seat_voice_at','asks_named')").fetchone()[0], 2)

    def test_text_report_looks_up_only_named_tasks_and_no_pictures(self):
        from hub import reports, todos
        self.cli("todo", "add", "Plan", "Draw")
        with patch.object(reports, "roots", wraps=reports.roots) as roots, patch.object(todos, "board", wraps=todos.board) as board:
            self.cli("report", "host", "--title", "Work", "--summary", "Drawing done", "--task", "T2", "--link", "usage")
            self.cli("ask", "host", "--question", "Which day?", "--task", "T1")
        self.assertEqual(roots.call_count, 0)
        self.assertEqual([call.kwargs["selected"] for call in board.call_args_list], [["T2"], ["T1"]])
        with self.store.db() as db:
            for table, title in (("reports", "Draw"), ("asks", "Plan")):
                self.assertEqual(json.loads(db.execute(f"SELECT tasks FROM {table}").fetchone()[0])[0]["title"], title)

    def test_selected_tasks_keep_plan_names_and_reject_invalid_ids(self):
        from hub import alignment
        self.cli("plan", "add", "Inspect")
        names = alignment.named(self.store, {}, "host", ["1", "A label"])
        self.assertEqual([row["title"] for row in names], ["Inspect", "A label"])
        with self.assertRaises(Problem):
            alignment.named(self.store, {}, "host", [1])

    def test_short_usage_does_not_build_charts(self):
        from hub import usage
        now = 1800000000
        usage.save_sample(self.store, {}, {}, [], now)
        with self.store.db(True) as db:
            usage.save_slots(db, "claude", {("A", now, "m"): [2,3,4,5,1], ("A", now-86401, "m"): [1,2,3,4,1]})
            # The old typed Claude counter is replaced by the automatic records.
            db.execute("INSERT INTO usage_increments VALUES(?,'claude','A',999)", (now,))
            db.executemany("INSERT INTO usage_increments VALUES(?,'codex','B',5)",
                           [(now-86400+usage.INTERVAL+delta,) for delta in (-1, 0)])
            chart = usage.slots(db, now-86400, usage.INTERVAL, now+30)
            totals = usage.period_totals(db, now-86400, now+30)
            self.assertEqual(totals["codex"]["B"], 5)
            self.assertEqual(totals, {p: {name: sum(item[1] for item in values) for name, values in projects.items()}
                                      for p, projects in chart.items()})
        with patch.object(usage, "balance", return_value=None):
            full = usage.report(self.store, now)
            with patch.object(usage, "slots", wraps=usage.slots) as charts:
                short = usage.report(self.store, now, short=True)
        self.assertEqual(short["periods"]["24h"], full["periods"]["24h"])
        self.assertEqual(short["periods"]["24h"]["claude"], {"A":14})
        charts.assert_not_called()

    def test_short_storage_does_not_load_folder_rules(self):
        from hub import storage
        part = dict(name="orchard", at=100, bytes=500, daily=45, day=123, week=456, folders=[dict(name="trees",bytes=90)])
        disk = dict(path="/", at=100, used=500, free=200, parts=[part])
        self.store.cache_put("overview", 100, dict(storage=dict(disks=[disk])))
        with patch.object(storage, "shut", wraps=storage.shut) as rules:
            short = storage.report(self.store, 100, False)
        rules.assert_not_called()
        self.assertIn("orchard", short)
        self.assertIn("--all", short)
        self.assertNotIn("trees", short)
        self.assertIn("trees", storage.report(self.store, 100, True))
        self.assertNotIn("+123 B", storage.report(self.store, 90000, False))

    def test_short_receipts_keep_actions(self):
        self.cli("todo", "add", "Draw", "--note", "Wait for review")
        self.cli("ask", "host", "--question", "What color?", "--task", "T1")
        self.cli("todo", "wait", "T1")
        task = self.cli("todo", "list")["tasks"][0]
        self.assertEqual((task["note"], task["ask"]), ("Wait for review", "Question #1"))
        self.assertNotIn("since", task)
        self.assertIn("since", self.cli("todo", "list", "--all")["tasks"][0])
        self.cli("note", "host", "Waiting")
        note, = self.cli("note")
        detail, = self.cli("note", "--all")
        self.assertEqual(note["state"], "stored")
        self.assertEqual({"at"}, detail.keys()-note.keys())
        self.assertEqual(self.cli("report","host","--title","First","--summary","Ready","--link","usage"), {"id":1})
        self.assertEqual(self.cli("report","host","--title","Second","--summary","Ready","--link","usage","--all"), {"id":2,"pictures":0})

    def test_short_duty_keeps_pending_effort_and_access(self):
        from hub import shifts
        with self.store.db(True) as db:
            db.execute("""INSERT INTO shifts(seat,holder,state,why,at,actor,thread,model,effort)
                          VALUES('host','codex','on','owner',10,'test','example','codex','medium')""")
            db.execute("INSERT INTO seat_engines VALUES('codex/host','codex','high',11,'test')")
        with patch.object(shifts, "full", return_value=True):
            duty = self.cli("shift", "host")
            self.assertEqual((duty["number"],duty["holder"],duty["state"],duty["full"]), (1,"codex","on",True))
            self.assertNotIn("name", duty)
            self.assertEqual(self.cli("shift", "host", "--all")["since"], 10)
            with patch("controller.renewal.quiet", return_value=True) as quiet:
                engine = self.cli("engine", "host")
                quiet.assert_not_called()
                self.assertEqual((engine["effort"],engine["applied"],engine["waiting"]), ("high","medium",True))
                self.assertNotIn("levels", engine)
                self.assertTrue(self.cli("engine", "host", "--all")["idle"])
