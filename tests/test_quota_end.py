"""Quota planning with a temporary store, an injected clock and invented percentages."""
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from hub import machine, usage
from hub.__main__ import main
from hub.server import api, STATIC
from hub.store import Problem, Store

NOW = 1800000000
ZONES = machine.zone("America/Los_Angeles") is not None
END = NOW+86400


class QuotaEnd(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"data/hub.sqlite3")
        self.enterContext(patch.object(usage, "BALANCE", self.root/"none"))
        self.enterContext(patch.dict(usage.PAID, hide=[]))
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        self.sample(0, 70)

    def sample(self, offset, used, reset=END, **others):
        self.clock.return_value = NOW+offset
        week = dict(label="7 days", minutes=10080, reset=reset, used=used)
        usage.save_sample(self.store, {}, dict(codex=[week] if used is not None else None, **others),
                          [], NOW+offset)

    def read(self, key="codex", short=False):
        return usage.report(self.store, self.clock(), short=short)["limits"][key]

    def edit(self, **changes):
        body = dict(earlyReset="codex", time=NOW+7200, reset=END, seen=None, at=NOW)
        return api(self.store, {"owners":["owner"]}, "owner", "POST", "/api/usage", body | changes)

    def test_command_persists_only_for_that_account(self):
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["owner"],"sign_in":"tailscale"}')
        usage.observe_claude(self.store, {"seven_day": (70, END)}, NOW)
        end = datetime.fromtimestamp(NOW+7200, timezone.utc).isoformat()
        with patch("hub.caller.chat", return_value=None), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["usage", "reset", "codex", end], self.root), 0)
        result = json.loads(out.getvalue())["limits"]
        self.assertEqual(result["codex"]["pace"]["reset"], NOW+7200)
        self.assertEqual(result["claude"]["pace"]["reset"], END)
        self.store = Store(self.store.path)
        self.sample(300, 71, END+1)
        self.assertEqual(self.read()["pace"]["seconds"], 6900)
        self.assertEqual(self.read()["windows"][0]["reset"], END+1)
        self.assertEqual(usage.quota(self.store, NOW+300)["codex"]["earlyReset"], NOW+7200)

    @unittest.skipUnless(ZONES, "Windows knows no time zones without the package tzdata")
    def test_owner_can_name_a_day_and_hour(self):
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["owner"],"sign_in":"tailscale"}')
        with patch("hub.caller.chat", return_value="host"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main("usage reset codex today at 4 pm".split(), self.root), 0)
        end = usage.stamp("2027-01-16T00:00Z")
        self.assertEqual(self.read()["pace"]["earlyReset"], end)
        self.assertEqual(usage.reset_time("Friday 16:00", NOW), end)
        self.assertEqual(usage.reset_time("tomorrow at 12 am", NOW), END)
        self.assertEqual(usage.reset_time("2027-01-16 4:30pm", NOW), end+88200)
        for bad in ("tomorrow", "Friday 16 pm", "2027-03-14 2:30am", "2027-11-07 01:30", "maybe at 4"):
            self.assertIsNone(usage.reset_time(bad, NOW))
        with self.assertRaises(Problem):
            api(self.store, {"owners":["owner"]}, "guest", "POST", "/api/usage",
                dict(earlyReset="codex", time=None, reset=END, seen=end, at=NOW))

    def test_project_cannot_set_the_host_reset(self):
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["owner"],"sign_in":"tailscale"}')
        for caller in ("lab", "unknown"):
            with patch("hub.caller.chat", return_value=caller), contextlib.redirect_stdout(io.StringIO()):
                self.assertNotEqual(main(["usage", "reset", "codex", "16:00"], self.root), 0)
        self.assertIsNone(self.read()["pace"]["earlyReset"])

    def test_forecast_uses_today_not_the_last_hour_or_a_previous_week(self):
        self.edit(time=NOW+6*3600)
        self.assertIsNone(self.read()["pace"].get("projectedLeft"))
        self.sample(3600, 71)
        self.sample(7200, 74)
        for short in (True, False):
            p = self.read(short=short)["pace"]
            self.assertEqual((p["hourPoints"], p["todayRate"], p["projectedLeft"]), (3, 2, 18))
        self.clock.return_value += 601
        self.assertIsNone(self.read()["pace"].get("projectedLeft"))
        self.sample(10800, 90)
        self.assertEqual(self.read()["pace"]["projectedLeft"], 0)
        self.sample(11100, 2)
        self.assertIsNone(self.read()["pace"].get("projectedLeft"))
        self.sample(86400, 3, END+86400)
        self.assertIsNone(self.read()["pace"].get("projectedLeft"))

    @unittest.skipUnless(ZONES, "Windows knows no time zones without the package tzdata")
    def test_forecast_starts_over_at_local_midnight(self):
        self.sample(84000, 78, END+86400)
        self.sample(86400, 80, END+86400)
        self.assertIsNone(self.read()["pace"].get("projectedLeft"))
        self.sample(90000, 80, END+86400)
        self.assertEqual(self.read()["pace"]["projectedLeft"], 20)

    def notices(self):
        with self.store.db() as db:
            return list(db.execute("SELECT * FROM seat_messages ORDER BY id"))

    def test_reminders_are_once_per_hour_mark_even_after_restart(self):
        self.edit(time=NOW+7*3600)
        for passed in (1, 4, 6):
            self.sample(passed*3600+5, 70+passed)
            self.store = Store(self.store.path)
            self.sample(passed*3600+305, 70+passed, END+1)
        rows = self.notices()
        self.assertEqual(len(rows), 3)
        from controller.seat import Log
        messages = [t["messages"][0] for t in Log(self.store, "host").page()["turns"]]
        self.assertEqual([m["by"] for m in messages], ["hub"]*3)
        for row, hours in zip(rows, (6, 3, 1)):
            self.assertEqual((row["seat"], row["role"], row["author"], row["final"]), ("host","agent","hub",0))
            self.assertEqual(len(row["text"].splitlines()), 1)
            self.assertIn("Codex", row["text"])
            self.assertIn("23%", row["text"])
            self.assertTrue(row["ref"].endswith("/"+str(hours)))

    def test_no_reminders_on_little_left_old_or_missing_readings(self):
        self.edit(time=NOW+7*3600)
        self.sample(3600, 74)
        self.sample(4*3600, None)
        self.sample(6*3600-10, 95)
        self.sample(6*3600, 0)
        self.sample(7*3600, 96)
        self.assertFalse(self.notices())

    def test_early_drop_without_an_edit_is_visible_and_starts_clean(self):
        self.sample(300, 3, END+300)
        self.sample(600, 4, END+300)
        pace = self.read()["pace"]
        self.assertEqual(pace["drop"], dict(at=NOW+300, before=70, after=3))
        self.assertEqual((pace["reset"], pace["left"]), (END+300, 96))
        self.assertNotIn("drop", self.read("codex", True)["windows"][0])
        self.sample(86700, 0, END+86400)
        self.assertNotIn("drop", self.read()["pace"])

    def test_conflicting_minute_keeps_confirmed_week_and_owner_time(self):
        self.store = Store(self.root/"week.db")
        self.sample(300, 66)
        self.edit(at=NOW+300)
        self.sample(360, 0, END+86400)
        self.store = Store(self.store.path)
        plan = self.read()["pace"]
        self.assertNotIn("drop", plan)
        self.assertEqual(plan["reset"], NOW+7200)
        top = usage.quota(self.store, NOW+360)["codex"]
        self.assertEqual((top["left"], top["at"], top["reset"], top["old"]),
                         (34, NOW+300, END, True))
        self.sample(370, None)
        self.sample(390, 66)
        self.assertNotIn("drop", self.read()["pace"])
        self.assertEqual(self.read()["pace"]["earlyReset"], NOW+7200)
        self.sample(420, 0)
        self.sample(430, 1, END+86400)
        plan = self.read()["pace"]
        self.assertEqual(plan["reset"], END+86400)
        self.assertEqual(plan["drop"]["before"], 66)
        self.assertEqual(plan["left"], 99)

    def test_zero_then_rebound_within_a_minute_is_not_a_reset(self):
        self.edit()
        self.sample(300, 0)
        self.sample(345, 70)
        self.assertEqual(self.read()["pace"]["earlyReset"], NOW+7200)
        self.assertNotIn("drop", self.read()["pace"])

    def test_missing_week_does_not_confirm_a_fall(self):
        self.edit()
        usage.save_sample(self.store, {}, {"codex":[dict(label="5 hours", minutes=300,
                          used=2, reset=END)]}, [], NOW+10)
        self.sample(30, 0)
        self.assertNotIn("drop", self.read()["pace"])
        self.sample(60, 69)
        self.assertNotIn("drop", self.read()["pace"])
        self.sample(90, 70)
        self.assertEqual(self.read()["pace"]["earlyReset"], NOW+7200)

    def test_one_conflicting_week_cannot_lift_a_stop(self):
        self.sample(300, 100)
        self.sample(330, 0)
        usage.save_sample(self.store, {}, {"codex":[dict(label="5 hours", minutes=300,
                          used=2, reset=END)]}, [], NOW+340)
        self.assertEqual(usage.spent(self.store, NOW+340).get("codex"), END)
        self.assertNotIn("drop", self.read()["pace"])
        self.sample(600, 0)
        self.assertNotIn("codex", usage.spent(self.store, NOW+600))

    def test_earlier_time_never_reopens_a_spent_window(self):
        self.edit()
        self.sample(7200, 100)
        self.assertEqual(usage.spent(self.store, NOW+7200)["codex"], END)
        self.assertEqual(self.read()["pace"]["seconds"], 0)
        self.sample(7500, 5)
        pace = self.read()["pace"]
        self.assertEqual(pace["reset"], END)
        self.assertEqual(pace["drop"]["before"], 100)
        self.assertEqual(pace["drop"]["after"], 5)

    def test_short_window_and_other_groups_cannot_clear_a_week(self):
        self.edit()
        usage.save_sample(self.store, {}, {"codex":[dict(label="5 hours", minutes=300,
                          used=1, reset=NOW+2000)]}, [], NOW+300)
        self.sample(600, 71)
        self.assertEqual(self.read()["pace"]["reset"], NOW+7200)
        self.assertNotIn("drop", self.read()["pace"])
        self.sample(900, 69)
        self.assertIsNone(self.read()["pace"].get("earlyReset"))

    def test_edit_checks_time_window_account_and_two_tabs(self):
        for change in (dict(time=True), dict(time=NOW), dict(time=END), dict(time=END+1),
                       dict(earlyReset="deepseek"), dict(reset=END+1), dict(at=NOW-1),
                       dict(extra=True), dict(time=1e100)):
            with self.subTest(change=change), self.assertRaises(Problem):
                self.edit(**change)
        self.edit()
        with self.assertRaises(Problem):
            self.edit(time=NOW+3000)
        self.edit(time=None, seen=NOW+7200)
        self.assertEqual(self.read()["pace"]["reset"], END)
        self.clock.return_value += 1800
        with self.assertRaises(Problem):
            self.edit()

    @unittest.skipUnless(ZONES, "Windows knows no time zones without the package tzdata")
    def test_wall_clock_and_invalid_times(self):
        self.assertEqual(usage.reset_time("16:00", NOW), int(datetime(2027, 1, 16, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(usage.reset_time("2027-01-15T16:00-08:00", NOW), usage.reset_time("16:00", NOW))
        for value in ("2027-01-15T16:00", "later", "25:00"):
            self.assertIsNone(usage.reset_time(value, NOW))
        for day, clock in (("2027-03-14", "02:30"), ("2027-11-07", "01:30")):
            self.assertIsNone(usage.reset_time(clock, usage.stamp(day+"T12:00Z")))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    @unittest.skipUnless(ZONES, "Windows knows no time zones without the package tzdata")
    def test_reset_dialog_posts_local_time_and_previous_reading(self):
        js = (STATIC/"usage.js").read_text()
        script = js[js.index("function wishForm("):js.index("function grokForm(")]
        script += """
        const serverNow=()=>0,tr=String.raw,when=String,form={elements:{deadline:{}},querySelector:()=>({})};
        const document={createElement:()=>({querySelector:()=>form,showModal(){},close(){}}),body:{append(){}}};
        let post;
        const api=async (path,method,data)=>post=data;
        wishForm("codex", {at:1800000000,pace:{earlyReset:null},windows:[{editUntil:1,reset:1800086400}]},()=>{},true);
        form.elements.deadline.value="2027-01-15T16:00";
        await form.onsubmit({preventDefault(){}});
        console.log(JSON.stringify(post));
        """
        result = subprocess.check_output([shutil.which("node"), "--input-type=module"], input=script,
                                         text=True, env={**os.environ,"TZ":"America/Los_Angeles"})
        self.assertEqual(json.loads(result), dict(earlyReset="codex", time=usage.reset_time("16:00", NOW),
                                                reset=END, at=NOW, seen=None))

    def test_provider_advances_time_and_counter_in_separate_polls(self):
        self.edit()
        self.sample(300, 71, END+600)
        self.assertEqual(self.read()["pace"]["reset"], NOW+7200)
        self.sample(600, 1, END+600)
        self.sample(900, 2, END+900)
        self.assertEqual(self.read()["pace"]["drop"]["at"], NOW+600)
        self.assertEqual(self.read()["pace"]["reset"], END+900)

    def test_hour_and_total_helpers_to_safe_stop(self):
        self.edit(time=NOW+3*3600)
        self.sample(3600, 73)
        # Two full helper hours. Clip to the sample, expiry and finish. All projects count.
        with self.store.db(True) as db:
            db.execute("CREATE TABLE staff_jobs(space,account,started,expires,ended,day)")
            db.executemany("INSERT INTO staff_jobs VALUES(?,?,?,?,?,'2027-01-15')", [
                ("one","codex",NOW-60,NOW+7000,None),
                ("two","codex",NOW,NOW+7000,NOW+1800),
                ("one","codex",NOW+600,NOW+2400,None),
                ("one","claude",NOW,NOW+7000,None),
                ("one","codex",NOW+3700,NOW+7000,None)])
        for short in (True, False):
            p = self.read(short=short)["pace"]
            self.assertEqual((p["left"], p["seconds"], p["hourPoints"], p["helpers"]), (27, 7200, 3, 8))
        self.sample(3900, 97)
        self.assertEqual(self.read()["pace"]["helpers"], 0)

    def test_no_estimate_without_coverage_freshness_or_helper_time(self):
        for at, used, points in [(0, 70, None), (3000, 70, None), (3600, 70, 0), (3900, 73, 3),
                                 (4200, 1, None), (7800, 2, 1), (8100, None, None)]:
            if at:
                self.sample(at, used)
            p = self.read()["pace"]
            self.assertEqual(p["hourPoints"], points)
            self.assertIsNone(p["helpers"])
        self.clock.return_value += 1800
        self.assertIsNone(self.read()["pace"]["left"])

    def test_hour_does_not_cross_a_week_or_mix_model_groups(self):
        def sample(at, used, reset):
            self.sample(at, used, reset, gemini=[
                dict(label="Mixed", family="mixed", minutes=10080, used=100-used, reset=END),
                dict(label="Gemini", family="gemini", minutes=10080, used=used, reset=END)])
        sample(300, 70, END)
        sample(3900, 80, END+18000)
        self.assertIsNone(self.read()["pace"]["hourPoints"])
        self.assertEqual(self.read("gemini")["pace"]["hourPoints"], 10)
        self.clock.return_value += 601
        self.assertIsNone(self.read("gemini")["pace"]["hourPoints"])

    def test_future_finish_cannot_supply_a_helper_rate(self):
        self.sample(3600, 73)
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('one','x','codex','',?,?)",
                       (NOW, NOW+3631))
        self.assertIsNone(self.read()["pace"]["helpers"])

    def test_rounded_provider_time_cannot_leave_a_hidden_edit(self):
        self.edit(time=END-1)
        self.sample(300, 71, END-1)
        self.assertIsNone(self.read()["pace"]["earlyReset"])
        self.edit(at=NOW+300, reset=END-1)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_account_card_and_expiry(self):
        from page_words import page_words
        self.edit(time=NOW+3*3600)
        self.sample(3600, 73)
        with self.store.db(True) as db:
            db.execute("INSERT INTO helpers(seat,ident,kind,title,started,ended) VALUES('one','x','codex','',?,?)",
                       (NOW, NOW+3600))
        fresh = usage.report(self.store, NOW+3600)
        fresh["projects"] = ["one"]
        self.sample(3640, 0)
        pending = usage.report(self.store, NOW+3640)
        self.sample(3900, 2)
        dropped = usage.report(self.store, NOW+3900)
        for name in ("lang.js", "ui.js", "usage-sums.js", "usage.js"):
            shutil.copy(STATIC/name, self.root/name)
        (self.root/"package.json").write_text('{"type":"module"}')
        page_words(self.root)
        (self.root/"targets.js").write_text("export const targets=[];")
        (self.root/"rules.js").write_text("export const paintSessions=()=>{};")
        (self.root/"load.js").write_text('export const fillOf=()=>"";')
        with (self.root/"usage.js").open("a") as module:
            module.write("\nexport {readings};")
        script = """
        globalThis.document={documentElement:{lang:"en"}};
        const {readings}=await import("./usage.js");
        const [fresh,drop,pending]=JSON.parse((await import("node:fs")).readFileSync(0));
        Date.now=()=>fresh.now*1000;
        console.log(JSON.stringify([readings(fresh),readings({...fresh,now:fresh.now+601}),readings(drop),readings(pending)]));
        """
        html = subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=self.root,
                                       input=json.dumps([fresh, dropped, pending]), text=True, timeout=30)
        current, stale, new, checking = json.loads(html)
        for text in ('data-reset="codex"', '27%', '3 percentage points', '4 helpers', '97%', 'Expected early', '21% left at reset'):
            self.assertIn(text, current)
        self.assertNotIn('4 helpers', stale)
        self.assertNotIn('21% left at reset', stale)
        self.assertIn('Forecast unavailable', stale)
        self.assertIn('Readings disagree', checking)
        self.assertNotIn('Usage fell early', checking)
        self.assertIn('class="wrap"><button type="button" data-reset=', current)
        self.assertIn('Usage fell early', new)
        self.assertNotIn('Expected early', new)

    def test_past_plan_is_not_a_provider_reset(self):
        self.edit()
        self.sample(7200, 80)
        shown = usage.quota(self.store, NOW+7200)["codex"]
        self.assertEqual(shown["reset"], END)
        self.assertEqual(shown["earlyReset"], NOW+7200)
