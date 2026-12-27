"""Boundary cases with local records and no live controllers."""
from contextlib import nullcontext, redirect_stdout
from email.message import Message
import gzip
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from controller import bridge, chinese, context_stats, desk, door, gateway, handover, hook, media
from controller import seat, session, setup, stand_in, terminal, windows, workspaces
from empty_db import fresh_store
from hub import __main__ as cli
from hub import briefs, collaboration, config, crew, dashboard, deliveries, devices, engines, health, load, mcp
from hub import machine, metering, overview, projects, prompting, readonly, resources, server, store, system, usage, versions


class LocalStore(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"test.db")


class Records(LocalStore):
    def test_late_quota_does_not_restore_a_warning(self):
        now = 1800000000
        reset = now + 86400
        usage.observe_claude(self.store, {"seven_day": (5, reset)}, now)
        usage.observe_claude(self.store, {"seven_day": (95, reset)}, now - 30)
        week = usage.quota(self.store, now)["claude"]
        self.assertEqual((week["left"], week["at"]), (95, now))

    def test_delayed_poll_keeps_usage(self):
        now = 1800000000
        for at, amount in [(now-300, 10), (now, 83)]:
            readings = {"codex": {"rows": [usage.Counter("one", "demo", amount)]}}
            usage.save_sample(self.store, readings, {}, ["demo"], at)
        usage.save_sample(self.store, {}, {}, [], now-30)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT total(amount) FROM usage_increments").fetchone()[0], 73)

    def test_quota_at_clock_tolerance(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (5, now+86400)}, now+30)
        usage.observe_claude(self.store, {"seven_day": (5, now+86400)}, now)
        self.assertEqual(self.store.cache("usage/claude")[0], now+30)
        self.assertFalse(usage.quota(self.store, now)["claude"]["old"])
        usage.save_sample(self.store, {}, {"claude": None}, [], now)
        self.assertEqual(self.store.cache("usage/claude")[0], now+30)
        self.assertFalse(usage.quota(self.store, now)["claude"]["old"])
        self.assertTrue(usage.quota(self.store, now-1)["claude"]["old"])

    def test_delayed_partial_reading_keeps_stop(self):
        now = 1800000000
        usage.observe_claude(self.store, {"five_hour": (100, now+900)}, now)
        usage.observe_claude(self.store, {"seven_day": (13, now+86400)}, now-30)
        self.assertEqual(usage.spent(self.store, now).get("claude"), now+900)

    def test_future_collection(self):
        now = 1800000000
        with self.store.db(True) as db:
            db.execute("""INSERT INTO session_health(ref,space,name,role,provider,worked,busy,changed)
                          VALUES('one','host','desk','controller','claude',10,?,?)""", (now, now))
        self.store.cache_put(health.PASS, now+30, True)
        self.store.cache_put(health.CODEX_PASS, now+31, True)
        found = health.sessions(self.store, now)
        self.assertFalse(found["codex_ok"])
        self.assertEqual(found["sessions"][0]["worked"], 40)
        self.store.cache_put(health.PASS, now+31, True)
        self.assertIsNone(health.sessions(self.store, now)["sessions"][0]["worked"])

    def test_overview_age(self):
        self.store.cache_put("overview", 880.5, {"hardware": {"monitor": {"latest": None}}})
        with patch.object(dashboard.time, "time", return_value=1000):
            self.assertTrue(dashboard.health(self.store)["overview"]["fresh"])

    def test_busy_is_the_only_retry(self):
        busy = sqlite3.OperationalError()
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
        self.assertTrue(store.locked(busy, "send"))
        self.assertFalse(store.locked(sqlite3.OperationalError(), "send"))

    def test_task_history_keeps_its_place(self):
        rows = [{"at": n} for n in range(25)]
        page = collaboration.history_page("host", "task", "events", rows)
        self.assertEqual(page["events"], rows[1:])
        rows.append({"at": 25})
        older = collaboration.history_page("host", "task", "events", rows, page["cursor"])
        self.assertEqual(older["events"], [{"at": 0}])

    def test_long_version_keeps_full_receipt(self):
        card = {"title": "Demo", "space": "host"}
        with patch.object(deliveries, "receipt", return_value={"version": "v"*50, "path": "demo"}):
            deliveries.briefing(card, {}, [{}])
        self.assertIn("v"*37+"…", card["brief"])
        self.assertEqual(card["delivery"]["version"], "v"*50)

    def test_brief_keeps_total(self):
        items = [{"state": "open"} for _ in range(41)]
        with patch.object(briefs.todos, "open_work", return_value=dict(items=items, total=41, at=100)):
            result = briefs.chores(self.store, 100)
        self.assertEqual((len(result["open"]), result["total"]), (40, 41))

    def test_large_project_list(self):
        data = {"mcpServers": {"sample": {"command": "example"}}, "padding": " "*150000}
        (self.root/".mcp.json").write_text(json.dumps(data))
        self.assertEqual(mcp.brought(self.root)[0]["name"], "sample")

    def test_incomplete_motion(self):
        (self.root/"empty").touch()
        (self.root/"pet.json").write_text(json.dumps({"characters": {"cat": {
            "walk": {"file": "missing"}, "sleep": {"file": "empty"}}}}))
        self.assertEqual(server.pet_index(self.root)["characters"]["cat"], {})

    def test_default_page_keeps_asset_routes(self):
        self.assertIsNone(server.entry("/missing", {"ultra_default": True}))
        self.assertEqual(server.entry("/tasks", {"ultra_default": True}), server.ASSETS["/ultra"])

    def test_resume_99_messages(self):
        log = seat.Log(self.store)
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,100,1)",
                           [(str(i),) for i in range(100)])
        with patch.object(seat.time, "time", return_value=1234.5):
            start, *rest = seat.follow(log, None, lifetime=0, since=1)
        self.assertEqual(start["syncedAt"], 1234500)
        self.assertEqual(len(rest), 99)

    def test_workspace_retry_keeps_open_time(self):
        cfg = {"project_root": str(self.root)}
        body = dict(folder="garden", title="Garden", purpose="Plant\nseeds", fresh=True,
                    model=next(iter(engines.MODELS)), effort=next(iter(engines.EFFORTS)))
        with patch.object(workspaces.shifts, "current", return_value={"holder": "codex"}):
            with self.assertRaises(store.Problem) as error:
                workspaces.submit(self.store, cfg, "owner", body)
            self.assertEqual(error.exception.status, 409)
            ident = workspaces.submit(self.store, cfg, "owner", body, asked=1)["id"]
        with patch.object(workspaces.time, "time", return_value=123):
            workspaces.begin(self.store, ident)
        workspaces.begin(self.store, ident)
        self.assertEqual(workspaces.find(self.store, ident)["opened"], 123)
        with patch.object(workspaces.system, "discover", return_value=[dict(name="orchard", hidden=False)]):
            self.assertEqual(workspaces.folders(self.store, cfg), ["orchard"])

    def test_device_name_and_lifetime(self):
        origin = "https://hub.example.com"
        gate = door.Door(self.store, origin)
        out = io.StringIO()
        with patch.multiple(door, WAY="device", ORIGIN=origin), patch.object(config, "spoken", "en"):
            door.command(self.store, {"owners": ["owner"]}, Mock(remove=None, list=False), out)
        self.assertIn("10 minutes", out.getvalue())
        code = out.getvalue().split("#")[1].split()[0]
        self.assertEqual(list(map(len, code.split("-"))), [4, 4, 4])
        h = Mock(door=gate, headers=Message())
        h.server.store = self.store
        h.body.return_value = {"code": code}
        with patch.object(gate, "baked", return_value=()) as baked:
            door.DeviceHandler.sign_in(h)
            self.assertEqual(len(baked.call_args.args[0]), 43)
        number = devices.listing(self.store)[0]["id"]
        door.change(self.store, origin, number, dict(op="name", id=number, name="Tablet"))
        self.assertEqual(devices.listing(self.store)[0]["name"], "Tablet")

    def test_navigation_and_slow_links(self):
        gate = door.Door(self.store, "http://127.0.0.1:8080")
        h = Mock(door=gate, headers=Message(), command="GET")
        h.headers["Host"] = gate.host
        h.headers["Sec-Fetch-Site"] = "cross-site"
        h.headers["Sec-Fetch-Mode"] = "navigate"
        door.DeviceHandler.place(h)
        gate.open = {"late": (None, 1), "slow": (None, 3), "watch": (None, None)}
        with patch.object(door.time, "monotonic", return_value=2), patch.object(door, "end") as end:
            gate.tidy()
            end.assert_called_once_with("late")


