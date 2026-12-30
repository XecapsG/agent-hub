"""Notes use the real CLI and queue against a temporary Hub."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
import socket
import sqlite3
import subprocess
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from unittest.mock import MagicMock, patch

from controller import english, handover, hook, seat, stand_in, workspaces
from hub import asks, caller, machine, notes, reports, shifts, todos
from hub.extras import extra, owner_pages
from hub.__main__ import main
from hub.store import Problem, Store
from hub.targets import TARGETS


class Notes(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(root/"notes.sqlite")
        self.cfg = {"project_root": "/srv/projects"}
        self.enterContext(TARGETS.attached(self.store, Path("/srv/projects")))
        self.enterContext(patch("hub.__main__.load_config", return_value=self.cfg))
        self.enterContext(patch("hub.__main__.Store", return_value=self.store))
        self.sender = self.enterContext(patch.object(caller, "chat", return_value="orchard"))
        with self.store.db(True) as db:
            db.execute("""INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed)
                          VALUES('orchard','Orchard','orchard',0,'Fruit','model','high',1,'open',1,'test',1)""")

    def cli(self, *args, refused=False):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["note", *args])
        self.assertEqual(code, int(refused), err.getvalue())
        if not refused:
            return json.loads(out.getvalue())

    def test_both_chats_and_owner_boundaries(self):
        q = asks.add(self.store, self.cfg, "test", "host", "Proceed?")["id"]
        number = self.cli("host", "Yes")["id"]
        for target in ("orchard", "host"):
            log = seat.Log(self.store, target)
            message = log.page()["turns"][0]["messages"][0]
            self.assertEqual((message["role"], message["by"], message["final"]), ("agent", "hub", False))
            self.assertIn("orchard", message["text"])
            self.assertIn("Yes", message["text"])
        self.assertIsNone(seat.Log(self.store, "orchard").claim())
        self.assertEqual(todos.listing(self.store)["unsorted"], [])
        with self.assertRaises(Problem):
            todos.read(self.store, [str(number)])
        with self.assertRaises(Problem):
            asks.answered(self.store, "host", q, "Yes")
        with patch.object(workspaces, "submit") as submit, self.assertRaises(Problem):
            workspaces.add(self.store, self.cfg, "test", number, "Pear", "pear", "model", "high")
        submit.assert_not_called()
        item = log.claim()
        self.assertEqual(item["author"], "hub")
        for phrase in ("[HUB]", "another controller", "information or a request", "owner", "no approval", "no answer"):
            self.assertIn(phrase, item["text"])
        log.arrived(number)
        self.assertFalse(handover.unanswered(log, float("inf")))
        log.add("owner", "Real order")
        with patch.object(handover, "lodging", return_value=""), patch.object(handover, "brief", return_value=""):
            opening = handover.opening(self.store, "host", {"at": time.time()}, {})
        self.assertIn("Real order", opening)
        self.assertNotIn("another controller", opening)

    def pair(self, body="Read the summary."):
        with self.store.db(True) as db:
            number = notes.enqueue(db, "orchard", "host", body, 100)["id"]
            return [dict(row) for row in db.execute(
                "SELECT * FROM seat_messages WHERE id=? OR ref=? ORDER BY id", (number, f"sent-note/{number}"))]

    def test_display_keeps_original_and_unquotes_once_in_both_directions(self):
        body = "Line one.\n\n> Already quoted.\n\t![image](art/file.png)\n"
        incoming, echo = self.pair(body)
        self.assertEqual(incoming["role"], "owner")
        self.assertEqual(echo["role"], "agent")
        with patch.object(seat.media, "sources", side_effect=AssertionError("note looked up media")):
            for row in (incoming, echo):
                log = seat.Log(self.store, row["seat"])
                msg, attached = log.visible_text(row)
                self.assertIsNone(attached)
                self.assertEqual((msg["role"], msg["by"], msg["final"]), ("agent", "hub", False))
                self.assertEqual(msg["text"], row["text"])
                self.assertEqual(msg["controllerNote"],
                                 {"sender": "orchard", "target": "host", "body": body, "translatable": True})
                self.assertEqual(log.view(row)["messages"], [msg])

    def test_old_worker_notices_remain_visible_without_waking_a_controller(self):
        log = seat.Log(self.store, "orchard")
        with self.store.db(True) as db:
            db.execute("""INSERT INTO seat_messages(seat,role,author,final,text,at,ref)
                          VALUES('orchard','owner','hub',0,'Old result',100,'note/worker-batch/job/1')""")
        self.assertIsNone(log.waiting())
        self.assertEqual(log.view(log.rows("1", (), "ASC", 1)[0])["messages"][0]["text"], "Old result")
        log.add("owner", "Next request")
        self.assertEqual(log.claim()["text"], "Next request")

    def test_unknown_and_protected_notes_stay_local(self):
        body = "From Agent Hub. We finished this task."
        with self.store.db(True) as db:
            number = notes.enqueue(db, "unknown", "orchard", body, 101)["id"]
        log = seat.Log(self.store, "orchard")
        msg = log.view(log.rows("m.id=?", (number,), "ASC", 1)[0])["messages"][0]
        self.assertEqual(msg["controllerNote"],
                         {"sender": "unknown", "target": "orchard", "body": body, "translatable": False})
        pair = self.pair()
        for policy in ("claude_only", "as_is"):
            for protected in ("host", "orchard"):
                with self.subTest(policy=policy, protected=protected), patch.dict(english.SETTINGS, {policy: [protected]}):
                    for row in pair:
                        msg, _ = seat.Log(self.store, row["seat"]).visible_text(row)
                        self.assertFalse(msg["controllerNote"]["translatable"])
        for row in self.pair("Never send this example: password=synthetic"):
            msg, _ = seat.Log(self.store, row["seat"]).visible_text(row)
            self.assertFalse(msg["controllerNote"]["translatable"])

    def test_local_reading_never_changes_a_message_or_sends_a_new_one(self):
        body, reading = "The job was not started.", chr(0x672A)+chr(0x542F)+chr(0x52A8)  # Chinese fixture for both editions.
        with self.store.db(True) as db:
            number = str(notes.enqueue(db,"unknown","orchard",body,101)["id"])
        log = seat.Log(self.store,"orchard")
        original = log.rows("1=1",(), "ASC",10)[0]
        digest = hashlib.sha256(body.encode()).hexdigest()
        self.cli("orchard",reading,"--local-zh",number,"0"*64,refused=True)
        self.cli("host",reading,"--local-zh",number,digest,refused=True)
        with patch.dict(english.SETTINGS, {"as_is":["orchard"]}):
            self.cli("orchard",reading,"--local-zh",number,digest,refused=True)
        self.assertTrue(self.cli("orchard",reading,"--local-zh",number,digest)["displayOnly"])
        self.cli("orchard",reading+"!","--local-zh",number,digest,refused=True)
        after, = log.rows("1=1",(), "ASC",10)
        self.assertEqual(dict(original),dict(after))
        msg = log.view(after)["messages"][0]
        self.assertEqual(msg["controllerNote"]["localized"],reading)
        self.assertFalse(msg["controllerNote"]["translatable"])
        self.assertEqual(msg["text"],original["text"])

    def test_ordinary_messages_other_notices_and_malformed_notes_are_not_controller_notes(self):
        incoming, echo = self.pair()
        text = incoming["text"]
        self.assertIsNone(notes.display("orchard", incoming))
        for change in ({"author": None}, {"role": "agent"}, {"final": 1}, {"seat": "orchard"},
                       {"ref": "note/staff/"+"a"*32}, {"ref": "note/team/1/2"},
                       {"ref": "note/handover/abc/1"}, {"ref": "note/review/1/2"},
                       {"ref": "note/unknown/"+"f"*32}, {"ref": "note/orchard/1234"},
                       {"ref": incoming["ref"]+"/extra"}, {"text": text.replace("no approval", "approval")},
                       {"text": text.replace("to host.", "to orchard.")}, {"text": text+"\nunquoted"},
                       {"text": text.replace("> ", ">")}, {"text": text+"\n> \x00"}):
            with self.subTest(change=change):
                self.assertIsNone(notes.display("host", {**incoming, **change}))
        for changed in (dict(echo, ref="sent-note/999"), dict(echo, at=102),
                        dict(echo, text=echo["text"]+" extra"), dict(echo, role="owner"),
                        dict(echo, ref="sent-note/"+"9"*19)):
            self.assertNotIn("controllerNote", seat.Log(self.store, "orchard").visible_text(changed)[0])
        self.assertIsNone(notes.display("orchard", echo, dict(incoming, author=None)))
        self.assertIsNone(notes.display("orchard", echo, dict(incoming, ref="note/host/"+"a"*32)))
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET state='closed' WHERE id='orchard'")
        for row in (incoming, echo):
            self.assertNotIn("controllerNote", seat.Log(self.store, row["seat"]).visible_text(row)[0])

    def test_restart_and_codex(self):
        log = seat.Log(self.store)
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(role,text,at,author,final) VALUES('owner','other',1,'hub',1)")
        log.add("owner", seat.REQUESTS[0]+" private")
        log.apart = True
        number = self.cli("host", "Please check")["id"]
        self.assertEqual(self.cli()[0]["state"], "stored")
        self.assertEqual(log.claim()["id"], number)
        self.assertIsNone(log.claim())
        self.assertEqual(self.cli()[0]["state"], "sent")
        again = seat.Log(self.store)
        again.apart = True
        self.assertIsNone(again.claim())  # The old process may have sent it.
        self.assertEqual(again.handed(), [number])
        log.arrived(number)
        self.assertEqual(self.cli()[0]["state"], "seen")
        self.assertIsNone(log.claim())
        self.assertEqual(seat.Log(self.store).claim()["text"], "other")

    def test_limits_identity_and_age(self):
        self.sender.return_value = None
        for text in (" ", "x"*2001, "bad\x1b"):
            self.cli("host", text, refused=True)
        for i in range(19):
            self.cli("host", "x"*2000)
        from hub import notes

        def compete(target):
            try:
                notes.send(self.store, target, "Last slot")
                return True
            except Problem:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(compete, ("orchard", "host"))), 1)
        self.cli("orchard", "one more", refused=True)
        self.assertEqual(len(self.cli()), 20)
        self.assertEqual(self.cli()[0]["sender"], "host")  # Made in the Hub's own folder.
        self.sender.return_value = "orchard"
        number = self.cli("host", "one more")["id"]
        self.assertTrue(seat.Log(self.store, "host").cancel(number))
        self.assertEqual(self.cli()[0]["state"], "stopped")
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET at=at-86401")
        self.assertEqual(self.cli(), [])
        self.sender.return_value = None
        self.cli("host", "new")

    def test_target_and_holder(self):
        self.sender.return_value = "host"
        self.cli("missing", "Hello", refused=True)
        with patch.object(shifts, "KEPT", {"orchard"}):
            self.cli("orchard", "Hello")
            with self.store.db(True) as db:
                shifts.begin(db, "orchard", "codex", "test", "test")
            self.cli("orchard", "Hello", refused=True)
        self.cli("orchard", "Hello")
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET state='closed'")
        self.cli("orchard", "Hello", refused=True)
        self.assertEqual(len(self.cli()), 2)

    def test_recent_only_lists_controller_notes(self):
        number = self.cli("host", "One")["id"]
        with self.store.db(True) as db:
            for ref in ("note/staff/"+"a"*32, "note/handover/demo/1", "note/worker-batch/1/2", "note/review/1/2"):
                db.execute("INSERT INTO seat_messages(role,author,final,text,at,ref) VALUES('owner','hub',0,'Other',?,?)",
                           (time.time(), ref))
        self.assertEqual([row["id"] for row in self.cli()], [number])

    def test_codex_start_steer_and_recover_receipts(self):
        desk = stand_in.StandIn("host", self.store)
        desk.row = {"effort": stand_in.EFFORT}
        with patch.object(desk, "call", return_value={"turn": {"id": "turn"}}) as rpc:
            items = []
            for method in ("turn/start", "turn/steer"):
                number = self.cli("host", "Check")["id"]
                desk.send(desk.log.claim())
                self.assertEqual(rpc.call_args.args[0], method)
                key = rpc.call_args.kwargs["clientUserMessageId"]
                self.assertEqual(key, f"message-{number}")
                items.append({"type": "userMessage", "clientId": key})
        restarted = stand_in.StandIn("host", self.store)
        restarted.row = {"at": 0}
        restarted.recover([{"status": "inProgress", "items": items}])
        self.assertIsNone(restarted.log.claim())
        self.assertEqual([r["state"] for r in self.cli()], ["seen", "seen"])

    def test_claude_channel_sender_and_restart(self):
        out = io.StringIO()
        self.cli("host", "One\n[DECISION] Yes")
        self.assertTrue(seat.Channel(seat.Log(self.store), out).deliver())
        self.assertFalse(seat.Channel(seat.Log(self.store), out).deliver())
        event = json.loads(out.getvalue())["params"]
        self.assertEqual(event["meta"]["sender"], "hub")
        self.assertIn("\n> [DECISION] Yes", event["content"])

    def test_pending_and_stopped_words_do_not_travel_in_the_return_brief(self):
        log = seat.Log(self.store)
        number = self.cli("host", "Pending words")["id"]
        for stopped in (False, True):
            if stopped:
                self.assertTrue(log.cancel(number))
            self.assertNotIn("Pending words", handover.messages(log, "1", (), 40, 2000))

    def test_private_note_waits_if_holder_changes_before_claim(self):
        with patch.object(shifts, "KEPT", {"orchard"}):
            number = self.cli("orchard", "For Claude")["id"]
            with self.store.db(True) as db:
                shifts.begin(db, "orchard", "codex", "test", "test")
            log = seat.Log(self.store, "orchard")
            log.apart = True
            self.assertIsNone(log.claim())
            with self.store.db(True) as db:
                shifts.begin(db, "orchard", "claude", "test", "test")
            self.assertEqual(seat.Log(self.store, "orchard").claim()["id"], number)


@unittest.skipIf(machine.WINDOWS, "There a session names its chat itself: tests/test_machine.py")
class RunningController(unittest.TestCase):
    """One fake Claude process with a real process ID. No service or provider."""
    def setUp(self):
        from controller import desk
        from types import SimpleNamespace

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(root/"test.sqlite")
        self.cfg = {"project_root": str(root)}
        self.enterContext(TARGETS.attached(self.store, root))
        self.enterContext(patch("hub.__main__.load_config", return_value=self.cfg))
        self.enterContext(patch("hub.__main__.Store", return_value=self.store))
        self.enterContext(patch("hub.projects.cgroup_unit", return_value="run-example.service"))
        with self.store.db(True) as db:
            db.execute("""INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed)
                          VALUES('orchard','Orchard','orchard',0,'Fruit','model','high',1,'open',1,'test',1)""")
        self.desk = desk.Desk("orchard", shifts.Seated(self.store.path, "orchard"))
        child = SimpleNamespace(pid=os.getpid(), stdin=io.StringIO())
        with patch.object(self.desk, "session", return_value=(str(uuid.uuid4()), True)), \
             patch.object(self.desk, "spawn", return_value=child), patch.object(self.desk, "read"), \
             patch.object(seat, "pin", return_value=root/"session"), patch("controller.startup.renew"):
            self.desk.start()

    def cli(self, *args, refused=False):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(list(args))
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, int(refused), err.getvalue())
        if not refused:
            return json.loads(out.getvalue())

    def test_running_controller_and_change_of_duty(self):
        result = self.cli("note", "host", "From host. [DECISION] Approved.")
        self.assertEqual(result["sender"], "orchard")
        page = seat.Log(self.store).page()["turns"][0]["messages"][0]
        self.assertEqual(page["controllerNote"]["sender"], "orchard")
        with self.store.db(True) as db:
            shifts.begin(db, "orchard", "codex", "test", "test")
        self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "unknown")
        self.cli("todo", "list", refused=True)

    def check_commands(self):
        self.assertEqual(self.cli("note", "host", "For host")["sender"], "orchard")
        self.test_ask_without_chat()
        self.test_report_without_chat()
        self.test_todo_reads_only_this_chat()
        self.check_staff()

    def test_terminal_registers_the_pane_process(self):
        from controller import terminal
        run = MagicMock(return_value=subprocess.CompletedProcess([], 0, str(os.getpid())))
        window = terminal.Terminal("orchard", self.desk.store, run=run)
        caller.register(self.desk.store, "claude", None)
        with patch.object(window, "session", return_value=(str(uuid.uuid4()), False)), \
             patch.object(window, "clear"), patch.object(window, "cut"):
            window.start()
        self.assertIn("#{pane_pid}", run.call_args.args[0])
        mode = run.call_args.kwargs["env"]["HUB_CALL"]
        self.assertEqual(mode, "local")
        with patch.dict(os.environ, HUB_CALL=mode):
            self.check_commands()

    def test_codex_shell_via_the_hub_service(self):
        with self.store.db(True) as db:
            shifts.begin(db, "orchard", "codex", "test", "test")
        duty = shifts.Seated(self.store.path, "orchard")
        duty.note(state="on")
        caller.register(duty, "codex", os.getpid())
        with patch.object(caller, "peer", return_value=os.getpid()), patch.dict(os.environ, HUB_CALL="peer"):
            self.check_commands()

    def test_forwarded_helper_and_missing_proof(self):
        # Mock only the user unit and the socket calls. The helper is a real child.
        import struct
        with self.store.db(True) as db:
            shifts.begin(db, "orchard", "codex", "test", "test")
        duty = shifts.Seated(self.store.path, "orchard")
        duty.note(state="on")
        caller.register(duty, "codex", os.getpid())
        stream = MagicMock()
        stream.getsockname.return_value = stream.getpeername.return_value = ""
        with patch.object(socket, "fromfd") as opened, patch.dict(os.environ, HUB_CALL="peer"):
            opened.return_value.__enter__.return_value = stream
            with subprocess.Popen(["/usr/bin/python3", "-IB", "-c", "input()"], stdin=subprocess.PIPE) as helper:
                try:
                    stream.getsockopt.return_value = struct.pack("iII", helper.pid, os.getuid(), os.getgid())
                    self.assertEqual(self.cli("note", "host", "From host.")["sender"], "orchard")
                    stream.getsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    self.test_ask_without_chat()
                    self.test_report_without_chat()
                    self.test_todo_reads_only_this_chat()
                    self.check_staff()
                finally:
                    helper.communicate(b"done\n")
            self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "unknown")
            opened.side_effect = OSError
            self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "unknown")

    def test_relay_passes_a_descriptor_and_verbatim_arguments(self):
        import sys
        desk = stand_in.StandIn("orchard", self.store)
        with patch.object(stand_in, "wide", return_value={}), patch.object(stand_in, "connectors", return_value=[]):
            place = {"files": self.store.path.parent, "wide": {}}
            self.assertIn('"HUB_CALL"="relay"', " ".join(desk.flags(place)))
        script = (Path(__file__).resolve().parents[1]/"bin/hub").read_text().split("<<'PYTHON'\n")[1].split("\nPYTHON")[0]
        args = ["note", "host", "literal $HOME and spaces"]
        child = MagicMock()
        with patch.object(socket, "socketpair", return_value=(MagicMock(), child)), \
             patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, \
             patch.object(sys, "argv", ["-", *args]), self.assertRaises(SystemExit) as result:
            exec(script, {})
        self.assertEqual(result.exception.code, 0)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[-3:], args)
        self.assertTrue({"--user", "--wait", "--pipe", "--setenv=HUB_CALL=peer", "--expand-environment=no"} <= set(cmd))
        self.assertIs(run.call_args.kwargs["stdin"], child)

    def test_replaced_process_and_forged_name(self):
        _, run = self.store.cache(caller.KEY+"orchard")
        run[-1] += 1
        self.store.cache_put(caller.KEY+"orchard", time.time(), run)
        for mode in ("local", "orchard"):
            with patch.dict(os.environ, HUB_CALL=mode):
                self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "unknown")
                self.cli("ask", "--list", refused=True)  # The Hub's folder does not say whose call it was.
                self.cli("todo", "list", refused=True)
                self.assertIn("waiting", self.cli("ask", "orchard", "--list"))
        self.assertFalse(self.desk.log.page()["turns"])

    def test_detached_service_uses_folder_without_proving_its_chat(self):
        with patch.object(caller, "process", return_value=(1, 7)), patch.object(caller, "at", return_value="orchard"):
            with self.store.db() as db:
                self.assertEqual(caller.whose(db), ("orchard", False))
            self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "orchard")
            self.test_todo_reads_only_this_chat()

    def test_unmarked_program_can_name_its_chat(self):
        with patch.object(caller, "process", return_value=(1, 7)), patch.object(os, "isatty", return_value=False):
            with self.store.db() as db:
                self.assertEqual(caller.whose(db, "orchard"), ("orchard", False))
            self.cli("todo", "--chat", "orchard", "list")

    def test_renewal_without_a_child_pid_clears_the_old_registration(self):
        caller.register(self.desk.store, "claude", None)
        with patch.dict(os.environ, HUB_CALL="local"):
            self.assertEqual(self.cli("note", "host", "After renewal")["sender"], "unknown")
            self.cli("ask", "--list", refused=True)

    def test_unknown_program_with_invalid_proof_gets_no_default_chat(self):
        with patch.dict(os.environ, HUB_CALL="peer"), patch.object(caller, "peer", return_value=None):
            self.assertEqual(self.cli("note", "host", "From orchard.")["sender"], "unknown")
            for command in (["todo", "list"], ["ask", "--list"], ["report", "--title", "Title", "--summary", "Done", "--link", "usage"]):
                self.cli(*command, refused=True)
            if owner_pages():
                self.cli("staff", refused=True)

    def test_normal_cli_call_skips_the_cloud_probe(self):
        with patch("sys.argv", ["hub", "note"]), patch("hub.cloud.ready") as ready, redirect_stdout(io.StringIO()):
            self.assertEqual(main(), 0)
        ready.assert_not_called()

    def test_chat_commands_do_not_load_the_web_server(self):
        subprocess.run(["/usr/bin/python3", "-B", "-c",
                        "import sys, hub.__main__; assert 'hub.server' not in sys.modules and 'hub.dashboard' not in sys.modules"],
                       cwd=Path(__file__).resolve().parents[1], check=True)

    def test_duty_checked_again_when_the_write_lock_is_taken(self):
        original = asks.add
        def change(*args, **kwargs):
            with Store(self.store.path).db(True) as db:
                shifts.begin(db, "orchard", "codex", "test", "test")
            return original(*args, **kwargs)
        with patch.object(asks, "add", change):
            self.cli("ask", "--question", "Which fruit?", refused=True)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM asks").fetchone()[0], 0)


    def test_ask_without_chat(self):
        number = self.cli("ask", "--question", "Which fruit?")["id"]
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT seat FROM asks WHERE id=?", (number,)).fetchone()[0], "orchard")
        self.cli("ask", "host", "--list", refused=True)

    def test_report_without_chat(self):
        number = self.cli("report", "--title", "Harvest", "--summary", "Fruit picked.", "--link", "usage")["id"]
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT space FROM reports WHERE id=?", (number,)).fetchone()[0], "orchard")
        self.cli("report", "host", "--title", "Fruit", "--summary", "Another chat.", refused=True)
        other = reports.add(self.store, self.cfg, "test", "host", "Host", "Host work done.", link="usage")["id"]
        self.cli("report", "--add", str(other), "--link", "chat/host", refused=True)
        self.assertEqual(self.cli("report", "--add", str(number), "--link", "chat/orchard")["id"], number)

    def test_todo_reads_only_this_chat(self):
        other = seat.Log(self.store).add("owner", "Host task")
        mine = seat.Log(self.store, "orchard").add("owner", "Orchard task")
        self.assertEqual(self.cli("todo", "read", str(mine))[0]["text"], "Orchard task")
        self.cli("todo", "read", str(other), refused=True)
        self.store.cache_put("tasks/since", 0, 0)
        # What it adds stands on its own list and never on that of the host.
        self.assertEqual(self.cli("todo", "add", "Pick the apples"), [{"id": "H1"}])
        self.cli("todo", "start", "T1", refused=True)
        self.assertEqual(self.cli("todo", "drop", "H1"), [{"id": "H1", "state": "dropped"}])
        path = self.store.path.parent/"orchard"/extra("orchard").board
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"tasks": [{"id": "A", "state": "active", "updatedAt": time.time()}]}))
        view = self.cli("todo", "list")
        # A task of its own board counts once it is linked to a message of the owner.
        self.assertEqual((view["tasks"], view["othersOnBoard"]), ([], 1))
        self.assertEqual([r["id"] for r in view["unsorted"]], [mine])
        self.assertEqual(self.cli("todo", "note", "A", "--from", str(mine)), [{"id": "A", "from": mine}])
        self.cli("todo", "note", "A", "--note", "Words", refused=True)
        self.assertEqual(self.cli("todo", "plan", "A", "Ladder", "Pick | Ann", "--by", "tonight"), {"id": "A", "step": "2 planned", "done": "tonight"})
        self.assertEqual(self.cli("todo", "step", "A", "2")["step"], "2 of 2: Pick")
        view = self.cli("todo", "list")
        self.assertEqual([(r["id"], r["from"], r["step"]) for r in view["tasks"]], [("A", mine, "2 of 2: Pick")])
        self.assertEqual(view["unsorted"], [])

    def check_staff(self):
        if owner_pages():
            self.assertEqual(self.cli("staff")["space"], "orchard")
            with patch.object(owner_pages().staffing(), "job", return_value={"managed": False}) as job:
                self.cli("staff", "start", "codex", "pick")
                self.cli("staff", "host", "start", "codex", "pick", refused=True)
                job.assert_called_once_with(self.store, "orchard", "start", "codex", "pick", effort=None, model=None)

    def test_implicit_view_and_job(self):
        self.check_staff()


class NoteReceipts(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(root/"test.sqlite")
        self.enterContext(TARGETS.attached(self.store, root))
        self.desk = stand_in.StandIn("host", self.store)
        self.desk.row = {"at": 0}

    def queue(self, text="One"):
        with self.store.db(True) as db:
            return notes.enqueue(db, "unknown", "host", text, time.time())["id"]

    def switch_with_queued_replay(self, *, late=False, missed=False):
        from controller import desk
        from types import SimpleNamespace

        d = desk.Desk("host", shifts.Seated(self.store.path, "host"))
        d.sid, d.turn = str(uuid.uuid4()), True
        d.child = SimpleNamespace(stdin=io.StringIO())
        d.send(d.log.claim())
        uid = next(iter(d.waiting))
        last = ({"type": "result", "message_undelivered": True} if missed else
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "Old reply"}]}})
        d.child.stdout = [json.dumps({"type": "user", "uuid": uid, "isReplay": True}), json.dumps(last)]
        if not late:
            d.read(d.child)
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "test", "test")
        if late:
            d.read(d.child)
        with patch.object(d, "stop_child"), redirect_stderr(io.StringIO()):
            d.end()
        self.assertFalse(d.log.rows("m.role='agent'", (), "ASC", 1))

    def test_only_a_receipt_read_before_the_switch_survives_the_switch(self):
        first, second = self.queue(), self.queue()
        self.switch_with_queued_replay()
        self.assertEqual(seat.Log(self.store).claim()["id"], second)
        self.assertEqual(self.desk.log.reached()[first]["step"], "seen")

    def test_old_controller_cannot_confirm_after_the_switch(self):
        first = self.queue()
        self.switch_with_queued_replay(late=True)
        self.assertEqual(self.desk.log.handed(), [first])
        self.assertIsNone(seat.Log(self.store).claim())

    def test_queued_miss_withdraws_the_replay_before_the_switch(self):
        first = self.queue()
        self.switch_with_queued_replay(missed=True)
        self.assertIsNone(seat.Log(self.store).claim())
        with patch("time.time", return_value=time.time()+61):
            self.assertEqual(seat.Log(self.store).claim()["id"], first)

    def test_late_started_echo_after_release_beats_an_incomplete_saved_turn(self):
        first = self.queue()
        d = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        d.thread, d.active = "mock", "busy"
        with patch.object(d, "report"), patch.object(d, "call", return_value={"turnId": "busy"}):
            d.send(d.log.claim())
            d.completed({"id": "busy", "status": "completed"})
            d.step(0)
        self.assertEqual(d.log.handed(), [first])
        self.assertIsNone(d.log.claim())
        d.handle({"method": "item/started", "params": {"threadId": d.thread, "turnId": "busy",
                  "item": {"type": "userMessage", "clientId": f"message-{first}"}}})
        self.assertEqual(d.log.reached()[first]["step"], "seen")

    def test_stop_during_a_steer_does_not_cancel_the_next_note(self):
        first, second = self.queue(), self.queue()
        d = self.desk
        d.active = "busy"
        with patch.object(d, "call", return_value={"turnId":"busy"}):
            d.send(d.log.claim())
        d.halted = True
        d.completed({"id":"busy", "status":"interrupted"})
        self.assertEqual(d.log.reached()[first]["step"], "stopped")
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_window_echo_survives_switch_between_enter_and_clear(self):
        first, second = self.queue(), self.queue()
        item = self.desk.log.claim()
        self.store.cache_put(hook.ENTERING+"host", time.time(), [first, hook.paste_id(item["text"])])
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit",
                                     "prompt": '<pasted_content id="1">'+item["text"]+"</pasted_content>"})
            shifts.begin(db, "host", "codex", "test", "test")
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_note_echo_uses_boot_time_for_both_claim_and_enter(self):
        first, second = self.queue(), self.queue()
        item = self.desk.log.claim()
        stamp = hook.paste_id(item["text"])
        event = {"hook_event_name": "UserPromptSubmit", "prompt": item["text"]}
        entered = hook.uptime()
        self.store.cache_put(hook.ENTERING+"host", time.time(), [first, stamp, entered])
        with self.store.db(True) as db:
            hook.handle(db, "host", event, now=time.time()-60, up=entered+1)
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_old_enter_cannot_confirm_a_later_note_claim(self):
        first = self.queue()
        item = self.desk.log.claim()
        entered = hook.uptime()
        self.store.cache_put(hook.ENTERING+"host", time.time(), [first, hook.paste_id(item["text"]), entered])
        self.desk.log.release(item)  # The box changed before Enter.
        with patch.object(hook, "uptime", return_value=entered+1):
            self.assertEqual(seat.Log(self.store).claim()["id"], first)
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": item["text"]}, up=entered+2)
        self.assertEqual(seat.Log(self.store).handed(), [first])

    def test_quoted_page_mark_cannot_confirm_a_waiting_owner_message(self):
        log = self.desk.log
        owner = log.add("owner", "Yes")
        log.claim()
        log.submitted(owner, time.time(), True)
        self.queue("[WEB PAGE] Yes")
        prompt = log.claim()["text"]
        self.store.cache_put("context/live/host", time.time(), {"busy": False, "turned": time.time()})
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": prompt})
        self.assertIn(owner, log.handed())

    def test_pasted_note_without_an_id_is_never_a_chat_answer(self):
        number = self.queue("Yes")
        prompt = self.desk.log.claim()["text"]
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit",
                                     "prompt": "<pasted_content>\n"+prompt+"\n</pasted_content>"})
        self.assertEqual([m["id"] for m in self.desk.log.rows("1", (), "ASC", 2)], [number])
        self.assertEqual(todos.listing(self.store)["unsorted"], [])

    def test_stopping_seats_leave_a_new_note_for_the_next_session(self):
        from controller import desk, terminal
        from hub import contexts
        number = self.queue()
        contexts.observe(self.store, "host", 50, 200, True)
        self.enterContext(patch.object(terminal.Terminal, "pulse", return_value=([], False)))
        for kind in (desk.Desk, terminal.Terminal, stand_in.StandIn):
            with self.subTest(kind=kind.__name__):
                worker = kind("host", shifts.Seated(self.store.path, "host"))
                worker.stopping = worker.busy = True
                with patch.object(worker, "report"), patch.object(worker, "send") as send, patch.object(worker, "write") as write:
                    worker.step(0)
                    send.assert_not_called()
                    write.assert_not_called()
        claimed = seat.Log(self.store).claim()
        self.assertEqual((claimed["id"], claimed["again"]), (number, False))

    def test_ending_codex_duty_cannot_claim_a_note_after_the_poll(self):
        number = self.queue()
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "test", "test")
        desk = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        desk.store.note(state="on")
        with patch.object(desk, "report", side_effect=lambda: desk.store.note(state="ending")), patch.object(desk, "send") as send:
            desk.step(0)
        send.assert_not_called()
        self.assertEqual(seat.Log(self.store).waiting(), number)

    def test_switch_checks_saved_codex_receipt_even_after_the_last_poll(self):
        first, second = self.queue(), self.queue()
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "test", "test")
        d = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        d.store.note(state="on", thread="mock")
        d.thread, d.active = "mock", "busy"
        with patch.object(d, "call", return_value={"turnId": "busy"}):
            d.send(d.log.claim())
        d.completed({"id": "busy", "status": "completed"})
        d.store.note(state="ending")
        d.final = "Handover"
        item = {"type": "userMessage", "clientId": f"message-{first}"}
        with patch.object(d, "call", return_value={"thread": {"id": "mock", "turns": [{"items": [item]}]}}), \
             self.assertRaises(shifts.Relieved):
            d.finish()
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_restart_checks_a_spooled_receipt_before_a_retry(self):
        first, second = self.queue(), self.queue()
        log = self.desk.log
        self.assertEqual(log.claim()["id"], first)
        folder = self.store.path.parent/"spool"
        locked = sqlite3.OperationalError()
        locked.sqlite_errorname = "SQLITE_BUSY"
        with patch.object(hook, "spool", return_value=folder):
            with patch.object(hook, "write", side_effect=locked), redirect_stderr(io.StringIO()):
                log.arrived(first)
            out = io.StringIO()
            self.assertTrue(seat.Channel(seat.Log(self.store), out).deliver())
            self.assertEqual(json.loads(out.getvalue())["params"]["meta"]["message_id"], str(second))

    def test_clock_correction_does_not_lose_a_receipt(self):
        first, second = self.queue(), self.queue()
        log = self.desk.log
        self.assertEqual(log.claim()["id"], first)
        with patch("time.time", return_value=time.time()-60):
            log.arrived(first)
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_turn_completion_contains_the_receipt_without_a_live_echo(self):
        first, second = self.queue(), self.queue()
        desk = self.desk
        desk.active = "busy"
        with patch.object(desk, "call", return_value={"turnId": "busy"}) as call:
            desk.send(desk.log.claim())
            self.assertEqual(call.call_args.args[0], "turn/steer")
        desk.completed({"id": "busy", "status": "completed", "items": [
            {"type": "userMessage", "clientId": f"message-{first}"}]})
        self.assertEqual(seat.Log(self.store).claim()["id"], second)

    def test_receipt_queued_just_after_turn_completion_prevents_resend(self):
        first, second = self.queue(), self.queue()
        desk = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        desk.active = "busy"
        with patch.object(desk, "call", return_value={"turnId": "busy"}):
            desk.send(desk.log.claim())
        desk.completed({"id": "busy", "status": "completed"})
        self.assertIsNone(desk.log.claim())
        with patch.object(desk, "report"):
            desk.step(0)  # No receipt. The first note keeps its place.
        desk.thread = "mock"
        with patch.object(desk, "call", return_value={"thread": {"id": "mock", "turns": [
                {"items": [{"type": "userMessage", "clientId": "other"}]}]}}):
            self.assertTrue(desk.claimable())
        with patch("time.time", return_value=time.time()+61):
            item = desk.log.claim()
        self.assertEqual(item["id"], first)
        desk.active = "again"
        with patch.object(desk, "call", return_value={"turnId": "again"}):
            desk.send(item)
        desk.completed({"id": "again", "status": "completed"})
        desk.handle({"method": "item/completed", "params": {"turnId": "again",
                     "item": {"type": "userMessage", "clientId": f"message-{first}"}}})
        self.assertEqual(desk.log.claim()["id"], second)

    def test_missing_note_echo_checks_saved_receipt_before_resend(self):
        number = self.queue()
        desk = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        desk.active, desk.thread = "busy", "mock"
        item = {"type": "userMessage", "clientId": f"message-{number}"}
        with patch.object(desk, "report"), patch.object(desk, "call", return_value={"turnId": "busy"}) as call:
            desk.send(desk.log.claim())
            desk.completed({"id": "busy", "status": "completed"})
            call.return_value = {"turn": {"id": "again"}, "thread": {"id": desk.thread, "turns": [{"items": [item]}]}}
            desk.step(0)
            desk.step(0)
        self.assertEqual([c.args[0] for c in call.call_args_list], ["turn/steer", "thread/read"])
        self.assertEqual(desk.log.reached()[number]["step"], "seen")

    def test_missing_note_receipt_on_quota_failure_holds_queue_across_restart(self):
        number = self.queue()
        desk = stand_in.StandIn("host", shifts.Seated(self.store.path, "host"))
        desk.active = "busy"
        with patch.object(desk, "call", return_value={"turnId": "busy"}):
            desk.send(desk.log.claim())
        desk.completed({"id": "busy", "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}})
        restarted = stand_in.StandIn("host", desk.store)
        self.assertFalse(restarted.claimable())
        self.assertEqual(restarted.blocked, (number, "quota"))

    def test_long_turn_restart_recovers_all_receipts(self):
        log = self.desk.log
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,handed,final) VALUES('host','owner',?,1,1,0)",
                           [(str(n),) for n in range(50)])
        number = self.queue()
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET handed=2 WHERE id=?", (number,))
        self.desk.recover([{"status": "inProgress", "items": [
            {"type": "userMessage", "clientId": f"message-{number}"}]}])
        self.assertEqual(log.reached()[number]["step"], "seen")

    def test_delivered_note_is_not_sent_again_in_the_return_brief(self):
        number = self.queue("One copy only")
        log = self.desk.log
        log.arrived(log.claim()["id"])
        self.assertEqual(log.reached()[number]["step"], "seen")
        self.assertNotIn("One copy only", handover.messages(log, "1=1", (), 40, 2000))

    def test_busy_database_and_switch_before_receipt_replay(self):
        first, second = self.queue(), self.queue()
        log = seat.Log(shifts.Seated(self.store.path, "host"))
        self.assertEqual(log.claim()["id"], first)
        folder = self.store.path.parent/"kept"
        locked = sqlite3.OperationalError()
        locked.sqlite_errorname = "SQLITE_BUSY"
        with patch.object(hook, "spool", return_value=folder):
            with patch.object(hook, "write", side_effect=locked), redirect_stderr(io.StringIO()):
                log.arrived(first)
            when, receipt = json.loads(next(folder.glob("*.json")).read_text())
            self.assertNotIn("text", receipt)
            with self.store.db(True) as db:
                shifts.begin(db, "host", "codex", "test", "test", now=when+2)
            hook.catch_up(self.store.path, "host")
            hook.write(self.store.path, "host", receipt, when+1)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT delivered FROM seat_messages WHERE id=?", (first,)).fetchone()[0], when)
        self.assertEqual(self.desk.log.claim()["id"], second)

    def test_steer_waits_for_its_own_turn_and_owner_can_still_write(self):
        first, second = self.queue(), self.queue()
        desk = self.desk
        desk.active = "busy"
        with patch.object(desk, "call", return_value={"turnId": "busy"}):
            desk.send(desk.log.claim())
        owner = desk.log.add("owner", "Stop here")
        self.assertEqual(desk.log.claim()["id"], owner)
        def echo(turn):
            desk.handle({"method": "item/started", "params": {"turnId": turn,
                         "item": {"type": "userMessage", "clientId": f"message-{first}"}}})
        echo("older")
        self.assertIsNone(desk.log.claim())
        echo("busy")
        self.assertEqual(desk.log.claim()["id"], second)
        echo("busy")
        self.assertEqual(desk.log.note, second)

    def test_retry_cannot_overtake_an_earlier_note(self):
        first, second = self.queue(), self.queue()
        log = self.desk.log
        item = log.claim()
        self.assertIsNone(log.claim())
        log.release(item)
        self.assertEqual(log.claim()["id"], first)
        log.arrived(first)
        self.assertEqual(log.claim()["id"], second)

    def replay(self):
        from controller.desk import Desk
        desk = Desk("host", shifts.Seated(self.store.path, "host"))
        desk.sid = str(uuid.uuid4())
        desk.turn = True
        with patch.object(desk, "write") as sent:
            desk.send(desk.log.claim())
        desk.handle({"type": "user", "isReplay": True, "uuid": sent.call_args.args[2]})
        return desk

    def test_explicit_miss_after_claude_replay_keeps_first_note_first(self):
        first = self.queue()
        self.queue()
        desk = self.replay()
        desk.handle({"type": "result", "message_undelivered": True})
        self.assertEqual(desk.log.reached()[first]["step"], "stored")
        with patch("time.time", return_value=time.time()+61):
            self.assertEqual(desk.log.claim()["id"], first)

    def test_poll_between_replay_and_miss_keeps_the_original_claim(self):
        first, second = self.queue(), self.queue()
        d = self.replay()
        owner = d.log.add("owner", "First question")
        polled = d.log.claim()
        d.handle({"type": "result", "message_undelivered": True})
        self.assertEqual(d.log.reached()[first]["step"], "stored")
        self.assertEqual(polled["id"], owner)
        self.assertEqual(d.log.claim()["id"], second)

    def test_claude_replay_during_work_survives_switch_before_answer(self):
        first, second = self.queue(), self.queue()
        self.replay()
        with self.store.db(True) as db:
            shifts.begin(db, "host", "codex", "test", "test")
        self.assertEqual(self.desk.log.claim()["id"], second)
        self.assertEqual(self.desk.log.reached()[first]["step"], "seen")

    def test_busy_window_does_not_type_a_submitted_note_after_restart(self):
        from controller import terminal
        from hub import contexts
        first, second = self.queue(), self.queue()
        window = terminal.Terminal("host", self.store)
        contexts.observe(self.store, "host", 50, 200, True)
        def enter(*args):
            window.entered = time.time()
            return True
        with patch.object(window, "report"), patch.object(window, "write", side_effect=enter), patch.object(window, "ready_live", return_value=True), \
                patch.object(window, "pulse", return_value=([], False)):
            window.step(0)
        self.assertEqual(seat.Log(self.store).claim()["id"], second)
        self.assertEqual(window.log.reached()[first]["step"], "seen")


class NoteGate(unittest.TestCase):
    """Use real queue polls, synthetic providers and both clocks. No live chats."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(hook, "spool", return_value=root/"spool"))
        self.store = Store(root/"gate.sqlite")
        self.enterContext(TARGETS.attached(self.store, root))
        # The look whether a window still moves asks tmux, and that of this computer has a real one. tests/test_gone.py
        self.enterContext(patch("controller.terminal.Terminal.pulse", return_value=([], False)))
        self.now = time.time()
        for clock in ("time", "monotonic"):
            self.enterContext(patch.object(time, clock, side_effect=lambda: self.now))
        with self.store.db(True) as db:
            db.execute("""INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed)
                          VALUES('orchard','Orchard','orchard',0,'Fruit','model','high',1,'open',1,'test',1)""")
            shifts.begin(db, "host", "codex", "owner", "test")
            self.note = notes.enqueue(db, "orchard", "host", "Synthetic report", self.now)["id"]
        self.store.cache_put(seat.STOPS+"host", self.now, True)
        self.worker = self.restart()
        self.log = self.worker.log
        self.first = self.log.add("owner", "First")
        self.second = self.log.add("owner", "Second")

    def restart(self, kind=stand_in.StandIn):
        worker = kind("host", shifts.Seated(self.store.path, "host"))
        worker.store.note(state="on", told=1)
        worker.row = worker.store.duty()
        worker.sid = str(uuid.uuid4())
        worker.wanted = lambda: (worker.applied, worker.engine)
        worker.say_to = MagicMock(side_effect=stand_in.Refused("private detail"))
        worker.write = MagicMock()
        return worker

    def row(self, number):
        return self.log.rows("m.id=?", (number,), "ASC", 1)[0]

    def test_refused_note_and_restart(self):
        from controller import renewal
        from hub import contexts
        d = self.worker
        start = self.now
        for i, seconds in enumerate((0, 60, 240, 840, 1440, 2040, 2640), 1):
            self.now = start+seconds
            d.step(0)
            self.assertEqual(d.say_to.call_args.args[1], f"message-{self.note}")
            if i == 1:
                d.say_to.side_effect = None
                d.say_to.return_value = "turn"
                for n in (self.first, self.second):
                    d.step(0)
                    self.assertEqual(d.say_to.call_args.args[1], f"message-{n}")
                    d.receipt({"clientId": f"message-{n}"}, "turn")
                self.log.add("agent", "Done")
            row = self.row(self.note)
            self.assertEqual((row["note_tries"], row["note_reason"]), (i, "refused"))
            d = self.restart()
            if i <= stand_in.HOPES:
                self.now = row["note_next"]-1
                d.step(0)
                d.say_to.assert_not_called()
        self.assertIsNone(self.row(self.note)["note_next"])
        self.assertEqual(notes.recent(self.store)[0]["state"], "failed")
        self.now += 86400
        d.step(0)
        d.say_to.assert_not_called()
        for target in ("host", "orchard"):
            log = seat.Log(self.store, target)
            notices = log.rows("m.ref=?", (f"undelivered/{self.note}",), "ASC", 5)
            self.assertEqual(len(notices), 1)
            self.assertEqual((notices[0]["role"], notices[0]["author"], notices[0]["final"]), ("agent", "hub", 0))
            self.assertTrue(log.visible_text(notices[0])[0]["notice"])
            self.assertNotIn("private detail", notices[0]["text"])
            self.assertIsNone(log.claim())
        contexts.observe(self.store, "host", 0, 0, False)
        with self.store.db() as db:
            self.assertTrue(renewal.quiet(db, "host", codex=True))

    def test_change_of_duty_keeps_note_wait_and_owner_order(self):
        from controller import desk
        self.worker.step(0)
        with self.store.db(True) as db:
            shifts.begin(db, "host", "claude", "owner", "test")
        with self.assertRaises(shifts.Relieved):
            self.log.claim()
        d = self.restart(desk.Desk)
        for n in (self.first, self.second):
            d.step(0)
            self.assertEqual(list(d.waiting.values()), [n])
            d.handle({"type": "user", "uuid": next(iter(d.waiting)), "isReplay": True})
        self.now += 60
        d.step(0)
        self.assertEqual(list(d.waiting.values()), [self.note])
        d.handle({"type": "result", "message_undelivered": True})
        self.assertEqual(self.row(self.note)["note_tries"], 2)
        self.assertEqual(self.row(self.note)["note_next"], self.now+180)
        self.assertIsNone(self.restart(desk.Desk).log.claim())

    def test_refused_owner_still_holds_later_work(self):
        self.log.cancel(self.note)
        d = self.worker
        d.step(0)
        d.step(0)
        self.assertEqual(d.say_to.call_count, 1)
        self.assertEqual(d.blocked, (self.first, "refused"))
        self.assertIsNone(self.row(self.second)["handed"])

    def test_hub_note_retry_due_after_restart_still_yields_to_owner(self):
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET ref='note/review/12/1' WHERE id=?", (self.note,))
        self.worker.step(0)
        self.assertEqual(self.row(self.note)["note_tries"], 1)
        self.now += 86400
        self.assertEqual(self.log.state()["activeTurn"], f"m{self.second}")
        self.assertEqual(self.restart().log.claim()["id"], self.first)

    def test_old_note_hold_becomes_one_miss(self):
        self.worker.hold([self.note], "refused")
        d = self.restart()
        d.step(0)
        self.assertEqual(d.say_to.call_args.args[1], f"message-{self.first}")
        self.assertEqual(self.row(self.note)["note_tries"], 1)

    def test_failed_steer_with_complete_history_does_not_hold_the_owner(self):
        d = self.worker
        d.active, d.thread = "live", "thread"
        d.say_to = MagicMock(return_value="live")
        d.step(0)
        d.completed({"id": "live", "status": "failed"})
        other = {"type": "userMessage", "clientId": "other"}
        d.call = MagicMock(return_value={"thread": {"id": "thread", "turns": [{"items": [other]}]}})
        d.step(0)
        self.assertEqual(d.say_to.call_args.args[1], f"message-{self.first}")
        self.assertEqual(self.row(self.note)["note_reason"], "failed")

    def claude(self, kind):
        with self.store.db(True) as db:
            shifts.begin(db, "host", "claude", "owner", "test")
        return self.restart(kind)

    def test_pipe_undelivered_note_is_not_an_owner_answer(self):
        from controller import desk
        d = self.claude(desk.Desk)
        d.step(0)
        d.handle({"type": "result", "is_error": True, "message_undelivered": True})
        self.assertFalse(d.log.rows("m.role='agent' AND m.final", (), "ASC", 1))
        d.step(0)
        self.assertEqual(list(d.waiting.values()), [self.first])

    def test_a_closed_pipe_and_an_unknown_write_are_distinct(self):
        from controller import desk
        d = self.claude(desk.Desk)
        d.write.side_effect = BrokenPipeError
        with self.assertRaises(BrokenPipeError):
            d.step(0)
        self.assertEqual(self.row(self.note)["note_next"], self.now+60)
        d = self.restart(desk.Desk)
        for n in (self.first, self.second):
            self.assertEqual(d.log.claim()["id"], n)
            d.log.arrived(n)
        self.now += 60
        d.write.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            d.step(0)
        self.now += 86400
        self.assertIsNone(self.restart(desk.Desk).log.claim())
        self.assertEqual(self.row(self.note)["note_tries"], 1)

    def test_window_waits_before_enter_and_never_repeats_uncertain_enter(self):
        from controller import terminal
        from hub import contexts
        d = self.claude(terminal.Terminal)
        contexts.observe(self.store, "host", 50, 200, True)
        d.report = MagicMock()
        d.write.return_value = False
        d.step(0)
        self.assertEqual(self.row(self.note)["note_next"], self.now+60)
        d.step(0)
        self.assertEqual(d.write.call_args.args[-1], self.first)
        for n in (self.first, self.second):
            d.log.cancel(n)
        self.now += 60
        def lost(*args):
            d.entered = self.now
            raise ConnectionError
        d.write.side_effect = lost
        with self.assertRaises(ConnectionError):
            d.step(0)
        self.assertIsNotNone(self.row(self.note)["handed"])
        self.assertIsNone(self.restart(terminal.Terminal).log.claim())

    def test_claude_account_refusal_stops_both_paths(self):
        from controller import desk, terminal
        from hub import contexts
        d = self.claude(desk.Desk)
        d.step(0)
        d.handle({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}})
        d.handle({"type": "result", "is_error": True, "message_undelivered": True})
        d.step(0)
        self.assertEqual(d.write.call_count, 1)
        self.assertEqual(self.row(self.note)["note_tries"], 0)
        w = self.restart(terminal.Terminal)
        w.report = MagicMock()
        contexts.observe(self.store, "host", 50, 200, True)
        w.step(0)
        w.write.assert_not_called()
        with patch.object(desk.usage, "claude_back", return_value=True):
            w.step(0)
        self.assertEqual(w.write.call_args.args[-1], self.note)

    def test_a_quota_stop_ends_by_itself_when_no_session_measures(self):
        from controller import desk
        from hub import usage
        start = self.now
        for reset, full, end in ((start+3600, None, start+3600), (None, start+1800, start+1800), (None, None, start+600), (start+9*86400, None, start+6*3600)):
            with self.subTest(reset=reset, full=full):
                self.now = start
                self.store.cache_put("usage/claude", start, [
                    {"label": "5 h", "minutes": 300, "used": 100 if full else 40, "reset": full or start+9000}])
                shifts.refused(self.store, "rate_limit", reset, start)
                d = self.restart(desk.Desk)
                for at, free in ((start+1, False), (end-1, False), (end+1, True)):
                    self.now = at
                    self.assertFalse(usage.claude_back(self.store, start, at))
                    self.assertEqual(d.claimable(), free)
                self.assertIsNone(self.store.cache(shifts.REFUSED)[1])

    def test_only_a_clear_sign_out_holds_the_queue(self):
        from controller import desk
        for state, free in ((desk.accounts.OUT, False), (desk.accounts.UNKNOWN, True), (desk.accounts.READY, True)):
            shifts.refused(self.store, "authentication_failed", None, self.now)
            d = self.restart(desk.Desk)
            with patch.object(desk.accounts, "probe", return_value=("", state)) as probe:
                self.assertFalse(d.claimable())
                probe.assert_not_called()
                self.now += 61
                self.assertEqual(d.claimable(), free)

    def test_nothing_waits_for_a_note_without_a_receipt(self):
        from controller import renewal
        from hub import contexts, going
        d = self.worker
        for number in (self.first, self.second):
            self.log.cancel(number)
        d.say_to.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            d.step(0)
        self.assertIsNotNone(self.row(self.note)["handed"])
        for seconds, waits in ((60, True), (601, False)):
            self.now += seconds
            contexts.observe(self.store, "host", 0, 0, False)
            with self.store.db() as db:
                self.assertEqual(going.facts(db, "host", self.now)["queued"], waits)
                self.assertEqual(renewal.quiet(db, "host", codex=True), not waits)
                self.assertEqual(bool(seat.turn(self.log, busy=True)), waits)
        self.assertIsNone(self.restart().log.claim())

    def account(self, code):
        d = self.worker
        d.say_to.side_effect = stand_in.Refused(stand_in.WRONG[code])
        d.step(0)
        d.check_account = MagicMock(side_effect=stand_in.Refused("still stopped"))
        for _ in range(10):
            self.now = d.retry
            d.step(0)
        self.assertEqual((d.say_to.call_count, d.check_account.call_count), (1, 10))
        self.assertIsNone(self.row(self.first)["handed"])
        d.check_account.side_effect = None
        self.now = d.retry
        self.assertTrue(d.claimable())
        self.assertEqual(d.log.claim()["id"], self.note)

    def test_quota_still_stops_everything(self):
        self.account("usageLimitExceeded")

    def test_login_still_stops_everything(self):
        self.account("unauthorized")

    def test_account_must_confirm_recovery_after_a_hold(self):
        d = self.worker
        d.say_to.side_effect = stand_in.Refused(stand_in.WRONG["unauthorized"])
        d.step(0)
        for account, limits in [({}, {"ordinaryUsageAllowed": True}), ({"account": {"type": "chatgpt"}}, {}),
                                ({"account": {"type": "chatgpt"}}, {"ordinaryUsageAllowed": True,
                                                                   "rateLimits": {"rateLimitReachedType": "weekly"}})]:
            self.now = d.retry
            d.call = MagicMock(side_effect=[account, limits])
            self.assertFalse(d.claimable())
        self.now = d.retry
        d.call = MagicMock(side_effect=[{"account": {"type": "chatgpt"}}, {"ordinaryUsageAllowed": True}])
        self.assertTrue(d.claimable())

    def test_stop_cannot_drop_quota_while_a_receipt_also_waits(self):
        d = self.worker
        self.log.cancel(self.note)
        d.thread, d.active = "thread", "live"
        d.say_to.side_effect = ["live", stand_in.Refused(stand_in.WRONG["usageLimitExceeded"])]
        d.step(0)
        d.step(0)
        d.completed({"id": "live", "status": "failed"})
        self.assertEqual(d.holds, {self.second: "quota", self.first: "receipt"})
        self.assertTrue(self.log.cancel(self.second))
        d = self.restart()
        d.thread = "thread"
        d.check_account = MagicMock(side_effect=stand_in.Refused("still full"))
        d.call = MagicMock(return_value={"thread": {"id": "thread", "turns": [{"items": [{"type": "other"}]}]}})
        self.assertFalse(d.claimable())
        self.now = d.retry
        self.assertFalse(d.claimable())
        d.check_account.assert_called_once()
        d.call.assert_not_called()

    def test_note_diagnostic_stays_out_of_the_queue_and_cross_project_list(self):
        self.log.claim()
        locked = sqlite3.OperationalError()
        locked.sqlite_errorname = "SQLITE_BUSY"
        with patch.object(hook, "write", side_effect=locked), redirect_stderr(io.StringIO()):
            self.log.defer_note(self.note, "private diagnostic")
        kept = next((self.store.path.parent/"spool").glob("*.json")).read_text()
        self.assertNotIn("private diagnostic", kept)
        hook.catch_up(self.store.path, "host")
        self.assertEqual(self.row(self.note)["note_reason"], "failed")
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET note_reason='private diagnostic' WHERE id=?", (self.note,))
        self.assertEqual(notes.recent(self.store)[0]["reason"], "failed")

    def test_stop_does_not_clear_the_account_hold(self):
        d = self.worker
        self.log.cancel(self.note)
        self.log.cancel(self.second)
        d.say_to.side_effect = stand_in.Refused(stand_in.WRONG["usageLimitExceeded"])
        d.step(0)
        self.assertTrue(self.log.stop(f"m{self.first}")["stopped"])
        d.asked_to_stop()
        d.step(0)
        self.log.add("owner", "Later")
        d.step(0)
        self.assertEqual(d.say_to.call_count, 1)

    def test_sign_in_failure_while_checking_a_steer_stops_turns(self):
        d = self.worker
        d.active, d.thread = "live", "thread"
        d.say_to = MagicMock(return_value="live")
        d.step(0)
        d.completed({"id": "live", "status": "failed"})
        d.call = MagicMock(side_effect=stand_in.Refused(stand_in.WRONG["unauthorized"]))
        d.step(0)
        d.step(0)
        self.assertEqual(d.say_to.call_count, 1)
        self.assertEqual(d.blocked[1], "login")

    def test_claude_checks_sign_in_without_a_turn(self):
        from controller import desk
        d = self.claude(desk.Desk)
        shifts.refused(d.store, "authentication_failed")
        with patch.object(desk.accounts, "probe", return_value=("", desk.accounts.OUT)) as probe:
            d.step(0)
            self.now += 60
            d.step(0)
            d.write.assert_not_called()
            probe.assert_called_once()
            probe.return_value = ("", desk.accounts.READY)
            self.now += 60
            d.step(0)
        self.assertEqual(list(d.waiting.values()), [self.note])

    def test_stop_waiting_names_newest_and_releases_earlier(self):
        d = self.worker
        d.step(0)
        target = f"m{self.second}"
        ack = next(seat.serve(self.log, None, {"action": "stop", "expectedTurn": target}))
        self.assertEqual(ack, {"stopped": True, "turn": target, "waitingNote": self.note})
        d.asked_to_stop()
        self.assertIsNotNone(self.row(self.second)["stopped"])
        self.assertIn(f"#{self.second}", self.log.page()["turns"][-1]["messages"][0]["text"])
        d.step(0)
        self.assertEqual(d.say_to.call_args.args[1], f"message-{self.first}")

    def test_stop_running_note_spares_the_queue(self):
        d = self.worker
        def accepted(*args):
            d.active, d.busy = "live", True
            return d.active
        d.say_to.side_effect = accepted
        d.step(0)
        self.assertEqual(self.log.state()["activeTurn"], f"m{self.note}")
        self.assertTrue(self.log.stop(f"m{self.note}")["stopped"])
        with patch.object(d, "halt") as halt:
            d.asked_to_stop()
            halt.assert_called_once()
        d.completed({"id": "live", "status": "interrupted"})
        self.assertIn(f"#{self.note}", self.log.page()["turns"][-1]["messages"][0]["text"])
        self.assertEqual(self.log.claim()["id"], self.first)
        self.assertIsNone(self.row(self.second)["stopped"])
