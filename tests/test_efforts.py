"""The effort that the owner chose for one task: kept with it, shown, told once, and used by whoever starts for it."""
from pathlib import Path
import tempfile
import unittest

from controller import desk
from hub import asked, efforts, todos
from hub.server import api
from hub.store import Problem, Store
from hub.targets import TARGETS


class Efforts(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store, self.cfg = Store(root/"hub.sqlite3"), {"owners": ["owner"], "project_root": str(root)}
        self.enterContext(TARGETS.attached(self.store, root))
        todos.add(self.store, "test", ("Draw the map", "Check the roads", "Old one"), 0)
        todos.change(self.store, "test", "done", ["T3"])

    def choose(self, effort, task="T1", actor="owner"):
        return api(self.store, self.cfg, actor, "POST", "/api/effort", {"space": "host", "task": task, "effort": effort})

    def listed(self):
        return {t["id"]: t.get("effort") for t in todos.listing(self.store)["tasks"]}

    def test_only_the_owner_chooses_and_only_a_level_that_exists(self):
        self.assertEqual(self.choose("high"), {"id": "T1", "effort": "high", "told": False})
        self.assertEqual(self.listed(), {"T1": "high, chosen by the owner", "T2": None})
        for more in (dict(effort="huge"), dict(effort="high", actor="guest"), dict(effort="high", task="T9"), dict(effort="high", task="T3")):
            with self.subTest(more), self.assertRaises(Problem):
                self.choose(**more)
        self.choose("")
        self.assertEqual(self.listed(), {"T1": None, "T2": None})

    def test_the_controller_hears_it_once_with_the_next_message(self):
        self.assertEqual(efforts.news(self.store, "host", 1), "")
        self.choose("xhigh")
        self.choose("low", "T2")
        said = efforts.news(self.store, "host", 7)
        self.assertIn("T1 “Draw the map”: xhigh; T2 “Check the roads”: low.", said)
        self.assertEqual(efforts.news(self.store, "host", 7), said, "a second try of the message has the same words")
        self.assertEqual(efforts.news(self.store, "host", 8), "")
        self.assertEqual(self.choose("xhigh"), {"id": "T1", "effort": "xhigh", "told": True})
        # Taken back before the controller heard of it is no news. After that it is.
        self.choose("max")
        self.choose("xhigh")
        self.assertEqual(efforts.news(self.store, "host", 9), "")
        self.choose("")
        self.assertIn("T1 “Draw the map”: your choice again.", efforts.news(self.store, "host", 10))
        self.assertEqual(efforts.news(self.store, "meadow", 11), "")

    def test_it_travels_with_a_message_and_makes_none(self):
        seat = desk.Desk.__new__(desk.Desk)
        seat.store, seat.target = self.store, "host"
        self.choose("high")
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages").fetchone()[0], 0)
        first = seat.turn_text({"id": 3, "text": "Go on", "again": False})
        self.assertTrue(first.startswith("Go on\n\n(System note: in Tasks the owner chose"))
        self.assertEqual(seat.turn_text({"id": 3, "text": "Go on", "again": False}), first)
        self.assertEqual(seat.turn_text({"id": 4, "text": "And this", "again": False}), "And this")

    def test_the_levels_are_those_of_whoever_does_the_task(self):
        found = {who: [(one["id"], one["only"]) for one in efforts.offer(who)] for who in ("claude:maps", "codex", "gemini", "", "Clear tasks")}
        self.assertEqual([level for level, _ in found["claude:maps"]], ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual([level for level, _ in found["codex"]][-2:], ["ultra", "persistent"])
        self.assertEqual(found["gemini"], [])
        self.assertEqual(found[""], found["Clear tasks"])
        self.assertEqual(found[""][-3:], [("max", ""), ("ultra", "Codex"), ("persistent", "Codex")])

    def test_the_pages_and_a_message_name_it(self):
        with self.store.db(True) as db:
            number = db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered,ref) VALUES('host','owner','Draw it',1,1,1,'x')").lastrowid
        todos.change(self.store, "test", "note", ["T1"], message=number)
        self.choose("high")
        self.assertEqual(todos.read(self.store, [str(number)])[0]["efforts"], {"T1": "high"})
        card = api(self.store, self.cfg, "owner", "GET", "/api/collaboration/host/T1", {})["given"]
        self.assertEqual((card["effort"], card["effortTold"], len(card["levels"])), ("high", False, 7))
        self.assertNotIn("levels", api(self.store, self.cfg, "owner", "GET", "/api/collaboration/host/T3", {})["given"])
        row = next(t for t in api(self.store, self.cfg, "owner", "GET", "/api/overview/host", {})["tasks"] if t["id"] == "T1")
        self.assertEqual(row["effort"], "high")

    def test_a_job_names_its_task(self):
        self.choose("high")
        with self.store.db() as db:
            for job, found in (("T1", ("T1", "high")), ("t1-maps", ("T1", "high")), ("T12", (None, None)), ("maps-T1", (None, None)), ("T2", (None, None))):
                self.assertEqual(efforts.wanted(db, "host", job), found, job)
