"""What is left of the accounts, for the top bar and the usage page. Numbers only, temporary store."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from controller import statusline
from hub import machine, metering, providers, shifts, usage
from empty_db import fresh_store
from hub.store import Problem


class QuotaTests(unittest.TestCase):
    def test_early_reset_between_polls_starts_a_new_forecast(self):
        now = 1800000000
        end = now+86400
        usage.observe_claude(self.store, {"seven_day": (1, end)}, now)
        usage.save_sample(self.store, {}, {"claude": None}, [], now)
        for offset, percent in ((7200, 95), (7230, 2), (7260, 4), (7290, 95)):
            usage.observe_claude(self.store, {"seven_day": (percent, end)}, now+offset)
        account = usage.report(self.store, now+7290)["limits"]["claude"]
        week, = account["windows"]
        self.assertEqual((week["used"], account["at"]), (4, now+7260))
        self.assertGreaterEqual(week["baseAt"], now+7230)

    def test_expired_week_cannot_reject_a_current_reading(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (100, now+60)}, now)
        usage.observe_claude(self.store, {"seven_day": (40, now+120)}, now+61)
        week = usage.quota(self.store, now+61)["claude"]
        self.assertEqual((week["left"], week["old"]), (60, False))

    def test_remaining_matches_the_usage_card_at_exact_ties(self):
        self.assertEqual(usage.remaining(87.75), 12.3)
        self.assertEqual(usage.remaining(99.75), 0.3)

    def test_stale_warning_does_not_hide_a_current_window(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (95, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (94, now+86400), "five_hour": (70, now+9000)}, now+1200)
        self.assertEqual(shifts.quota(self.store, "claude", now+1801)["left"], 30)

    def test_partial_line_keeps_early_renewal(self):
        now = 1800000000
        for i, advance in enumerate((0, 86400)):
            at = now+i*604800
            end = at+86400
            with self.subTest(advance=advance):
                usage.observe_claude(self.store, {"seven_day": (95, end)}, at)
                usage.observe_claude(self.store, {"seven_day": (2, end+advance)}, at+30)
                usage.observe_claude(self.store, {"five_hour": (20, at+9000)}, at+60)
                usage.save_sample(self.store, {}, {"claude": None}, [], at+70)
                usage.observe_claude(self.store, {"seven_day": (100 if advance else 95, end)}, at+90)
                week = usage.quota(self.store, at+90)["claude"]
                self.assertEqual((week["left"], week["at"]), (98, at+30))
                self.assertNotIn("claude", usage.spent(self.store, at+90))
                self.assertIsNone(shifts.suggestion(self.store, at+90))

    def test_a_limit_raised_in_the_middle_of_the_week_lifts_the_stop(self):
        """An idle session can lift it wrongly like this, and the next refusal sets it again. The other way round Claude would stand still for days."""
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (50, now+86400)}, now+1801)
        self.assertNotIn("claude", usage.spent(self.store, now+1801))

    def test_missing_reset_after_half_an_hour_keeps_the_stop(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (85, None)}, now+1801)
        self.assertEqual(usage.spent(self.store, now+1801).get("claude"), now+86400)
        self.assertEqual(usage.quota(self.store, now+1801)["claude"]["at"], now)
        self.assertNotIn("claude", usage.spent(self.store, now+86400))

    def test_missing_reset_cannot_lift_a_known_stop(self):
        now = 1800000000
        usage.observe_claude(self.store, {"five_hour": (100, now+900)}, now)
        usage.observe_claude(self.store, {"five_hour": (100, None)}, now+10)
        usage.observe_claude(self.store, {"five_hour": (80, None), "seven_day": (40, now+86400)}, now+30)
        self.assertEqual(usage.spent(self.store, now+30).get("claude"), now+900)
        self.assertEqual(usage.quota(self.store, now+30)["claude"]["left"], 60)
        self.assertNotIn("claude", usage.spent(self.store, now+900))

    def test_warning_keeps_window_time(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (95, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (94, now+86400), "five_hour": (20, now+9000)}, now+600)
        self.assertEqual(shifts.suggestion(self.store, now+600)["at"], now)
        self.assertIsNone(shifts.suggestion(self.store, now+1800))

    def test_idle_claude_session_repeats_pre_reset_percentage(self):
        now = 1800000000
        for offset, used in ((0, 95), (30, 2), (60, 3), (90, 95)):
            usage.observe_claude(self.store, {"seven_day": (used, now+86400)}, now+offset)
        self.assertIsNone(shifts.suggestion(self.store, now+90))
        self.assertEqual(usage.quota(self.store, now+90)["claude"]["left"], 97)
        usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now+120)
        self.assertIn("claude", usage.spent(self.store, now+120))

    def test_idle_session_cannot_restore_a_previous_short_window(self):
        now = 1800000000
        for offset, used, end in ((0, 100, 900), (30, 2, 18000), (60, 100, 900)):
            usage.observe_claude(self.store, {"five_hour": (used, now+end)}, now+offset)
        self.assertNotIn("claude", usage.spent(self.store, now+60))

    def test_claude_drop_before_or_after_the_week_moves(self):
        now = 1800000000
        for day, delay in enumerate((0, 5400)):
            at = now+day*86400+delay
            end = at+5*86400
            def read(offset, used, reset):
                usage.observe_claude(self.store, {"seven_day": (used, reset)}, at+offset)
            read(-60, 95, end)
            self.assertEqual(shifts.suggestion(self.store, at-30)["left"], 5)
            if day:
                read(-10, 95, end+86400)
                end += 86400
            read(0, 2, end)
            self.assertIsNone(shifts.suggestion(self.store, at))
            self.assertEqual(usage.quota(self.store, at)["claude"]["left"], 98)
            read(-5, 95, end)  # An older writer got the lock second.
            self.assertEqual(usage.quota(self.store, at)["claude"]["left"], 98)
            read(60, 3, end+86400)
            self.assertEqual(usage.quota(self.store, at+60)["claude"]["left"], 97)

    def test_claude_short_reset_survives_a_lagging_week(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (45, now+86400), "five_hour": (100, now+900)}, now)
        usage.observe_claude(self.store, {"seven_day": (44, now+86400), "five_hour": (2, now+18000)}, now+60)
        self.assertNotIn("claude", usage.spent(self.store, now+60))
        week = usage.quota(self.store, now+60)["claude"]
        self.assertEqual((week["left"], week["at"]), (55, now))

    def test_partial_claude_read_keeps_the_real_age_and_hold(self):
        now = 1800000000
        usage.observe_claude(self.store, {"five_hour": (100, None), "seven_day": (95, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (2, now+604800)}, now+60)
        self.assertIn("claude", usage.spent(self.store, now+60))
        self.assertEqual(shifts.quota(self.store, "claude", now+60)["at"], now)
        self.assertNotIn("claude", usage.spent(self.store, now+1801))

    def test_slow_poll_cannot_restore_a_spent_codex_week(self):
        from controller import deepseek
        now = 1800000000
        old = metering.window("7 days", 100, now+86400)
        fresh = metering.window("7 days", 2, now+604800)

        def finish_newer_poll():
            usage.save_sample(self.store, {}, {"codex": [fresh]}, [], now+5)
            clock.return_value = now+40

        with (patch.multiple(metering, discover=lambda cfg: [], coded=lambda: {}, codex_limits=lambda: [old],
                             cli_limits=lambda *a: None, xai_limits=lambda *a: None, codex=lambda *a: None,
                             grok=lambda *a: None, grok_build=lambda *a: None),
              patch.object(deepseek, "renew", finish_newer_poll), patch("time.time", return_value=now) as clock):
            metering.collect(self.store, {"project_root": "/srv/projects"})
        self.assertEqual(usage.quota(self.store, now+40)["codex"]["left"], 98)
        self.assertNotIn("codex", usage.spent(self.store, now+40))

    def test_balance_uses_the_sample_time_and_the_hub_folder(self):
        from controller import deepseek
        with patch.dict(usage.PAID, balance=None), patch.object(deepseek, "put") as put:
            deepseek.note(3, "USD", now=1800000000)
            self.assertEqual(json.loads(put.call_args.args[1])["at"], 1800000000)
        with patch.object(deepseek.subprocess, "run") as run:
            deepseek.look(run)
            self.assertEqual(run.call_args.kwargs["cwd"], Path(__file__).resolve().parents[1])

    def test_balance_distinguishes_rejected_from_unavailable(self):
        from controller import deepseek
        for status, error in ((401, deepseek.Refused), (503, OSError)):
            with patch.object(deepseek.request, "build_opener") as opener:
                opener.return_value.open.side_effect = deepseek.error.HTTPError("https://example.com", status, "", {}, None)
                with self.assertRaises(error):
                    deepseek.ask("fixture", "https://example.com")

    def test_bad_component_does_not_make_a_partial_context_total(self):
        for value in ("5", -1, 10**30):
            usage = {"input_tokens": 1, "cache_read_input_tokens": value}
            self.assertIsNone(statusline.reading(json.dumps({"context_window": {"current_usage": usage}})))

    def setUp(self):
        self.store = fresh_store(Path(self.enterContext(tempfile.TemporaryDirectory()))/"test.sqlite3")
        self.enterContext(patch.dict(usage.PAID, {"hide": []}))  # Whatever the settings of this Hub hide.

    def test_renamed_week_keeps_its_balance_and_baseline(self):
        now = 1700000000
        old = {"label": "7 days", "used": 80, "reset": now+86400}
        usage.save_sample(self.store, {}, {"codex": [old]}, [], now)
        short = {"label": "5 hours", "used": 5, "reset": now+9000, "minutes": 300}
        week = dict(old, label="Weekly", minutes=10080, used=92)
        usage.save_sample(self.store, {}, {"codex": [short, week]}, [], now+300)
        self.assertEqual(usage.quota(self.store, now+300)["codex"]["left"], 8)
        self.assertEqual(usage.report(self.store, now+300)["limits"]["codex"]["windows"][1]["baseAt"], now)

    def test_renamed_model_still_reports_an_empty_week(self):
        now = 1700000000
        group = {"name": "Gemini", "buckets": [{"remaining_fraction": 0, "window": "weekly", "reset_time": now+86400}]}
        windows = metering.parse_gemini({"command": {"data": {"groups": [group]}}})
        windows[0]["label"] = "Weekly"
        usage.save_sample(self.store, {}, {"gemini": windows}, [], now)
        self.assertEqual(usage.spent(self.store, now).get("gemini"), now+86400)

    def test_shift_changes_as_status_line_writes(self):
        self.store.cache_put("context/live/host", 1, {"used": 5})
        writer = sqlite3.connect(self.store.path)
        self.addCleanup(writer.close)
        shifts.begin(writer, "host", "codex", "test", "test")
        line = sqlite3.connect(self.store.path)
        self.addCleanup(line.close)
        # Commit the pending change of duty just as the old reading reaches SQLite.
        line.set_trace_callback(lambda sql: writer.commit() if sql.startswith("UPDATE") else None)
        with patch.object(statusline.sqlite3, "connect", return_value=line):
            statusline.record(self.store.path, "host", 7, 500000, 0)
        self.assertFalse(writer.in_transaction)
        self.assertEqual(self.store.cache("context/live/host")[1]["used"], 5)

    def test_status_line_keeps_only_known_percentages(self):
        text = '{"rate_limits":{"seven_day":{"used_percentage":4.2,"resets_at":1797976800},"other":{"used_percentage":1},"five_hour":null}}'
        self.assertEqual(statusline.limits(text), {"seven_day": (4.2, 1797976800)})
        self.assertEqual(statusline.limits("{}"), {})

    def test_status_line_reads_current_context_usage(self):
        text = json.dumps({"context_window": {
            "total_input_tokens": 900000,
            "current_usage": {"input_tokens": 1200, "cache_creation_input_tokens": 3000, "cache_read_input_tokens": 45000, "output_tokens": 800}}})
        self.assertEqual(statusline.reading(text), 50000)
        line = subprocess.run([sys.executable, "-B", statusline.__file__, "500000", "host", self.store.path],
                              input=text, capture_output=True, text=True, check=True, timeout=5)
        self.assertEqual(line.stdout.strip(), "Context 50K / 500K")
        for empty in ("{}", '{"context_window":{"total_input_tokens":900000,"current_usage":null}}',
                      '{"context_window":{"current_usage":{"input_tokens":true,"output_tokens":-1}}}',
                      '{"context_window":{"current_usage":{}}}', '{"context_window":null}'):
            self.assertIsNone(statusline.reading(empty), empty)

    def test_reading_expires_and_reaches_the_top_bar(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (4, now+86400), "five_hour": ("x", 1), "month": (3, 1)}, now)
        rows = usage.claude_limits(self.store, now+60)
        self.assertEqual([(r["label"], r["used"], r["reset"]) for r in rows], [("7 days", 4.0, now+86400)])
        self.assertIsNone(usage.claude_limits(self.store, now+3600))
        usage.save_sample(self.store, {}, {"claude": rows}, [], now)
        self.assertEqual(usage.quota(self.store, now+60)["claude"]["left"], 96)
        self.assertFalse(usage.quota(self.store, now+60)["claude"]["old"])
        self.assertTrue(usage.quota(self.store, now+7200)["claude"]["old"])

    def test_newest_observation_wins_even_if_a_cache_is_older(self):
        now = 1800000000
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
        now = 1800000000
        usage.save_sample(self.store, {}, {"codex": [{"label": "Week", "used": 4, "reset": now+9000}]}, [], now+31)
        self.assertTrue(usage.quota(self.store, now)["codex"]["old"])
        self.assertFalse(usage.quota(self.store, now+1)["codex"]["old"])

    def test_a_number_says_itself_until_when_it_counts(self):
        account = {"at": 1000}
        self.assertEqual([usage.lasts("claude", account, {"reset": reset}) for reset in (None, 2000, 9000)], [2800, 2000, 2800])
        self.assertEqual(usage.lasts("codex", {**account, "unavailable": True}, {"reset": 9000}), 0)
        self.assertEqual(usage.lasts("grok-xai", {**account, "unavailable": True}, {"reset": 9000}), 9000)

    def test_the_last_answer_stays_with_its_own_time(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (90, int(now)+86400)}, now)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, now+60)}, [], now+60)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, now+2400)}, [], now+2400)
        row = usage.quota(self.store, now+2400)["claude"]
        self.assertEqual((row["left"], row["at"], row["old"]), (10, now, True))
        # A new answer counts at once, not at the next sample.
        usage.observe_claude(self.store, {"seven_day": (92, int(now)+86400)}, now+2410)
        self.assertEqual(usage.quota(self.store, now+2411)["claude"], {"left": 8, "reset": int(now)+86400, "at": now+2410, "old": False, "until": now+2410+1800})

    def test_a_late_answer_from_last_week_cannot_replace_this_week(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (75, now+7*86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (100, now-1)}, now+10)
        usage.observe_claude(self.store, {"seven_day": (100, now-1), "five_hour": (4, now+100)}, now+10)
        current = usage.quota(self.store, now+10)["claude"]
        self.assertEqual((current["left"], current["at"], current["old"]), (25, now, False))

    def test_early_week_survives_a_late_status_line(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (5, now+604800)}, now)
        usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now+60)
        week = usage.quota(self.store, now+60)["claude"]
        self.assertEqual((week["left"], week["at"]), (95, now))
        self.assertNotIn("claude", usage.spent(self.store, now+60))

    def test_another_account_with_an_earlier_week_is_taken_after_six_hours(self):
        now, left = 1800000000, lambda at: usage.quota(self.store, at)["claude"]["left"]
        usage.observe_claude(self.store, {"seven_day": (77, now+604800)}, now)
        usage.observe_claude(self.store, {"seven_day": (78, now+604799)}, now+400)  # The same week, one second off.
        self.assertEqual(left(now+400), 22)
        # A partial reading after half an hour must not erase the week used for comparison.
        usage.observe_claude(self.store, {"five_hour": (5, now+9000)}, now+2400)
        for later, share in ((21000, 22), (22400, 90)):
            usage.observe_claude(self.store, {"seven_day": (10, now+300000)}, now+later)
            self.assertEqual(left(now+later), share)

    def test_week_reset_rounding_cannot_reopen_an_exhausted_week(self):
        now = 1800000000
        for shift in (-1, 1):
            with self.subTest(shift=shift):
                usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now)
                usage.observe_claude(self.store, {"seven_day": (80, now+86400+shift)}, now+60)
                self.assertEqual(usage.spent(self.store, now+60).get("claude"), now+86400)

    def test_new_week_just_outside_rounding_tolerance(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (100, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (80, now+86400+121)}, now+60)
        self.assertNotIn("claude", usage.spent(self.store, now+60))

    def test_new_week_with_a_lagging_five_hour_reading(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (94, now+86400), "five_hour": (100, now+900)}, now)
        usage.observe_claude(self.store, {"seven_day": (2, now+604800), "five_hour": (98, now+900)}, now+60)
        self.assertEqual(usage.quota(self.store, now+60)["claude"]["left"], 98)
        self.assertEqual(usage.spent(self.store, now+60)["claude"], now+900)

    def test_older_grok_entry_cannot_replace_a_newer_one(self):
        now = 1800000000
        body = {"account": "grok-xai", "used": 5, "reset": now+604800}
        usage.limit_by_hand(self.store, body, now, now)
        with self.assertRaises(Problem):
            usage.limit_by_hand(self.store, {**body, "used": 100, "reset": now+86400}, now-60, now)
        self.assertEqual(usage.quota(self.store, now)["grok"]["left"], 95)

    def test_future_grok_reading_after_clock_change(self):
        now = 1800000000
        usage.limit_by_hand(self.store, {"account": "grok-xai", "used": 10, "reset": now+3600}, now, now)
        self.assertTrue(usage.quota(self.store, now-31)["grok"]["old"])
        self.assertFalse(usage.quota(self.store, now-30)["grok"]["old"])

    def test_partial_reading_keeps_full_window_until_reset(self):
        now = 1800000000
        usage.observe_claude(self.store, {"five_hour": (100, now+3600), "seven_day": (20, now+86400)}, now)
        usage.observe_claude(self.store, {"seven_day": (22, now+86400)}, now+60)
        self.assertEqual(usage.quota(self.store, now+60)["claude"]["left"], 78)
        self.assertEqual(usage.spent(self.store, now+60).get("claude"), now+3600)
        self.assertNotIn("claude", usage.spent(self.store, now+3600))

    def test_broken_codex_window_neither_hides_nor_reopens_a_full_one(self):
        now = 1800000000
        full = {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": now+3600}
        week = {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": now+86400}
        for offset, pair in [(0, [True, full]), (300, [week, {"usedPercent": None}])]:
            windows = metering.parse_codex({"rateLimits": dict(zip(("primary", "secondary"), pair))})
            usage.save_sample(self.store, {}, {"codex": windows}, [], now+offset)
            self.assertEqual(usage.spent(self.store, now+offset)["codex"], now+3600)
        self.assertEqual(usage.quota(self.store, now+300)["codex"]["left"], 80)
        self.assertNotIn("codex", usage.spent(self.store, now+3600))

    def test_millisecond_reset_expires_even_from_old_cache(self):
        now = 1800000000
        reset = now + 3600
        self.store.cache_put("usage/claude", now, [{"label": "7 days", "used": 100, "reset": reset*1000}])
        self.assertEqual(usage.quota(self.store, now)["claude"]["reset"], reset)
        self.assertNotIn("claude", usage.spent(self.store, reset))
        usage.observe_claude(self.store, {"seven_day": (5, (reset+86400)*1000)}, reset)
        self.assertEqual(self.store.cache("usage/claude")[1][0]["reset"], reset+86400)
        self.assertIsNone(metering.stamp(10**400))
        self.assertIsNone(metering.stamp(True))

    def test_rounding_cannot_exhaust_an_account(self):
        now = 1800000000
        usage.observe_claude(self.store, {"seven_day": (99.999, now+86400)}, now)
        self.assertNotIn("claude", usage.spent(self.store, now))
        self.assertEqual(usage.quota(self.store, now)["claude"]["left"], 0.001)
        self.assertEqual(usage.remaining(metering.window("week", 0.001, now+86400)["used"]), 99.999)
        self.assertLess(metering.window("week", 99.999, now+86400)["used"], 100)
        usage.limit_by_hand(self.store, {"account": "grok-xai", "used": 99.999, "reset": now+86400}, now=now)
        self.assertNotIn("grok", usage.spent(self.store, now))

    def test_an_idle_session_does_not_bring_back_its_old_share(self):
        now = 1800000000
        read = lambda used, at, reset=now+86400: (usage.observe_claude(self.store, {"seven_day": (used, reset)}, at),
                                                  self.store.cache("usage/claude")[1][0]["used"])[1]
        self.assertEqual([read(77, now), read(80, now+60), read(77, now+90), read(80.5, now+120)], [77, 80, 80, 80.5])
        # Nobody confirmed the higher share for half an hour, or a new week began: the new number counts.
        self.assertEqual([read(70, now+2000), read(1, now+2010, now+700000)], [70, 1])

    def test_paid_use_has_no_share_but_shows_recent_receipts(self):
        now = 1800000000
        for at, total in ((now-600, 1000), (now-300, 1500)):
            usage.save_sample(self.store, {"deepseek": {"rows": [usage.Counter("r", "Journal", total, at)], "missing": 0}}, {}, [], at)
        row = usage.quota(self.store, now)["deepseek"]
        self.assertEqual((row["tokens"], row["day"]), (1500, 500))
        with patch.dict(usage.PAID, {"hide": ["deepseek"]}):
            self.assertNotIn("deepseek", usage.quota(self.store, now))

    def test_a_quota_that_the_owner_does_not_want_to_see(self):
        now = 1800000000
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
