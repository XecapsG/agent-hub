"""Offline counterexamples for the operator's check. No network or host data."""
from contextlib import closing, redirect_stdout
import io
import json
import shutil
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hub import crew, health, targets
from hub.store import Store
from tools import self_check as check


NOW = 1700000000
PRIVATE = "a private sentence"


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.blank = Store(base/"empty.sqlite").path

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home/"first"
        self.project.mkdir()
        shutil.copyfile(self.blank, self.home/"fixture.sqlite")
        self.store = Store(self.home/"fixture.sqlite")
        self.db = check.ReadOnly(self.store.path)
        self.a = check.Audit(NOW)
        self.card = {"crew": {"total": 0, "ais": {}, "rows": []}}
        self.seat = targets.Target("first", "controller", "First", "First", self.project)
        self.enterContext(targets.TARGETS.attached(self.store, self.home))

    def output(self, status=1):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(self.a.finish(), status, self.a.wrong+self.a.missed)
        self.assertNotIn(PRIVATE, out.getvalue())
        return out.getvalue()

    def threads(self):
        directory = self.home/".codex"
        directory.mkdir()
        with closing(sqlite3.connect(directory/"state_5.sqlite")) as conn, conn:
            conn.execute("CREATE TABLE threads(id,cwd,source,name,model,reasoning_effort,archived,updated_at,title)")
            conn.executemany("INSERT INTO threads VALUES(?,?,'vscode',?,'gpt-6','high',0,?,?)",
                             [(i, str(self.project/"inside"), PRIVATE if i%2 else None, NOW-2, PRIVATE) for i in range(7)])
        with closing(sqlite3.connect(directory/"thread_history_1.sqlite")) as conn, conn:
            conn.executescript("CREATE TABLE thread_turns(thread_id,rollout_ordinal,started_at,completed_at,duration_ms);"
                               "CREATE TABLE thread_items(thread_id,created_at_ms,item_type,item_json);")
            conn.executemany("INSERT INTO thread_turns VALUES(?,1,?,NULL,NULL)", [(i, NOW-5) for i in range(7)])
            conn.execute("INSERT INTO thread_turns VALUES(6,2,?,?,2000)", (NOW-5, NOW-3))
            conn.execute("INSERT INTO thread_items VALUES(0,?,'contextCompaction',?)", (NOW*1000, PRIVATE))
        return check.codex(self.home, {self.project: "first"}, NOW)

    def test_six_recent_turns_even_without_the_expected_name(self):
        threads = self.threads()
        self.assertEqual(sum(t["cuts"] for t in threads), 1)
        self.assertNotIn(PRIVATE, repr(threads))
        check.workers(self.a, "first", self.card, NOW-20, {}, threads, [], False)
        out = self.output()
        self.assertEqual(out.count("Codex turn"), 6)
        self.assertIn("20 s old", out)
        self.assertIn("0 s old", out)

    def test_exec_process_and_its_turn_count_once(self):
        p = dict(key="12-100", space="first", cwd=str(self.project), kind="exec", ai="codex",
                 inner=False, since=100, pid=12, unit="", model="gpt-6", effort="high")
        turn = dict(p, busy=True, direct=True, key="f"*24, sign=NOW)
        self.card["crew"].update(total=1, ais={"codex": 1}, rows=[p])
        check.workers(self.a, "first", self.card, NOW, {12: p}, [turn], [], False)
        self.output(0)

    def test_phone_gets_html_but_cannot_open_a_chat(self):
        page = SimpleNamespace(phone=lambda: (200, False), lane=lambda: (403, 0, False))
        check.phone(self.a, page)
        text = self.output()
        self.assertIn("403", text)
        self.assertIn("same origin", text)
        self.assertIn("1 checks could not run", text)

    def test_silent_lane_or_short_first_line(self):
        check.phone(self.a, SimpleNamespace(phone=lambda: (200, True), lane=lambda: (200, 2, False)))
        self.assertEqual(len(self.a.wrong), 2)

    def test_two_opus_rows_same_worker_and_no_model_or_effort(self):
        proc = self.home/"proc"
        directory = proc/"123"
        directory.mkdir(parents=True)
        (proc/"stat").write_text(f"btime {NOW-100}\n")
        (directory/"stat").write_text("123 (name) S 1 "+"0 "*17+"0")
        (directory/"comm").write_text("claude")
        (directory/"cwd").symlink_to(self.project, target_is_directory=True)
        (directory/"cgroup").write_text("0::/user.slice/job.service")
        (directory/"cmdline").write_bytes(b"claude\0--model\0claude-opus-5-6\0--effort=xhigh\0--\0"+PRIVATE.encode())
        procs = check.processes(self.a, proc, {self.project: "first"})
        self.assertNotIn(PRIVATE, repr(procs))
        row = {"key": procs[123]["key"], "ai": "claude"}
        self.card["crew"].update(total=2, ais={"claude": 2}, rows=[row, row])
        check.workers(self.a, "first", self.card, NOW, procs, [], [], False)
        text = self.output()
        for word in ("duplicate", "model", "xhigh", "Opus 5.6"):
            self.assertIn(word, text)
        self.a = check.Audit(NOW)
        procs[123].update(chat="first", busy=True)
        self.card["crew"].update(total=0, ais={}, rows=[], lead={"ai": "claude"})
        check.workers(self.a, "first", self.card, NOW, procs, [], [], True)
        self.assertIn("controller effort", self.output())

    def test_one_worker_with_two_tickets_is_not_a_duplicate(self):
        row = {"key": "help-1", "helper": True, "ai": "claude", "model": "opus", "effort": "high"}
        self.card["crew"].update(total=1, ais={"claude": 1}, rows=[dict(row, task=n) for n in ("A1", "A2")])
        check.workers(self.a, "first", self.card, NOW, {}, [], [], False)
        self.output(0)

    def test_task_left_in_progress_when_a_helper_ended(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','maps','',?,?, 'me')",
                       (PRIVATE, NOW-900, NOW-20))
        self.card["counts"] = {"working": 1}
        listed = {"at": NOW, "tasks": [{"id": "T1", "group": "working", "at": NOW-20}]}
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [])
        self.assertIn("no live match", self.output())

    def test_silent_chat_does_not_need_message_bodies(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('first','owner',?,?,1)", (PRIVATE, NOW-601))
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.rows("SELECT text FROM seat_messages")
        pet = {"at": NOW, "targets": [{"id": "first", "state": "idle"}]}
        check.chats(self.a, pet, None, self.db, {"first": self.seat}, {}, {}, lambda s: s)
        self.assertIn("undelivered", self.output())

    def test_usage_and_quota_clocks_include_future_and_expired_readings(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO cache VALUES('usage',?,'{}')", (NOW,))
        pay = {"at": NOW, "sources": {"codex": {"at": NOW-900}},
               "limits": {"codex": {"at": NOW+31, "windows": [{"used": 20, "reset": NOW+800, "until": NOW+800}]}}}
        check.usage(self.a, self.db, pay, {}, ["claude", "gemini"])
        out = self.output()
        for word in ("900 s old", "31 s ahead", "window 1 fresh", "missing"):
            self.assertIn(word, out)

    def test_compactions_disagree_with_the_history(self):
        thread = next(t for t in self.threads() if t["cuts"])
        data = {"at": NOW, "sessions": [{"id": thread["key"], "state": "busy", "level": "fine", "sign": NOW,
                                         "provider": "codex", "compactions": 0, "since": None, "worked": 5}]}
        check.sessions(self.a, data, self.db, [thread], {})
        self.assertIn("compactions shows 0", self.output())

    def test_waiting_count_excludes_snoozed(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO asks(seat,at,question,options,recommend,why,meanwhile,waits,costs,tasks,runs,actor) "
                       "VALUES('first',?,?,'[]','','','','','','[]','[]','me')", (NOW-8, PRIVATE))
            db.execute("INSERT INTO asks(seat,at,question,options,tasks,actor) VALUES('first',?,'','[]','[]','me')", (NOW-7,))
            db.execute("INSERT INTO ask_later VALUES('2','first',?)", (NOW-1,))
        check.questions(self.a, self.db, {"first": self.seat}, {"asked": [], "boards": [], "unread": []},
                        {"first": {"questions": 0}}, None)
        self.assertIn("waiting", self.output())
        self.assertEqual(self.output().count(" waiting shows"), 1)

    def test_memory_disk_gpu_and_missing_service(self):
        (self.home/"meminfo").write_text("MemTotal: 20 kB\nMemAvailable: 5 kB\n")
        dash = {"at": NOW, "hardware": {"at": NOW, "gpus": [], "mem": {}},
                "storage": {"disks": []}, "user_units_ok": True, "services": []}
        check.hardware(self.a, {"disks": ["/"]}, dash, None, self.home, lambda args: "512,4",
                       lambda p: SimpleNamespace(f_frsize=10, f_blocks=4, f_bfree=2, f_bavail=2))
        check.services(self.a, "user", ({"job.service": ("active", "running")}, {"job.service"}), dash)
        out = self.output()
        for word in ("Disk", "Memory", "Graphics cards", "job.service"):
            self.assertIn(word, out)

    def test_wrong_fields_slow_answer_and_denial(self):
        with patch.object(check.time, "monotonic", side_effect=[0, 4]):
            check.probe(self.a, lambda key: (200, {"at": NOW, "targets": [{"id": "first"}]}), "pet")
        self.a.try_read("disk", lambda: (_ for _ in ()).throw(PermissionError(PRIVATE)))
        out = self.output()
        self.assertIn("response seconds", out)
        self.assertIn("state", out)
        self.assertIn("access was refused", out)

    def test_response_filter_drops_strings_before_json_decoding(self):
        raw = json.dumps({"question": PRIVATE, "words": PRIVATE, "nested": [{"text": PRIVATE+'\n"'}],
                          "list": [PRIVATE], "chat": "first", "time": 5, "key": "1-2"}).encode()
        with patch.object(check.json, "loads", wraps=json.loads) as loads:
            data = check.numbers(raw)
            self.assertNotIn(PRIVATE.encode(), loads.call_args.args[0])
        self.assertEqual((data["chat"], data["time"], data["key"]), ("first", 5, "1-2"))

    def test_store_cannot_write_or_create_a_file(self):
        with self.assertRaises(PermissionError):
            with self.db.db(True):
                self.fail()
        with self.assertRaises(sqlite3.Error):
            self.db.rows("DELETE FROM cache")
        missing = self.home/"absent"
        with self.assertRaises(sqlite3.Error):
            check.ReadOnly(missing).rows("SELECT 1")
        self.assertFalse(missing.exists())

    def test_read_only_handlers_and_real_results(self):
        from hub import config, server
        cfg = dict(config.DEFAULTS, project_root=str(self.home), owners=["me"])
        page = check.Page(self.db, cfg)
        with patch.object(targets.TARGETS, "table", return_value={"host": targets.BUILT_IN["host"]}), \
                patch.object(crew.workers, "current", return_value=[]), \
                patch("hub.usage.balance", return_value=None), patch("hub.server.references", return_value=[]):
            for route in ("asks", "overview", "overview/host", "rules", "contexts", "reports", "collaboration",
                          "usage", "look", "client", "files", "ultra/host/dashboard"):
                with self.subTest(route=route):
                    if route in ("asks", "ultra/host/dashboard", "collaboration"):
                        code, row = page.get(route)
                        self.assertEqual(code, 200)
                    else:
                        row = server.api(self.store, cfg, "me", "GET", "/api/"+route, {})
                    if route.startswith("ultra/"):
                        self.assertIn("asks", row)
                        continue  # No hardware sampler in this fixture.
                    self.assertTrue(check.contract(self.a, route, check.numbers(json.dumps(row).encode())))
            check.contract(self.a, "health/sessions", health.sessions(self.store, NOW))
        self.output(0)

    def test_one_failed_source_does_not_stop_the_other_checks(self):
        from hub import config
        cfg = dict(config.DEFAULTS, project_root=str(self.home))
        proc = self.home/"proc"
        proc.mkdir()
        (proc/"stat").write_text("btime 100\n")
        (proc/"meminfo").write_text("MemTotal: 20 kB\nMemAvailable: 2 kB\n")
        (self.home/".claude/sessions").mkdir(parents=True)
        self.threads()
        pin = self.home/"pin"
        pin.write_text("demo")
        requested = []

        def get(name):
            requested.append(name)
            return 503, None

        page = SimpleNamespace(get=get, phone=lambda: (200, True), lane=lambda: (200, 2048, True))
        with patch.object(targets.TARGETS, "table", return_value={"first": self.seat}), \
                patch("controller.seat.pin", return_value=pin), patch.object(check, "units", return_value=({}, set())):
            check.check(self.a, cfg, self.db, page, self.home, proc)
        self.assertEqual(set(requested), {*check.FIELDS, "overview/first"})
        self.assertEqual(len(requested), 19)
        self.assertEqual(len(self.a.wrong), 19)
        self.assertIn("503", self.output())

    def test_new_worker_unit_and_an_unreadable_service(self):
        def run(args):
            self.assertNotIn("ExecStart", " ".join(args))
            if "list-unit-files" in args:
                return "main.service enabled\n"
            return "Id=main.service\nActiveState=active\nSubState=running\n\nId=run-A1.service\nActiveState=active\nSubState=running"
        states, wanted = check.units("user", [], run)
        self.assertEqual(wanted, {"main.service"})
        jobs = list(check.jobs(states, [("first", "run-", "A[0-9]+", None, "")]))
        check.workers(self.a, "first", self.card, NOW, {}, [], jobs, False)
        self.assertIn("run-A1.service", self.output())

    def test_service_short_names_and_enabled_instances(self):
        def run(args):
            self.assertIn("demo.service", args)
            return "Id=demo.service\nActiveState=active\nSubState=running"
        state = check.units("system", ["demo"], run)
        dash = {"services": [dict(unit="demo", scope="system", state="active", substate="running", at=NOW)], "at": NOW, "user_units_ok": True}
        check.services(self.a, "system", state, dash)
        self.output(0)
        check.services(self.a, "user", ({"seat@a.service": ("active", "running")}, {"seat@a.service"}), dash)
        self.assertIn("seat@a.service", self.output())

    def test_old_page_revision_and_fields(self):
        rows = [{"name": "first", "last": {"id": "9426863"}}]
        check.versions(self.a, {"rows": rows}, {"code": "abcde1234"}, self.project, lambda args: "f"*40)
        data = {k: [] for k in check.FIELDS["usage"].split() if k != "modelMinutes"}
        data["limits"] = {}
        self.assertTrue(check.contract(self.a, "usage", data))
        self.assertIn("9426863", self.output(0))
        self.a.legacy = False
        self.assertFalse(check.contract(self.a, "usage", data))

    def test_chat_before_the_stop_action(self):
        path = self.home/"old.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("CREATE TABLE seat_messages(id,seat,role,at,final,delivered,text);"
                             "CREATE TABLE bridges(id,state,sign,closed); CREATE TABLE cache(name,at);")
            db.execute("INSERT INTO seat_messages VALUES(1,'first','owner',?,1,NULL,?)", (NOW-741, PRIVATE))
            db.execute("INSERT INTO cache VALUES('context/live/first',?)", (NOW,))
        pet = {"at": NOW, "targets": [{"id": "first", "state": "idle"}]}
        check.chats(self.a, pet, None, check.ReadOnly(path), {"first": self.seat}, None, None, lambda s: s)
        self.assertFalse(self.a.missed)
        self.assertIn("unanswered turn", self.output())

    def test_quiet_and_waiting_are_not_claims_of_live_work(self):
        with self.store.db(True) as db:
            for _ in range(2):
                db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','maps','',?,?, 'me')",
                           (PRIVATE, NOW-900, NOW-800))
        self.card["counts"] = {"working": 0}
        listed = {"at": NOW, "tasks": [dict(id="T1", group="quiet", at=NOW-800), dict(id="T2", group="yours", at=NOW)]}
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [])
        self.assertEqual(len(self.output(0).splitlines()), 1)
        self.a.tasks = True
        self.assertIn("quiet on the page", self.output(0))

    def test_one_unit_one_open_turn_and_a_suffix(self):
        threads = self.threads()
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET name='First · codex:lane · T12AB' WHERE id=0")
        job = dict(space="first", unit="run-T12AB.service", task="T12AB", ai=None)
        check.links(self.home, {"first": self.seat}, [job], threads)
        row = next(t for t in threads if t["key"] == job["thread"])
        self.card["crew"].update(total=1, ais={"codex": 1}, rows=[dict(row, task="T12")])
        check.workers(self.a, "first", self.card, NOW, {}, [row], [job], False)
        self.assertEqual(check.ticket("T12AB", {"T12"}), "T12")
        self.assertEqual(check.ticket("T12AB", {"T12", "T12AB"}), "T12AB")
        self.output(0)

    def test_job_with_no_recent_board_event(self):
        p = dict(key="12-100", space="first", kind="--print", ai="gemini", inner=False, since=100, pid=12,
                 unit="", model="gemini-pro", effort="high", sign=NOW-3000)
        self.card["crew"].update(total=1, ais={"gemini": 1}, rows=[p])
        check.workers(self.a, "first", self.card, NOW, {12: p}, [], [], False)
        self.output(0)

    def test_two_second_cross_check(self):
        before = {"sessions": [dict(id="a", provider="claude", state="busy")]}
        after = {"sessions": [dict(id="a", provider="claude", state="idle")]}
        live = {"a": {"busy": False}}
        with patch.object(check.time, "sleep") as wait, patch.object(check, "probe", return_value=after):
            result = check.confirm(self.a, SimpleNamespace(get=None), before, live, lambda: live)
        wait.assert_called_once_with(2)
        self.assertEqual(result, (after, live))

    def test_job_name_can_differ_from_its_ticket(self):
        notes = self.project/"jobs"/"maps"
        notes.mkdir(parents=True)
        (notes/"ABOUT").write_text("A3 | "+PRIVATE)
        job = dict(unit="run-maps.service", ai="gemini", task=None, space="first")
        check.job_tickets(self.a, [job], [("first", [("run-", "[a-z]+", "gemini", "jobs")])], {"first": self.seat})
        self.assertEqual(job["task"], "A3")
        self.assertNotIn(PRIVATE, repr(job))

    def test_collaboration_cannot_pin_a_new_review(self):
        key = "frozen/first/test"
        self.assertEqual(self.db.pin_versions("first", [(key, "one"), (key, "two")]), {key: "one"})
        self.assertFalse(self.db.rows("SELECT name FROM cache WHERE name LIKE 'frozen/%'"))
        page = check.Page(self.db, {"owners": ["me"]})
        with patch("hub.server.api", return_value={"spaces": {}}) as get:
            self.assertEqual(page.get("collaboration"), (200, {"spaces": {}}))
            self.assertIs(get.call_args.args[0], self.db)

    def test_offline_bridge_and_a_moving_heartbeat(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,sign,opened,changed,actor) VALUES"
                       "('paint','first','','','codex','offline',NULL,1,1,'me')")
            db.execute("INSERT INTO cache VALUES('context/live/first',?,'{}')", (NOW+2,))
        pet = {"at": NOW, "targets": [{"id": "paint", "state": "offline"}, {"id": "first", "state": "idle"}]}
        context = {"live": {"first": {"at": NOW-1, "fresh": True}}}
        with patch.object(check.time, "time", return_value=NOW+3):
            check.chats(self.a, pet, context, self.db, {"first": self.seat, "paint": SimpleNamespace(ai="codex")}, None, None, lambda s: s)
        self.assertEqual(len(self.output(0).splitlines()), 1)
        pet["targets"][0]["state"] = "idle"
        check.chats(self.a, pet, context, self.db, {"paint": SimpleNamespace(ai="codex")}, None, None, lambda s: s)
        self.assertIn("offline", self.output())

    def test_chat_bridge_and_its_service_are_checked_separately(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,sign,opened,changed,actor) VALUES"
                       "('paint','first','','','codex','idle',?,1,1,'me')", (NOW-1,))
        seat = targets.Target("paint", "agent", "Paint", "Paint", self.home/"Map_Room", "first", ai="codex")
        service = "maproom-paint-session.service"
        pet = {"at": NOW, "targets": [{"id": "paint", "state": "idle"}]}
        check.chats(self.a, pet, None, self.db, {"paint": seat}, {}, {service: ("inactive", "dead")}, None)
        self.assertIn(service, self.output())
        self.a = check.Audit(NOW)
        pet["targets"][0]["state"] = "offline"
        with self.store.db(True) as db:
            db.execute("UPDATE bridges SET state='offline' WHERE id='paint'")
        check.chats(self.a, pet, None, self.db, {"paint": seat}, {}, {service: ("active", "running")}, None)
        self.assertIn("running", self.output())
        self.assertFalse(self.a.wrong)  # A live service is not proof the chat is connected.

    def test_disclosed_omissions_and_stale_helpers(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('first',?,'a','',1)", [("one",), ("two",)])
        row = {"ended": None, "sign": NOW-700}
        crew = {"omitted": 1, "rows": [{"helper": True, "unknown": True, "sign": row["sign"]}]}
        page = {"at": NOW, "spaces": [{"space": "first", "crew": crew}], "helpers": {"first": {"running": 2, "rows": [row]}}}
        check.helpers(self.a, self.db, {"first": self.seat}, page)
        self.output(0)
        crew["omitted"] = 0
        check.helpers(self.a, self.db, {"first": self.seat}, page)
        self.assertIn("omitted", self.output())

    def test_known_unassigned_turns_do_not_hide_a_missing_worker(self):
        threads = self.threads()
        self.card["crew"]["other"] = 6
        check.workers(self.a, "first", self.card, NOW, {}, threads, [], False)
        self.output(0)
        self.card["crew"]["other"] = 5
        check.workers(self.a, "first", self.card, NOW, {}, threads, [], False)
        self.assertIn("unmatched", self.output())

    def test_claude_process_renamed_by_its_launcher(self):
        folder = self.home/".claude/sessions"
        folder.mkdir(parents=True)
        proc = self.home/"proc"
        (proc/"41").mkdir(parents=True)
        (proc/"41/stat").write_text("41 (new name) S 1 "+"0 "*17+"23")
        (folder/"41.json").write_text(json.dumps(dict(pid=41, procStart="23", sessionId="0"*36, cwd=str(self.project), status="idle")))
        self.assertEqual(len(check.claude(self.a, self.home, {}, {}, proc, {self.project: "first"})), 1)
        # A word that nobody knows yet is no work, and no broken file either.
        for word, busy in (("busy", True), ("shell", False)):
            (folder/"41.json").write_text(json.dumps(dict(pid=41, procStart="23", sessionId="0"*36, cwd=str(self.project), status=word)))
            self.assertEqual([r["busy"] for r in check.claude(self.a, self.home, {}, {}, proc, {self.project: "first"}).values()], [busy])
        (proc/"41/stat").write_text("41 (new name) S 1 "+"0 "*17+"24")
        self.assertFalse(check.claude(self.a, self.home, {}, {}, proc, {self.project: "first"}))

    def test_utc_and_age_without_unix_times(self):
        self.a.compare("Context time", NOW-20, NOW, NOW-20, NOW)
        text = self.output()
        self.assertIn("22:13:00 UTC", text)
        self.assertIn("20 s old", text)
        self.assertNotIn(str(NOW), text)

    def test_legacy_uses_collector_clock_for_the_claude_quota(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO cache VALUES(?,?,'{}')", [("usage", NOW-70), ("usage/claude", NOW-101)])
        pay = {"at": NOW-70, "sources": {"claude": {"at": NOW-80}},
               "limits": {"claude": {"at": NOW-70, "windows": [{"used": 20, "reset": NOW+800, "until": NOW+800}]}}}
        bar = {"claude": {"at": NOW-101, "left": 80, "reset": NOW+800, "old": False}}
        self.a.legacy = True
        check.usage(self.a, self.db, pay, bar, ["codex", "gemini"])
        self.assertEqual(len(self.a.wrong), 1)
        self.assertIn("quota time", self.output())

    def test_server_reports_the_commit_loaded_at_startup(self):
        from hub import dashboard
        proof = SimpleNamespace(commit="a"*40, step=lambda: None)
        with patch("hub.versions.Proof", return_value=proof), patch("hub.dashboard.threading.Thread"), \
                patch("hub.usage.balance", return_value=None):
            dashboard.Sampler(self.store, {}).start()
            proof.commit = None
            self.assertEqual(dashboard.web_dashboard(self.store, {"thresholds": {"activity_seconds": 600}}, "me").get("revision"), "a"*40)
