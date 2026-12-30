"""Controllers run in Claude Code auto mode, never approve prompts, and refuse administrator commands. docs/setup.md"""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

from controller import desk, hook, terminal
from hub import machine
from hub.store import Store

ADMIN = ("Bash(sudo *)", "Bash(su *)", "Bash(pkexec *)", "Bash(doas *)")


def flag_values(command, flag):
    """Arguments right after `flag`, up to the next option."""
    start = command.index(flag)+1
    end = next((i for i in range(start, len(command)) if command[i].startswith("--")), len(command))
    return command[start:end]


class DeskPermissionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.folder/"hub.sqlite3")

    def cutoff(self, target="host"):
        d = desk.Desk(target, self.store)
        d.sid = "sample"
        d.write = unittest.mock.Mock()
        with self.store.db(True) as db:
            hook.handle(db, target, {"hook_event_name": "UserPromptSubmit", "prompt": "Work"}, 1000)
            hook.handle(db, target, {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": d.sid}, 1010)
        return d

    def readings(self):
        for at in (1100, 1150):
            desk.usage.observe_claude(self.store, {"five_hour": (at/100, 4000), "seven_day": (9, 6000)}, at)

    def test_stream_does_not_publish_provider_error_blocks_as_progress(self):
        d = desk.Desk("host", self.store)
        d.sid = "sample"
        d.handle({"type": "assistant", "message": {"content": [{"type": "text", "text": "Working"}]}})
        d.handle({"type": "assistant", "error": "rate_limit",
                  "message": {"content": [{"type": "text", "text": "PRIVATE diagnostic"}]}})
        d.handle({"type": "result", "is_error": True, "result": "PRIVATE detail"})
        self.assertEqual([(r["text"], r["final"]) for r in d.log.rows("1", (), "ASC", 10)],
                         [("Working", 0), (hook.LIMIT_REACHED, 1)])

    def test_codex_forecast_does_not_cancel_a_claude_quota_wait(self):
        d = self.cutoff()
        self.readings()
        with self.store.db(True) as db:
            hook.add(db, "host", "agent", "Forecast", 1155, False, "quota/codex/2000/1", "hub")
        with patch("time.time", return_value=1160):
            d.resume_quota()
            d.resume_quota()
        d.write.assert_called_once_with(hook.CONTINUE)

    def test_quota_waits_for_explicit_reset_and_new_readings(self):
        d = self.cutoff()
        desk.shifts.refused(self.store, "rate_limit", reset=1200, now=1011)
        self.readings()
        for at in (1160, 1200, 1210, 1240):
            if at > 1200:
                desk.usage.observe_claude(self.store, {"five_hour": (at/100, 4000), "seven_day": (9, 6000)}, at)
            with patch("time.time", return_value=at):
                d.resume_quota()
            self.assertEqual(d.write.call_count, int(at == 1240))

    def test_quota_needs_thirty_seconds_after_the_first_new_reading(self):
        for at in (990, 1100, 1101, 1130):
            if at == 1100:
                d = self.cutoff()
            desk.usage.observe_claude(self.store, {"five_hour": (at/100, 4000), "seven_day": (9, 6000)}, at)
            if at >= 1100:
                with patch("time.time", return_value=at):
                    d.resume_quota()
                self.assertEqual(d.write.call_count, int(at == 1130))

    def test_quota_does_not_wait_for_a_quiet_account(self):
        d = self.cutoff()
        for at in range(1100, 1170, 10):
            desk.usage.observe_claude(self.store, {"five_hour": (at/100, 4000), "seven_day": (9, 6000)}, at)
            with patch("time.time", return_value=at):
                d.resume_quota()
        d.write.assert_called_once_with(hook.CONTINUE)

    def test_quota_does_not_follow_an_owner_or_shift(self):
        d = self.cutoff()
        self.readings()
        with patch("time.time", return_value=1160):
            with patch.dict(desk.shifts.SETTINGS, resume_after_quota=False):
                d.resume_quota()
            with self.store.db(True) as db:
                desk.shifts.begin(db, "host", "codex", "owner", "owner")
            d.resume_quota()
            with self.store.db(True) as db:
                desk.shifts.begin(db, "host", "claude", "owner", "owner")
            d.resume_quota()
            d.write.assert_not_called()

    def test_an_owner_message_cancels_quota_return(self):
        d = self.cutoff()
        self.readings()
        d.log.add("owner", "Stop")
        with patch("time.time", return_value=1160):
            d.resume_quota()
        d.write.assert_not_called()

    def test_quota_readings_must_be_fresh_and_both_present(self):
        d = self.cutoff()
        self.readings()
        for now in (1149, 1800):
            with patch("time.time", return_value=now):
                d.resume_quota()
        desk.usage.observe_claude(self.store, {"five_hour": (20, 4000)}, 1200)
        with patch("time.time", return_value=1210):
            d.resume_quota()
        d.write.assert_not_called()

    def test_restart_after_long_outage(self):
        d = desk.Desk("host", self.store)
        with patch("time.time", return_value=1000):
            number = d.log.add("owner", "Work")
            d.log.arrived(number)
            d.log.add("agent", "In progress", final=False)
        self.assertEqual(d.log.state()["state"], "idle")
        d.interrupted()
        d.interrupted()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE author='hub'").fetchone()[0], 1)

    def test_daily_check_does_not_hide_interrupted_work(self):
        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                d = desk.Desk("host", self.store)
                d.log.arrived(d.log.add("owner", "Review notes"))
                note = d.log.add("owner", "Daily check")
                with self.store.db(True) as db:
                    db.execute("UPDATE seat_messages SET author='hub' WHERE id=?", (note,))
                if delivered:
                    d.log.arrived(note)
                self.assertTrue(d.log.cancel(d.log.add("owner", "Later")))
                d.interrupted()
                d.interrupted()
                rows = d.log.rows("m.role='agent' AND m.id>?", (note,), "ASC", 2)
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["text"].endswith(desk.RESTARTED))
                d.log.arrived(note)

    def test_restart_ignores_old_busy_signal(self):
        d = desk.Desk("host", self.store)
        d.log.add("agent", "Done")
        with patch.object(desk.contexts, "live", return_value={"fresh": True, "busy": True}), patch.object(d, "tell") as tell:
            d.interrupted()
            number = d.log.add("owner", "Wait")
            d.interrupted()
            d.log.stopped(number)
            d.interrupted()
            tell.assert_not_called()

    def test_start_checks_both_program_and_project_before_work(self):
        program = self.folder/"program"
        project = self.folder/"project"
        with patch.object(desk, "CLAUDE", program), patch.object(desk.seat, "root", return_value=project):
            self.assertIn(str(program), desk.missing("host"))
            program.touch()
            self.assertIn(str(project), desk.missing("host"))
            project.mkdir()
            self.assertEqual(desk.missing("host"), "")
        self.assertEqual(desk.folder(Path("/srv/example.one")).name, "-srv-example-one")

    @unittest.skipIf(machine.WINDOWS, "Windows cannot sync a folder")
    def test_pin_is_private_and_synced_before_start(self):
        pin = self.folder/"seat/session"
        desk.put(pin, "old")
        self.assertEqual(pin.parent.stat().st_mode & 0o777, 0o700)
        pin.chmod(0o644)
        saved = []

        def sync(fd):
            if os.path.samestat(os.fstat(fd), pin.parent.stat()):
                saved.append((pin.read_text(), pin.stat().st_mode & 0o777))

        with patch("os.fsync", sync):
            desk.put(pin, "new")
        self.assertEqual(saved, [("new", 0o600)])

    def test_controller_role(self):
        from controller import stand_in
        for prompt in (desk.ROLE, stand_in.ROLE):
            self.assertIn("only holder of that role", prompt)

    def test_decision_rules_once_per_role(self):
        from controller import stand_in, startup
        from hub import asks
        for enabled in (True, False):
            with patch.dict(startup.SETTINGS, managed_startup=enabled):
                if enabled and not (Path(__file__).resolve().parents[1]/"tools/public_copy.py").is_file():
                    with self.assertRaisesRegex(ValueError, "optional module"):
                        desk.role("host")
                    continue
                roles = [desk.role("host")]
                actor = unittest.mock.Mock(target="host", row={"thread": ""})
                actor.call.side_effect = stand_in.Refused("captured")
                with self.assertRaises(stand_in.Refused):
                    stand_in.StandIn.open(actor, dict(files=self.folder, wide={}))
                start = actor.call.call_args.kwargs
                roles.append(start["developerInstructions"])
                tool = start["dynamicTools"][0]
                self.assertIn("No answer comes back now", tool["description"])
                self.assertNotIn(asks.OWNER_STEPS, tool["description"])
                for role in roles:
                    self.assertIn(asks.OWNER_STEPS, role)
                    self.assertIn(desk.AI_LANGUAGE, role)
                    self.assertIn("Check existing decisions", role)
                    for rule in ("what to read within scope", "Never approve for the owner", "Never retry or bypass"):
                        self.assertEqual(role.count(rule), 1, rule)
                    if enabled:
                        self.assertIn("keep the step on hold", role)
                        self.assertIn("independent reviews", role)

    def test_only_hub_reviews_skip_the_policy_in_streamed_turns(self):
        from controller import stand_in
        from hub import asks
        cfg = {"project_root": str(self.folder)}
        number = asks.add(self.store, cfg, "fixture", "host", "Which draft?")["id"]
        asks.resolve(self.store, cfg, "fixture", number, True, 0)
        actor = desk.Desk("host", self.store)
        actor.sid = str(uuid.uuid4())
        review = actor.log.claim()
        original = review["text"]
        self.assertIn(asks.OWNER_STEPS, original)
        compact = original.replace(asks.OWNER_STEPS+"\n", "")
        self.assertIn("No permission was granted", compact)
        self.assertIn(f"--reopen {number} 1", compact)
        for sender, method in ((actor, "write"), (stand_in.StandIn("host", self.store), "say_to")):
            with patch.object(sender, method, return_value="turn") as send:
                for author, ref, expected in (("hub", review["ref"], compact),
                                              (None, review["ref"], original), ("hub", "note/staff/1", original)):
                    sender.send(dict(review, author=author, ref=ref, again=True))
                    self.assertEqual(send.call_args.args[0], expected+desk.seat.AGAIN)

    def test_decision_pointers(self):
        role = desk.role("host")
        for hint in ("--run", "--why", "#settings/cloud"):
            with self.subTest(hint=hint):
                self.assertTrue(hint in role)

    def test_first_read_waits_for_permission_to_delegate(self):
        for name in ("project.md", "start.md"):
            with self.subTest(name=name):
                note = (desk.BRIEFS/name).read_text()
                self.assertIn("open no other agent before the owner has answered", note)
                self.assertNotIn("Give long reading to a helper", note.split("owner has answered")[0])

    def test_desk_command_uses_auto_mode_no_prompts_and_refuses_admin_tools(self):
        seat = desk.Desk("host", self.store)
        seat.applied, seat.engine = seat.wanted()
        for known, flag in ((False, "--session-id"), (True, "--resume")):
            cmd = seat.command("sid-1", known)
            self.assertEqual(flag_values(cmd, flag), ["sid-1"])
            self.assertEqual(flag_values(cmd, "--permission-mode"), ["auto"])
            self.assertEqual(flag_values(cmd, "--permission-prompts"), ["none"])
            role = cmd[cmd.index("--append-system-prompt")+1]
            with self.subTest(known=known):
                self.assertEqual([word for word in ("--meanwhile", "--link", "|WHO") if word not in role], [])
            disallowed = flag_values(cmd, "--disallowedTools")
            for tool in ADMIN:
                self.assertIn(tool, disallowed)

    def test_terminal_command_and_settings_enforce_auto_mode_and_permission_hook(self):
        seat = terminal.Terminal("host", self.store)
        seat.applied, seat.engine = seat.wanted()
        cmd = seat.command("sid-1", False)
        self.assertEqual(flag_values(cmd, "--permission-mode"), ["auto"])
        disallowed = flag_values(cmd, "--disallowedTools")
        for tool in ADMIN:
            self.assertIn(tool, disallowed)
        settings = json.loads(flag_values(cmd, "--settings")[0])
        self.assertEqual(settings, seat.settings())
        hooks = [h["command"] for entry in settings["hooks"]["PermissionRequest"] for h in entry["hooks"]]
        self.assertTrue(hooks)
        for command in hooks:
            script, database, target = shlex.split(command)[-3:]
            self.assertEqual((Path(script), Path(database), target), (Path(hook.__file__).resolve(), self.store.path, "host"))

    def test_hook_denies_permission_requests_without_touching_the_database(self):
        missing = self.folder/"no-such-dir"/"hub.sqlite3"
        for event in ({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "sudo id"}},
                      {"hook_event_name": "PermissionRequest", "agent_id": "sub-1", "tool_name": "Bash"}):
            out = io.StringIO()
            with (patch.object(sys, "stdin", io.StringIO(json.dumps(event))), redirect_stdout(out),
                  patch.object(hook, "store", side_effect=AssertionError),
                  patch.object(sqlite3, "connect", side_effect=AssertionError)):
                hook.main(str(missing), "host")
            got = json.loads(out.getvalue())["hookSpecificOutput"]
            self.assertEqual((got["hookEventName"], got["decision"]["behavior"]), ("PermissionRequest", "deny"))
            self.assertTrue(got["decision"]["message"].strip())
            self.assertEqual(hook.handle(None, "host", event)["hookSpecificOutput"]["decision"]["behavior"], "deny")
        self.assertFalse(missing.parent.exists())


if __name__ == "__main__":
    unittest.main()
