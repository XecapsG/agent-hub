"""Session bridge durability, idempotency, expiry, pictures and CLI exit codes. docs/session-bridge.md"""
import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from controller import bridge, media, seat
from hub import reports
from hub.__main__ import main
from hub.store import Problem
from empty_db import fresh_store
from hub.targets import TARGETS

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class BridgeTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root, self.projects = base/"hub", base/"projects"
        self.project = self.projects/"alpha"
        (self.root/"config").mkdir(parents=True)
        (self.project/"docs").mkdir(parents=True)
        (self.root/"config/hub.json").write_text(json.dumps({"owners": ["owner"], "sign_in": "tailscale", "project_root": str(self.projects)}))
        self.cfg = {"project_root": str(self.projects)}
        self.store = fresh_store(self.root/"data/hub.sqlite3")
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES('alpha','Alpha','alpha',0,'Test','claude-opus-5-6','xhigh',0,'open',1000,'owner',1000,1000)")
        self.enterContext(TARGETS.attached(self.store, self.projects))
        self.enterContext(patch.object(seat, "INBOX", base/"inbox"))
        self.picture = self.project/"docs/ok.png"
        self.picture.write_bytes(PNG)

    def cli(self, *args, text=""):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(text)), redirect_stdout(out), redirect_stderr(err):
            code = main(["session", *args], root=self.root)
        return code, out.getvalue(), err.getvalue()

    def test_open_close_reopen_keeps_history_and_refuses_other_parent(self):
        with patch.object(bridge.time, "time", return_value=1000.0):
            opened = bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini", "Reviews pictures")
        self.assertEqual((opened["id"], opened["chat"], opened["link"]), ("critic", "chat/critic", "offline"))
        first_id = bridge.identity(bridge.find(self.store, "critic"))
        bridge.Log(self.store, "critic").add("owner", "Look at this")
        bridge.say(self.store, self.cfg, "critic", "Looks good.")
        self.assertEqual(bridge.close(self.store, "critic"), {"id": "critic", "closed": True})
        self.assertNotIn("critic", TARGETS)
        with self.assertRaises(Problem) as closed:
            bridge.find(self.store, "critic")
        self.assertEqual(closed.exception.status, 404)
        with self.assertRaises(Problem):
            bridge.open_session(self.store, "owner", "host", "critic", "Critic", "gemini")
        # Reopening restores the chat with all previous messages under a fresh session identity.
        with patch.object(bridge.time, "time", return_value=2000.0):
            reopened = bridge.open_session(self.store, "owner", "alpha", "critic", "Critic 2", "gemini")
        self.assertEqual((reopened["link"], TARGETS["critic"].title), ("offline", "Critic 2"))
        self.assertNotEqual(bridge.identity(bridge.find(self.store, "critic")), first_id)
        texts = [turn["messages"][0]["text"] for turn in bridge.Log(self.store, "critic").page()["turns"]]
        self.assertEqual(texts, ["Look at this", "Looks good."])

    def test_a_chat_that_the_owner_removed_answers_with_exit_code_4(self):
        again = ("open", "alpha", "critic", "--title", "Critic", "--ai", "gemini")
        self.assertEqual(self.cli(*again)[0], 0)
        seat.Log(self.store, "critic").add("owner", "Look at this")
        bridge.owner(self.store, {"target": "critic", "op": "remove"})
        for args in (again, ("next", "critic"), ("state", "critic", "idle")):
            code, out, err = self.cli(*args)
            self.assertEqual((code, out, err.count("\n")), (4, "", 1))
            self.assertIn("The owner removed this chat.", err)
        self.assertNotIn("critic", TARGETS)
        bridge.owner(self.store, {"target": "critic", "op": "back"})
        code, out, _ = self.cli("next", "critic")
        self.assertEqual((code, json.loads(out)["text"]), (0, "Look at this"))

    def test_old_wait_and_reply_stop_at_reopen(self):
        def reopen(*args):
            bridge.close(self.store, "critic")
            bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
            seat.Log(self.store, "critic").add("owner", "New work")
            return []

        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        with self.subTest(step="wait"), self.assertRaises(Problem):
            bridge.take(self.store, "critic", 5, reopen)
        with self.subTest(step="first claim"):
            self.assertFalse(bridge.take(self.store, "critic")["again"])
        with patch.object(reports, "load", side_effect=reopen), self.assertRaises(Problem):
            bridge.say(self.store, self.cfg, "critic", "Old reply")
        self.assertEqual(bridge.link(bridge.find(self.store, "critic"))["link"], "offline")

    def test_take_redelivers_until_say_to_and_keeps_busy(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        # Empty queue returns None (CLI exit code 3) and brings an offline session back to idle.
        self.assertIsNone(bridge.take(self.store, "critic"))
        self.assertEqual(bridge.link(bridge.find(self.store, "critic"))["link"], "idle")
        code, out, err = self.cli("next", "critic")
        self.assertEqual((code, out, err), (bridge.NOTHING, "", ""))
        self.assertEqual(bridge.NOTHING, 3)

        # next never clears busy.
        self.assertEqual(bridge.tell(self.store, "critic", "busy")["link"], "busy")
        self.assertIsNone(bridge.take(self.store, "critic"))
        self.assertEqual(bridge.link(bridge.find(self.store, "critic"))["link"], "busy")

        # Messages stay undelivered across repeated take() calls until say --to names their id.
        log = bridge.Log(self.store, "critic")
        m1 = log.add("owner", "First task", [PNG])
        m2 = log.add("owner", "Second task")
        got1 = bridge.take(self.store, "critic")
        self.assertEqual((got1["id"], got1["text"], got1["again"], got1["note"]), (m1, "First task", False, ""))
        self.assertEqual(len(got1["files"]), 1)
        self.assertEqual(Path(got1["files"][0]).read_bytes(), PNG)
        # Loop crash before answering: next returns the same message with again=True and a note.
        got1_again = bridge.take(self.store, "critic")
        self.assertEqual((got1_again["id"], got1_again["text"], got1_again["again"]), (m1, "First task", True))
        self.assertEqual(got1_again["note"], seat.AGAIN.strip())
        # say without --to does not mark m1 delivered.
        bridge.say(self.store, self.cfg, "critic", "Still looking.")
        self.assertEqual((bridge.take(self.store, "critic")["id"], bridge.take(self.store, "critic")["again"]), (m1, True))
        # say --to marks m1 delivered so next moves on to m2, and busy is still preserved.
        bridge.say(self.store, self.cfg, "critic", "First done.", to=m1)
        got2 = bridge.take(self.store, "critic")
        self.assertEqual((got2["id"], got2["text"], got2["again"]), (m2, "Second task", False))
        self.assertEqual(bridge.link(bridge.find(self.store, "critic"))["link"], "busy")

    def test_lost_receipt_after_commit(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        args = ("say", "critic", "--file", "-", "--key", "one")
        with patch("sys.stdout") as out, patch("sys.stdin", io.StringIO("Done")), redirect_stderr(io.StringIO()):
            out.flush.side_effect = BrokenPipeError
            with patch("os.dup2"):
                self.assertEqual(main(["session", *args], root=self.root), 1)
        code, reply, _ = self.cli(*args, text="Done")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(reply)["already"])

    def test_reply_key_taken_while_loading_pictures(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        log = bridge.Log(self.store, "critic")

        def other_writer(*args):
            log.add("agent", "First", [PNG], ref="say/one")
            return []

        with patch.object(reports, "load", side_effect=other_writer):
            with self.assertRaisesRegex(Problem, "--key"):
                bridge.say(self.store, self.cfg, "critic", "Second", key="one")
        self.assertEqual(bridge.say(self.store, self.cfg, "critic", "First", key="one"),
                         {"id": 1, "pictures": 1, "already": True})

    def test_say_key_idempotency_note_state_written_and_cli(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        bridge.tell(self.store, "critic", "idle")
        m1 = bridge.Log(self.store, "critic").add("owner", "Please check")

        # --note keeps the chat active until a final answer arrives.
        note = bridge.say(self.store, self.cfg, "critic", "Working on it", final=False, to=m1)
        self.assertFalse(note["already"])
        self.assertEqual(bridge.Log(self.store, "critic").state()["state"], "active")
        done = bridge.say(self.store, self.cfg, "critic", "All checked.", final=True, key="ans-1")
        self.assertEqual((done["already"], bridge.Log(self.store, "critic").state()["state"]), (False, "idle"))

        # Repeating --key with the same text is idempotent; different text is a 400 error.
        again = bridge.say(self.store, self.cfg, "critic", "All checked.", key="ans-1")
        self.assertEqual(again, {"id": done["id"], "pictures": 0, "already": True})
        with self.assertRaises(Problem) as conflict:
            bridge.say(self.store, self.cfg, "critic", "Changed answer.", key="ans-1")
        self.assertEqual(conflict.exception.status, 400)
        self.assertEqual(len(bridge.Log(self.store, "critic").rows("m.ref=?", ("say/ans-1",), "ASC", 10)), 1)
        # --to must name an owner message of this session.
        with self.assertRaises(Problem) as bad_to:
            bridge.say(self.store, self.cfg, "critic", "Bad target", to=done["id"])
        self.assertEqual(bad_to.exception.status, 400)

        # written() reads relative files, absolute files, and stdin, and refuses invalid UTF-8.
        (self.project/"reply.md").write_text("From relative file")
        outside = self.root/"abs.md"
        outside.write_text("From absolute file")
        (self.project/"bad.md").write_bytes(b"\xff\xfe")
        self.assertEqual(bridge.written(self.store, self.cfg, "critic", "reply.md"), "From relative file")
        self.assertEqual(bridge.written(self.store, self.cfg, "critic", str(outside)), "From absolute file")
        with patch.object(sys, "stdin", io.StringIO("From stdin")):
            self.assertEqual(bridge.written(self.store, self.cfg, "critic", "-"), "From stdin")
        with self.assertRaises(Problem) as bad_utf8:
            bridge.written(self.store, self.cfg, "critic", "bad.md")
        self.assertEqual(bad_utf8.exception.status, 400)

        # End-to-end through the CLI subcommand.
        m2 = bridge.Log(self.store, "critic").add("owner", "Via CLI")
        code, out, err = self.cli("next", "critic")
        self.assertEqual((code, err, json.loads(out)["id"], json.loads(out)["again"]), (0, "", m2, False))
        code, out, _ = self.cli("say", "critic", "--file", "-", "--to", str(m2), "--key", "cli-1", text="CLI answer")
        self.assertEqual((code, json.loads(out)["already"]), (0, False))
        code, out, _ = self.cli("say", "critic", "--file", "-", "--to", str(m2), "--key", "cli-1", text="CLI answer")
        self.assertEqual((code, json.loads(out)["already"]), (0, True))
        code, out, err = self.cli("say", "critic", "--file", "-", "--key", "cli-1", text="Conflict")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("--key", err)
        self.assertEqual(self.cli("next", "critic")[0], bridge.NOTHING)

    def test_say_enforces_report_picture_rules(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        saved = bridge.say(self.store, self.cfg, "critic", "With picture", pictures=("docs/ok.png", str(self.picture)))
        self.assertEqual(saved["pictures"], 2)
        self.assertEqual(bridge.Log(self.store, "critic").image(saved["id"], 0), PNG)

        # Hidden folders (like ~/.local), hidden files, non-public folders, symlinks and fake images are refused.
        for bad in (self.projects/".local/hidden.png", self.project/".local/hidden.png", self.project/"docs/.secret.png", self.project/"src/private.png"):
            bad.parent.mkdir(parents=True, exist_ok=True)
            bad.write_bytes(PNG)
        (self.project/"docs/link.png").symlink_to(self.picture)
        (self.project/"docs/fake.png").write_bytes(b"not a png")
        for ref in (str(self.projects/".local/hidden.png"), ".local/hidden.png", "docs/.secret.png", "src/private.png", "docs/link.png", "docs/fake.png"):
            with self.subTest(ref), self.assertRaises(Problem) as refused:
                bridge.say(self.store, self.cfg, "critic", "No", pictures=(ref,))
            self.assertEqual(refused.exception.status, 400)

        # Picture count (>8), per-file limit (>8 MB) and total limit (>24 MB) are enforced.
        with self.assertRaises(Problem) as too_many:
            bridge.say(self.store, self.cfg, "critic", "Many", pictures=("docs/ok.png",)*(reports.PICTURES+1))
        self.assertEqual(too_many.exception.status, 400)
        with patch.object(media, "MAX_FILE", len(PNG)-1), self.assertRaises(Problem) as too_big:
            bridge.say(self.store, self.cfg, "critic", "Big", pictures=("docs/ok.png",))
        self.assertEqual(too_big.exception.status, 400)
        with patch.object(reports, "TOTAL", len(PNG)), self.assertRaises(Problem) as too_much:
            bridge.say(self.store, self.cfg, "critic", "Total", pictures=("docs/ok.png", "docs/ok.png"))
        self.assertEqual(too_much.exception.status, 400)

    def test_busy_and_close_affect_only_one_session(self):
        for name in ("first", "second"):
            bridge.open_session(self.store, "owner", "alpha", name, name, "gemini")
        bridge.tell(self.store, "first", "busy")
        self.assertEqual(bridge.find(self.store, "second")["state"], "offline")
        bridge.close(self.store, "second")
        self.assertEqual(bridge.find(self.store, "first")["state"], "busy")

    def test_old_heartbeat_cannot_reconnect_a_reopened_chat(self):
        with patch.object(bridge.time, "time", return_value=100):
            bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
            bridge.close(self.store, "critic")
        with patch.object(bridge.time, "time", return_value=200):
            bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
            bridge.sign(self.store, "critic", 100)
        self.assertEqual(bridge.find(self.store, "critic")["state"], "offline")

    def test_silence_over_ten_minutes_turns_link_unknown(self):
        bridge.open_session(self.store, "owner", "alpha", "critic", "Critic", "gemini")
        for state in ("idle", "busy"):
            bridge.tell(self.store, "critic", state)
            row = bridge.find(self.store, "critic")
            at = row["sign"]
            self.assertEqual(bridge.link(row, now=at+bridge.SILENT)["link"], state)
            self.assertEqual(bridge.link(row, now=at+bridge.SILENT+1)["link"], "unknown")
        # Offline stays offline even after silence; an expired session is not reachable by there().
        bridge.tell(self.store, "critic", "offline")
        row = bridge.find(self.store, "critic")
        self.assertEqual(bridge.link(row, now=row["sign"]+bridge.SILENT+1)["link"], "offline")
        bridge.tell(self.store, "critic", "idle")
        self.assertTrue(bridge.there(self.store, "critic"))
        with self.store.db(True) as db:
            db.execute("UPDATE bridges SET sign=1 WHERE id='critic'")
        self.assertFalse(bridge.there(self.store, "critic"))


if __name__ == "__main__":
    unittest.main()
