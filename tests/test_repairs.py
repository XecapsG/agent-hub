"""Regression tests for long-running SQLite indexes, health polling, prompting, todo snapshots and shown.js caches."""
import contextlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import chinese, hook, seat
from hub import health, plugins, prompting, todos, ultra, usage
from hub.server import STATIC
from hub.store import Store
from page_words import page_words


def trace_queries(store, fn):
    """Run fn() and capture every SQL statement executed through store.db()."""
    queries, active, real = [], {}, store.db

    @contextlib.contextmanager
    def watched(write=False):
        with real(write) as db:
            key = id(db)
            active[key] = active.get(key, 0)+1
            if active[key] == 1:
                db.set_trace_callback(queries.append)
            try:
                yield db
            finally:
                active[key] -= 1
                if active[key] == 0:
                    db.set_trace_callback(None)

    with patch.object(store, "db", watched):
        result = fn()
    return result, queries


def plan(store, sql):
    with store.db() as db:
        return [r[-1] for r in db.execute("EXPLAIN QUERY PLAN "+sql)]


def claude_item(ref, space, *, chat=None, name="Claude session", role="worker", started=1000.0, changed=1050.0, busy=False, process=None):
    return {"ref": ref, "space": space, "chat": chat, "name": name, "role": role, "provider": "claude",
            "model": None, "task": None, "started": started, "changed": changed, "busy": busy,
            "process": started if process is None else process}


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.folder/"hub.sqlite3")

    def test_project_alignment_seeks_only_its_own_chat(self):
        from hub import alignment
        tasks = [{"id": "first", "created": 10}, {"id": "second", "created": 12}]
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES(?,'owner','Hi',?,1)",
                           [("maps", 11), ("maps", 11), ("host", 12)])
        with patch.object(alignment, "listed", return_value=tasks):
            rows, queries = trace_queries(self.store, lambda: alignment.linked(self.store, {}, "maps", 20))
        self.assertEqual(rows, {None: tasks[:1], 2: tasks[1:]})
        lookups = [q for q in queries if "FROM seat_messages" in q]
        self.assertTrue(lookups)
        for query in lookups:
            self.assertIn("seat_voice_at", " ".join(plan(self.store, query)))

    def test_pet_poll_reuses_a_connection_across_chats(self):
        from hub.server import api
        chats = [SimpleNamespace(id=f"room{i}", title="Room", ai="") for i in range(10)]
        with (patch("hub.client.shown", return_value=chats), patch.object(seat, "seated", return_value=False),
              patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connections):
            self.assertEqual(len(api(self.store, {}, "owner", "GET", "/api/pet", {})["targets"]), 10)
            self.assertEqual(connections.call_count, 1)

    def test_seat_messages_queries_use_indexes(self):
        now = 2_000_000.0
        with self.store.db(True) as db:
            for n in range(40):
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner',?,?,1)", (f"ask {n}", now-7200+n))
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,1)", (f"old {n}", now-7200+n))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','recent answer',?,1)", (now-60,))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('quiet','owner','hello',?,1)", (now-30,))

        quiet = seat.Log(self.store, "quiet")
        reached, q_reached = trace_queries(self.store, quiet.reached)
        self.assertEqual(len(reached), 1)
        since, q_since = trace_queries(self.store, lambda: quiet.since(0))
        self.assertEqual(len(since), 1)
        _, q_state = trace_queries(self.store, quiet.state)
        with patch.object(ultra, "workspaces", return_value=("host", "quiet")):
            rooms, q_rooms = trace_queries(self.store, lambda: ultra.rooms(self.store, {"host": 0, "quiet": 0}, {"host": 0, "quiet": 0}))
        self.assertEqual((rooms["host"]["answered"], rooms["quiet"]["answered"]), (now-60, None))

        for label, queries in (("reached", q_reached), ("since", q_since), ("state", q_state), ("rooms", q_rooms)):
            sqls = [q for q in queries if "FROM seat_messages" in q]
            self.assertTrue(sqls, label)
            for sql in sqls:
                details = " | ".join(plan(self.store, sql))
                if label == "state":
                    index = "seat_final" if "m.final=1" in sql else "seat_waiting" if "delivered IS NULL" in sql else "seat_turn"
                    self.assertIn(f"INDEX {index} (seat=?", details, label)
                else:
                    self.assertIn("INDEX seat_final" if label == "rooms" else "INDEX seat_history", details, label)
                self.assertNotIn("SCAN seat_messages", details, f"{label}: {details}")

        for seat_map in ({"host": SimpleNamespace(id="host", kind="controller"), "quiet": SimpleNamespace(id="quiet", kind="controller")},
                         {"host": SimpleNamespace(id="host", kind="controller")}):
            asked = []
            with (patch.object(plugins, "language", return_value="zh"),
                  patch.object(chinese, "TARGETS", seat_map),
                  patch.object(chinese, "as_is", return_value=False),
                  patch.object(chinese, "shown", side_effect=lambda _s, about, kind, texts, ahead: asked.append((about, kind, texts)))):
                _, q_ahead = trace_queries(self.store, lambda: chinese.ahead(self.store, now=now))
            self.assertEqual(asked, [("host", "text", ["recent answer"])])
            for table in ("asks", "reports"):
                query = next(q for q in q_ahead if "FROM "+table+" " in q)
                self.assertIn("INDEX "+table+"_at", " ".join(plan(self.store, query)))
            sqls = [q for q in q_ahead if "FROM seat_messages" in q]
            self.assertEqual(len(sqls), 1)
            details = " | ".join(plan(self.store, sqls[0]))
            self.assertIn("INDEX seat_by_time", details, details)
            self.assertNotIn("SCAN seat_messages", details, details)
            self.assertNotIn("TEMP B-TREE", details, details)

    def test_cancelled_queue_and_old_helpers_do_not_slow_polls_after_upgrade(self):
        with self.store.db(True) as db:
            db.execute("DROP INDEX seat_waiting")
            db.execute("CREATE INDEX seat_waiting ON seat_messages(seat,id) WHERE role='owner' AND delivered IS NULL")
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final,stopped) VALUES('host','owner','',?,1,1)",
                           ((i,) for i in range(2000)))
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('host',?,'task','',0,1)",
                           ((str(i),) for i in range(2000)))
        store = Store(self.store.path)
        log = seat.Log(store)
        with store.db() as db:
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1), 1000)
            self.assertIsNone(log.claim())
            self.assertEqual(log.state()["state"], "idle")
            hook.helpers(db, "host", 10, live=[])
            self.assertLess(len(ticks), 3)
            db.set_progress_handler(None, 0)
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages").fetchone()[0], 2000)
        number = log.add("owner", "New")
        self.assertEqual(log.claim()["id"], number)

    def test_long_progress_tail_limits_page_resume_and_badges(self):
        log = seat.Log(self.store)
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','Answer',7,1)")
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','Note',?,0)",
                           ((i,) for i in range(5000)))
            last = db.execute("SELECT max(id) FROM seat_messages").fetchone()[0]
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1), 1000)
            with patch.object(ultra, "workspaces", return_value=("host",)):
                self.assertEqual(ultra.rooms(self.store, {"host": 0}, {})["host"]["answered"], 7)
            self.assertIsNone(log.open_before(last))
            page = log.page(most=40)
            self.assertEqual((len(page["turns"]), page["cursor"]), (40, str(last-39)))
            self.assertLess(len(ticks), 10)

    def test_chat_header_and_compaction_list_skip_old_history(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO session_health(ref,space,name,role,provider,started,ended) "
                           "VALUES(?,'host','Worker','worker','claude',1,2)", ((str(i),) for i in range(2000)))
            db.execute("INSERT INTO session_health(ref,space,name,chat,role,provider,started,changed,compactions) "
                       "VALUES('live','host','Host','host','controller','claude',3,4,2000)")
            db.executemany("INSERT INTO session_compactions(ref,at,before) VALUES('live',?,?)",
                           ((i, i+1) for i in reversed(range(2000))))
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1), 1000)
            self.assertIsNone(health.renewed(self.store, "host"))
            row, = health.sessions(self.store, now=200000)["sessions"]
            self.assertEqual(row["compacted"], list(range(1980, 2000)))
            self.assertEqual((row["compactions"], row["before"]), (2000, 2000))
            self.assertLess(len(ticks), 4)

    def test_health_queries_stay_indexed_and_keep_old_workers(self):
        now, keep = 2_000_000.0, health.KEEP
        with self.store.db(True) as db:
            rows = [
                ("old-ctrl", "host", "host", "Host", "controller", "claude", now-5*keep, 100.0, None, None, now-4*keep, now-3*keep, 1),
                ("old-agent", "host", "art", "Artist", "agent", "claude", now-5*keep, 100.0, None, None, now-4*keep, now-3*keep, 1),
                ("old-worker", "host", None, "W1", "worker", "claude", now-3*keep, 50.0, None, None, now-2*keep, now-keep-10, 1),
                ("old-review", "host", None, "R1", "reviewer", "claude", now-3*keep, 50.0, None, None, now-2*keep, now-keep-10, 1),
                ("old-codex", "host", None, "Codex session", "worker", "codex", now-3*keep, 50.0, None, None, now-keep-10, None, 1),
                ("recent-worker", "host", None, "W2", "worker", "claude", now-300, 40.0, None, None, now-200, now-100, 2),
                ("idle-worker", "host", None, "W3", "worker", "claude", now-3*keep, 20.0, None, None, now-2*keep, None, 0),
            ]
            db.executemany("INSERT INTO session_health(ref,space,chat,name,role,provider,started,worked,since,busy,changed,ended,compactions) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.executemany("INSERT INTO session_compactions(ref,at,before,after) VALUES(?,?,?,?)", [
                ("old-ctrl", now-4*keep, 100000, 20000),
                ("old-worker", now-2*keep, 90000, 15000),
                ("old-codex", now-2*keep, 80000, 15000),
                ("recent-worker", now-250, 70000, 12000),
                ("recent-worker", now-150, 75000, 14000),
            ])

        seen = [
            claude_item("new-ctrl", "host", chat="host", name="Host", role="controller", started=now-100, changed=now-10),
            claude_item("new-agent", "host", chat="art", name="Artist", role="agent", started=now-100, changed=now-10),
            claude_item("idle-worker", "host", name="W3", role="worker", started=now-3*keep, changed=now-2*keep),
        ]
        _, q_record = trace_queries(self.store, lambda: health.record(self.store, seen, [], now))
        for sql in q_record:
            if "session_health" in sql and sql.lstrip().upper().startswith(("SELECT", "UPDATE")):
                details = " | ".join(plan(self.store, sql))
                self.assertNotIn("SCAN session_health", details, f"{sql} -> {details}")
        self.assertTrue(any("INDEX session_health_live" in " | ".join(plan(self.store, s)) for s in q_record if "session_health" in s))
        self.assertTrue(any("INDEX session_health_chat" in " | ".join(plan(self.store, s)) for s in q_record if "SET chat=NULL" in s))

        with self.store.db() as db:
            left = {r["ref"]: dict(r) for r in db.execute("SELECT * FROM session_health")}
            cuts = {r["ref"] for r in db.execute("SELECT ref FROM session_compactions")}
        self.assertEqual(set(left), {r[0] for r in rows} | {"new-ctrl", "new-agent"})
        self.assertEqual((left["old-ctrl"]["chat"], left["old-agent"]["chat"]), (None, None))
        self.assertEqual(cuts, {"old-ctrl", "old-worker", "old-codex", "recent-worker"})
        # Former controller and agent rows are preserved so renewed() still reports the new session start.
        self.assertEqual((health.renewed(self.store, "host"), health.renewed(self.store, "art")), (now-100, now-100))

        # Resuming an ended session that was not in the ended-IS-NULL scan must update it, not raise IntegrityError.
        resumed = claude_item("recent-worker", "host", name="W2", role="worker", started=now-300, changed=now+5, busy=True)
        health.record(self.store, [*seen, resumed], [], now+10)
        with self.store.db() as db:
            row = db.execute("SELECT ended,busy FROM session_health WHERE ref='recent-worker'").fetchone()
        self.assertEqual((row["ended"], row["busy"]), (None, now+5))

        with (patch.object(health, "TARGETS", {}),
              patch.object(health, "claude", return_value=seen),
              patch.object(health, "codex", return_value=[])):
            _, q_read = trace_queries(self.store, lambda: health.read(self.store, home=self.folder, now=now+15))
        read_sqls = [q for q in q_read if "SELECT ref,changed,worked,busy FROM session_health" in q]
        self.assertEqual(len(read_sqls), 1)
        read_plan = " | ".join(plan(self.store, read_sqls[0]))
        self.assertIn("INDEX session_health_live", read_plan, read_plan)
        self.assertNotIn("SCAN session_health", read_plan, read_plan)

        listed, q_sessions = trace_queries(self.store, lambda: health.sessions(self.store, now=now+20))
        by_id = {s["id"]: s for s in listed["sessions"]}
        self.assertIn("recent-worker", by_id)
        self.assertIn("new-ctrl", by_id)
        self.assertEqual(by_id["recent-worker"]["compacted"], [now-250, now-150])
        self.assertNotIn("old-ctrl", by_id)
        self.assertNotIn("old-worker", by_id)
        for sql in q_sessions:
            if "session_health" in sql:
                details = " | ".join(plan(self.store, sql))
                self.assertIn("INDEX session_health_live", details, details)
                self.assertNotIn("SCAN session_health", details, details)
            if "session_compactions" in sql:
                details = " | ".join(plan(self.store, sql))
                self.assertNotIn("SCAN session_compactions", details, details)
                self.assertNotIn("TEMP B-TREE", details, details)

    def test_health_record_deletes_no_old_rows(self):
        now, keep = 2_000_000.0, health.KEEP
        with self.store.db(True) as db:
            db.executemany("INSERT INTO session_health(ref,space,chat,name,role,provider,started,worked,since,busy,changed,ended,compactions) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                ("stale-codex", "host", None, "Codex session", "worker", "codex", now-3*keep, 50.0, None, None, now-keep-10, None, 1),
                ("stale-claude", "host", None, "W1", "worker", "claude", now-3*keep, 50.0, None, None, now-2*keep, now-keep-10, 1),
            ])
            db.executemany("INSERT INTO session_compactions(ref,at,before,after) VALUES(?,?,?,?)", [
                ("stale-codex", now-2*keep, 80000, 15000),
                ("stale-claude", now-2*keep, 80000, 15000),
            ])
        live_codex = {"ref": "live-codex", "space": "host", "chat": None, "name": "Codex session", "role": "worker",
                      "provider": "codex", "model": "gpt-5", "task": None, "started": now-200, "changed": now-20,
                      "counts": {"worked": 30.0, "since": None, "busy": None, "cuts": [now-50]}}
        health.record(self.store, None, [live_codex], now)
        with self.store.db() as db:
            refs = {r["ref"] for r in db.execute("SELECT ref FROM session_health")}
            cuts = {r["ref"] for r in db.execute("SELECT ref FROM session_compactions")}
        self.assertEqual((refs, cuts), ({"live-codex", "stale-codex", "stale-claude"},)*2)
        self.assertEqual(self.store.cache(health.PASS), (None, None))

    def test_health_record_reads_by_index_and_keeps_short_workers(self):
        now, keep = 2_000_000.0, health.KEEP
        targets = {"host": SimpleNamespace(id="host", kind="controller", parent=None, title="Host")}
        with patch.object(health, "TARGETS", targets):
            health.opened(self.store, "short-old", "host", True, now=now-keep-10)
            health.opened(self.store, "short-new", "host", True, now=now-10)
            health.opened(self.store, "ctrl-old", "host", True, chat="host", now=now-keep-10)
        with self.store.db(True) as db:
            health.compacted(db, "short-old", 80000, 15000, now=now-keep-5)
            db.execute("INSERT INTO session_health(ref,space,chat,name,role,provider,compactions) VALUES('legacy-orphan','host',NULL,'Claude session','worker','claude',0)")
        _, q_record = trace_queries(self.store, lambda: health.record(self.store, [], [], now))
        for sql in q_record:
            if "session_health" in sql and sql.lstrip().upper().startswith(("SELECT", "UPDATE")):
                details = " | ".join(plan(self.store, sql))
                self.assertNotIn("SCAN session_health", details, f"{sql} -> {details}")
        with self.store.db() as db:
            rows = {r["ref"]: dict(r) for r in db.execute("SELECT ref,started FROM session_health")}
            cuts = {r["ref"] for r in db.execute("SELECT ref FROM session_compactions")}
        short_old, short_new, ctrl_old = (health.reference("claude", ident) for ident in ("short-old", "short-new", "ctrl-old"))
        self.assertEqual(set(rows), {short_old, short_new, ctrl_old, "legacy-orphan"})
        self.assertEqual((rows[short_new]["started"], rows[ctrl_old]["started"]), (now-10, None))
        self.assertEqual(cuts, {short_old})

    def test_duplicate_claude_processes_for_one_session_do_not_break_health(self):
        now, project = 2_000_000.0, self.folder/"proj"
        project.mkdir()
        sid1, sid2 = ("-".join(digit*n for n in (8, 4, 4, 4, 12)) for digit in "12")
        sessions_dir = self.folder/".claude/sessions"
        sessions_dir.mkdir(parents=True)
        for pid, sid, started, status, updated in (
            (1001, sid1, now-300, "idle", now-100),
            (1002, sid1, now-50, "busy", now-20),
            (1003, sid2, now-200, "idle", now-80),
        ):
            (sessions_dir/f"{pid}.json").write_text(json.dumps({
                "sessionId": sid, "pid": pid, "cwd": str(project), "startedAt": int(started*1000),
                "status": status, "statusUpdatedAt": int(updated*1000), "procStart": str(pid)}))
        targets = {"host": SimpleNamespace(id="host", kind="controller", parent=None, title="Host", folder=project)}
        with (patch.object(health.machine, "WINDOWS", False),  # Simulate the Linux session list.
              patch.object(health.machine, "up", return_value=1e9),  # Windows has no clock of Linux.
              patch.object(health, "alive", return_value=True),
              patch.object(health, "born", return_value=None),
              patch.object(health, "TARGETS", targets),
              patch.object(health, "worker", return_value=(None, None))):
            found = health.claude(self.folder, {"host": sid1})
        self.assertEqual(len(found), 2)
        first = next(r for r in found if r["session"] == sid1)
        self.assertEqual((first["busy"], first["changed"], first["started"]), (True, now-20, now-300))

        # Direct duplicate entries passed into record() must neither raise IntegrityError nor oscillate busy/idle.
        ref1 = health.reference("claude", sid1)
        dup_idle = claude_item(ref1, "host", chat="host", name="Host", role="controller", started=now-300, changed=now-100, busy=False)
        dup_busy = claude_item(ref1, "host", chat="host", name="Host", role="controller", started=now-50, changed=now-20, busy=True)
        for step in (0, 20, 40, 60):
            health.record(self.store, [dup_idle, dup_busy], [], now+step)
            out = health.sessions(self.store, now=now+step)
            self.assertEqual(out["at"], now+step)
            row, = out["sessions"]
            self.assertEqual((row["id"], row["state"], row["started"]), (ref1, "busy", now-300))

    def test_prompt_windows_after_a_clock_correction(self):
        now = 1_798_000_000
        for offset in (30, 3600):
            prompting.add(self.store, "english", "Claude", 1, 2, 3, now+offset)
        report = prompting.view(self.store, now)
        self.assertEqual([prompting.day(self.store, now)["tokens"], report["day"]["tokens"], report["week"]["tokens"]], [6]*3)
        self.assertEqual(prompting.day(self.store, now+3600)["tokens"], 12)

    def test_prompt_calls_index_and_day_and_single_pass_view(self):
        now, day = 1_798_000_000.0, prompting.DAY
        self.assertIsNone(prompting.day(self.store, now))
        self.assertIsNone(prompting.view(self.store, now))
        prompting.add(self.store, "english", "DeepSeek", 100, 200, 300, now-10*day)
        prompting.add(self.store, "polish", "DeepSeek Pro", 400, 500, 600, now-3*day)
        prompting.add(self.store, "shown", "DeepSeek", 700, 800, 900, now-100)
        prompting.add(self.store, "english", "Claude", 1000, 2000, 3000, now-50)

        day_out, q_day = trace_queries(self.store, lambda: prompting.day(self.store, now))
        day_sqls = [q for q in q_day if "prompt_calls" in q]
        self.assertEqual(len(day_sqls), 2)
        for sql in day_sqls:
            details = " | ".join(plan(self.store, sql))
            self.assertIn("prompt_calls_at", details, details)
            self.assertNotIn("SCAN prompt_calls", details, details)

        with patch.dict(usage.PAID, {"hide": []}), patch.object(usage, "BALANCE", self.folder/"missing.json"):
            quota_out, q_quota = trace_queries(self.store, lambda: usage.quota(self.store, now))
        self.assertEqual(quota_out["prompts"], day_out)
        quota_sqls = [q for q in q_quota if "prompt_calls" in q]
        self.assertEqual(len(quota_sqls), 2)
        for sql in quota_sqls:
            details = " | ".join(plan(self.store, sql))
            self.assertIn("prompt_calls_at", details, details)
            self.assertNotIn("SCAN prompt_calls", details, details)

        with patch.object(prompting.time, "time", return_value=now):
            plugin_out, q_plugin = trace_queries(self.store, lambda: plugins.view(self.store))
        self.assertEqual(plugin_out["plugins"][0]["day"], {"tokens": day_out["tokens"], "dollars": day_out["dollars"]})
        self.assertEqual(len([q for q in q_plugin if "prompt_calls" in q]), 2)

        view_out, q_view = trace_queries(self.store, lambda: prompting.view(self.store, now))
        self.assertEqual(len([q for q in q_view if "prompt_calls" in q]), 1)
        self.assertEqual(view_out["since"], now-10*day)
        self.assertEqual({"since": view_out["since"], **view_out["day"]}, day_out)
        self.assertEqual((view_out["day"]["tokens"], view_out["week"]["tokens"], view_out["all"]["tokens"]), (8400, 9900, 10500))
        self.assertEqual(view_out["day"]["claude"], 6000)

        with patch.object(chinese.time, "time", return_value=now):
            spent_out, q_spent = trace_queries(self.store, lambda: chinese.spent(self.store))
        self.assertAlmostEqual(spent_out, prompting.dollars(now-100, 700, 800, 900, "deepseek"))
        spent_sqls = [q for q in q_spent if "prompt_calls" in q]
        self.assertEqual(len(spent_sqls), 1)
        details = " | ".join(plan(self.store, spent_sqls[0]))
        self.assertIn("INDEX prompt_calls_at", details, details)
        self.assertNotIn("SCAN prompt_calls", details, details)

    def test_todos_board_reads_atomic_snapshot(self):
        todos.add(self.store, "host", ["First task"])
        committed, real = False, self.store.db

        def try_write():
            nonlocal committed
            other = sqlite3.connect(self.store.path, timeout=0)
            try:
                other.execute("PRAGMA foreign_keys=ON")
                other.execute("BEGIN IMMEDIATE")
                num = other.execute("INSERT INTO todos(title,state,who,note,at,changed,actor) VALUES('Second task','todo','','',10,10,'host')").lastrowid
                other.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(?,'todo','','',10,'host')", (num,))
                other.commit()
                committed = True
            except sqlite3.OperationalError:
                other.rollback()
            finally:
                other.close()

        @contextlib.contextmanager
        def intercepted(write=False):
            with real(write) as db:
                class Proxy:
                    def __getattr__(self, name):
                        return getattr(db, name)

                    def execute(self, sql, *args):
                        if "FROM todo_log" in sql:
                            try_write()
                        return db.execute(sql, *args)
                yield Proxy()

        with patch.object(self.store, "db", intercepted):
            tasks, events = todos.board(self.store)
        self.assertFalse(committed)
        self.assertEqual((len(tasks), len(events)), (1, 1))

        # Nested inside an outer write or read block must neither fail nor leak a transaction.
        with self.store.db(True) as outer:
            tasks, events = todos.board(self.store)
            self.assertTrue(outer.in_transaction)
        self.assertEqual((len(tasks), len(events)), (1, 1))
        with self.store.db() as outer:
            self.assertFalse(outer.in_transaction)
            todos.board(self.store)
            self.assertFalse(outer.in_transaction)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_shown_caches_stay_bounded_and_keep_detached_panels(self):
        for name in ("shown.js", "lang.js", "ui.js", "brief.js"):
            shutil.copy(STATIC/name, self.folder/name)
        (self.folder/"targets.js").write_text('export const targets=[{id:"host",kind:"controller",title:"Host",name:"Host controller"}];export const providers=[];')
        (self.folder/"floating.js").write_text('export const sayThis=()=>"";')
        (self.folder/"places.js").write_text('export const reportLinks=()=>"";')
        (self.folder/"package.json").write_text('{"type":"module"}')
        page_words(self.folder)
        script = r'''
const domSn=[],domTurn=[],timers=[],observed=new Set(),fetches=new Map();
let ioCallback=null,clickHandler=null,onTranslated=null,failFetch=false;
const makeEl=(dataset={},text="")=>({
  dataset:{...dataset},textContent:text,hidden:false,
  getBoundingClientRect:()=>({top:10,bottom:30,left:10,right:100,height:20}),
  closest(sel){return sel==="[data-turn]"&&this.dataset.turn!==undefined?this:null;}
});
globalThis.innerHeight=800;globalThis.innerWidth=1000;
globalThis.AbortSignal={};
globalThis.NodeFilter={SHOW_TEXT:4};
globalThis.setTimeout=fn=>{timers.push(fn);return timers.length;};
globalThis.IntersectionObserver=class{
  constructor(cb){ioCallback=cb;}
  observe(el){observed.add(el);}
  unobserve(el){observed.delete(el);}
};
globalThis.document={
  documentElement:{lang:"zh-CN",dataset:{shown:"zh",asIs:""},classList:{remove(){}}},
  body:{querySelectorAll:()=>[]},
  createTreeWalker:()=>({nextNode:()=>null}),
  createElement(){
    return {type:"",className:"",dataset:{},hidden:false,textContent:"",
      get outerHTML(){return `<button data-turn="${this.dataset.turn}">${this.textContent}</button>`;}};
  },
  querySelectorAll(sel){
    if(sel==="[data-sn]")return domSn.filter(el=>el.dataset.sn!==undefined);
    if(sel==="[data-turn]")return domTurn.filter(el=>el.dataset.turn!==undefined);
    return [];
  },
  addEventListener(kind,fn){if(kind==="click")clickHandler=fn;},
  dispatchEvent(e){if(e.type==="translated")onTranslated?.();}
};
globalThis.fetch=async(url,opts)=>{
  if(url==="/api/brief/host"){
    return {ok:true,async json(){return {space:"host",brief:true,behind:false,running:"Running",
      lines:{now:"Current brief status line",next:"Next brief action line"},questions:{total:0,items:[]}};}};
  }
  if(failFetch)return {ok:false};
  const body=JSON.parse(opts.body);
  for(const t of body.texts)fetches.set(t,(fetches.get(t)||0)+1);
  return {ok:true,async json(){return {texts:body.texts.map(t=>"\u8bd1:"+t)};}};
};
async function flush(){
  while(timers.length){
    timers.shift()();
    await new Promise(r=>setImmediate(r));
  }
}
const {alsoCalled,inChinese,toRead,whenShown,other,renew}=await import("./shown.js");
const {briefCard}=await import("./brief.js");
const must=(ok,msg)=>{if(!ok){console.error("FAIL:",msg);process.exit(1);}};

// 1. Non-English and oversized strings are neither fetched nor cached as null in the LRU.
inChinese("Keep this English line cached","host");
await flush();
must(inChinese("Keep this English line cached","host")==="\u8bd1:Keep this English line cached","initial cache hit");
for(let i=0;i<700;i++)inChinese("\u4e2d\u6587\u6d4b\u8bd5 "+i,"host");
for(let i=0;i<100;i++)inChinese("word ".repeat(13000)+i,"host");
must(fetches.size===1,"non-English/oversized never fetched");
must(inChinese("Keep this English line cached","host")==="\u8bd1:Keep this English line cached","null entries must not evict real cache");

// 2. texts evicts oldest entries by count (LRU) and by character budget.
inChinese("Old English sentence zero","host");
await flush();
must(inChinese("Old English sentence zero","host")==="\u8bd1:Old English sentence zero","cached before count flood");
for(let i=0;i<2050;i++)inChinese("Unique English sentence number "+i,"host");
await flush();
must(inChinese("Old English sentence zero","host")===null,"oldest entry evicted after count flood");
await flush();
must(fetches.get("Old English sentence zero")===2,"evicted entry re-fetched cleanly");
const beforeRecent=fetches.get("Unique English sentence number 2049");
must(inChinese("Unique English sentence number 2049","host")==="\u8bd1:Unique English sentence number 2049"&&fetches.get("Unique English sentence number 2049")===beforeRecent,"newest stays cached");

inChinese("Small English sentence one","host");
await flush();
const big="hello world ".repeat(4200);
for(let i=0;i<50;i++)inChinese(big+i,"host");
await flush();
must(inChinese("Small English sentence one","host")===null,"oldest entry evicted by char budget");

// 3. places/known/items evict old toRead entries and stay null-safe when old data-sn spans remain.
const firstHtml=toRead("First card title to evict","host",{item:"ask/first"});
const firstSn=firstHtml.match(/data-sn="([^"]+)"/)?.[1];
must(!!firstSn&&other("ask/first").includes('data-turn="ask/first"'),"first toRead registered");
for(let i=0;i<1600;i++)toRead("Card title number "+i,"host",{item:"ask/"+i});
await flush();
must(other("ask/0")==="","old item evicted from items");
const evictedSpan=makeEl({sn:firstSn},"First card title to evict");
domSn.push(evictedSpan);
const secondHtml=toRead("First card title to evict","host",{item:"ask/first"});
const secondSn=secondHtml.match(/data-sn="([^"]+)"/)?.[1];
must(!!secondSn&&secondSn!==firstSn,"evicted place gets a new data-sn");
const liveSpan=makeEl({sn:secondSn},"First card title to evict");
await flush();
renew({querySelectorAll:()=>[evictedSpan,liveSpan]});
must(evictedSpan.textContent==="First card title to evict","evicted span safely skipped");
must(liveSpan.textContent==="\u8bd1:First card title to evict","live span updated by renew");
domSn.length=0;

const longTitle="Read all the words ".repeat(40)+"at the end";
must(toRead(longTitle,"host").includes(longTitle),"the whole title stays visible before translation");

// 4. Detached whenShown chat panels survive heavy eviction and keep their Original/Chinese toggle.
const chatEl=makeEl(),chatBtn=makeEl({turn:"chat/host/1"});
let drawn="";
whenShown(chatEl,"Detached chat panel answer","host",text=>{drawn=text;},{item:"chat/host/1"});
must(drawn==="Detached chat panel answer"&&other("chat/host/1").includes('data-turn="chat/host/1"')&&observed.has(chatEl),"detached chat panel registered");
for(let i=0;i<1600;i++)toRead("Noise title "+i,"host",{item:"noise/"+i});
await flush();
domSn.push(chatEl);domTurn.push(chatBtn);
ioCallback([{isIntersecting:true,target:chatEl}]);
await flush();
must(drawn==="\u8bd1:Detached chat panel answer"&&!chatBtn.hidden,"re-attached chat panel translated");
const onLabel=chatBtn.textContent;
clickHandler({target:chatBtn});
must(drawn==="Detached chat panel answer"&&chatBtn.textContent!==onLabel,"toggle back to original works after items eviction");
clickHandler({target:chatBtn});
must(drawn==="\u8bd1:Detached chat panel answer"&&chatBtn.textContent===onLabel,"toggle back to Chinese works");
domSn.length=0;domTurn.length=0;

// 5. Non-Chinese alsoCalled never inserts into texts, and Chinese search over >MAX_TEXTS tasks does not thrash or loop.
inChinese("Keep me during plain search","host");
await flush();
for(let i=0;i<2200;i++)alsoCalled("Plain search task number "+i,"host","");
for(let i=0;i<2200;i++)alsoCalled("English search task number "+i,"host","login");
must(inChinese("Keep me during plain search","host")==="\u8bd1:Keep me during plain search","non-Chinese alsoCalled does not evict cache");

const searchTasks=Array.from({length:2200},(_,i)=>"Search task title "+i);
const query="\u8bd1:Search task title 12";
let searchPasses=0,searchHits=0;
const taskSearch={};
function runSearch(){
  searchPasses++;
  alsoCalled("Another search box","host","\u767b\u5f55",taskSearch);
  must(searchPasses<100,"Chinese search must not infinite-loop");
  searchHits=searchTasks.filter((t,i)=>(alsoCalled(t,"host",query)+" "+alsoCalled("Task note "+i,"host")).includes(query)).length;
}
onTranslated=runSearch;
const beforeSearch=new Map(fetches);
runSearch();
await flush();
onTranslated=null;
let fetchedInSearch=0;
for(const t of searchTasks){
  const n=(fetches.get(t)||0)-(beforeSearch.get(t)||0);
  must(n<=1,"search title fetched at most once: "+t);
  if(n)fetchedInSearch++;
}
must(fetchedInSearch===1000,"search capped to MAX_SEARCH new entries");
must(searchHits>=1,"search finds translated matches");

const hugeTasks=Array.from({length:80},(_,i)=>"big search words ".repeat(3000)+i);
const hugeQuery="\u8bd1:big search words";
let hugePasses=0;
onTranslated=()=>{hugePasses++;must(hugePasses<50,"huge Chinese search must not loop");hugeTasks.forEach(t=>alsoCalled(t,"host",hugeQuery));};
const beforeHuge=new Map(fetches);
hugeTasks.forEach(t=>alsoCalled(t,"host",hugeQuery));
await flush();
onTranslated=null;
for(const t of hugeTasks)must((fetches.get(t)||0)-(beforeHuge.get(t)||0)<=1,"huge search title fetched at most once");

const repeatTitle="Repeated search target task",repeatQuery="\u767b\u5f55";
alsoCalled(repeatTitle,"host",repeatQuery);
await flush();
must(alsoCalled(repeatTitle,"host",repeatQuery)==="\u8bd1:"+repeatTitle,"initial repeated search hit");
alsoCalled(repeatTitle,"host","");
for(let i=0;i<2050;i++)inChinese("Evict repeat cache "+i,"host");
await flush();
must(alsoCalled(repeatTitle,"host")==="","repeated search target evicted");
alsoCalled(repeatTitle,"host",repeatQuery);
await flush();
must(alsoCalled(repeatTitle,"host",repeatQuery)==="\u8bd1:"+repeatTitle,"repeating Chinese query after clear re-fetches evicted title");

alsoCalled(repeatTitle,"host","denglu");
for(let i=0;i<2050;i++)inChinese("Evict pinyin cache "+i,"host");
await flush();
alsoCalled(repeatTitle,"host",repeatQuery);
await flush();
must(alsoCalled(repeatTitle,"host",repeatQuery)==="\u8bd1:"+repeatTitle,"repeating Chinese query after Pinyin input re-fetches evicted title");

const offlineTitle="Offline search target task";
failFetch=true;
alsoCalled(offlineTitle,"host",repeatQuery);
await flush();
must(alsoCalled(offlineTitle,"host",repeatQuery)==="","offline search stays empty");
failFetch=false;
alsoCalled("","","");
alsoCalled(offlineTitle,"host",repeatQuery);
await flush();
must(alsoCalled(offlineTitle,"host",repeatQuery)==="\u8bd1:"+offlineTitle,"re-searching after reset retries previously failed title");

// 6. Deferred trimPlaces keeps mounted data-sn spans and top spans from eager renders while evicting unmounted ones.
const mountedHtml=toRead("Mounted decision question text","host",{item:"ask/mounted"});
const mountedSn=mountedHtml.match(/data-sn="([^"]+)"/)?.[1];
const mountedEl=makeEl({sn:mountedSn},"Mounted decision question text");
const mountedBtn=makeEl({turn:"ask/mounted"});
domSn.push(mountedEl);domTurn.push(mountedBtn);
for(let i=0;i<1700;i++)toRead("Sidebar flood title "+i,"host",{item:"flood/"+i});
await flush();
must(mountedEl.textContent==="\u8bd1:Mounted decision question text","mounted span translated despite 1700-item flood");
must(!mountedBtn.hidden,"mounted button visible after flood");
clickHandler({target:mountedBtn});
must(mountedEl.textContent==="Mounted decision question text","mounted button toggles to original after flood");
clickHandler({target:mountedBtn});
must(mountedEl.textContent==="\u8bd1:Mounted decision question text","mounted button toggles back to Chinese after flood");
domSn.length=0;domTurn.length=0;

const eagerSns=[];
let discardedBefore="";
for(let i=0;i<1700;i++){
  const html=toRead("Overview task title "+i,"host");
  const sn=html.match(/data-sn="([^"]+)"/)?.[1];
  if(i<5)eagerSns.push(sn);
  if(i===5)discardedBefore=sn;
}
const topSpans=eagerSns.map((sn,i)=>makeEl({sn},"Overview task title "+i));
domSn.push(...topSpans);
await flush();
for(let i=0;i<5;i++){
  must(topSpans[i].textContent==="\u8bd1:Overview task title "+i,"top eager span translated: "+i);
  const againSn=toRead("Overview task title "+i,"host").match(/data-sn="([^"]+)"/)?.[1];
  must(againSn===eagerSns[i],"mounted top span keeps stable data-sn: "+i);
}
const discardedAfter=toRead("Overview task title 5","host").match(/data-sn="([^"]+)"/)?.[1];
must(discardedAfter!==discardedBefore,"unmounted eager span was evicted");
domSn.length=0;

const brief=await briefCard("host");
brief.html();
for(let i=0;i<1700;i++)toRead("Brief flood title "+i,"host");
await flush();
const briefSns=[...brief.html().matchAll(/data-sn="([^"]+)"/g)].map(m=>m[1]);
must(briefSns.length===2,"briefCard re-emits two data-sn spans");
const briefEls=briefSns.map(sn=>makeEl({sn}));
domSn.push(...briefEls);
await flush();
renew({querySelectorAll:()=>briefEls});
must(briefEls[0].textContent==="\u8bd1:Current brief status line"&&briefEls[1].textContent==="\u8bd1:Next brief action line","rebuilt brief HTML translates after eviction");
domSn.length=0;
const {called}=await import("./shown.js");
called({id:"critic",parent:"host",title:"Special review"});
await flush();
must(inChinese("Special review","critic")==="\u8bd1:Special review","chat title must use its own translation rules");

console.log("ok");
process.exit(0);
'''
        (self.folder/"try.js").write_text(script)
        run = subprocess.run([shutil.which("node"), "try.js"], cwd=self.folder, capture_output=True, text=True, timeout=30)
        self.assertEqual((run.returncode, run.stdout.strip(), run.stderr), (0, "ok", ""))


if __name__ == "__main__":
    unittest.main()