class Messages(unittest.TestCase):
    def test_stop_during_intro_with_busy_store(self):
        d = desk.Desk("host", Mock())
        d.log = Mock(held=set())
        d.log.cancel.return_value = None
        d.tell = Mock()
        d.halted, d.preamble, d.halted_turn = True, desk.FIRST, 12
        d.handle({"type": "result"})
        self.assertEqual(d.log.held, {12})
        d.log.mark.assert_called_once()
        d.log.cancel.reset_mock()
        d.halted, d.halted_turn = True, 13
        d.handle({"type": "result"})
        d.log.cancel.assert_not_called()

    def test_quiet_seat_and_pending_stop(self):
        d = desk.Desk("host", Mock())
        d.log = Mock()
        d.log.state.return_value = {"state": "active"}
        d.log.open.return_value = False
        d.tell = Mock()
        d.interrupted()
        d.tell.assert_called_once()
        d.asked_to_stop, d.report = Mock(), Mock()
        d.ended, d.claimable = Mock(), Mock()
        d.wish = 1
        d.sent = time.monotonic() - desk.SILENT - 1
        with patch.object(desk.hook, "catch_up"):
            d.step(0)
        d.ended.assert_not_called()
        d.claimable.assert_not_called()

    def test_interrupted_turn_leaves_next_turn_alone(self):
        d = stand_in.StandIn("host", Mock())
        d.log = Mock()
        d.tell = Mock()
        d.active, d.halted = "old", True
        d.waiting, d.into = {"a": 1, "b": 2}, {"a": "old", "b": "new"}
        d.completed({"status": "interrupted", "id": "old"})
        d.log.stopped.assert_called_once_with(1)
        self.assertEqual(d.waiting, {"b": 2})

    def test_report_title(self):
        d = stand_in.StandIn("host", Mock())
        with patch.object(stand_in, "load_config", return_value={}), patch.object(stand_in.reports, "add") as add:
            d.tool("report_to_owner", dict(title="Ready", summary="All done"))
        self.assertEqual(add.call_args.args[-2:], ("Ready", "All done"))

    def test_bad_reply_shape(self):
        self.assertTrue(seat.Channel.reply(Mock(), [])["isError"])

    def test_color_does_not_hide_text(self):
        self.assertEqual(terminal.lit("\033[38;2;9;2;2mword"), "word")
        self.assertEqual(terminal.lit("\033[38;5;2mword"), "word")
        self.assertEqual(terminal.lit("\033[38;2mword"), "word")
        self.assertEqual(terminal.lit("\033[7mc\033[2mhint"), "")
        self.assertEqual(terminal.lit("a\033[7mb\033[2mhint"), "a")

    def test_retry_skipped_start(self):
        d = terminal.Terminal("host", Mock())
        d.initial, d.reset = (12,), False
        with patch.object(terminal.contexts, "live", return_value={"used": 90}), patch.object(terminal.contexts, "observe") as observe:
            d.ready_live()
            self.assertEqual(observe.call_args.args[2], 12)

    def test_send_limits_preserve_original(self):
        run = Mock(return_value=[{"ok": True}])
        g = gateway.Gateway(run)
        body = dict(ticket="a"*32, text="hello", model="", effort="", expectedTurn="b"*128, said="x"*16000)
        g.grants[body["ticket"]] = (time.monotonic()+60, "owner", "one")
        with self.assertRaises(store.Problem):
            list(g.send("owner", dict(body, said="x"*16001)))
        list(g.send("owner", body))
        self.assertEqual(run.call_args.args[0]["said"], body["said"])
        with self.assertRaises(store.Problem):
            list(g.send("owner", body))
        run.assert_called_once()

    def test_oldest_history_link_expires(self):
        g = gateway.Gateway(lambda payload: [{"cursor": "next"}])
        g.grants["page"] = (time.monotonic()+60, "owner", None)
        def page(cursor):
            event, = g.stream("owner", "history", dict(ticket="page", cursor=cursor))
            return event["cursor"]
        first = page("")
        for _ in range(256):
            page("")
        with self.assertRaises(store.Problem):
            page(first)

    def test_lane_compresses_only_once(self):
        h = Mock(headers={"Accept-Encoding": "gzip", "User-Agent": "Chrome/120"})
        for lane in (False, True):
            if lane:
                h.headers["X-Lane"] = "chat"
            h.wfile = io.BytesIO()
            write, end = gateway.OwnerHandler.lines(h)
            write(b"hello")
            end()
            data = h.wfile.getvalue()
            self.assertEqual(data if lane else gzip.decompress(data), b"hello")
        with self.assertRaises(store.Problem):
            gateway.OwnerHandler.lane(h, {"lane": "bad", "drop": 1})

    def post(self, action, body, g):
        raw = json.dumps(body).encode()
        h = Mock(path="/controller/"+action, headers=Message(), rfile=io.BytesIO(raw))
        h.headers["Content-Type"] = "application/json"
        h.headers["Content-Length"] = str(len(raw))
        h.entrance.return_value = g
        h.stored.return_value = None
        gateway.OwnerHandler.answer_post(h)
        h.fail.assert_not_called()
        return h.reply.call_args.args[0]

    def test_controller_routes_files_only_to_their_chat(self):
        payload = {"target": "studio", "text": "Check", "files": ["file"]}
        with patch.object(gateway, "bridged") as linked, patch.object(gateway, "opus") as seated, \
                patch.object(gateway, "worker") as worker, patch.object(bridge, "exchange") as remote, patch.object(seat, "exchange") as local:
            linked.return_value = True
            self.assertIs(gateway.controller(payload), remote.return_value)
            remote.assert_called_once_with(payload)
            linked.return_value, seated.return_value = False, True
            self.assertIs(gateway.controller(payload), local.return_value)
            local.assert_called_once_with(payload)
            seated.return_value = False
            self.assertIs(gateway.controller(payload), worker.return_value)
            worker.assert_called_once_with({"target": "studio", "text": "Check"})

    def test_steering_keeps_original_words_and_rechecks_a_duplicate(self):
        log = Mock()
        log.add.side_effect = [7, None]
        body = dict(text="Check"+seat.uploads.HEAD+"path", files=["file"], said=" Read ", expectedTurn="m3", request="one")
        first, = seat.serve(log, "chat", body)
        self.assertEqual(first, {"accepted": True, "turn": "m7", "steered": True})
        log.add.assert_called_once_with("owner", body["text"], [], attached=["file"], ref="send/one", said="Read", new_only=True)
        again, = seat.serve(log, "chat", body)
        self.assertIs(again, log.repeated.return_value)
        log.repeated.assert_called_once_with("one", "Check", [], ["file"])
        self.assertEqual(list(seat.serve(log, "chat", {"action": "stop", "expectedTurn": "m7"})), [log.stop.return_value])
        log.stop.assert_called_once_with("m7")

    def test_handover_limits_a_burst_without_silently_losing_orders(self):
        log = Mock()
        orders = [{"role": "owner", "text": str(i)+"x"*handover.WORDS} for i in range(51)]
        log.rows.side_effect = [[], orders]
        text = handover.unanswered(log, 10)
        lines = text.splitlines()[::2]
        self.assertEqual(len(lines), 51)
        self.assertTrue(all(line.endswith("(shortened)") for line in lines[:-1]))
        self.assertIn("Check with the owner", lines[-1])
        self.assertLess(len(text), 6*handover.WORDS)

    def test_send_receipt_and_stop_need_no_socket(self):
        gate = Mock()
        gate.stop.return_value = {"stopped": True}
        body = {"ticket": "ticket", "expectedTurn": "m9"}
        self.assertEqual(self.post("stop", body, gate), 200)
        self.assertEqual(gate.stop.call_args.args[1], body)
        gate.send.return_value = (row for row in [{"locked": True, "error": seat.BUSY}])
        self.assertEqual(self.post("send", {"text": "Check"}, gate), 423)
        gate.send.return_value = iter(())
        self.assertEqual(self.post("send", {"text": "Check"}, gate), 503)
        gate.send.side_effect = ValueError
        self.assertEqual(self.post("send", {"text": "Check"}, gate), 400)
        busy = sqlite3.OperationalError()
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch("sys.stderr"):
            gate.send.side_effect = busy
            self.assertEqual(self.post("send", {"text": "Check"}, gate), 423)
            gate.send.side_effect = sqlite3.OperationalError()
            self.assertEqual(self.post("send", {"text": "Check"}, gate), 503)

    def test_asset_skips_wait_and_keeps_the_original(self):
        gate = Mock()
        def asset(**extra):
            return self.post("asset", {"key": "one", "ticket": "ticket", **extra}, gate)
        gate.stream.return_value = iter([{"waiting": True}, {"error": "gone"}])
        self.assertEqual(asset(), 404)
        def stream(*args):
            yield {"waiting": True}
            yield {"mime": "image/png", "content": "YWJj"}
        gate.stream.side_effect = stream
        with patch.object(gateway.thumbnails, "small", side_effect=[None, b"png"]) as small:
            self.assertEqual(asset(), 200)
            small.assert_not_called()
            self.assertEqual(asset(small=True), 415)
            self.assertEqual(asset(small=True), 200)
            small.assert_called_with(b"abc")

    def test_file_send_disconnect(self):
        g = Mock()
        g.send.side_effect = OSError
        with patch.object(gateway.uploads, "pending", return_value=[{"id": 7}]), patch.object(gateway.uploads, "note", return_value="note"):
            self.assertEqual(self.post("send", {"files": [7]}, g), 503)
        self.assertEqual(g.send.call_args.args[2], [{"id": 7}])

    def test_archive_and_current_task_are_distinct(self):
        body = dict(target="host", action="preview", pin="a", image=0, archive=True, id="task")
        with patch.object(gateway, "extra") as extra:
            self.assertEqual(self.post("task", body, Mock()), 400)
            extra.assert_not_called()

    def test_wallpaper_too_large_before_read(self):
        h = Mock(headers=Message())
        h.headers["Content-Type"] = "application/json"
        h.headers["Content-Length"] = str(12*2**20+1)
        gateway.OwnerHandler.wallpaper(h)
        self.assertEqual(h.reply.call_args.args[0], 413)
        h.rfile.read.assert_not_called()

    def test_full_report_picture(self):
        h = Mock(command="GET", path="/reports/1/2")
        h.server.cfg = {}
        with patch.object(server.reports, "image", return_value=("image/png", b"data")) as image:
            server.Handler.handle_route(h)
            image.assert_called_once_with(h.server.store, "report_pictures", 1, 2, False)

    def test_read_only_views(self):
        with patch.object(server.files, "view", return_value={"items": []}) as view:
            self.assertEqual(server.api(None, {}, "owner", "GET", "/api/files/"+"a"*12, {}), {"items": []})
            view.assert_called_once()
        with patch.object(collaboration, "board") as board, self.assertRaises(store.Problem) as error:
            server.api(None, {}, "owner", "POST", "/api/ultra/host/test/messages", {})
        self.assertEqual(error.exception.status, 404)
        board.assert_not_called()

    def test_source_without_pin(self):
        with patch.object(session, "connect", return_value=nullcontext(Mock())), \
                patch.object(session.targets, "STUDIOS", {"demo": (Path("/srv/demo"), None)}), \
                patch.object(session.targets, "resolve", return_value="thread"), \
                patch.object(session, "current"), patch.object(session.feed, "page", return_value={"turns": []}):
            request = dict(action="history", target="demo", thread="thread", cursor=None)
            self.assertEqual(next(session.exchange(request)), {"turns": []})

    def test_host_policy(self):
        with patch.object(context_stats, "check_policy", return_value="matched"):
            self.assertEqual(context_stats.observed_policy("host", {}), "matched")

    def test_bridge_trims_only_within_input_limit(self):
        with patch.object(bridge, "Log") as log, self.assertRaises(store.Problem):
            bridge.say(None, {}, "demo", " "*200000+"a")
        log.return_value.add.assert_not_called()

    def test_handover_keeps_recent_end(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {"id": 1, "at": 1, "began": 2}
        db.execute.return_value.fetchall.return_value = []
        hub = Mock()
        hub.db.return_value = nullcontext(db)
        text = "x"*(4*handover.ANSWERS)+"!"
        with patch.multiple(handover, **{k: Mock(return_value="") for k in ("changes", "unanswered", "stopped")}), \
                patch.object(handover, "messages", return_value=text):
            note = handover.returning(hub, "host", dict(id=2, at=3, brief=""))
        self.assertTrue(note.rstrip().endswith("x"*(4*handover.ANSWERS-1)+"!"))
        self.assertNotIn(text, note)

    def test_brief_wait_ends_on_time_even_without_an_event(self):
        d = stand_in.StandIn("host", Mock())
        d.events.get = Mock(side_effect=[stand_in.queue.Empty, AssertionError("waited past deadline")])
        d.catch = Mock()
        with patch.object(time, "monotonic", side_effect=[10, 11, 11]):
            d.listen(1, lambda: False)
        d.store.duty.assert_called_once()
        d.catch.assert_called_once()

    def test_stand_in_call_keeps_notices(self):
        d = stand_in.StandIn("host", Mock())
        d.post = Mock()
        d.events.put((None, {"method": "notice"}))
        d.events.put((None, {"id": 1, "result": {"ok": True}}))
        d.events.put((None, None))
        self.assertEqual(d.call("initialize"), {"ok": True})
        self.assertEqual(d.later, [{"method": "notice"}])

    def test_interrupt_wait_before_brief(self):
        d = stand_in.StandIn("host", Mock())
        d.active = "one"
        d.call, d.catch, d.give_back = Mock(), Mock(), Mock()
        d.listen = Mock(side_effect=lambda *args: setattr(d, "stopping", True))
        d.finish()
        self.assertEqual(d.listen.call_args.args[0], 10)

    def test_recent_partial_message_survives_switch(self):
        d = terminal.Terminal("host", Mock())
        d.clear, d.record = Mock(), Mock()
        db = Mock()
        db.execute.return_value.fetchone.return_value = (100.5,)
        d.store.db.return_value = nullcontext(db)
        with patch.object(terminal.time, "time", return_value=3700):
            d.end()
        d.record.assert_called_once_with({"hook_event_name": "Cut"}, 100.5)


class Collection(LocalStore):
    def test_translation_day(self):
        prompting.add(self.store, "shown", "DeepSeek", 0, 300, 0, now=100)
        with patch.object(chinese.time, "time", return_value=86500):
            self.assertEqual(chinese.spent(self.store), 0)

    def test_one_paste_wrapper(self):
        text = '<pasted_content id="a"><pasted_content id="b">'+hook.MARK+"sample"
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": text}, now=123)
            self.assertEqual(db.execute("SELECT text FROM seat_messages").fetchone()[0], text)

    def test_window_expires_after_32_days(self):
        obs = context_stats.Observer("host", "sample", self.store.path, clock=lambda: 100+32*86400)
        self.store.cache_put(obs.latest, 99, [1000, 50, 2])
        obs._sync(load=True)
        self.assertFalse(obs.sample)
        self.store.cache_put(obs.latest, 100, [1000, 50, 2])
        obs._sync(load=True)
        self.assertEqual(obs.sample["lastInput"], 50)

    def test_slot_does_not_redate_available_counter(self):
        sources = {"grok": {"at": 201, "totals": {}}}
        self.store.cache_put("usage/grok-build", 100, {})
        with self.store.db(True) as db:
            usage.save_slots(db, "grok", {("demo", 50, "model"): [5, 0, 0, 0, 1]})
            usage.recorded(db, sources, 200)
        self.assertEqual(sources["grok"]["at"], 201)

    def test_wal_read_sees_latest_commit(self):
        path = self.root/"sample.db"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE sample(n)")
        self.assertEqual(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        looks, look = [], readonly.file_state
        with patch.object(readonly, "restrict_sqlite_writes") as restrict, \
                patch.object(readonly, "file_state", lambda file: looks.append((file.name, look(file))) or looks[-1][1]):
            self.assertEqual(readonly.read_rows(path, "SELECT n FROM sample"), [])
            self.assertFalse(restrict.called, looks)  # Failed on 2026-12-27 at 03:03 UTC for an unknown reason: the looks tell more.
        db.execute("INSERT INTO sample VALUES(7)")
        db.commit()
        with patch.object(readonly, "restrict_sqlite_writes") as restrict:
            self.assertEqual(readonly.read_rows(path, "SELECT n FROM sample"), [(7,)])
            restrict.assert_called_once()

    def test_mount_appears_on_second_look(self):
        (self.root/"7").mkdir()
        file = self.root/"7/mountinfo"
        file.write_text("")
        reader = resources.Reader(self.root)
        reader.projects = [{"name": "demo", "path": "/srv/demo"}]
        p = SimpleNamespace(pid=7, unit="docker-run", looks=1)
        self.assertIsNone(reader.mounted(p))
        file.write_text("1 2 3 /srv/demo /dir rw")
        p.looks += 1
        self.assertEqual(reader.mounted(p), "demo")

    def test_watch_checks_stalls_every_third_pass(self):
        reader = Mock()
        reader.look.return_value = {"open": {"cpu": 1}}
        watch = load.Watch(self.store, {}, reader)
        reader.hour.return_value = {}
        watch.queue, watch.search, watch.sessions_ok = Mock(return_value=[]), Mock(return_value=[]), True
        with patch.object(system, "discover", return_value=[]):
            for i in range(4):
                watch.look(100+i)
        self.assertEqual(watch.search.call_count, 2)

    def test_process_parents_stop_before_init(self):
        proc = self.root/"proc"
        (proc/"3").mkdir(parents=True)
        (proc/"3/cmdline").write_bytes(b"codex")
        (proc/"3/stat").write_text("3 (codex) S 1")
        def read(path):
            self.assertNotEqual(path.parent.name, "1")
            return system.read_text(path)
        with patch.object(projects, "read_text", read):
            _, rows, _ = projects.processes([], 100, proc)
        self.assertEqual(rows[0]["_lineage"], [3])

    def test_archived_plan_and_hot_cpu(self):
        sample = dict(at=100, cpu_temp_c=95, gpu_temp_c=96)
        data = dict(at=100, hardware=dict(monitor=dict(latest=sample), boots=[]), services=[], projects=[],
                    storage={"disks": []}, spool={"failed": 0}, plans=[dict(archived=True, status="active", target="1970-01-01", id=1, title="Old", updated=1, project=None)])
        alerts = dashboard.blockers(data, config.DEFAULTS, 100)
        self.assertEqual([a["key"] for a in alerts], ["cpu", "gpu"])
        self.assertEqual(alerts[0]["level"], alerts[1]["level"])

    def test_ended_task_uses_board_time(self):
        row = dict(id="a", owner="a", state="done", dropped=False, at=98, sign=90, ended=None, title="Done")
        rows, _ = overview.tasks(None, {}, "host", 100, {}, board=([row], []), asked=(set(), set(), {}))
        self.assertEqual(rows[0]["at"], 98)

    def test_host_assignment_and_long_title(self):
        task = dict(id="a", owner="host", state="active", association="job", updatedAt=10, title="plant trees "*20)
        link = dict(action="create", id="job", executor="worker", reviewer="review", dueAt=None)
        hub = Mock()
        hub.task_links.return_value = [link]
        with patch.object(collaboration, "board", return_value={"tasks": [task]}), \
                patch.object(collaboration, "roster", return_value={"reviewer": []}), \
                patch.object(deliveries, "submissions", return_value=({}, [])):
            _, entries, _ = collaboration.linked(hub, {}, "host", 100)
        card = entries[0][1]
        self.assertEqual(card["owner"], "worker")
        self.assertEqual(len(card["title"]), collaboration.room(110))

    def test_chat_without_task(self):
        worker = dict(space="host", chat="demo", task=None, name="", key="abc", busy=True)
        with patch.object(crew, "TARGETS", {"demo": SimpleNamespace(kind="agent", title="Demo")}):
            self.assertEqual(crew.join("host", [worker], [], [], [], 100)["total"], 1)

    def test_overview_counts_only_live_helpers(self):
        view = dict(total=1, running=1, rows=[{"ended": None}])
        with patch.multiple(overview, workspaces=lambda: ["host"], shown=lambda: [SimpleNamespace(id="host", parent=None)],
                            signals=Mock(), card=Mock(return_value={"crew": {"total": 1}})), \
                patch.object(overview.helpers, "view", return_value=view), patch.object(crew, "level"):
            result = overview.summary(self.store, {}, 100)
        self.assertEqual(result["spaces"][0]["crew"]["omitted"], 0)

    def test_late_jpeg_dimensions(self):
        # Two long metadata blocks before the frame header.
        block = b"\xff\xe2\xff\xe2"+bytes(65504)
        data = b"\xff\xd8"+block*2+b"\xff\xc0\x00\x11\x08\x00\x20\x00\x40"
        (self.root/"photo.jpg").write_bytes(data)
        info = media.described({"image": True}, Path("photo.jpg"), self.root)
        self.assertEqual((info["width"], info["height"]), (64, 32))

    def test_ignore_blank_and_comment_lines(self):
        (self.root/windows.LIST).parent.mkdir(parents=True, exist_ok=True)
        (self.root/windows.LIST).write_text("# notes/examples\n\noutput/\n")
        self.assertEqual(windows.own_list(self.root), (["output"], []))

    @unittest.skipIf(machine.WINDOWS, "systemd units")
    def test_service_folder_falls_back_for_relative_path(self):
        wanted = self.root/".config/systemd/user/default.target.wants"
        wanted.mkdir(parents=True)
        (wanted/"seat@demo.service").symlink_to("../seat@.service")
        with patch.object(system.os, "environ", {"XDG_CONFIG_HOME": "relative"}), patch.object(Path, "home", return_value=self.root):
            rows, _, _ = system.services({"services": []}, 100, run=Mock(side_effect=["", "", None]))
        self.assertEqual([r["unit"] for r in rows], ["seat@demo.service"])

    def test_metering_limits_parallel_reads(self):
        with patch.multiple(metering, discover=lambda cfg: [], coded=lambda: {}, attempt=Mock(), save_sample=Mock()), \
                patch.object(metering, "ThreadPoolExecutor") as pool:
            metering.collect(self.store, {"project_root": str(self.root)})
            pool.assert_called_once_with(max_workers=3)

    def test_restore_version_times_out(self):
        with patch.object(versions.subprocess, "run", side_effect=versions.subprocess.TimeoutExpired("git", 20)) as run:
            self.assertIsNone(versions.committed(self.root))
            self.assertEqual(run.call_args.kwargs["timeout"], 20)

    def test_first_project_and_manual_start(self):
        cfg = {"address": "http://127.0.0.1:8080"}
        with patch.multiple(setup, controllers=lambda: [], begun=lambda store: [], say=Mock(),
                            new_project=Mock(), by_hand=Mock()), patch.object(seat, "alive", return_value=True), \
                patch.object(setup.socket, "socket") as socket:
            probe = socket.return_value.__enter__.return_value
            probe.connect_ex.return_value = 1
            setup.begin(self.store, cfg, services=False, ready=True)
            setup.new_project.assert_called_once_with(self.store, cfg)
            probe.settimeout.assert_called_once_with(1)
            setup.by_hand.assert_called_once_with(self.store, cfg, [], [])

    def test_setup_keeps_existing_files_after_no(self):
        folder = self.root/"units"
        folder.mkdir()
        with patch.multiple(setup, UNITS=folder, yes=Mock(return_value=False), say=Mock()), \
                patch.object(workspaces, "systemctl", return_value=0) as ctl:
            self.assertIsNone(setup.units())
            self.assertEqual(list(folder.iterdir()), [])
            ctl.assert_not_called()

    def test_settings_offer_translation_once(self):
        data = dict(owners=["owner"], project_root="/srv/demo", sign_in="device", address="http://127.0.0.1:8190" if machine.WINDOWS else "https://hub.example.com")
        with patch.multiple(setup, checked_settings=lambda: data, ask=Mock(return_value=("zh", "Chinese")),
                            say=Mock(), write=Mock(), yes=Mock(return_value=True)), patch.object(config, "spoken", "en"):
            setup.settings()
            self.assertEqual(data["prompts"], "en")

    def test_account_step_can_update_ready_provider(self):
        row = SimpleNamespace(id="deepseek")
        with patch.multiple(setup, stands=lambda r: ("ready", None), service_issue=Mock(return_value=None),
                            tell=Mock(), scrub=Mock(), head=Mock(), say=Mock(), deepseek_key=Mock(), yes=Mock(return_value=True)):
            setup.connections(row)
            setup.deepseek_key.assert_called_once()
            self.assertEqual(setup.head.call_args.args[0], 3)

    def test_account_after_sign_in(self):
        program = Path("/srv/bin/example")
        row = SimpleNamespace(id="demo")
        with patch.multiple(setup, stands=Mock(side_effect=[("out", program), ("ready", program)]),
                            tell=Mock(), sign_in=Mock(), service_issue=Mock(return_value=None)), \
                patch.object(setup.providers, "folders", return_value=[program.parent]):
            self.assertEqual(setup.connect(row, services=True), "ready")

    @unittest.skipIf(machine.WINDOWS, "WSL and systemd")
    def test_wsl_drive_and_service_probe(self):
        self.assertFalse(setup.windows("Microsoft", True, "/mnt/c/demo")[1][0])
        with patch.object(workspaces.subprocess, "run", return_value=Mock(returncode=0)) as run:
            self.assertTrue(workspaces.managed())
            self.assertEqual(run.call_args.kwargs["timeout"], 3)

    def test_cli_explanation_and_server_choice(self):
        from hub import asks
        with patch.multiple(cli, load_config=lambda root: {"project_root": str(self.root)}, WAY="tailscale", serve=Mock()), \
                patch.object(asks, "explain", return_value={}) as explain, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["ask", "host", "--explain", "4", "Details"], self.root), 0)
            self.assertEqual(explain.call_args.args[-2:], (4, "Details"))
            self.assertEqual(cli.main(["serve"], self.root), 0)
            cli.serve.assert_called_once()

    def test_copy_reuses_base_and_keeps_large_board(self):
        folder = self.root/"demo"
        folder.mkdir()
        for name in ("board", "other"):
            (folder/name).write_bytes(bytes(101))
        rule = Mock(names=False)
        rule.more.return_value = []
        rule.added.return_value = rule.shut.return_value = False
        done = SimpleNamespace(returncode=0, stdout="base")
        with patch.multiple(stand_in, ACTING=self.root/"acting", LARGEST=100, TARGETS={"demo": SimpleNamespace(folder=folder)},
                            listed=lambda target: rule, lying=Mock(return_value=("start", ["board", "other"])), git=Mock(return_value=done)), \
                patch.object(stand_in.shifts, "kept", return_value=False), patch.object(handover, "board", return_value="board"):
            stand_in.git.side_effect = lambda *args, **kw: SimpleNamespace(returncode=0, stdout="") if "ls-tree" in args else done
            place = stand_in.prepare("demo", 1)
            self.assertEqual((place["tmp"]/"larger-files.txt").read_text(), "other\n")
            self.assertEqual(stand_in.prepare("demo", 1)["source"], "start")

    @unittest.skipIf(machine.WINDOWS, "Linux backup job")
    def test_copy_retention(self):
        from ops import second_copy as copy
        day = self.root/"2020-01-01"
        (day/"docs").mkdir(parents=True)
        file = day/"docs/note"
        file.write_text("ok")
        data = {"files": {"docs/note": copy.measure(file)}, "inode": day.stat().st_ino, "day": day.name, "format": "hub-copy-1"}
        (day/copy.LIST).write_text(json.dumps(data))
        with patch.object(copy, "keep", return_value=set()):
            copy.prune(self.root, copy.date(2020, 1, 2))
        self.assertFalse(day.exists())

    @unittest.skipIf(machine.WINDOWS, "Linux backup job")
    def test_bad_restore_day_exits_with_error(self):
        import os
        import runpy
        import subprocess
        import sys
        argv = ["second_copy", str(self.root), "--restore", "bad", str(self.root/"empty")]
        with patch.object(sys, "argv", argv), patch.multiple(os, umask=Mock(), nice=Mock(), sched_setaffinity=Mock()), \
                patch.object(subprocess, "run"), self.assertRaisesRegex(SystemExit, "YYYY-MM-DD"):
            with patch.dict(sys.modules):
                sys.modules.pop("ops.second_copy", None)
                runpy.run_module("ops.second_copy", run_name="__main__")

    def test_stand_in_start_clock(self):
        d = stand_in.StandIn("host", Mock(), spawn=Mock(side_effect=OSError))
        d.store.duty.return_value = dict(id=1, state="asked", tries=0)
        d.help, d.command, d.proof, d.give_back = Mock(), Mock(return_value=[]), Mock(), Mock()
        with patch.object(stand_in, "prepare", return_value={"files": self.root, "tmp": self.root}), \
                patch.object(stand_in, "codex_home", return_value=self.root), patch.object(time, "monotonic", return_value=100):
            d.start()
        self.assertEqual(d.limit, 160)

    def test_missing_time_sorts_last(self):
        rows = [{"id": "a"}, {"id": "b", "at": 5}]
        self.assertEqual(sorted(rows, key=collaboration.task_order), rows[::-1])

    def test_case_of_first_letter_only(self):
        table = [(re.compile("(.*)"), ["1"], "{1>}")]
        with patch.object(config, "answers", return_value=table):
            text = "demo"+chr(0x3002)
            self.assertEqual(config.english(text), "Demo"+chr(0x3002))
