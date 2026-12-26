"""What is left of the accounts, for the top bar and the usage page. Numbers only, temporary store."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from controller import statusline
from hub import machine, metering, providers, usage
from hub.store import Problem, Store


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(self.enterContext(tempfile.TemporaryDirectory()))/"test.sqlite3")
        self.enterContext(patch.dict(usage.PAID, {"hide": []}))  # Whatever the settings of this Hub hide.

    def test_status_line_keeps_only_known_percentages(self):
        text = '{"rate_limits":{"seven_day":{"used_percentage":4.2,"resets_at":1797976800},"other":{"used_percentage":1},"five_hour":null}}'
        self.assertEqual(statusline.limits(text), {"seven_day": (4.2, 1797976800)})
        self.assertEqual(statusline.limits("{}"), {})

    def test_status_line_reads_current_context_usage(self):
        text = json.dumps({"context_window": {
            "total_input_tokens": 900000,
            "current_usage": {"input_tokens": 1200, "cache_creation_input_tokens": 3000, "cache_read_input_tokens": 45000, "output_tokens": 800}}})
        self.assertEqual(statusline.reading(text), 50000)
        for empty in ("{}", '{"context_window":{"total_input_tokens":900000,"current_usage":null}}',
                      '{"context_window":{"current_usage":{"input_tokens":true,"output_tokens":-1}}}',
                      '{"context_window":{"current_usage":{}}}', '{"context_window":null}'):
            self.assertIsNone(statusline.reading(empty), empty)

    def test_reading_expires_and_reaches_the_top_bar(self):
        now = time.time()
        usage.observe_claude(self.store, {"seven_day": (4, now+86400), "five_hour": ("x", 1), "month": (3, 1)}, now)
        rows = usage.claude_limits(self.store, now+60)
        self.assertEqual([(r["label"], r["used"]) for r in rows], [("7 days", 4.0)])
        self.assertIsNone(usage.claude_limits(self.store, now+3600))
        usage.save_sample(self.store, {}, {"claude": rows}, [], now)
        self.assertEqual(usage.quota(self.store, now+60)["claude"]["left"], 96)
        self.assertFalse(usage.quota(self.store, now+60)["claude"]["old"])
        self.assertTrue(usage.quota(self.store, now+7200)["claude"]["old"])

    def test_newest_observation_wins_even_if_a_cache_is_older(self):
        now = int(time.time())
        reset = now+86400
        usage.observe_claude(self.store, {"seven_day": (20, reset)}, now)
        usage.save_sample(self.store, {}, {"claude": None}, [], now+27)
        self.store.cache_put("usage/claude", now-40, [{"label": "Week", "used": 10, "reset": reset}])
        for reading in (now+30, now+60):
            account = usage.report(self.store, reading)["limits"]["claude"]
            bar = usage.quota(self.store, reading)["claude"]
            self.assertEqual((account["at"], account["windows"][0]["used"], bar["at"], bar["left"]), (now, 20, now, 80))
            usage.save_sample(self.store, {}, {"claude": None}, [], reading)
        usage.observe_claude(self.store, {"seven_day": (22, reset)}, now+70)
        self.assertEqual(usage.quota(self.store, now+71)["claude"]["at"], now+70)
        self.assertEqual(usage.report(self.store, now+71)["limits"]["claude"]["at"], now+70)

    def test_a_quota_from_the_future_is_not_current(self):
        now = time.time()
        usage.save_sample(self.store, {}, {"codex": [{"label": "Week", "used": 4, "reset": now+9000}]}, [], now+31)
        self.assertTrue(usage.quota(self.store, now)["codex"]["old"])
        self.assertFalse(usage.quota(self.store, now+1)["codex"]["old"])

    def test_a_number_says_itself_until_when_it_counts(self):
        account = {"at": 1000}
        self.assertEqual([usage.lasts("claude", account, {"reset": reset}) for reset in (None, 2000, 9000)], [2800, 2000, 2800])
        self.assertEqual(usage.lasts("codex", {**account, "unavailable": True}, {"reset": 9000}), 0)
        self.assertEqual(usage.lasts("grok-xai", {**account, "unavailable": True}, {"reset": 9000}), 9000)

    def test_the_last_answer_stays_with_its_own_time(self):
        now = time.time()
        usage.observe_claude(self.store, {"seven_day": (90, int(now)+86400)}, now)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, now+60)}, [], now+60)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, now+2400)}, [], now+2400)
        row = usage.quota(self.store, now+2400)["claude"]
        self.assertEqual((row["left"], row["at"], row["old"]), (10, now, True))
        # A new answer counts at once, not at the next sample.
        usage.observe_claude(self.store, {"seven_day": (92, int(now)+86400)}, now+2410)
        self.assertEqual(usage.quota(self.store, now+2411)["claude"], {"left": 8, "reset": int(now)+86400, "at": now+2410, "old": False, "until": now+2410+1800})

    def test_an_idle_session_does_not_bring_back_its_old_share(self):
        now = int(time.time())
        read = lambda used, at, reset=now+86400: (usage.observe_claude(self.store, {"seven_day": (used, reset)}, at),
                                                  self.store.cache("usage/claude")[1][0]["used"])[1]
        self.assertEqual([read(77, now), read(80, now+60), read(77, now+90), read(80.5, now+120)], [77, 80, 80, 80.5])
        # Nobody confirmed the higher share for half an hour, or a new week began: the new number counts.
        self.assertEqual([read(70, now+2000), read(1, now+2010, now+700000)], [70, 1])

    def test_paid_use_has_no_share_but_shows_recent_receipts(self):
        now = time.time()
        for at, total in ((now-600, 1000), (now-300, 1500)):
            usage.save_sample(self.store, {"deepseek": {"rows": [usage.Counter("r", "Journal", total, at)], "missing": 0}}, {}, [], at)
        row = usage.quota(self.store, now)["deepseek"]
        self.assertEqual((row["tokens"], row["day"]), (1500, 500))
        with patch.dict(usage.PAID, {"hide": ["deepseek"]}):
            self.assertNotIn("deepseek", usage.quota(self.store, now))

    def test_a_quota_that_the_owner_does_not_want_to_see(self):
        now = time.time()
        rows = [{"label": "7 days", "used": 40, "reset": now+86400}]
        usage.save_sample(self.store, {}, {"grok-xai": rows, "codex": rows}, [], now)
        with patch.dict(usage.PAID, {"hide": ["grok"]}):
            self.assertEqual(sorted({*usage.quota(self.store, now)}-{"deepseek"}), ["codex"])
            self.assertEqual(usage.report(self.store, now)["hide"], ["grok"])
        self.assertEqual([row["id"] for row in providers.page(["grok"]) if row.get("quiet")], ["grok"])
        self.assertEqual(sorted({*usage.quota(self.store, now)}-{"deepseek"}), ["codex", "grok"])

    def test_gemini_quota_card_keeps_its_account_name(self):
        report = usage.report(self.store, 1797923000)
        self.assertIn(report["accounts"]["gemini"], ("Gemini / Antigravity", "AGY"))
        self.assertTrue(all(report["accounts"].values()))

    def test_a_plan_that_is_no_longer_read_is_gone(self):
        now = 1797923000
        window = lambda used: [{"label": "Current period", "used": used, "reset": now+86400}]
        # A reading saved by an earlier version is neither shown nor kept.
        self.store.cache_put("usage", now-300, {"at": now-300, "sources": {"grok": {"at": now-300, "since": 1, "samples": 2, "totals": {"A": 7}}},
                                                "limits": {"grok": {"at": now-300, "windows": window(59.0)}}})
        self.assertNotIn("grok", usage.quota(self.store, now))
        report = usage.report(self.store, now)
        self.assertEqual((report["limits"], report["accounts"]["grok-xai"]), ({}, "Grok Build · this server"))
        self.assertEqual(report["sources"]["grok"]["totals"], {"A": 7})
        usage.save_sample(self.store, {}, {"grok-xai": window(7)}, [], now)
        self.assertEqual(list(self.store.cache("usage")[1]["limits"]), ["grok-xai"])
        self.assertEqual(usage.quota(self.store, now)["grok"], {"left": 93, "reset": now+86400, "at": now, "old": False, "until": now+86400})

    def test_gemini_account_name_is_antigravity_in_usage_report(self):
        now = 1797923000
        usage.save_sample(self.store, {}, {"gemini": [{"label": "Gemini · 7 days", "used": 22, "reset": now+86400}]}, [], now)
        report = usage.report(self.store, now)
        self.assertEqual(usage.ACCOUNTS["gemini"], "Gemini / Antigravity")
        self.assertEqual(report["accounts"]["gemini"], "Gemini / Antigravity")

    def test_the_last_number_of_grok_stands_until_the_reset(self):
        now = 1797923000
        body = {"account": "grok-xai", "used": 100, "reset": now+90000}
        usage.limit_by_hand(self.store, body, now-1200, now)
        expected = {"left": 0, "reset": now+90000, "at": now-1200, "old": False, "until": now+90000, "manual": True}
        self.assertEqual(usage.quota(self.store, now)["grok"], expected)
        # The program cannot read it. That changes nothing before the reset, and afterwards the number says nothing.
        usage.save_sample(self.store, {}, {"grok-xai": None}, [], now+300)
        self.assertEqual(usage.quota(self.store, now+89999)["grok"], expected)
        self.assertEqual(usage.quota(self.store, now+90000)["grok"], {**expected, "old": True})
        for wrong in ({"used": 101}, {"used": None}, {"used": True}, {"reset": now}, {"reset": now+9*86400}, {"reset": None}, {"account": "grok"}, {"more": 1}):
            with self.subTest(wrong), self.assertRaises(Problem):
                usage.limit_by_hand(self.store, {**body, **wrong}, None, now)
        with self.assertRaises(Problem):
            usage.limit_by_hand(self.store, body, now+60, now)
        # The next reading of the program itself takes its place.
        usage.save_sample(self.store, {}, {"grok-xai": [{"label": "7 days", "used": 5, "reset": now+90000}]}, [], now+600)
        self.assertEqual(usage.quota(self.store, now+600)["grok"], {"left": 95, "reset": now+90000, "at": now+600, "old": False, "until": now+90000})

    def test_the_money_left_comes_from_a_file_of_numbers(self):
        now = 1797923000
        path = Path(self.store.path).parent/"balance.json"
        good = {"at": now-60, "currency": "CNY", "total": 12.345}
        with patch.object(usage, "BALANCE", path):
            self.assertNotIn("deepseek", usage.quota(self.store, now))
            path.write_text(json.dumps(good))
            self.assertEqual(usage.quota(self.store, now)["deepseek"], {"tokens": 0, "day": 0, "at": None, "balance": {"at": now-60, "total": 12.35, "sign": "¥", "old": False, "until": now-60+3900}})
            self.assertEqual(usage.report(self.store, now)["balance"]["total"], 12.35)
            # The main currency first, small rests of others beside it.
            path.write_text(json.dumps({"at": now-90000, "currency": "USD", "total": 20.5, "others": [{"currency": "CNY", "total": -0.5}]}))
            self.assertEqual(usage.balance(now=now), {"at": now-90000, "total": 20.5, "sign": "$", "old": True, "until": now-90000+3900})
            both = {"at": now-60, "currency": "USD", "total": 24.0, "others": [{"currency": "CNY", "total": 300}, {"currency": "EUR", "total": 5}, 7, {"currency": ["CNY"], "total": 5}]}
            path.write_text(json.dumps(both))
            self.assertEqual(usage.balance(now=now)["others"], [{"sign": "¥", "total": 300}])
            path.write_text(json.dumps({**both, "others": "x"}))
            self.assertNotIn("others", usage.balance(now=now))
            for age, old in ((3900, False), (3901, True)):
                path.write_text(json.dumps({**good, "at": now-age}))
                self.assertEqual(usage.balance(now=now)["old"], old)
            for wrong in ({"total": "12"}, {"total": True}, {"total": 1e9}, {"total": None}, {"currency": "key"}, {"currency": None}, {"currency": ["CNY"]}, {"at": now+60}, {"at": "x"}, {"at": 0}):
                path.write_text(json.dumps({**good, **wrong}))
                self.assertIsNone(usage.balance(now=now), wrong)
            for text in ("", "[]", "12", "{", '{"at":1}', '{"total":NaN,"currency":"CNY","at":%d}' % now, json.dumps({**good, "more": "x"*5000})):
                path.write_text(text)
                self.assertIsNone(usage.balance(now=now), text[:40])
            path.write_text(json.dumps(good))
            (path.parent/"link.json").symlink_to(path)
            self.assertIsNone(usage.balance(path.parent/"link.json", now))

    def test_the_build_that_cannot_answer_is_asked_only_a_few_times_a_day(self):
        with patch.object(metering, "cli_limits", side_effect=subprocess.CalledProcessError(1, "grok-xai")) as ask, patch.object(metering.time, "time") as clock:
            for clock.return_value in (1000, 1300, 20000, 1000+6*3600, 1300+6*3600):
                self.assertIsNone(metering.xai_limits(self.store, Path("/nobody")))
            self.assertEqual([c.args[1] for c in ask.call_args_list], ["grok-xai"]*2)
            ask.side_effect, clock.return_value = None, 1e6
            for _ in range(3):
                self.assertEqual(metering.xai_limits(self.store, Path("/nobody")), ask.return_value)
            self.assertEqual(ask.call_count, 5)

    def test_the_command_is_fixed(self):
        answer = subprocess.CompletedProcess([], 0, stdout=b'{"usedPercent":7,"resetsAt":1797923000}')
        with patch.object(metering.subprocess, "run", return_value=answer) as run:
            self.assertEqual(metering.cli_limits(Path("/home/nobody"), "grok-xai")[0]["used"], 7)
            self.assertEqual(run.call_args.args[0], [str(Path("/home/nobody/.grok-xai/bin/grok-xai"+machine.EXE)), "usage", "--json"])
            self.assertLessEqual(run.call_args.kwargs["timeout"], 12)
            with self.assertRaises(KeyError):
                metering.cli_limits(Path("/home/nobody"), "grok")


if __name__ == "__main__":
    unittest.main()
