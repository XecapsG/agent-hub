"""The morning report: DST transitions and late controller updates keep the right reporting window."""
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hub import machine, morning
from hub.store import Store
from hub.targets import TARGETS

ZONE = "America/Los_Angeles"
LA = machine.zone(ZONE)


class QuotaText(unittest.TestCase):
    def test_old_balance_and_nonweekly_reset_survive_the_report(self):
        now = 1800000000
        data = {"deepseek": {"balance": {"sign": "$", "total": 5, "old": True}},
                "claude": {"left": 10, "reset": now-60, "old": True}}
        with patch.object(morning.usage, "quota", return_value=data), patch.dict(morning.SETTINGS, morning={"zone":"UTC"}):
            money, reset = morning.quota(None, now)
        def read(line):
            return morning.rows("**Quota**\n- "+line)[-1]
        with self.subTest("balance"):
            self.assertEqual(money, "DeepSeek $5.00 left (old reading)")
            self.assertTrue(read(money)["old"])
            self.assertNotIn("old", read("DeepSeek $5.00 left"))
        with self.subTest("window"):
            self.assertNotIn("week", reset)
            previous = "Claude: a new week began on Jan 15, 07:59, no reading since"
            self.assertEqual(read(reset)["kind"], read(previous)["kind"])
            self.assertEqual(read(previous)["when"], "Jan 15, 07:59")
            expected = "2027-01-15T07:59+00:00" if machine.zone("UTC") else datetime.fromtimestamp(now-60).astimezone().isoformat(timespec="minutes")
            self.assertEqual(read(reset)["when"], expected)

    @unittest.skipIf(LA is None, "Los Angeles time zone data is missing")
    def test_promises_keep_the_year_and_both_fall_back_hours(self):
        with patch.dict(morning.SETTINGS, morning={"zone": ZONE}):
            for hour in ("2026-12-31T23:59-08:00", "2027-11-07T01:30-07:00", "2027-11-07T01:30-08:00"):
                stamp = morning.clock(datetime.fromisoformat(hour).timestamp())
                number = 8
                body = f"**{morning.OWED}**\n- Meadow: Result (promised {stamp}, question {number})"
                row = morning.rows(body)[-1]
                self.assertEqual((row["when"], row["number"]), (hour, str(number)))

    def test_small_shares_still_read_as_percentages(self):
        for left, expected in [(99.99999, "99.99999"), (0.00001, "0.00001"), (0.0, "0")]:
            row = {"left": left, "old": False, "reset": None}
            with patch.object(morning.usage, "quota", return_value={"claude": row}):
                line = morning.quota(None, 1800000000)[0]
            result = morning.rows("**Quota**\n- "+line)[-1]
            self.assertEqual((result["kind"], result["left"]), ("left", expected))


