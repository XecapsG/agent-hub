"""Task overview, helpers and crew matching."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from hub import crew, extras, helpers, load, overview, targets, work
from hub.store import Store


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root/"home"
        self.home.mkdir()
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        self.cfg = {"project_root": str(self.home), "exclude": [], "projects": {}}
        self.place = self.root/"subagents"
        self.place.mkdir()
        self.enterContext(mock.patch.object(helpers, "folder", return_value=self.place))
        self.enterContext(mock.patch.object(helpers, "spoken", return_value="English"))
        self.enterContext(mock.patch.object(overview.workers, "current", return_value={}))
        self.addCleanup(overview.known.clear)
        self.now = 1_700_000_000.0

    def add_project(self, ident, title="Maps", board=None):
        folder = ident+"-proj"
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed) VALUES(?,?,?,1,'','','',0,'open',1,'me',1)",
                       (ident, title, folder))
        if board is not None:
            path = self.home/folder/extras.extra(ident).board
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(board))
            overview.known.clear()

    def test_sleep_expires_worker_list(self):
        with mock.patch("time.monotonic", return_value=100), mock.patch("time.clock_gettime", return_value=100) as boot:
            reader = crew.Crew(mock.Mock(side_effect=[crew.Reading([1]), crew.Reading()]))
            self.assertEqual(list(reader.current()), [1])
            boot.return_value += 8*3600
            self.assertEqual(list(reader.current()), [])

    def test_recent_work_skips_unmarked_messages_before_limiting(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','hello',?,1)",
                           [(self.now-i,) for i in reversed(range(31))])
            db.execute("INSERT INTO message_notes VALUES(1,'First mark',?,'test')", (self.now,))
        for latest in (False, True):
            items = overview.hub(self.store, self.now, latest)
            self.assertEqual([i["title"] for i in items], ["First mark"])

    def test_recent_reports_skip_future_dates_before_limiting(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) "
                           "VALUES('host','Report','','[]','usage',?,'test',?)",
                           [(self.now, 'first')]+[(self.now+60, str(i)) for i in range(30)])
        self.assertEqual([i["id"] for i in overview.hub(self.store, self.now)], ["1"])

    def test_tied_tickets_have_one_order_across_lists(self):
        from hub import alignment, collaboration, ultra
        self.add_project("maptest", board={"tasks": [
            {"id": uid, "title": uid, "state": "active", "updatedAt": self.now} for uid in ("B", "A")]})
        index = ultra.index(self.store, self.cfg, "owner", "maptest", now=self.now)
        board = collaboration.overview(self.store, self.cfg, self.now)["spaces"]["maptest"]
        rest = alignment.others(self.store, self.cfg, "maptest")["tasks"]
        self.assertEqual([[t["id"] for t in rows] for rows in (index["rows"], board, rest)], [["A", "B"]]*3)

    def test_requests_are_limited_per_ticket(self):
        from hub import collaboration, ultra
        self.add_project("maptest", board={"tasks": [
            {"id": uid, "title": uid, "state": "active", "updatedAt": self.now} for uid in ("A", "B")]})
        with self.store.db(True) as db:
            db.executemany("INSERT INTO cache VALUES(?,?,?)", [
                (f"coord/maptest/{i}", i, json.dumps({"id": "B" if i else "A", "action": "message", "request": str(i)}))
                for i in range(102)])
        first = ultra.index(self.store, self.cfg, "owner", "maptest", now=self.now)
        self.assertNotIn("receipts", first)

        def requests(uid):
            detail = collaboration.detail(self.store, self.cfg, "maptest", uid, self.now)
            return [r["request"] for r in detail["receipts"]]
        self.assertEqual(requests("A"), ["0"])
        self.assertEqual(requests("B"), [str(i) for i in range(101, 1, -1)])

    def test_ticket_separator_keeps_the_helper_name(self):
        board = [dict(id="T1", title="Build", owner="claude:build", state="active", held=False, dropped=False)]
        for title, expected in (("Check C++ · T1", "Check C++"), ("T1 · (Draft)", "(Draft)")):
            helper = dict(title=title, since=1, ended=None, tasks=[])
            crew.match([helper], board, {})
            self.assertEqual(helper["title"], expected)

    def test_helper_leading_ticket_id_matches_project_task(self):
        self.add_project("maptest", board={
            "tasks": [{"id": "MAP-3", "state": "active", "title": "Draw the map", "owner": "codex:maps", "updatedAt": self.now-900}],
            "events": [{"taskId": "MAP-3", "kind": "start", "by": "codex:maps", "at": self.now-900}],
        })
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('maptest','h1','general-purpose',?,?)",
                       ("MAP-3 \u00b7 Draw the map", self.now-60))
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('host','h2','general-purpose',?,?)",
                       ("T1 \u00b7 Check logs", self.now-60))
        self.assertEqual(work.plain("MAP-3 \u00b7 Draw the map"), "Draw the map")
        self.assertEqual(work.plain("MAP-3 \u00b7 Draw the map", strip_id=False), "MAP-3 \u00b7 Draw the map")
        self.assertEqual(helpers.view(self.store, "maptest", self.now)["rows"][0]["title"], "MAP-3 \u00b7 Draw the map")
        self.assertEqual(helpers.view(self.store, "host", self.now)["rows"][0]["title"], "Check logs")
        with mock.patch.object(crew.workers, "current", return_value=()):
            listed = overview.listed(self.store, self.cfg, "maptest", now=self.now)
            self.assertEqual([(t["id"], t["group"], t.get("open")) for t in listed["tasks"]], [("MAP-3", "working", "agent")])
            summary = overview.summary(self.store, self.cfg, now=self.now)
        card = next(s for s in summary["spaces"] if s["space"] == "maptest")
        self.assertEqual((card["counts"]["working"], card["counts"]["quiet"]), (1, 0))
        self.assertEqual(summary["helpers"]["maptest"]["rows"][0]["tasks"], [{"id": "MAP-3", "title": "Draw the map"}])
        self.assertEqual(summary["helpers"]["maptest"]["rows"][0]["title"], "Draw the map")
        self.assertEqual([r.get("task") for r in card["crew"]["rows"]], ["MAP-3"])

    def test_job_on_other_ais_quiet_task_does_not_fabricate_worker(self):
        with self.store.db(True) as db:
            number = db.execute("INSERT INTO todos(title,state,who,note,at,started,changed,actor) VALUES('Fix layout','doing','','',?,?,?,'me')",
                                (self.now-900, self.now-900, self.now-900)).lastrowid
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'doing','','',?,'me')", (number, self.now-900))
        self.add_project("maptest", board={
            "tasks": [{"id": "MAP-3", "state": "active", "title": "Draw the map", "owner": "codex:maps", "updatedAt": self.now-900}],
            "events": [{"taskId": "MAP-3", "kind": "start", "by": "codex:maps", "at": self.now-900}],
        })
        idle_lead = {"key": "1-1", "space": "host", "chat": "host", "ai": "claude", "name": None, "task": None,
                     "model": "claude-opus-4-6", "effort": "high", "since": self.now-3600, "sign": self.now-900, "busy": False, "turn": None}
        gem = {"key": "hub-gemini-check.service-1", "space": "host", "chat": None, "ai": "gemini", "name": "gemini:check",
               "task": f"T{number}", "title": "check layout", "model": "gemini-3-pro", "effort": "high", "since": self.now-30, "sign": None,
               "busy": True, "job": True, "review": False}
        ds = {"key": "hub-ds-check.service-1", "space": "maptest", "chat": None, "ai": "deepseek", "name": "deepseek:check",
              "task": "MAP-3", "title": "check layout", "model": "deepseek-reasoner", "effort": None, "since": self.now-30, "sign": None,
              "busy": True, "job": True, "review": False}

        with mock.patch.object(crew.workers, "current", return_value=(idle_lead, gem, ds)):
            by_space = {s["space"]: s for s in overview.summary(self.store, self.cfg, now=self.now)["spaces"]}
        self.assertEqual((by_space["host"]["crew"]["total"], by_space["host"]["crew"]["told"], by_space["host"]["crew"]["ais"]), (1, 0, {"gemini": 1}))
        self.assertEqual([r["key"] for r in by_space["host"]["crew"]["rows"]], ["hub-gemini-check.service-1"])
        self.assertEqual((by_space["maptest"]["crew"]["total"], by_space["maptest"]["crew"]["told"], by_space["maptest"]["crew"]["ais"]), (1, 0, {"deepseek": 1}))
        self.assertEqual([r["key"] for r in by_space["maptest"]["crew"]["rows"]], ["hub-ds-check.service-1"])

        # A genuinely busy host controller on its sole active task still appears alongside Gemini.
        busy_lead = {**idle_lead, "busy": True, "turn": self.now-100}
        self.store.cache_put("context/live/host", self.now-10, {"busy": True, "turned": self.now-100})
        with mock.patch.object(crew.workers, "current", return_value=(busy_lead, gem)):
            host_crew = next(s for s in overview.summary(self.store, self.cfg, now=self.now)["spaces"] if s["space"] == "host")["crew"]
        self.assertEqual((host_crew["total"], host_crew["ais"]), (2, {"gemini": 1, "claude": 1}))

        # With two active host tasks, only the one started in the current turn is attributed to the busy controller.
        with self.store.db(True) as db:
            second = db.execute("INSERT INTO todos(title,state,who,note,at,started,changed,actor) VALUES('Other','doing','','',?,?,?,'me')",
                                (self.now-50, self.now-50, self.now-50)).lastrowid
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'doing','','',?,'me')", (second, self.now-50))
        with mock.patch.object(crew.workers, "current", return_value=(busy_lead, gem)):
            host_crew = next(s for s in overview.summary(self.store, self.cfg, now=self.now)["spaces"] if s["space"] == "host")["crew"]
        self.assertEqual({(r["key"], r.get("task")) for r in host_crew["rows"]},
                         {("hub-gemini-check.service-1", f"T{number}"), ("board-host", f"T{second}")})

        # A project task with a fresh event from its own owner still reports that owner alongside DeepSeek.
        path = self.home/"maptest-proj"/extras.extra("maptest").board
        path.write_text(json.dumps({
            "tasks": [{"id": "MAP-3", "state": "active", "title": "Draw the map", "owner": "codex:maps", "updatedAt": self.now-100}],
            "events": [{"taskId": "MAP-3", "kind": "progress", "by": "codex:maps", "at": self.now-100}],
        }))
        overview.known.clear()
        with mock.patch.object(crew.workers, "current", return_value=(ds,)):
            map_crew = next(s for s in overview.summary(self.store, self.cfg, now=self.now)["spaces"] if s["space"] == "maptest")["crew"]
        self.assertEqual((map_crew["total"], map_crew["told"]), (1, 1))
        self.assertEqual({r["key"] for r in map_crew["rows"]}, {"hub-ds-check.service-1", "board-codex:maps"})

    def test_job_on_quiet_review_card_does_not_fabricate_worker(self):
        self.add_project("maptest", board={
            "tasks": [
                {"id": "MAP-3R", "state": "active", "title": "Review map", "owner": "codex:review", "updatedAt": self.now-900},
                {"id": "MAP-4R", "state": "active", "title": "Check map", "owner": "deepseek:check", "updatedAt": self.now-900},
            ],
            "events": [
                {"taskId": "MAP-3R", "kind": "start", "by": "codex:review", "at": self.now-900},
                {"taskId": "MAP-4R", "kind": "start", "by": "deepseek:check", "at": self.now-900},
            ],
        })
        ds1 = {"key": "hub-ds-check.service-1", "space": "maptest", "chat": None, "ai": "deepseek", "name": "deepseek:check",
               "task": "MAP-3R", "title": "check review", "model": "deepseek-reasoner", "effort": None, "since": self.now-30, "sign": None,
               "busy": True, "job": True, "review": False}
        ds2 = {"key": "hub-ds-other.service-1", "space": "maptest", "chat": None, "ai": "deepseek", "name": "deepseek:other",
               "task": "MAP-4R", "title": "check map", "model": "deepseek-reasoner", "effort": None, "since": self.now-20, "sign": None,
               "busy": True, "job": True, "review": False}
        with mock.patch.object(crew.workers, "current", return_value=(ds1, ds2)):
            map_crew = next(s for s in overview.summary(self.store, self.cfg, now=self.now)["spaces"] if s["space"] == "maptest")["crew"]
        self.assertEqual((map_crew["total"], map_crew["told"], map_crew["ais"]), (2, 0, {"deepseek": 2}))
        self.assertEqual({(r["key"], r.get("task"), r.get("review")) for r in map_crew["rows"]},
                         {("hub-ds-check.service-1", "MAP-3R", True), ("hub-ds-other.service-1", "MAP-4R", True)})

    def test_helpers_view_uses_index_and_avoids_excess_disk_io(self):
        self.add_project("maptest")
        with self.store.db() as db:
            for query, args in (
                ("SELECT * FROM helpers WHERE seat=? AND ended IS NULL ORDER BY started DESC, ident LIMIT ?", ("maptest", 40)),
                ("SELECT * FROM helpers WHERE seat=? AND ended>? ORDER BY ended DESC, ident LIMIT ?", ("maptest", self.now-helpers.DAY, 40)),
                ("SELECT count(*) FROM helpers WHERE seat=? AND ended IS NULL", ("maptest",)),
                ("SELECT count(*) FROM helpers WHERE seat=? AND ended>?", ("maptest", self.now-helpers.DAY)),
            ):
                plan = " ".join(r["detail"] for r in db.execute("EXPLAIN QUERY PLAN "+query, args))
                self.assertIn("helpers_seat_ended", plan, query)

        def put_files(ident, mtime):
            transcript = self.place/f"agent-{ident}.jsonl"
            transcript.touch()
            os.utime(transcript, (mtime, mtime))
            (self.place/f"agent-{ident}.meta.json").write_text(json.dumps({"model": "claude-opus-4-6", "effort": "high"}))

        with self.store.db(True) as db:
            for i in range(3):
                ident = f"run{i:02d}"
                db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('maptest',?,'g',?,?,NULL)",
                           (ident, f"Running {i}", self.now-10-i))
                put_files(ident, self.now-5)
            for i in range(60):
                ident = f"end{i:02d}"
                db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('maptest',?,'g',?,?,?)",
                           (ident, f"Ended {i}", self.now-500-i, self.now-100-i))
                put_files(ident, self.now-2000)
            for i in range(50):
                db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('maptest',?,'g',?,?,?)",
                           (f"old{i:02d}", f"Old {i}", self.now-2*helpers.DAY-i, self.now-helpers.DAY-10-i))
            for i in range(50):
                ident = f"hrun{i:02d}"
                db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host',?,'g',?,?,NULL)",
                           (ident, f"Host {i}", self.now-i))
                put_files(ident, self.now-5)
            for i in range(10):
                db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host',?,'g',?,?,?)",
                           (f"hend{i:02d}", f"Host end {i}", self.now-200-i, self.now-100-i))

        touched_ids, engine_ids = [], []
        real_touched, real_engine = helpers.touched, helpers.engine
        with mock.patch.object(helpers, "touched", side_effect=lambda p, i: touched_ids.append(i) or real_touched(p, i)), \
                mock.patch.object(helpers, "engine", side_effect=lambda p, i: engine_ids.append(i) or real_engine(p, i)):
            got = helpers.view(self.store, "maptest", self.now)
            self.assertEqual((got["running"], got["total"], len(got["rows"])), (3, 63, helpers.MANY))
            self.assertEqual(touched_ids, ["run00", "run01", "run02"])
            self.assertEqual(engine_ids, ["run00", "run01", "run02"])
            self.assertTrue(all(r["sign"] is None for r in got["rows"] if r["ended"] is not None))

            touched_ids.clear()
            engine_ids.clear()
            host = helpers.view(self.store, "host", self.now)
            self.assertEqual((host["running"], host["total"], len(host["rows"])), (50, 60, helpers.MANY))
            self.assertEqual((len(touched_ids), len(engine_ids)), (helpers.MANY, helpers.MANY))

            # search_helpers queries only running helpers and skips engine reads and ended helpers.
            with self.store.db(True) as db:
                db.execute("DELETE FROM helpers WHERE seat='host'")
                db.execute("UPDATE helpers SET ended=? WHERE seat='maptest' AND ident IN ('run01','run02')", (self.now-50,))
            os.utime(self.place/"agent-run00.jsonl", (self.now-load.SILENT-60, self.now-load.SILENT-60))
            touched_ids.clear()
            engine_ids.clear()
            watch = object.__new__(load.Watch)
            watch.store = self.store
            found = []
            watch.search_helpers(self.now, lambda *a: found.append(a))
            self.assertEqual(touched_ids, ["run00"])
            self.assertEqual(engine_ids, [])
            self.assertEqual([(f[0], f[1], f[3], f[6]) for f in found], [("stuck", "helper", "Running 0", "maptest")])


if __name__ == "__main__":
    unittest.main()
