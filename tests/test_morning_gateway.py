"""Morning report prompts and CLI checks without touching real seats or config."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import seat
from hub import morning, shifts, targets
from hub.store import Problem, Store


class MorningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root/"hub.sqlite3")
        self.home = self.root/"home"
        (self.home/"morning-proj").mkdir(parents=True)
        self.enterContext(targets.TARGETS.attached(self.store, self.home))

    def add_project(self, ident="morning-proj", title="Morning Proj", folder="morning-proj"):
        now = 1798000000.0
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES(?,?,?,1,'test','m','e',0,'open',?,'cli/test',?,?)", (ident, title, folder, now, now, now))

    def test_step_skips_workspaces_held_by_codex_stand_in(self):
        self.add_project()
        day1 = datetime(2026, 12, 24, 7, 40, tzinfo=timezone.utc).timestamp()
        day2 = datetime(2026, 12, 25, 7, 40, tzinfo=timezone.utc).timestamp()
        summary = {"spaces": [{"space": "morning-proj", "counts": {"working": 1}, "questions": 0},
                              {"space": "host", "counts": {}, "questions": 0}]}
        with self.store.db(True) as db:
            shifts.begin(db, "morning-proj", "codex", "owner", "me", now=day1-60)
        with (patch.dict(morning.SETTINGS, {"morning": {"at": "08:00", "zone": "UTC"}}),
              patch.object(morning.overview, "summary", return_value=summary),
              patch.object(seat, "alive", return_value=True)):
            morning.step(self.store, {}, day1)
            with self.store.db() as db:
                asked1 = [r["seat"] for r in db.execute("SELECT seat FROM seat_messages WHERE author='hub' AND at=?", (day1,))]
            self.assertEqual(asked1, ["host"])
            with self.store.db(True) as db:
                shifts.begin(db, "morning-proj", "claude", "owner", "me", now=day2-60)
                num = shifts.begin(db, "host", "codex", "owner", "me", now=day2-60)
                db.execute("UPDATE shifts SET state='on' WHERE id=?", (num,))
            morning.step(self.store, {}, day2)
            with self.store.db() as db:
                asked2 = [r["seat"] for r in db.execute("SELECT seat FROM seat_messages WHERE author='hub' AND at=?", (day2,))]
            self.assertEqual(asked2, ["morning-proj"])

    def test_queued_or_unanswered_morning_prompt_never_reaches_codex_stand_in(self):
        from controller import handover
        t0 = 1798000000.0
        with self.store.db(True) as db:
            hub_id = db.execute("INSERT INTO seat_messages(seat,role,text,at,final,author) VALUES('host','owner','[HUB] Morning report.',?,1,'hub')", (t0,)).lastrowid
            owner_id = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','Please check the tests.',?,1)", (t0+1,)).lastrowid
        # StandIn (apart=True) skips undelivered Hub prompts and claims only owner messages.
        codex_log = seat.Log(self.store, "host")
        codex_log.apart = True
        self.assertEqual(codex_log.claim()["id"], owner_id)
        self.assertIsNone(codex_log.claim())
        shown = handover.messages(codex_log, "m.role='owner'", (), 10, 200)
        self.assertIn("Hub, ", shown)
        self.assertIn("not delivered yet: it waits for Claude:\n> [HUB] Morning report.", shown)
        self.assertNotIn("will be sent to you by itself:\n> [HUB] Morning report.", shown)
        # Claude (apart=False) still claims Hub morning prompts.
        self.assertEqual(seat.Log(self.store, "host").claim()["id"], hub_id)
        # An already-delivered Hub prompt left unanswered before handover is not handed to Codex.
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET delivered=? WHERE id=?", (t0+2, hub_id))
            db.execute("UPDATE seat_messages SET delivered=? WHERE id=?", (t0+3, owner_id))
        left = handover.unanswered(codex_log, t0+10)
        self.assertNotIn("[HUB] Morning report.", left)
        self.assertIn("Please check the tests.", left)

    def test_show_without_morning_config_raises_problem_instead_of_keyerror(self):
        base = dict(space=None, done=[], tried=[], stuck=[], today=[], waits=[], owe=None, ask=None, paid=None, show=False)
        with patch.dict(morning.SETTINGS, {"morning": {}}):
            with self.assertRaisesRegex(Problem, "Morning report off. No report created"):
                morning.run(self.store, {}, "cli/test", SimpleNamespace(**{**base, "show": True}))
            # --owe and --paid stay usable when morning reports are not configured.
            owed = morning.run(self.store, {}, "cli/test", SimpleNamespace(**{**base, "space": "host", "owe": "Promised result"}))
            self.assertEqual(morning.run(self.store, {}, "cli/test", SimpleNamespace(**{**base, "paid": owed["owed"]})), {"paid": owed["owed"]})


if __name__ == "__main__":
    unittest.main()