@unittest.skipIf(LA is None, "Los Angeles time zone data is missing")
class MorningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES('meadow','Meadow','meadow',0,'','claude','medium',0,'open',1,'test',1,1)")
        self.enterContext(TARGETS.attached(self.store, self.root))
        self.enterContext(patch.dict(morning.SETTINGS, {"morning": {"at": "08:00", "zone": ZONE}}))
        spaces = lambda *_, for_report=False: {"spaces": [{"space": s, "questions": 0, "counts": {}, "today": 0, "finished": [], "stops": []} for s in ("meadow", "host")]}
        self.enterContext(patch.object(morning.overview, "summary", side_effect=spaces))
        self.enterContext(patch.object(morning, "quota", return_value=[]))
        self.enterContext(patch("controller.seat.alive", return_value=True))

    def at(self, text):
        return datetime.fromisoformat(text).replace(tzinfo=LA).timestamp()

    def report(self, space, title, when, store=None):
        with (store or self.store).db(True) as db:
            return db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES(?,?,'ok','[]','usage','[]',?,'test',?)",
                              (space, title, when, f"{space}:{title}:{when}")).lastrowid

    def published(self, day):
        with self.store.db() as db:
            return db.execute("SELECT r.summary FROM morning_days m JOIN reports r ON r.id=m.report WHERE m.day=?", (day,)).fetchone()[0]

    def asked(self):
        with self.store.db() as db:
            return [r["seat"] for r in db.execute("SELECT seat FROM seat_messages ORDER BY id")]

    def test_reused_title_does_not_move_old_lines_to_a_new_project(self):
        from hub import reports
        due = self.at("2026-06-10 08:00")
        morning.owe(self.store, "meadow", "Trial result", now=due-100)
        morning.write(self.store, {}, "cli", "meadow", {"done": ["Checked trial"]}, now=due-60)
        morning.step(self.store, {}, due)

        def spaces():
            rows = reports.listing(self.store)["items"][0]["morning"]["rows"]
            return [r["space"] for r in rows if r["kind"] in ("owed", "line")]

        self.assertEqual(spaces(), ["meadow", "meadow"])
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET state='closed' WHERE id='meadow'")
        self.assertEqual(spaces(), [None, None])
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES('field','Meadow','field',0,'','claude','medium',0,'open',?,'test',?,?)", (due+1, due+2, due+2))
        self.assertEqual(spaces(), [None, None])

    def test_fall_back_dst_keeps_reports_from_the_extra_hour(self):
        self.report("meadow", "Before yesterday eight", self.at("2026-10-31 07:45"))
        self.report("meadow", "In the extra hour", self.at("2026-10-31 08:15"))
        morning.step(self.store, {}, self.at("2026-11-01 07:30"))
        self.assertIn("meadow", self.asked())
        self.report("meadow", "Later in the extra hour", self.at("2026-10-31 08:45"))
        morning.step(self.store, {}, self.at("2026-11-01 08:00"))
        body = self.published("2026-11-01")
        self.assertIn("In the extra hour", body)
        self.assertIn("Later in the extra hour", body)
        self.assertNotIn("Before yesterday eight", body)

    def test_spring_forward_dst_does_not_duplicate_previous_day_reports(self):
        self.report("meadow", "Before yesterday eight", self.at("2026-03-07 07:30"))
        morning.step(self.store, {}, self.at("2026-03-07 08:00"))
        self.assertIn("Before yesterday eight", self.published("2026-03-07"))
        morning.step(self.store, {}, self.at("2026-03-08 07:30"))
        self.assertEqual(self.asked(), ["host"])
        self.report("meadow", "After yesterday eight", self.at("2026-03-08 07:45"))
        morning.step(self.store, {}, self.at("2026-03-08 08:00"))
        body = self.published("2026-03-08")
        self.assertIn("After yesterday eight", body)
        self.assertNotIn("Before yesterday eight", body)
        # Also without a prior morning_days row, the fallback start is yesterday's scheduled hour in the owner's zone.
        fresh = Store(self.root/"spring.sqlite3")
        self.report("meadow", "Before yesterday eight", self.at("2026-03-07 07:30"), fresh)
        self.report("meadow", "After yesterday eight", self.at("2026-03-07 08:30"), fresh)
        self.assertEqual(morning.told(fresh, *morning.span(fresh, "2026-03-08", self.at("2026-03-08 08:00"))),
                         {"meadow": ["After yesterday eight (report 2)"]})

    def test_late_write_keeps_published_window_and_excludes_later_reports(self):
        self.report("meadow", "Yesterday morning", self.at("2026-06-09 09:00"))
        self.report("meadow", "Right before publish", self.at("2026-06-10 08:00:15"))
        morning.step(self.store, {}, self.at("2026-06-10 08:00:30"))
        self.report("meadow", "Today after publish", self.at("2026-06-10 10:00"))
        out = morning.write(self.store, {}, "claude", "meadow", {"done": ["Late line"]}, now=self.at("2026-06-10 12:00"))
        self.assertTrue(out["published"])
        body = self.published("2026-06-10")
        self.assertIn("Late line", body)
        self.assertIn("Yesterday morning", body)
        self.assertIn("Right before publish", body)
        self.assertNotIn("Today after publish", body)
        morning.step(self.store, {}, self.at("2026-06-11 08:00:20"))
        tomorrow = self.published("2026-06-11")
        self.assertIn("Today after publish", tomorrow)
        self.assertNotIn("Right before publish", tomorrow)
        self.assertNotIn("Yesterday morning", tomorrow)


if __name__ == "__main__":
    unittest.main()
