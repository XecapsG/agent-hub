"""Quota wishes use only invented account percentages."""
import contextlib
from datetime import datetime, timezone
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hub import briefs, usage
from hub.__main__ import main
from hub.server import api, STATIC
from hub.store import Problem, Store


class UseBy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(self.root/"data"/"hub.sqlite3")
        self.now = 1800000000
        self.reset = self.now+400000
        self.body = dict(useBy="codex", deadline=self.now+36000)
        self.sample(0, 50)

    def sample(self, seconds, used):
        rows = [dict(label="5 hours", minutes=300, reset=self.now+18000, used=90)]
        if used is not None:
            rows.append(dict(label="7 days", minutes=10080, reset=self.reset, used=used))
        usage.save_sample(self.store, {}, {"codex": rows}, [], self.now+seconds)

    def wish(self, **fields):
        with patch("hub.usage.time.time", return_value=self.now):
            return api(self.store, {}, "owner", "POST", "/api/usage", self.body | fields)

    def read(self, seconds=0):
        return usage.report(self.store, self.now+seconds, short=True)["limits"]["codex"].get("wish")

    def test_windows(self):
        self.wish(deadline=self.now+34*3600)
        self.sample(21*3600, 67)
        self.sample(24*3600, 70)
        self.store = Store(self.store.path)
        goal = self.read(86400)
        self.assertEqual((goal["points3"], goal["points24"], goal["needed"]), (3, 20, 2))
        self.assertIn("Too slow", goal["sentence"])
        self.assertEqual(usage.quota(self.store, self.now+86400)["codex"]["wish"], goal)
        self.assertIsNone(self.read(34*3600))

    def test_day_boundary_between_polls(self):
        self.wish(deadline=self.now+34*3600)
        self.sample(310, 51)
        self.sample(86400+301, 70)
        self.assertEqual(self.read(86400+301)["points24"], 19)

    def test_partial_old_and_early_reset(self):
        self.wish()
        self.assertEqual(self.read(1800)["status"], "old")
        self.sample(2000, None)
        self.assertEqual(self.read(2000)["status"], "old")
        self.reset += 86400
        self.sample(2200, 51)
        self.assertIsNone(self.read(2200))

    def test_refill(self):
        self.wish()
        self.sample(300, 1)
        self.assertIsNone(self.read(300))

    def test_codex_week_rounding_keeps_only_the_pace_target(self):
        self.wish(reserve=0)
        original = self.reset
        for at, offset, used in ((300, 0, 50), (600, 1, 50), (900, 0, 51), (10800, 1, 52)):
            self.reset = original+offset
            self.sample(at, used)
            goal = self.read(at)
            self.assertIsNotNone(goal)
            self.assertEqual((goal["deadline"], goal["reserve"]), (self.body["deadline"], 0))
        now = self.now+10800
        self.assertEqual(goal["points3"], 2)
        self.assertEqual(usage.quota(self.store, now)["codex"]["wish"], goal)
        week = usage.report(self.store, now)["limits"]["codex"]["windows"][1]
        self.assertEqual((week["reset"], week["baseAt"], week["baseUsed"]), (self.reset, now, 52))
        self.reset += 1  # A second step away from the original is a different period.
        self.sample(11100, 53)
        self.assertIsNone(self.read(11100))

    def test_codex_week_earlier_rounding_and_refill(self):
        self.wish(reserve=0)
        self.reset -= 1
        self.sample(300, 51)
        self.assertEqual(self.read(300)["reserve"], 0)
        self.reset += 1
        self.sample(600, 50)
        self.assertIsNone(self.read(600))

    def test_codex_week_rounding_cannot_extend_deadline(self):
        self.wish(deadline=self.now+600, reserve=0)
        self.reset += 1
        self.sample(300, 51)
        self.assertEqual(self.read(599)["until"], self.now+600)
        self.assertIsNone(self.read(600))

    def test_codex_week_expires_at_the_earlier_reset(self):
        self.wish(deadline=self.reset)
        self.reset -= 1
        cutoff = self.reset-self.now
        self.sample(cutoff-300, 70)
        goal = self.read(cutoff-1)
        self.assertEqual((goal["deadline"], goal["until"]), (self.reset+1, self.reset))
        self.assertIsNone(self.read(cutoff))
        self.reset += 1
        self.sample(cutoff, 71)
        self.assertIsNone(self.read(cutoff))

    def test_codex_week_first_correction_already_elapsed(self):
        self.wish(deadline=self.reset)
        self.reset -= 1
        cutoff = self.reset-self.now
        self.sample(cutoff, 70)
        self.assertIsNone(self.read(cutoff))
        self.reset += 1
        self.sample(cutoff+.5, 71)
        self.assertIsNone(self.read(cutoff+.5))

    def test_fast_and_reserve(self):
        self.wish(reserve=5)
        self.sample(10800, 80)
        goal = self.read(10800)
        self.assertEqual(goal["empty"], self.now+18000)
        self.assertEqual(goal["status"], "fast")
        self.sample(11100, 96)
        self.assertEqual(self.read(11100)["needed"], 0)

    def test_bad_wish(self):
        for fields in [dict(deadline=self.now), dict(reserve=True), dict(reserve=-1),
                       dict(reserve=101), dict(useBy="deepseek"), dict(deadline=self.reset+1)]:
            with self.assertRaises(Problem):
                self.wish(**fields)

    def test_one_notice(self):
        self.wish(deadline=self.now+100000)
        for i in range(1, 39):
            self.sample(900*i, 50)
            if i in (35, 36, 38):
                with self.store.db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM reports").fetchone()[0], int(i>=36))

        with self.store.db() as db:
            self.assertIn("Too slow", db.execute("SELECT title FROM reports").fetchone()[0])

    def test_command(self):
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["owner"],"sign_in":"tailscale"}')
        end = datetime.fromtimestamp(self.body["deadline"], timezone.utc).isoformat()
        with patch("hub.usage.time.time", return_value=self.now), contextlib.redirect_stdout(io.StringIO()) as out:
            main(["usage", "--use-by", "codex", end], self.root)
        self.assertEqual(json.loads(out.getvalue())["limits"]["codex"]["wish"]["reserve"], 10)

    def test_two_tabs_and_brief(self):
        self.wish(seen=None)
        with self.assertRaises(Problem):
            self.wish(seen=None, reserve=20)
        quota = usage.quota(self.store, self.now)
        other = dict.fromkeys(("work", "reports", "questions", "answers", "git", "session"), {"problem":"Unavailable"})
        text = briefs.markdown(dict(other, quota=quota, at=self.now, title="Lab", brief=None, since={}))
        self.assertIn("Need 4 points/h", text)
        self.assertIn("Waiting for 3 hours", text)

    def test_missing_breaks_warning(self):
        self.wish(deadline=self.now+100000)
        for i in range(1, 56):
            self.sample(600*i, None if i == 45 else 50)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reports").fetchone()[0], 0)

    def test_claude_keeps_week_on_short_reset(self):
        usage.observe_claude(self.store, {"seven_day": (50, self.reset)}, self.now)
        self.wish(useBy="claude")
        usage.observe_claude(self.store, {"five_hour": (2, self.now+18000)}, self.now+300)
        usage.observe_claude(self.store, {"seven_day": (62, self.reset+60)}, self.now+10800)
        goal = usage.report(self.store, self.now+10800, short=True)["limits"]["claude"]["wish"]
        self.assertEqual(goal["status"], "pace")
        self.assertEqual(goal["points3"], 12)
        self.assertIsNone(goal["points24"])

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_form(self):
        js = (STATIC/"usage.js").read_text()
        script = js[js.index("function wishText("):js.index("function prompts(")]
        script += js[js.index("function wishForm("):js.index("function grokForm(")]
        script += """
        const serverNow=()=>0,tr=String.raw,when=String,form={elements:{deadline:{},reserve:{value:"12"}},querySelector:()=>({})};
        const document={createElement:()=>({querySelector:()=>form,showModal(){},close(){}}),body:{append(){}}};
        let post;
        const api=async (path,method,data)=>post=data;
        wishForm("codex",{windows:[{editUntil:1,reset:1800400000,seen:null}]},()=>{});
        form.elements.deadline.value="2027-01-15T16:00";
        await form.onsubmit({preventDefault(){}});
        const g={deadline:200,reserve:10,until:100,points3:3,points24:15,needed:2,status:"slow"};
        console.log(JSON.stringify([post,wishText(g,99),wishText(g,100)]));
        """
        out = subprocess.check_output([shutil.which("node"), "--input-type=module"], input=script,
                                      text=True, env={**os.environ, "TZ": "Asia/Tokyo"})
        post, fresh, old = json.loads(out)
        self.assertEqual(post, dict(useBy="codex", deadline=int(datetime(2027,1,15,7,tzinfo=timezone.utc).timestamp()),
                                    reserve=12, reset=self.reset, seen=None))
        self.assertIn("3 / 15", fresh)
        self.assertNotIn("3 / 15", old)
