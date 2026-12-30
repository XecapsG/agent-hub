"""Decisions and reports accept tabs and CRLF line ends and separate control-character errors."""
from pathlib import Path
import tempfile
import unittest

from hub import asks, reports
from hub.store import Problem, Store


class AsksAndReportsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        self.cfg = {"project_root": str(self.root), "home": str(self.root)}

    def test_decisions_accept_tabs_and_crlf_and_separate_control_errors(self):
        first = asks.add(self.store, self.cfg, "claude", "host", "Which layout?", ("A", "B"), why="col1\tcol2\r\nline2\rline3")
        second = asks.add(self.store, self.cfg, "claude", "host", "Keep draft?", ("Yes", "No"))
        third = asks.add(self.store, self.cfg, "claude", "host", "Deploy now?", ("Yes", "No"))
        got = asks.decide(self.store, self.cfg, "owner", {
            "answers": [{"id": first["id"], "choice": 1, "words": "a\tb\r\nc\rd"}, {"id": second["id"], "choice": 2, "words": ""}]})
        self.assertEqual(got, {"saved": [first["id"], second["id"]], "refused": []})
        asks.decide(self.store, self.cfg, "owner", {"entry": third["id"], "question": "diff:\r\n\t+line"})
        asks.explain(self.store, "claude", "host", third["id"], "step1\tstep2\r\ndone")
        with self.store.db(True) as db:
            asked_at = db.execute("SELECT at FROM asks WHERE id=?", (third["id"],)).fetchone()["at"]
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','ok',?,1)", (asked_at+1,))
        asks.answered(self.store, "host", third["id"], "yes\tgo\r\nnow")
        with self.store.db() as db:
            row = db.execute("SELECT why,words FROM asks WHERE id=?", (first["id"],)).fetchone()
            self.assertEqual((row["why"], row["words"]), ("col1\tcol2\nline2\nline3", "a\tb\nc\nd"))
            notes = [r["text"] for r in db.execute("SELECT text FROM ask_notes WHERE entry=? ORDER BY id", (str(third["id"]),))]
            self.assertEqual(notes, ["diff:\n\t+line", "step1\tstep2\ndone"])
            self.assertEqual(db.execute("SELECT words FROM asks WHERE id=?", (third["id"],)).fetchone()["words"], "yes\tgo\nnow")
        for call in (lambda: asks.typed("bad\x07text", "your note"),
                     lambda: asks.line("bad\x07text", 100, "the reason", breaks=True),
                     lambda: asks.line("bad\x07text", 100, "the question")):
            with self.assertRaises(Problem) as caught:
                call()
            self.assertEqual((caught.exception.status, str(caught.exception)), (400, "Invalid input. Nothing submitted. Check the form entries."))
        with self.assertRaises(Problem) as caught:
            asks.typed("a"*(asks.WORDS+1), "your note")
        self.assertIn(f"at most {asks.WORDS} characters", str(caught.exception))
        for bad in ("a\nb", "a\r\nb"):
            with self.assertRaises(Problem) as caught:
                asks.line(bad, 100, "the question")
            self.assertIn("in one line", str(caught.exception))

    def test_reports_accept_tabs_and_crlf_and_separate_control_errors(self):
        made = reports.add(self.store, self.cfg, "claude", "host", "Build done", "col1\tcol2\r\nline2\rline3", link="usage")
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT summary FROM reports WHERE id=?", (made["id"],)).fetchone()["summary"], "col1\tcol2\nline2\nline3")
        for title, summary in (("Build done", "bad\x07text"), ("bad\x07title", "ok")):
            with self.assertRaises(Problem) as caught:
                reports.add(self.store, self.cfg, "claude", "host", title, summary)
            self.assertEqual((caught.exception.status, str(caught.exception)), (400, "Invalid input. Nothing submitted. Check the form entries."))
        with self.assertRaises(Problem) as caught:
            reports.add(self.store, self.cfg, "claude", "host", "line1\nline2", "ok")
        self.assertIn("one line", str(caught.exception))
        with self.assertRaises(Problem) as caught:
            reports.add(self.store, self.cfg, "claude", "host", "Long", "a"*(reports.SUMMARY+1))
        self.assertIn(f"at most {reports.SUMMARY} characters", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
