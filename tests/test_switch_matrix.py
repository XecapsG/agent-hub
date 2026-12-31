"""Switches at the boundaries between a claim, a handover and a fresh session."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from controller import desk, handover, hook, seat, stand_in, workspaces
from empty_db import fresh_store
from hub import closed, machine, shifts, targets
from test_stand_in import FakeChild

BRIEF = handover.brief  # The tests here have another one in its place.


@unittest.skipUnless(machine.STANDS_IN, "Codex cannot be a controller there")
class Switches(unittest.TestCase):
    target = "trial"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.root/self.target
        self.project.mkdir()
        self.store = fresh_store(self.root/"hub/data/hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.root))
        self.enterContext(patch.object(seat, "ROOT", self.root/"hub"))
        self.enterContext(patch.object(hook, "spool", lambda path, target: self.root/"spool"/target))
        self.enterContext(patch.object(closed, "LISTS", self.root/"rules.json"))
        self.enterContext(patch.object(shifts, "ACTING", self.root/"acting"))
        self.enterContext(patch.object(stand_in, "ACTING", shifts.ACTING))
        self.enterContext(patch.object(handover, "brief", return_value="Keep all holds."))
        self.enterContext(patch.object(desk, "folder", return_value=self.root/"sessions"))
        self.enterContext(patch.object(desk.threading.Thread, "start"))
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed,codex_scope) "
                       "VALUES('trial','Trial','trial',0,'Sample','claude-opus-5-6','high',0,'open',1,'owner',1,'copy')")
        self.store.cache_put(shifts.ABLE+self.target, 1, True)
        self.log = seat.Log(self.store, self.target)
        desk.put(seat.pin(self.target).with_name("first.md"), "Repeat the initial setup.")

    def codex(self, why="owner"):
        with self.store.db(True) as db:
            shifts.begin(db, self.target, "codex", why, "owner")
        actor = stand_in.StandIn(self.target, shifts.Seated(self.store.path, self.target))
        actor.store.note(state="on", began=time.time(), thread="old", told=time.time())
        actor.row = actor.store.duty()
        return actor

    def test_return_between_poll_and_claim(self):
        actor = self.codex()
        item = self.log.add("owner", "For Claude")
        self.assertTrue(actor.claimable())
        shifts.ask(self.store, "owner", self.target, "claude", actor.store.number, skip_brief=False)
        self.assertIsNone(actor.log.claim())
        with self.assertRaises(shifts.Relieved):
            actor.give_back(brief="Ready")
        self.assertEqual(self.log.claim()["id"], item)

    def test_project_readiness_ignores_return_briefs(self):
        actor = self.codex("project")
        actor.tell("Ready")
        actor.final = ""
        actor.heed("Handover")
        actor.completed({"status": "completed"})
        self.assertEqual(actor.final, "Handover")
        self.assertEqual(workspaces.said(self.store, self.target, "codex"), ["Ready"])

    def test_new_claude_session_starts_with_handover(self):
        actor = self.codex("project")
        with self.assertRaises(shifts.Relieved):
            actor.give_back(brief="Setup complete")
        child = FakeChild()
        back = desk.Desk(self.target, shifts.Seated(self.store.path, self.target), lambda *a, **kw: child)
        back.start()
        sent, = child.written
        text = sent["message"]["content"][0]["text"]
        self.assertIn("Setup complete", text)
        self.assertIn("Keep all holds.", text)
        self.assertNotIn("Repeat the initial setup.", text)

    def test_resubmitted_project_gives_new_claude_its_current_request(self):
        self.codex("project")
        # Unlike an ordinary return, a new submission has a new first message.
        desk.put(seat.pin(self.target).with_name("first.md"), "Review the new design.")
        with self.store.db(True) as db:
            shifts.begin(db, self.target, "claude", "project", "owner")
        child = FakeChild()
        back = desk.Desk(self.target, shifts.Seated(self.store.path, self.target), lambda *a, **kw: child)
        back.start()
        sent, = child.written
        text = sent["message"]["content"][0]["text"]
        self.assertEqual(text.count("Review the new design."), 1)
        self.assertIn("Keep all holds.", text)
        back.handle({"type": "result", "is_error": False})
        self.assertEqual(back.store.duty()["state"], "on")

    def test_old_project_is_tied_before_first_switch(self):
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET codex_scope=''")
        self.assertTrue(shifts.can_enable(self.target))
        child = FakeChild()
        current = desk.Desk(self.target, shifts.Seated(self.store.path, self.target))
        with patch.object(current, "spawn", return_value=child) as spawn:
            current.start()
        self.assertEqual(tuple(spawn.call_args.args[0][:len(desk.TIED)]), desk.TIED)

    def test_widening_uses_current_work_even_after_restart(self):
        actor = self.codex("project")
        home = stand_in.workplace(self.target, actor.store.number)["home"]
        desk.put(home/"ready", "base - 10 0")
        desk.put(home/"files/draft.md", "Kept")
        self.log.arrived(self.log.add("owner", "Continue the unfinished draft"))
        for restarted in (False, True):
            with self.subTest(restarted=restarted):
                if restarted:
                    desk.put(home/"thread", "whole")
                    actor.store.note(thread="whole")
                place = stand_in.prepare(self.target, actor.store.number)
                text = handover.opening(self.store, self.target, actor.store.duty(), place)
                self.assertNotIn("Repeat the initial setup.", text)
                self.assertIn("Take care of them first:\n> Continue the unfinished draft", text)
                self.assertIn(str(home/"files"), text)
                self.assertEqual((home/"files/draft.md").read_text(), "Kept")

    def test_failed_git_queries_do_not_claim_no_changes(self):
        from subprocess import CompletedProcess
        place = stand_in.workplace(self.target, 1)
        place["home"].mkdir(parents=True)
        (place["home"]/"full").write_text("abc 10")
        (self.project/".git").mkdir()
        bad = CompletedProcess(["git"], 128, stdout="")
        saved = CompletedProcess(["git"], 0, stdout="draft work")
        for failed in ("project", "copy", "diff"):
            with self.subTest(failed=failed):
                if failed == "copy":
                    (place["home"]/"ready").write_text("abc - 10 0")
                calls = {"project": [bad], "copy": [saved, bad], "diff": [saved, saved, bad]}
                with patch.object(stand_in, "git", side_effect=calls[failed]):
                    report = handover.changes(self.target, {"id": 1})
                self.assertIn("unavailable", report)
                self.assertNotIn("No commits", report)
                if failed != "project":
                    self.assertIn("draft work", report)

    def test_return_with_missing_change_history(self):
        actor = self.codex()
        with self.assertRaises(shifts.Relieved):
            actor.give_back(brief="Check the draft")
        with patch.object(stand_in, "history", side_effect=OSError("example")):
            text = handover.returning(self.store, self.target, actor.store.take())
        self.assertIn("Check the draft", text)
        self.assertIn("check the project", text)

    def tap(self, holder, login="ready", online=True):
        from types import SimpleNamespace
        from controller import accounts, gateway
        handler = SimpleNamespace(server=SimpleNamespace(store=self.store), actor="owner")
        number = shifts.mark(self.store, self.target)[0]
        with (patch.object(accounts, "installed", return_value=self.root/"fake"),
              patch.object(accounts, "probe", return_value=("test", login)), patch.object(seat, "alive", return_value=online)):
            return gateway.OwnerHandler.shift(handler, {"target": self.target, "op": holder, "number": number})

    def test_known_sign_out_keeps_the_running_controller(self):
        from hub.store import Problem
        for incoming in ("codex", "claude"):
            if incoming == "claude":
                self.codex()
            before = shifts.mark(self.store, self.target)
            with self.subTest(incoming=incoming), self.assertRaisesRegex(Problem, shifts.NAMES[incoming]):
                self.tap(incoming, "out")
            self.assertEqual(shifts.mark(self.store, self.target), before)

    def test_empty_quota_only_blocks_the_incoming_account_until_reset(self):
        from hub.store import Problem
        for incoming in ("codex", "claude"):
            now = time.time()
            account = {"at": now, "windows": [{"label": "week", "used": 100, "reset": now+10}]}
            self.store.cache_put("usage", now, {"limits": {incoming: account}})
            before = shifts.mark(self.store, self.target)
            with self.subTest(incoming=incoming), self.assertRaisesRegex(Problem, shifts.NAMES[incoming]):
                self.tap(incoming)
            self.assertEqual(shifts.mark(self.store, self.target), before)
            with patch.object(time, "time", return_value=now+11):
                self.tap(incoming)
            if incoming == "codex":
                shifts.Seated(self.store.path, self.target).note(state="on")

    def test_missing_poll_cannot_cancel_a_confirmed_quota_stop(self):
        from hub import usage
        from hub.store import Problem
        now = int(time.time())
        full = {"label": "Week", "used": 100, "reset": now+900}
        usage.save_sample(self.store, {}, {"codex": [full]}, [], now-300)
        usage.save_sample(self.store, {}, {"codex": None}, [], now)
        before = shifts.mark(self.store, self.target)
        self.assertEqual(shifts.quota(self.store, "codex", now)["left"], 0)
        with self.assertRaisesRegex(Problem, "Codex"):
            self.tap("codex")
        self.assertEqual(shifts.mark(self.store, self.target), before)
        with patch.object(time, "time", return_value=now+901):
            self.assertEqual(self.tap("codex")["holder"], "codex")

    def test_stopped_or_old_seat(self):
        self.store.cache_put(shifts.ABLE+self.target, 1, None)
        view = shifts.view(self.store, self.target)
        self.assertFalse(view["offered"])
        self.assertTrue(view.get("needsRestart"))
        self.store.cache_put(shifts.ABLE+self.target, 2, True)
        queued = self.tap("codex", online=False)
        self.assertIs(queued.get("online"), False)
        self.assertEqual(queued["state"], "asked")
        self.assertEqual(self.tap("claude", "out", online=False)["holder"], "claude")

    def test_missing_closed_path_gives_a_specific_action(self):
        (self.project/"ops").mkdir()
        (self.project/"ops/closed-paths.txt").write_text("closed/missing\n")
        with self.assertRaisesRegex(stand_in.Refused, "ops/closed-paths.txt"):
            stand_in.shut_in(self.target, stand_in.prepare(self.target, 1))

    def test_too_many_rules_never_drop_a_deny(self):
        import errno
        self.tap("codex")
        actor = stand_in.StandIn(self.target, shifts.Seated(self.store.path, self.target))
        with patch.object(actor, "command", side_effect=OSError(errno.E2BIG, "private")), self.assertRaises(shifts.Relieved):
            actor.start()
        back = actor.store.take()
        self.assertEqual(back["holder"], "claude")
        self.assertNotIn("private", back["why"])
        self.assertIn("closed-paths.txt", back["why"])

    def test_refused_resume_keeps_queue_and_accepts_return(self):
        actor = self.codex()
        number = self.log.add("owner", "Still waiting")
        with patch.object(actor, "command", side_effect=stand_in.Refused(stand_in.WRONG["unauthorized"])):
            actor.start()
        self.assertEqual(actor.store.duty()["state"], "blocked")
        self.assertIn(stand_in.WRONG["unauthorized"], self.log.rows("m.author='hub'", (), "DESC", 1)[0]["text"])
        self.assertEqual(self.tap("claude")["holder"], "claude")
        self.assertEqual(self.log.claim()["id"], number)

    def test_first_full_start_has_no_predecessor(self):
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET fresh=1,made=1,codex_scope='project'")
            shifts.begin(db, self.target, "codex", "project", "owner")
            row = shifts.current(db, self.target)
        place = stand_in.prepare(self.target, row["id"])
        message = handover.opening(self.store, self.target, row, place)
        self.assertIn("Repeat the initial setup.", message)
        self.assertNotIn("Another Codex session", message)

    def test_queued_server_file_keeps_its_original_access(self):
        import io
        from controller import uploads
        entry = uploads.save(self.store, self.target, "sample.txt", 5, io.BytesIO(b"input"))
        text = "Read it"+uploads.note(self.store, [entry])
        number = self.log.add("owner", text, attached=[entry["id"]])
        actor = self.codex()
        queued = actor.log.claim()
        self.assertEqual(queued["id"], number)
        self.assertNotIn(str(self.root), queued["text"])
        self.assertNotIn("input", queued["text"])
        self.assertIn("Claude", queued["text"])
        self.assertNotIn(str(self.root), handover.messages(self.log, "1", (), 1, 500))
        self.assertEqual(uploads.path(self.store, entry).read_bytes(), b"input")
        self.assertEqual(self.log.rows("1", (), "ASC", 1)[0]["text"], text)

    def test_new_project_handover_uses_only_message_fields(self):
        from controller import uploads
        part = uploads.CODEX_HEAD+"Name: Example\nId: sample"
        text = f"[NEW PROJECT] Discuss later\n\n{part}\n[End of attached files, {len(part)} characters, text]"
        self.assertNotIn("Example", handover.words({"role": "owner", "text": text}))

    def test_owner_words_travel_without_delivery_only_attachments(self):
        import io
        from controller import uploads
        from hub import engines, todos
        log = seat.Log(self.store)
        cfg = {"project_root": str(self.root)}
        for folder, trailer in (("inline-demo", uploads.for_codex), ("saved-demo", uploads.note)):
            with self.subTest(folder=folder):
                entry = uploads.save(self.store, "host", "sample.txt", 7, io.BytesIO(b"example"))
                body = "Build the demo"
                text = body+trailer(self.store, uploads.pending(self.store, "host", [entry["id"]]))
                number = log.add("owner", text, attached=[entry["id"]])
                result = workspaces.add(self.store, cfg, "test", number, folder, folder, *engines.DEFAULT)
                self.assertEqual(todos.read(self.store, [number])[0]["text"], body)
                self.assertEqual(workspaces.find(self.store, result["id"])["purpose"], body)
                self.assertEqual(log.rows("m.id=?", (number,), "ASC", 1)[0]["text"], text)

    def test_open_question_survives_with_the_brief_and_without(self):
        from hub import asks
        actor = self.codex()
        cfg = {"project_root": str(self.root), "exclude": [], "projects": {}}
        card = asks.add(self.store, cfg, "fixture", self.target, "Which sample should we use?")
        place = stand_in.prepare(self.target, actor.store.number)
        self.enterContext(patch.multiple(handover, brief=BRIEF, load_config=lambda: cfg))
        self.enterContext(patch.object(handover.briefs, "running", return_value=["example.service"]))
        broken = patch.object(handover.briefs, "short", side_effect=KeyError("example"))
        there, alone = f"do not ask again and assume no yes: #{card['id']} Which sample should we use?", f"Keep open question #{card['id']} pending."

        def both(text):
            self.assertIn(there, text())
            with broken:
                self.assertIn(alone, text())
        both(lambda: handover.opening(self.store, self.target, actor.store.duty(), place))
        with self.assertRaises(shifts.Relieved):
            actor.give_back()
        row = actor.store.take()
        both(lambda: handover.returning(self.store, self.target, row))
        self.assertEqual([q["id"] for q in asks.listing(self.store, self.target)["waiting"]], [card["id"]])
