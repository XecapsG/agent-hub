"""The same board and deadlines at home and away."""
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from controller import handover
from hub import asks, briefs, collaboration, machine, system, todos, usage
from hub.server import STATIC, api
from hub.store import Problem, Store
from page_words import page_words

ZONES = ("America/Los_Angeles", "Asia/Shanghai", "Asia/Kathmandu", "Pacific/Chatham", "UTC")


class Travel(unittest.TestCase):
    def zone(self, name):
        if machine.WINDOWS or not hasattr(time, "tzset"):
            self.skipTest("Changing the local time zone needs tzset")
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, TZ=name))
        time.tzset()

    def test_project_clock(self):
        for zone in ZONES:
            self.zone(zone)
            with self.subTest(zone=zone):
                day = "2027-03-14T00:05"
                at = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(zone)).timestamp()
                task = {"id": "A", "state": "active", "updatedAt": day, "dueAt": day}
                _, card = next(collaboration.cards({"tasks": [task]}, "meadow", at+86400))
                self.assertEqual((card["at"], card["due"]), (at, at))
                self.assertEqual(system.timestamp(day), system.timestamp(day+"Z"))

    def test_repeated_hour_in_briefs_and_instructions(self):
        self.zone(ZONES[0])
        self.assertIsNone(system.project_time("2027-11-07T01:30"))
        self.assertIsNone(system.project_time("2027-03-14T02:30"))
        for clock in (briefs.clock, handover.clock, todos.clock):
            for offset in ("-07:00", "-08:00"):
                with self.subTest(clock=clock.__module__, offset=offset):
                    at = datetime.fromisoformat("2027-11-07T01:30"+offset).timestamp()
                    self.assertEqual(system.project_time("2027-11-07T01:30"+offset), at)
                    self.assertEqual(datetime.fromisoformat(clock(at)).timestamp(), at)
                    self.assertIsNotNone(datetime.fromisoformat(clock(at)).tzinfo)

    def test_question_times_distinguish_both_readings_of_one_hour(self):
        self.zone(ZONES[0])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/"hub.sqlite3")
        times = [datetime.fromisoformat("2027-11-07T01:30"+offset).timestamp() for offset in ("-07:00", "-08:00")]
        with store.db(True) as db:
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,until,actor) VALUES('host','When?','[]','[]',?,?,'test')", times)
        row, = asks.listing(store, "host")["waiting"]
        self.assertEqual([datetime.fromisoformat(row[key]).timestamp() for key in ("asked", "until")], times)

    def test_question_deadline(self):
        self.zone(ZONES[0])
        for date in ("2027-11-07 01:30", "2027-03-14 02:30"):
            now = datetime.fromisoformat(date[:10]).timestamp()
            with self.subTest(date=date), self.assertRaises(Problem):
                asks.deadline(date, now)

    def test_usage_at_midnight(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/"hub.sqlite3")
        at = int(datetime.fromisoformat("2027-03-14T00:00+05:45").timestamp())
        with store.db(True) as db:
            usage.save_slots(db, "claude", {("meadow", t, "model"): [n, 0, 0, 0, 1]
                                           for t, n in [(at-300, 2), (at, 5)]})
        with patch("hub.usage.time.time", return_value=at+600):
            data = api(store, {}, "owner", "GET", "/api/usage", {})
            compact = api(store, {}, "owner", "GET", "/api/usage", {"short": "1"})
        self.assertEqual(compact["hours"]["claude"]["meadow"][0][:2], [at-900, 7])
        for rows in (data["hours"]["claude"]["meadow"], data["models"]["model"]):
            self.assertEqual(sum(r[1] for r in rows if r[0] >= at), 5)
            self.assertEqual(sum(r[1] for r in rows), 7)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page_fall_back(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/"package.json").write_text('{"type":"module"}')
        shutil.copy(STATIC/"lang.js", root)
        shutil.copy(STATIC/"usage-sums.js", root)
        page_words(root)
        run = subprocess.run(["node", "--input-type=module", "-"], cwd=root, env=os.environ | {"TZ": ZONES[0]},
                             text=True, capture_output=True, timeout=15, input="""
import assert from "node:assert/strict";
globalThis.document=Object.assign(new EventTarget(),{documentElement:{lang:"en"}});
const {formats}=await import("./lang.js");
const {edges}=await import("./usage-sums.js");
for(const key of ["exact","time","second","day","clock"]){
  const stamp=offset=>formats[key].format(new Date("2027-11-07T01:30"+offset));
  assert.notEqual(stamp("-07:00"),stamp("-08:00"),key);
  assert.doesNotMatch(formats[key].format(new Date("2027-11-07T03:30-08:00")),/GMT/,"only the hour that comes twice names its zone");
}
const at=Date.parse("2027-03-14T18:15Z");
assert.match(formats.exact.format(at),/11:15$/);
process.env.TZ="Asia/Shanghai";
document.dispatchEvent(new Event("visibilitychange"));
assert.match(formats.exact.format(at),/02:15$/);
assert.equal(edges("7d",at/1000).at(-2),Date.parse("2027-03-15T00:00+08:00")/1000);
process.env.TZ="Australia/Lord_Howe";
document.dispatchEvent(new Event("visibilitychange"));
const first=Date.parse("2027-04-04T01:45+11:00"),second=first+1800000;
const start=edges("7d",second/1000).at(-2);
assert.deepEqual([formats.time.format(first)!==formats.time.format(second),
  start-Date.parse("2027-04-04T00:00+11:00")/1000],[true,0]);
process.env.TZ="America/Santiago";
document.dispatchEvent(new Event("visibilitychange"));
const noon=Date.parse("2027-09-05T12:00-03:00");
assert.equal(edges("7d",noon/1000).at(-2),Date.parse("2027-09-05T01:00-03:00")/1000);
""")
        self.assertEqual(run.returncode, 0, run.stderr)
