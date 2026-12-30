"""Offline counterexamples for the operator's check. No network or host data."""
from contextlib import closing, contextmanager, redirect_stdout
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
    def test_large_node_process(self):
        proc = self.home/"proc"
        proc.mkdir()
        (proc/"stat").write_text("btime 100\n")
        for pid, name, gib in ((1, "node", 34), (2, "node", 64), (3, "node", 71),
                               (4, "node", 100), (5, "other", 100)):
            entry = proc/str(pid)
            entry.mkdir()
            (entry/"comm").write_text(name+"\n")
            pages = gib*2**30//check.machine.PAGE
            (entry/"stat").write_text(f"{pid} ({PRIVATE}) S 1 "+"0 "*19+str(pages))
        self.assertEqual(check.processes(self.a, proc, {}), {})
        self.assertEqual(len(self.a.wrong), 2)
        self.assertIn("71 GiB", self.output())
        self.assertIn("100 GiB", self.output())
        self.assertFalse(self.a.missed)

    def test_voice_majority(self):
        def sample(bad, good, reason):
            lines = ["voice "+json.dumps(dict(outcome="stopped", reason=reason, device=PRIVATE))]*bad
            lines += ['voice {"outcome":"text"}']*good
            check.voice(self.a, lambda args: "\n".join(lines))
        sample(5, 5, 1)
        sample(2, 0, 1)
        sample(10, 0, 6)
        self.assertFalse(self.a.wrong)
        sample(6, 4, 1)
        self.assertIn("6 of 10", self.output())
        self.assertIn("6 empty", self.output())

    def test_partial_poll_keeps_the_old_week_clock(self):
        self.store.cache_put("usage", NOW, {})
        week = dict(label="7 days", used=100, reset=NOW+86400, observedAt=NOW-2000, until=NOW-200)
        account = dict(at=NOW, windows=[week])
        data = dict(at=NOW, now=NOW, sources={}, limits={"codex": account})
        top = dict(at=NOW-2000, reset=week["reset"], old=True, left=0)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertFalse(self.a.wrong, self.a.wrong)

    def test_first_fraction_after_reset_is_not_a_full_allowance(self):
        self.store.cache_put("usage", NOW, {})
        week = dict(label="7 days", used=0.01, reset=NOW+86400, until=NOW+1800)
        data = dict(at=NOW, now=NOW, sources={}, limits={"codex": dict(at=NOW, windows=[week])})
        top = dict(at=NOW, reset=week["reset"], old=False, left=99.99)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertFalse(self.a.wrong, self.a.wrong)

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

    def test_replayed_cut_and_running_duration(self):
        self.threads()
        with closing(sqlite3.connect(self.home/".codex/thread_history_1.sqlite")) as conn, conn:
            conn.execute("INSERT INTO thread_items VALUES(0,?,'contextCompaction',?)", (NOW*1000, PRIVATE))
            conn.execute("UPDATE thread_turns SET duration_ms=4000 WHERE thread_id=0")
        threads = check.codex(self.home, {self.project: "first"}, NOW)
        self.assertEqual((sum(t["cuts"] for t in threads), sum(t["worked"] for t in threads)), (1, 2))

    def test_six_recent_turns_even_without_the_expected_name(self):
        threads = self.threads()
        self.assertEqual(sum(t["cuts"] for t in threads), 1)
        self.assertNotIn(PRIVATE, repr(threads))
        check.workers(self.a, "first", self.card, NOW-20, {}, threads, [], False)
        out = self.output()
        self.assertEqual(out.count("Codex turn"), 6)
        self.assertIn("20 s old", out)
        self.assertIn("0 s old", out)

    def test_only_current_codex_controller_is_excluded_from_workers(self):
        self.threads()
        with self.store.db(True) as db:
            db.executemany("INSERT INTO shifts(seat,holder,state,why,at,actor,thread) VALUES(?,'codex','on','',?,'me',?)",
                           [("first", NOW-10, "1"), ("first", NOW-5, "0"), ("second", NOW-5, "2")])
        turns = check.codex(self.home, {self.project: "first"}, NOW, check.duty(self.db))
        leader, = [t for t in turns if t.get("controller")]
        self.assertTrue(leader["cuts"])
        workers = [t for t in turns if t["busy"] and not t.get("controller")]
        self.assertEqual(len(workers), 5)
        crew = self.card["crew"]
        crew.update(lead=dict(ai="codex", model="gpt-6", effort="high"), rows=workers[:1],
                    total=1, ais={"codex": 1}, other=4)
        check.workers(self.a, "first", self.card, NOW, {}, turns, [], True, True)
        self.output(0)
        crew.update(rows=[leader], other=5)
        check.workers(self.a, "first", self.card, NOW, {}, turns, [], True, True)
        self.assertIn("controller also listed as worker", self.output())
        self.a = check.Audit(NOW)
        crew.update(rows=workers[:1], other=4, lead=None)
        check.workers(self.a, "first", self.card, NOW, {}, turns, [], True, True)
        self.assertIn("controller visible", self.output())

    def test_hidden_codex_helper_is_one_worker_even_with_simultaneous_starts(self):
        turns = sorted((t for t in self.threads() if t["busy"]), key=lambda t: t["key"])[:3]
        first, second, unrelated = turns
        with self.store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started) VALUES(?,?,'codex',?,?)",
                           [(seat, t["key"], PRIVATE, NOW-15) for seat, t in
                            (("first", first), ("first", second), ("other", unrelated))])
        check.link_helpers(self.db, {"first": self.seat, "other": SimpleNamespace(parent=None)}, turns)
        self.assertNotIn("helper_key", unrelated)
        self.assertNotIn(PRIVATE, repr(turns))
        hidden = dict(key=f"help-first-{float(NOW-15)}-2", ai="codex", model="gpt-6", effort="high", helper=True)
        visible = dict(hidden, key=first["key"])
        crew = self.card["crew"]
        crew.update(rows=[visible, hidden], total=2, ais={"codex": 2}, other=1)
        check.workers(self.a, "first", self.card, NOW, {}, turns, [], False)
        self.output(0)
        crew.update(rows=[visible, hidden, dict(hidden, key=second["key"])], total=3, ais={"codex": 3})
        check.workers(self.a, "first", self.card, NOW, {}, turns, [], False)
        self.assertIn("duplicate helper", self.output())

    def test_inactive_worker_counts_distinguish_idle_unknown_and_board_only(self):
        crew = self.card["crew"]
        crew.update(idle=1, unknown=1, told=1, rows=[dict(key="agent", idle=True), dict(key="helper", unknown=True),
                    dict(key="board-owner", task="T1", told=True), dict(key="board-owner", task="T2", told=True)])
        check.workers(self.a, "first", self.card, NOW, {}, [], [], False)
        self.output(0)
        crew.update(idle=0, unknown=2, told=2)
        check.workers(self.a, "first", self.card, NOW, {}, [], [], False)
        self.assertEqual(len(self.a.wrong), 3)
        crew["rows"][0]["unknown"] = True
        check.workers(self.a, "first", self.card, NOW, {}, [], [], False)
        self.assertIn("conflicting", self.output())

    def test_controller_task_requires_its_own_fresh_turn(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','host','',?,?, 'me')",
                       (PRIVATE, NOW-900, NOW-800))
        self.card["counts"] = {"working": 1}
        self.card["crew"]["rows"] = [dict(key="board-host", task="T1", ai="codex")]
        listed = dict(at=NOW, tasks=[dict(id="T1", group="working", at=NOW-800, open="seat")])
        turn = dict(key="a"*24, space="host", busy=True, controller=True, sign=NOW-3)
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [turn])
        self.output(0)
        for changed in (dict(busy=False), dict(controller=False), dict(space="second"), dict(sign=NOW-600)):
            with self.subTest(changed=changed):
                self.a = check.Audit(NOW)
                check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [dict(turn, **changed)])
                self.assertIn("no live match", self.output())

    def test_review_only_service_cannot_confirm_work_on_parent(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','maps','',?,?, 'me')",
                       (PRIVATE, NOW-900, NOW-800))
        self.card["counts"] = {"working": 1}
        listed = dict(at=NOW, tasks=[dict(id="T1", group="working", at=NOW-800, open="service")])
        check.tasks(self.a, self.db, "host", self.card, listed, [dict(space="host", task="T1A", ai=None)], {}, [])
        self.output(0)
        check.tasks(self.a, self.db, "host", self.card, listed, [dict(space="host", task="T1R", ai=None)], {}, [])
        self.assertIn("no live match", self.output())

    def test_exec_process_and_its_turn_count_once(self):
        p = dict(key="12-100", space="first", cwd=str(self.project), kind="exec", ai="codex",
                 inner=False, since=100, pid=12, unit="", model="gpt-6", effort="high")
        turn = dict(p, busy=True, direct=True, key="f"*24, sign=NOW)
        self.card["crew"].update(total=1, ais={"codex": 1}, rows=[p])
        check.workers(self.a, "first", self.card, NOW, {12: p}, [turn], [], False)
        self.output(0)

    def test_queue_fits_the_sixty_request_trial(self):
        from controller.door import LocalServer
        from hub.server import UnixServer
        for server in (UnixServer, LocalServer):
            self.assertGreaterEqual(server.request_queue_size, 60, server.__name__)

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

    def test_task_helper_must_be_live_on_its_seat_at_card_time(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','maps','',?,?, 'me')",
                       (PRIVATE, NOW-900, NOW-20))
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host','one','a','',?,?)",
                       (NOW-100, NOW-1))
        self.card["counts"] = {"working": 1}
        row = dict(task="T1", helper=True, seat="host", since=NOW-100)
        self.card["crew"]["rows"] = [row]
        listed = dict(at=NOW, tasks=[dict(id="T1", group="working", at=NOW-20)])
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [], NOW-2)
        self.output(0)
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('first','two','a','',?)", (NOW-100,))
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [], NOW)
        self.assertIn("no live match", self.output())

    def test_sign_expires_after_the_page_was_read(self):
        row = dict(key="help-0", ai="claude", model="opus", effort="high", helper=True, since=NOW-700, sign=NOW-601)
        self.card["crew"].update(total=1, rows=[row], ais={"claude": 1})
        check.workers(self.a, "first", self.card, NOW-2, {}, [], [], False)
        self.output(0)
        check.workers(self.a, "first", self.card, NOW, {}, [], [], False)
        self.assertIn("stale", self.output())

    def test_task_left_in_progress_when_a_helper_ended(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','maps','',?,?, 'me')",
                       (PRIVATE, NOW-900, NOW-20))
        self.card["counts"] = {"working": 1}
        listed = {"at": NOW, "tasks": [{"id": "T1", "group": "working", "at": NOW-20}]}
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [])
        self.assertIn("no live match", self.output())

    def test_a_worker_does_a_task_of_the_controller_itself(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES(?,'doing','host','',?,?, 'me')", (PRIVATE, NOW-900, NOW-20))
        self.card["counts"] = {"working": 1}
        listed = {"at": NOW, "tasks": [{"id": "T1", "group": "working", "at": NOW-20}]}
        turns = [{"key": "worker-1", "busy": True, "sign": NOW-5}]
        for rows, clean in (([{"key": "worker-1", "task": "T1"}], True), ([], False)):
            with self.subTest(clean=clean):
                self.a = check.Audit(NOW)
                self.card["crew"]["rows"] = rows
                check.tasks(self.a, self.db, "host", self.card, listed, [], {}, turns)
                self.assertEqual("no live match" not in self.output(not clean), clean)

    def test_shift_thread_replaces_claude_pin_until_handback(self):
        self.threads()
        self.store.cache_put("context/live/first", NOW, {})
        pet = dict(at=NOW, targets=[dict(id="first", state="idle")])
        with self.store.db(True) as db:
            db.execute("INSERT INTO shifts(seat,holder,state,why,at,actor,thread) VALUES('first','codex','on','',?,'me','6')", (NOW-100,))
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET id='6' WHERE id=6")
        def audit(handback=False):
            from hub import config
            def probe(a, get, name):
                if handback and name == "pet":
                    with self.store.db(True) as db:
                        db.execute("INSERT INTO shifts(seat,holder,state,why,at,actor) VALUES('first','claude','on','',?,'me')", (NOW,))
                return pages.get(name)

            a = check.Audit(NOW)
            pages = {"pet": pet, "overview": dict(at=NOW, agents=0, helpers={}, spaces=[dict(self.card, space="first")])}
            page = SimpleNamespace(get=lambda name: None)
            with patch.object(targets.TARGETS, "table", return_value={"first": self.seat}), \
                    patch("controller.seat.pin", return_value=self.home/"absent"), \
                    patch.object(check, "probe", side_effect=probe), \
                    patch.object(check, "units", return_value=({}, set())), patch.object(check, "voice"), \
                    patch.object(check, "phone"), patch.object(check.time, "sleep"), patch.object(check, "processes", return_value={}), \
                    patch.object(check, "claude", return_value={}), patch.object(check, "codex", return_value=[]):
                check.check(a, dict(config.DEFAULTS, project_root=str(self.home)), self.db, page, self.home, self.home/"proc")
            return [s for s in a.wrong+a.missed if "first" in s or "chat state" in s]
        self.assertEqual(audit(), [])
        self.card["crew"]["lead"] = {"ai": "claude"}
        self.assertIn("controller", " ".join(audit()))
        del self.card["crew"]["lead"]
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET archived=1 WHERE id='6'")
        self.assertIn("Codex shift thread", " ".join(audit()))
        notices = " ".join(audit(handback=True))
        self.assertIn("pinned session", notices)
        self.assertNotIn("Codex shift thread", notices)

    def test_controller_note_is_a_board_sign_only(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES('','doing','host','',?,?, 'me')",
                       (NOW-900, NOW-20))
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(1,'','',?,?, 'me')", (PRIVATE, NOW-20))
        self.card["counts"] = {"working": 1}
        self.card["crew"]["rows"] = [dict(key="board-host", task="T1")]
        task = dict(id="T1", group="working", at=NOW-20)
        listed = dict(at=NOW, tasks=[task])
        check.tasks(self.a, self.db, "host", self.card, listed, [], {}, [])
        self.output(0)
        self.a = check.Audit(NOW+600)
        listed["at"] += 600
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
            with patch.object(check, "voice") as reports:
                check.check(self.a, cfg, self.db, page, self.home, proc)
                reports.assert_called_once_with(self.a)
        self.assertEqual(set(requested), {*check.FIELDS, "overview/first"})
        self.assertEqual(len(requested), 19)
        self.assertEqual(len(self.a.wrong), 19)
        self.assertIn("503", self.output())

    def test_the_second_look_reads_everything_again(self):
        """It comes last, after the health of the sessions was compared."""
        from hub import config
        cfg = dict(config.DEFAULTS, project_root=str(self.home))
        pages = {"overview": {"at": NOW, "agents": 0, "spaces": []}, "health/sessions": {"at": NOW, "sessions": []}}
        page = SimpleNamespace(get=lambda name: (200, pages.get(name)), phone=lambda: (200, True), lane=lambda: (200, 2048, True))
        with patch.object(targets.TARGETS, "table", return_value={}), patch.object(check, "units", return_value=({}, set())), \
                patch.object(check, "probe", side_effect=lambda a, get, name: pages.get(name)), patch.object(check, "voice"), \
                patch.object(check, "processes", return_value={}), patch.object(check, "claude", return_value={}) as claude, \
                patch.object(check, "codex", return_value=({}, {})), patch.object(check, "stable", return_value={("workers", 1, 2): NOW}), \
                patch.object(check.time, "sleep"):
            check.check(self.a, cfg, self.db, page, self.home, self.home/"proc")
        self.assertNotIn("worker confirmation", self.output())
        self.assertEqual(claude.call_count, 2)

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
        restarted = dict(space="first", unit="run-T12AB.service", task="T12AB", ai=None, changed=NOW-1)
        check.links(self.home, {"first": self.seat}, [restarted], [dict(row, since=NOW-2700, sign=NOW-2460)])
        self.assertNotIn("thread", restarted)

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

    def test_open_turn_stops_at_last_sign(self):
        t = dict(key="c"*24, busy=True, since=NOW-4343, worked=0, cuts=0, space="first")
        row = dict(id=t["key"], provider="codex", since=None, level="fine", compactions=0)
        for age in (2445, 601, 600, -30, -31, None):
            live = age is not None and -30 <= age <= 600
            sign = None if age is None else NOW-age
            row.update(state="busy" if live else None, sign=sign, worked=4343 if live else 4343-(age or 0))
            for delta in (0, 100):
                audit = check.Audit(NOW)
                check.sessions(audit, dict(at=NOW, sessions=[dict(row, worked=row["worked"]+delta)]),
                               self.db, [dict(t, sign=sign)], {})
                self.assertEqual(len(audit.wrong), int(bool(delta and sign)), audit.wrong)
                self.assertEqual(bool(audit.missed), sign is None)

    def test_review_with_and_without_board_title(self):
        threads = self.threads()
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET name='First · codex:review · T400' WHERE id=0")
        turn = next(t for t in threads if t["cuts"])
        worker = dict(turn, chat=None, task="T400", thread=True, name="codex:review")
        job = dict(space="first", unit="review-T400.service", task="T400R", ai=None)
        check.links(self.home, {"first": self.seat}, [job], threads)
        for board in ([dict(id="T400", title="Task", owner="other")], []):
            joined = crew.join("first", [worker], board, [], [], NOW)
            card = check.numbers(json.dumps(dict(crew=joined)).encode())
            check.workers(self.a, "first", card, NOW, {}, [turn], [job], False)
            self.output(0)
        self.assertEqual(job["thread"], turn["key"])
        card["crew"]["rows"][0]["task"] = "T900"
        check.workers(self.a, "first", card, NOW, {}, [turn], [job], False)
        self.assertIn("review-T400.service task", self.output())
        self.a = check.Audit(NOW)
        check.workers(self.a, "first", self.card, NOW, {}, [turn], [job], False)
        self.assertIn("review-T400.service workers", self.output())

    def test_first_sample_and_unreadable_board(self):
        for name, data in (("load", {"at": None}), ("dashboard", {"at": None, "projects": [], "services": []}),
                           ("overview/first", dict(space="first", at=NOW, stamp="", problem=PRIVATE))):
            self.assertFalse(check.contract(self.a, name, data))
        self.assertEqual(len(self.a.missed), 3)
        self.assertFalse(self.a.wrong)
        check.contract(self.a, "load", {"at": NOW})
        self.assertIn("missing fields", self.output())

    def test_incomplete_and_new_codex_readings(self):
        turn = dict(key="b"*24, space="first", since=NOW-300, worked=10, sign=NOW, busy=True, cuts=4)
        row = dict(id=turn["key"], provider="codex", sign=NOW, state=None, since=None,
                   worked=None, compactions=None, level=None)
        check.sessions(self.a, dict(at=NOW, sessions=[row], codex_ok=False), self.db, [turn], {})
        check.sessions(self.a, dict(at=NOW-1, sessions=[]), self.db, [dict(turn, since=NOW)], {})
        self.assertFalse(self.a.wrong, self.a.wrong)
        self.assertTrue(self.a.missed)
        check.sessions(self.a, dict(at=NOW, sessions=[]), self.db, [turn], {})
        self.assertIn("missing", self.output())

    def test_claude_changed_after_the_health_sample(self):
        row = dict(id="a", provider="claude", sign=NOW-10, state="busy", since=None,
                   level=None, worked=30, compactions=None)
        live = {"a": dict(pid=41, busy=False, changed=NOW-1)}
        check.sessions(self.a, dict(at=NOW-10, sessions=[row]), self.db, [], live)
        self.assertFalse(self.a.wrong)
        check.sessions(self.a, dict(at=NOW, sessions=[row]), self.db, [], live)
        self.assertIn("Claude PID 41 health", self.output())

    def test_health_clock_is_the_thread_update(self):
        self.threads()
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET updated_at=? WHERE id=0", (NOW-1200,))
        with closing(sqlite3.connect(self.home/".codex/thread_history_1.sqlite")) as db, db:
            db.execute("UPDATE thread_turns SET started_at=? WHERE thread_id=0", (NOW-1500,))
        turn = next(t for t in check.codex(self.home, {self.project:"first"}, NOW) if t["cuts"])
        self.assertEqual(turn["sign"], NOW)
        row = dict(id=turn["key"], provider="codex", sign=NOW-1200, state=None,
                   level="fine", since=None, worked=300, compactions=1)
        check.sessions(self.a, dict(at=NOW, sessions=[row]), self.db, [turn], {})
        self.output(0)
        row.update(worked=1500)
        check.sessions(self.a, dict(at=NOW, sessions=[row]), self.db, [turn], {})
        self.assertIn("seconds worked", self.output())

    def test_service_and_process_started_after_snapshot(self):
        proc = dict(space="first", key="21-10", pid=21, unit="", kind="exec", inner=False, ai="codex", since=NOW)
        check.workers(self.a, "first", self.card, NOW-10, {21: proc}, [], [], False)
        self.assertFalse(self.a.wrong)
        dash = dict(at=NOW-10, user_units_ok=True, services=[dict(unit="one", scope="user", at=NOW-10,
                                                                state="inactive", substate="dead")])
        result = ({"one.service": ("active", "running")}, {"one.service"})
        check.services(self.a, "user", result, dash, {"one.service": NOW-2})
        self.assertFalse(self.a.wrong)
        check.services(self.a, "user", result, dash, {"one.service": NOW-20})
        self.assertEqual(len(self.a.wrong), 2)

    def test_task_closed_between_views_and_new_task_after_list(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES('','doing','maps','',?,?, 'me')",
                       (NOW, NOW))
        card = dict(self.card, counts={"working": 1})
        listed = dict(at=NOW-1, tasks=[dict(id="T2", group="done", at=NOW-2)])
        check.tasks(self.a, self.db, "host", card, listed, [], {}, [], NOW-4)
        self.assertFalse(self.a.wrong)
        self.assertTrue(self.a.missed)
        check.tasks(self.a, self.db, "host", card, listed, [], {}, [], NOW-1)
        self.assertIn("in work", self.output())

    def test_unread_board_does_not_imply_zero_calls(self):
        asks = dict(asked=[], boards=[], unread=["first"])
        dash = dict(at=NOW, asks=1, spaces={"first": {"asks": 1}})
        cards = {"first": {"questions": 0}}
        check.questions(self.a, self.db, {"first": self.seat}, asks, cards, dash)
        self.assertFalse(self.a.wrong)
        asks["unread"].clear()
        check.questions(self.a, self.db, {"first": self.seat}, asks, cards, dash)
        self.assertEqual(len(self.a.wrong), 2)

    def test_offline_controller_and_stopped_turn(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,stopped) VALUES('first','owner','',?,1,?)",
                       (NOW-800, NOW-790))
        pet = dict(at=NOW, targets=[dict(id="first", state="offline")])
        system = {"first": ("inactive", "dead")}
        check.chats(self.a, pet, None, self.db, {"first": self.seat}, {}, system, str)
        self.assertFalse(self.a.wrong, self.a.wrong)
        pet["targets"][0]["state"] = "active"
        check.chats(self.a, pet, None, self.db, {"first": self.seat}, {}, system, str)
        self.assertIn("service active", self.output())
        self.assertEqual(len(self.a.wrong), 1)

    def test_quota_selection_expiry_and_sign_out(self):
        self.store.cache_put("usage", NOW, {})
        end = NOW+100
        windows = [dict(label=label, reset=end, until=end, used=n)
                   for n, label in enumerate(("Other", "Gemini", "Gemini 7 days"), 1)]
        account = dict(at=NOW, windows=windows)
        data = dict(at=NOW, now=NOW, sources={"codex": dict(at=NOW-900, unavailable=True)},
                    limits={"gemini": account})
        top = dict(at=NOW, reset=end, old=False, left=97)
        check.usage(self.a, self.db, data, {"gemini": top}, ["claude"])
        self.assertFalse(self.a.wrong, self.a.wrong)
        self.assertTrue(self.a.missed)
        account["windows"] = windows[:1]
        check.usage(self.a, self.db, data, {}, ["claude"])
        self.assertFalse(self.a.wrong)
        account["windows"] = windows
        top.update(left=98, reset=end+1)
        check.usage(self.a, self.db, data, {"gemini": top}, ["claude"])
        self.assertIn("bar percent", self.output())
        self.assertIn("bar reset", self.output())

    def test_partial_sample_does_not_refresh_a_spent_week(self):
        self.store.cache_put("usage", NOW, {})
        seen, end = NOW-1900, NOW+500
        week = dict(label="7 days", used=100, reset=end, observedAt=seen, until=seen+1800)
        data = dict(at=NOW, sources={}, limits={"codex": dict(at=NOW, windows=[week])})
        top = dict(at=seen, reset=end, left=0, old=True)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertFalse(self.a.wrong, self.a.wrong)
        top.update(at=NOW, old=False)
        week.update(until=end)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        for issue in ("window 1 fresh", "bar reading time", "bar fresh"):
            self.assertIn(issue, self.output())

    def test_almost_spent_is_not_empty(self):
        self.store.cache_put("usage", NOW, {})
        window = dict(label="7 days", used=99.99, reset=NOW+50, until=NOW+50)
        data = dict(at=NOW, sources={}, limits={"codex": dict(at=NOW, windows=[window])})
        top = dict(at=NOW, reset=NOW+50, left=0.01, old=False)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertFalse(self.a.wrong, self.a.wrong)
        top.update(left=0)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertIn("bar percent", self.output())

    def test_quota_reset_during_request(self):
        self.store.cache_put("usage", NOW, {})
        account = dict(at=NOW-60, windows=[dict(label="week", reset=NOW+1, until=NOW+1, used=50)])
        data = dict(at=NOW, now=NOW+3, sources={"codex": dict(at=NOW)}, limits={"codex": account})
        top = dict(at=NOW-60, reset=NOW+1, old=True, left=50)
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertFalse(self.a.wrong)
        top["old"] = False
        account["windows"][0]["until"] = NOW+600
        check.usage(self.a, self.db, data, {"codex": top}, ["claude", "gemini"])
        self.assertIn("window 1 fresh", self.output())

    def test_day_ledger_and_collector_time_share_a_snapshot(self):
        self.store.cache_put("usage", NOW, {})
        data = dict(at=NOW, now=NOW, limits={}, periods={"24h": {"codex": {}}},
                    sources={"codex": dict(at=NOW, samples=2)})
        read = self.db.db

        @contextmanager
        def collect_after_read():
            with read() as conn:
                yield conn
            if self.store.cache("usage")[0] == NOW:
                with self.store.db(True) as writer:
                    writer.execute("INSERT INTO usage_increments VALUES(?,'codex','demo',50)", (NOW+1,))
                    writer.execute("UPDATE cache SET at=? WHERE name='usage'", (NOW+1,))

        with patch.object(self.db, "db", collect_after_read):
            check.usage(self.a, self.db, data, None, [])
        self.assertEqual(self.store.cache("usage")[0], NOW+1)
        self.assertFalse(self.a.wrong)

    def test_day_check_keeps_the_time_of_manual_readings_and_receipts(self):
        day = {key: {"demo": 7} for key in ("gemini", "deepseek", "openai")}
        data = dict(now=NOW, periods={"24h": day}, sources={k: dict(at=NOW, samples=2) for k in day})
        with self.store.db(True) as db:
            db.executemany("INSERT INTO usage_increments VALUES(?,?,'demo',7)", [(NOW-86400, key) for key in day])
            check.day_totals(self.a, db, data, [])
        self.assertFalse(self.a.wrong)

    def test_day_ledger_includes_five_minute_slots(self):
        self.store.cache_put("usage", NOW, {})
        with self.store.db(True) as db:
            db.executemany("INSERT INTO usage_increments(at,provider,project,amount) VALUES(?,'codex','demo',?)",
                           [(NOW-86400+299, 101), (NOW-86400+300, 17), (NOW+31, 103)])
            db.execute("INSERT INTO usage_slots(provider,project,at,model,fresh,cached,cache_write,output,calls) "
                       "VALUES('claude','demo',?,'opus',1,2,3,4,1)", (NOW-86400,))
            # A database from before Claude slots can still hold counter rows.
            db.execute("INSERT INTO usage_increments VALUES(?,'claude','demo',100)", (NOW-500,))
        day = {"codex": {"demo": 17}, "claude": {"demo": 10}}
        data = dict(at=NOW, now=NOW, limits={}, periods={"24h": day},
                    sources={k: dict(at=NOW, samples=2) for k in day})
        check.usage(self.a, self.db, data, None, ["gemini"])
        self.assertFalse(self.a.wrong)
        for values in day.values():
            values["demo"] += 1
        check.usage(self.a, self.db, data, None, ["gemini"])
        self.assertEqual(len(self.a.wrong), 2)

    def test_context_counts_at_same_heartbeat(self):
        live = dict(at=NOW, fresh=True, used=1234, size=200000)
        self.store.cache_put("context/live/first", NOW, live)
        pet = dict(at=NOW, targets=[dict(id="first", state="idle")])
        for delta in (0, 1):
            context = {"live": {"first": dict(live, used=1234+delta, size=200000+delta)}}
            check.chats(self.a, pet, context, self.db, {"first": self.seat}, None, None, str)
            self.assertEqual(len(self.a.wrong), 2*delta)

    def test_task_totals_use_rolling_day_and_exclude_dropped(self):
        rows = [dict(id=str(i), group=g, at=NOW-age) for i, (g, age) in enumerate(
                [("done", 86399), ("done", 86400), ("dropped", 100), ("blocked", 1)])]
        card = dict(self.card, counts=dict(working=0, done=2, blocked=1), total=3, today=1)
        listed = dict(at=NOW, tasks=rows)
        check.tasks(self.a, self.db, "host", card, listed, [], {}, [])
        self.output(0)
        card.update(today=2, total=4)
        card["counts"]["blocked"] = 0
        check.tasks(self.a, self.db, "host", card, listed, [], {}, [])
        self.assertEqual(len(self.a.wrong), 3)

    def test_helper_ended_between_samples(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('first','one','a','',?,?)",
                       (NOW-100, NOW-1))
        found = dict(running=1, rows=[dict(ended=None, sign=NOW-3, since=NOW-100)])
        page = dict(at=NOW-2, helpers={"first": found}, spaces=[])
        check.helpers(self.a, self.db, {"first": self.seat}, page)
        self.output(0)
        found["running"] = 2
        check.helpers(self.a, self.db, {"first": self.seat}, page)
        self.assertIn("helper count", self.output())

    def test_changed_claude_quota_after_page(self):
        self.store.cache_put("usage", NOW-5, {})
        self.store.cache_put("usage/claude", NOW+2, [])
        account = dict(at=NOW-5, windows=[dict(label="week", used=50, reset=NOW+300, until=NOW+300)])
        data = dict(at=NOW-5, now=NOW+1, sources={"claude": dict(at=NOW-5)}, limits={"claude": account})
        top = dict(at=NOW-5, reset=NOW+300, old=False, left=50)
        check.usage(self.a, self.db, data, {"claude": top}, ["codex", "gemini"])
        self.assertFalse(self.a.wrong)
        top["left"] = 70
        check.usage(self.a, self.db, data, {"claude": top}, ["codex", "gemini"])
        self.assertIn("bar percent", self.output())

    def test_only_persistent_worker_mismatches_survive_refresh(self):
        old = dict(key="21-10", ai="codex", model="gpt-6", effort="high")
        job = dict(space="first", unit="run-T2.service", task="T2", ai=None)
        card = dict(crew=dict(total=1, rows=[old], ais={"codex": 1}))

        def sample(a, second):
            check.workers(a, "first", self.card if second else card, a.now, {}, [], [job], False)

        with patch.object(check.time, "sleep"):
            check.lasting(self.a, sample, check.stable(self.a, sample))
        self.assertEqual(len(self.a.wrong), 1)
        self.assertIn("run-T2.service workers", self.output())

    def test_lane_ends_between_card_and_service_list(self):
        row = dict(key="a"*24, ai="codex", model="gpt-6", effort="high", sign=NOW-2460)
        old = dict(crew=dict(total=1, rows=[row], ais={"codex": 1}))
        for persists in (False, True):
            audit = check.Audit(NOW)
            def sample(a, second):
                card = old if persists or not second else self.card
                check.workers(a, "first", card, a.now, {}, [], [], False)
            with patch.object(check.time, "sleep"), patch.object(check.time, "time", return_value=NOW+16):
                check.lasting(audit, sample, check.stable(audit, sample))
            self.assertEqual(any("stale" in s for s in audit.wrong), persists, audit.wrong)

    def test_open_turn_changes_between_worker_samples(self):
        turn = dict(key="a"*24, space="first", direct=False, busy=True, sign=NOW-5)
        for persists in (False, True):
            audit = check.Audit(NOW)
            def sample(a, second):
                turns = [turn] if persists or not second else []
                check.workers(a, "first", self.card, a.now, {}, turns, [], False)
            with patch.object(check.time, "sleep"), patch.object(check.time, "time", return_value=NOW+16):
                check.lasting(audit, sample, check.stable(audit, sample))
            self.assertEqual(any("Codex turn" in s for s in audit.wrong), persists, audit.wrong)

    def test_compaction_between_page_and_database(self):
        row = dict(id="a"*24, provider="claude", state="gone", compactions=1, since=None, level="fine")
        with self.store.db(True) as db:
            db.executemany("INSERT INTO session_compactions(ref,at) VALUES(?,?)", [(row["id"], NOW-30), (row["id"], NOW+1)])
        with patch.object(check.time, "time", return_value=NOW+2):
            check.sessions(self.a, dict(at=NOW-5, sessions=[row]), self.db, [], {})
            self.output(0)
            row["compactions"] = 0
            check.sessions(self.a, dict(at=NOW-5, sessions=[row]), self.db, [], {})
            self.assertIn("compactions shows 0", self.output())

    def test_stopped_service_worker_and_new_job(self):
        old = dict(key="21-10", ai="codex", model="gpt-6", effort="high")
        self.card["crew"].update(total=1, rows=[old], ais={"codex": 1})
        job = dict(space="first", unit="run-T2.service", task="T2", ai=None, changed=NOW-1)
        check.workers(self.a, "first", self.card, NOW-5, {}, [], [job], False)
        self.assertIn("present", self.output())
        self.assertNotIn("run-T2.service workers", self.output())
        job["changed"] = NOW-10
        check.workers(self.a, "first", self.card, NOW-5, {}, [], [job], False)
        self.assertIn("run-T2.service workers", self.output())

    def test_completed_turn_after_sample(self):
        row = dict(id="d"*24, provider="codex", sign=NOW-10, state="busy", since=None,
                   level="fine", worked=100, compactions=0)
        turn = dict(key=row["id"], space="first", sign=NOW-1, since=NOW-110, busy=False,
                    ended=NOW-1, worked=109, cuts=0)
        check.sessions(self.a, dict(at=NOW-10, sessions=[row]), self.db, [turn], {})
        self.assertFalse(self.a.wrong)
        check.sessions(self.a, dict(at=NOW, sessions=[row]), self.db, [turn], {})
        self.assertIn("state shows busy", self.output())

    def test_competing_thread_cannot_replace_exact_review(self):
        turns = self.threads()
        with closing(sqlite3.connect(self.home/".codex/state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET name='First · codex:review · T400R' WHERE id=0")
            db.execute("UPDATE threads SET name='First · codex:author · T400' WHERE id=1")
        job = dict(space="first", unit="review-T400.service", task="T400R", ai=None)
        check.links(self.home, {"first": self.seat}, [job], turns)
        self.assertEqual(job["thread"], next(t["key"] for t in turns if t["cuts"]))
        self.assertEqual(sum("unit" in t for t in turns), 1)

    def test_partial_history_is_unknown_and_does_not_hide_busy_claims(self):
        turn = dict(key="b"*24, space="first", since=NOW-300, worked=10, sign=NOW, busy=True, cuts=4)
        row = dict(id=turn["key"], provider="codex", sign=NOW, state=None, since=None,
                   worked=None, compactions=None, level=None)
        check.sessions(self.a, dict(at=NOW, sessions=[row]), self.db, [turn], {})
        self.assertFalse(self.a.wrong)
        self.assertTrue(self.a.missed)
        row.update(state="busy", worked=300)
        check.sessions(self.a, dict(at=NOW, sessions=[row], codex_ok=False), self.db, [turn], {})
        self.assertTrue(self.a.wrong)

    def test_private_question_and_note_are_hidden(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO ask_notes(entry,seat,owner,about,text,said,at,actor) VALUES('1','first',1,?,?,?,?,'me')",
                       (PRIVATE, PRIVATE, PRIVATE, NOW))
        row, = self.db.rows("SELECT entry,about,text,said FROM ask_notes")
        self.assertEqual(tuple(row), ("1", None, None, None))

    def test_service_age_counted_once(self):
        row = dict(unit="one", scope="user", at=NOW-121, state="active", substate="running")
        dash = dict(at=NOW, user_units_ok=True, services=[row], projects=[], queues=[],
                    hardware=dict(monitor={"set": False}, sensors=[]))
        cache = dict.fromkeys(("overview", "git", "load", "health/pass"), NOW)
        check.freshness(self.a, {}, dash, cache)
        check.services(self.a, "user", ({"one.service": ("active", "running")}, set()), dash)
        self.assertEqual(len(self.a.wrong), 1, self.a.wrong)

    def test_sample_ages_and_balance_errors(self):
        dash = dict(at=NOW, hardware=dict(monitor={"latest": {"at": NOW}}, sensors=[dict(value=1, at=NOW)]),
                    projects=[dict(state="live", state_at=NOW, proc_ok=True, activity_limit=600, size=dict(at=NOW))],
                    queues=[dict(at=NOW)], services=[dict(at=NOW)])
        cache = dict.fromkeys(("overview", "git", "load", "health/pass"), NOW)
        cfg = dict(thresholds=dict(sensor_stale_seconds=60))
        check.freshness(self.a, cfg, dash, cache)
        self.output(0)
        self.a.now += 28801
        check.freshness(self.a, cfg, dash, cache)
        self.assertEqual(len(self.a.wrong), 11)
        self.store.cache_put("usage", NOW, {})
        data = dict(at=NOW, sources={}, limits={}, balance=dict(at=NOW-3901, old=False))
        self.a = check.Audit(NOW)
        check.usage(self.a, self.db, data, {}, ["claude", "codex", "gemini"])
        self.assertIn("Balance fresh", self.output())
