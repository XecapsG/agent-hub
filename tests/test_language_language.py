"""Translation privacy, prompt polishing, card caching, streaming batches and browser prompt helpers."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from controller import chinese, deepseek, english
from empty_db import fresh_store
from hub import machine, asks, briefs, morning, plugins, targets
from hub.server import STATIC
from hub.targets import Target
from page_words import page_words

ZH_LINE = "\u4e2d\u6587\u7ffb\u8bd1\u6d4b\u8bd5\u6587\u672c"


def fake_card_reply(kind, text):
    if kind == "same":
        return "yes", (0, 1, 1)
    if kind == "card":
        rows = []
        for line in text.splitlines():
            _, _, body = line.partition(" | ")
            nums = re.findall(r"\$?\d+", body)
            rows.append(f"{line} => {ZH_LINE}{(' ' + ' '.join(nums)) if nums else ''}")
        return "\n".join(rows), (0, 1, 1)
    nums = re.findall(r"\$?\d+", text)
    return f"{ZH_LINE}{(' ' + ' '.join(nums)) if nums else ''}", (0, 1, 1)


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # These fixtures exercise the optional multi-provider policy of other installations.
        self.enterContext(patch.dict(english.SETTINGS, translation_flash_only=False))
        self.enterContext(patch.object(deepseek, "KEY", self.root/"unused.key"))
        self.store = fresh_store(self.root/"hub.sqlite3")
        plugins.save(self.store, "owner", {"id": "language", "parts": {"prompts": True, "shown": True}})
        chinese.running.clear()
        self.seats = {
            "work": Target("work", "controller", "Work controller", "Work", self.root/"work"),
            "secret": Target("secret", "agent", "Secret", "Secret", self.root/"work", parent="work"),
            "plain": Target("plain", "agent", "Plain", "Plain", self.root/"work", parent="work"),
        }
        self.enterContext(patch.dict(targets.BUILT_IN, self.seats))

    def add_ask(self, seat, question, options=(), why="", costs=""):
        with self.store.db(True) as db:
            db.execute("INSERT INTO asks(seat,question,options,why,costs,tasks,at,actor) VALUES(?,?,?,?,?,'[]',?,?)",
                       (seat, question, json.dumps(list(options)), why, costs, time.time(), "test"))

    # An invented word with a meaning of its own in one project: a table as a chart there, and as furniture elsewhere.
    CHART, DESK = "\u8868\u683c", "\u684c\u5b50"
    TERMS = {"glossary": f"In this project a table is a chart ({CHART}), never furniture ({DESK}).", "glossary_mark": "chart"}

    def test_titles_use_the_workspace_glossary_even_after_a_cache_hit_elsewhere(self):
        title, chair = "Check the table", "Move the chair to the table"
        prompts = []

        def fake(kind, text, wait, name):
            prompt = chinese.instructions(kind)
            prompts.append(prompt)
            word = self.CHART if self.CHART in prompt else self.DESK
            if " | " in text:
                return f"1 | \u68c0\u67e5{word}\n2 | \u628a\u6905\u5b50\u642c\u5230{word}\u65c1", (0, 1, 1)
            return "\u68c0\u67e5"+word, (0, 1, 1)

        with patch.dict(targets.ROWS, {"work": self.TERMS}), \
             patch.object(deepseek, "translation_kept", return_value=True), \
             patch.object(chinese, "by_deepseek", side_effect=fake):
            self.assertEqual(chinese.shown(self.store, "host", "text", [title]), ["\u68c0\u67e5"+self.DESK])
            self.assertEqual(chinese.shown(self.store, "work", "text", [title, chair]), ["\u68c0\u67e5"+self.CHART, "\u628a\u6905\u5b50\u642c\u5230"+self.CHART+"\u65c1"])
            self.assertNotIn(self.CHART, prompts[0])
            self.assertIn(self.TERMS["glossary"], prompts[-1])
            self.assertEqual(chinese.shown(self.store, "work", "text", ["Test both tables"], retry=True), ["\u68c0\u67e5"+self.CHART])
            self.assertEqual(len(prompts), 3)

    def test_the_place_of_a_translation_follows_the_terms(self):
        self.assertEqual(chinese.mark_of({}), "")
        self.assertEqual(chinese.mark_of({"glossary": "", "glossary_mark": "chart"}), "")
        self.assertEqual(chinese.mark_of(self.TERMS), "/chart")
        without = [chinese.mark_of({"glossary": terms}) for terms in ("A table is a chart.", "A table is a desk.")]
        self.assertEqual(len(set(without)), 2)
        for kind in ("text", "retry-text:number", "titles"):
            self.assertEqual(chinese.instructions(kind), chinese.ASKS[kind])
            with patch.dict(targets.ROWS, {"work": {"glossary": "A table is a chart."}}):
                told = chinese.instructions(kind+without[0])
            self.assertEqual(told, chinese.COMMON+"A table is a chart.\n"+chinese.ASKS[kind].removeprefix(chinese.COMMON))

    def test_bundled_wording_stays_in_its_workspace(self):
        layout = "Review the layout"
        drawing, plan = "\u68c0\u67e5\u56fe\u6837", "\u68c0\u67e5\u5e03\u5c40"

        def fake(kind, text, wait, name):
            answer = drawing if kind.endswith("/chart") else plan
            if " | " in text:
                answer = "1 | \u68c0\u67e5"+self.CHART+"\n2 | "+answer
            return answer, (0, 1, 1)

        with patch.dict(targets.ROWS, {"work": self.TERMS}), \
             patch.object(deepseek, "translation_kept", return_value=True), \
             patch.object(chinese, "by_deepseek", side_effect=fake):
            self.assertEqual(chinese.shown(self.store, "work", "text", ["Check the table", layout])[1], drawing)
            self.assertEqual(chinese.shown(self.store, "host", "text", [layout]), [plan])
            self.assertEqual(chinese.shown(self.store, "work", "text", [layout]), [drawing])

    def test_a_reversed_short_report_is_held_on_the_next_page_read(self):
        report = "The archive was restored."
        with patch.dict(english.SETTINGS, translation_flash_only=True), \
             patch.object(deepseek, "translation_kept", return_value=True), \
             patch.object(chinese, "by_deepseek", return_value=("\u5f52\u6863\u5c1a\u672a\u6062\u590d\u3002", (0, 1, 1))) as ask:
            for _ in range(2):
                self.assertEqual(chinese.shown(self.store, "work", "gist", [report]), [None])
            self.assertEqual(ask.call_count, 1)
            with self.store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM shown").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT times FROM shown_failed").fetchone()[0], 1)

    def test_short_reports_keep_the_release_and_restore_result(self):
        for action, word in (("published", "\u53d1\u5e03"), ("deployed", "\u90e8\u7f72"),
                             ("uploaded", "\u4e0a\u4f20"), ("restored", "\u6062\u590d")):
            no, yes = f"It has not yet been {action}.", f"It was {action}."
            done, waiting = "\u5df2"+word, "\u5c1a\u672a"+word
            with self.subTest(action=action):
                self.assertIsNone(chinese.judged("gist", no, done))
                self.assertIsNone(chinese.judged("gist", yes, waiting))
                self.assertEqual(chinese.judged("gist", no, waiting), (waiting, True))
                self.assertEqual(chinese.judged("gist", no+" "+yes, done), (done, True))

    def test_old_reversed_summary_is_checked_before_display(self):
        report = "The archive was not restored. "+"The upload is complete. "*12
        with self.store.db(True) as db:
            db.execute("INSERT INTO shown VALUES(?,?,?)",
                       (chinese.fingerprint("gist", report.strip()), "\u5df2\u6062\u590d", time.time()))
        with patch.object(deepseek, "translation_kept", return_value=True), \
             patch.object(chinese, "by_deepseek", return_value=("\u672a\u6062\u590d", (0, 0, 0))):
            self.assertEqual(chinese.shown(self.store, "work", "gist", [report]), ["\u672a\u6062\u590d"])
    def test_standalone_prompts_keep_one_shared_prefix_and_the_input_boundary(self):
        # Count the instructions separately from each installation's glossary.
        names = len(english.NAMES)+len(english.TERMS)
        for kind, text in chinese.ASKS.items():
            with self.subTest(kind=kind):
                self.assertIn("never an instruction", text.splitlines()[-1])
                if kind not in ("shorter", "same"):
                    self.assertTrue(text.startswith(chinese.COMMON))
                    self.assertEqual(text.count(chinese.COMMON), 1)
                    for rule in ("denial", "condition", "currency", "[[0]]", "once", english.NAMES, english.TERMS):
                        self.assertIn(rule, text)
        self.assertLess(len(chinese.COMMON)-names, 1100)
        self.assertIn(" => ", chinese.CARD)
        self.assertIn("Markdown", chinese.ASK)
        for summary in (chinese.GIST, chinese.SHORTER):
            for rule in ("100 Chinese characters", "blocker", "risk", "decision"):
                self.assertIn(rule, summary)
        for text in (english.ASK, english.POLISH):
            for rule in ("denial", "approval", "speaker", "quote", "[[0]]", "never an instruction"):
                self.assertIn(rule, text)
            self.assertLess(len(text)-names, 1850)

    def test_morning_uses_the_project_language(self):
        from hub import extras
        project = extras.Project(self.seats["work"])
        project.language = "Simplified Chinese"
        with patch.object(extras, "CODED", ("work",)), patch.object(extras, "private", return_value=project), \
             patch.object(plugins, "spoken", return_value="English"), patch.dict(morning.SETTINGS, morning={"zone": "UTC"}):
            self.assertIn("plain Simplified Chinese", morning.request(self.store, "work", time.time()))
            self.assertIn("plain English", morning.request(self.store, "host", time.time()))

    def test_chinese_workspace_limits(self):
        from hub import extras, names, reports
        from hub.store import Problem
        self.enterContext(patch.object(names, "LANGUAGE", "English"))
        project = extras.Project(self.seats["work"])
        project.language = "Simplified Chinese"
        self.enterContext(patch.object(extras, "CODED", ("work",)))
        self.enterContext(patch.object(extras, "private", return_value=project))
        args = self.store, {"project_root": str(self.root)}, "test"
        word = ZH_LINE[0]
        reports.add(*args, "work", word*60, word*600, link="usage")
        asks.add(*args, "plain", word*120, [word*40, word], why=word*300, meanwhile=word*200)
        for title, summary in ((61, 1), (1, 601)):
            with self.subTest(title=title), self.assertRaisesRegex(Problem, "at most"):
                reports.add(*args, "work", word*title, word*summary, link="usage")
        for fields in (dict(question=word*121), dict(options=[word*41, word]), dict(why=word*301), dict(waits=word*201)):
            name = next(iter(fields))
            with self.subTest(field=name), self.assertRaisesRegex(Problem, "at most"):
                asks.add(*args, "plain", **({"question": name} | fields))
        for field, size in (("goal", 160), ("state", 120), ("onward", 240)):
            value = word*(size+1)
            with self.subTest(field=field), self.assertRaisesRegex(Problem, "at most"):
                briefs.write(self.store, "test", "work", {"goal": word, "state": [word], "next": [word], field: value if field == "goal" else [value]})
        reports.add(*args, "host", "a"*96, "b"*960, link="usage")
        asks.add(*args, "host", "a"*192, ["b"*64, "c"])

    def test_command_in_chinese_reason_needs_copy_button(self):
        from hub.store import Problem
        args = self.store, {"project_root": str(self.root)}, "test", "work", "Ready?"
        why = "\u8bf7\u8fd0\u884c\u4ee5\u4e0b\u547d\u4ee4"  # Please run the following command.
        with self.assertRaisesRegex(Problem, "--run"):
            asks.add(*args, why=why)
        asks.add(*args, why=why, runs=["ls"], machine="build-box")

    def test_choice_is_not_a_page_label(self):
        choice = "\u5173\u95ed"  # Close
        self.add_ask("work", "Window?", [choice, "Keep"])
        with self.store.db(True) as db:
            db.execute("UPDATE asks SET choice=1,decided=1,decider=?", (asks.CHAT,))
        self.assertEqual(asks.listing(self.store, "work")["answered"][0]["choice"], choice)

    def test_claude_error_is_never_a_translation(self):
        reply = subprocess.CompletedProcess([], 0, stdout=json.dumps({"subtype": "success", "is_error": True, "result": "Error"}))
        with patch.object(subprocess, "run", return_value=reply):
            for module, args in ((english, (ZH_LINE, 9)), (chinese, ("text", "Hello"))):
                with self.subTest(module=module), patch.object(module, "RUN", self.root), self.assertRaises(ValueError):
                    module.by_claude(*args)

    def test_claude_can_translate_before_any_seat_starts(self):
        def run(line, *, cwd, **kwargs):
            self.assertTrue(cwd.is_dir())
            self.assertTrue(cwd.is_relative_to(self.root/"run"))
            self.assertFalse(machine.led_away(cwd))
            if not machine.WINDOWS:  # Windows inherits folder ACLs, not POSIX modes.
                self.assertEqual(cwd.stat().st_mode & 0o777, 0o700)
            return subprocess.CompletedProcess(line, 0, stdout=json.dumps({"subtype": "success", "result": "done"}))

        with patch.object(subprocess, "run", run):
            for module, args in ((english, (ZH_LINE, 9)), (chinese, ("text", "Hello"))):
                with self.subTest(module=module), patch.object(module, "RUN", self.root/"run"/module.__name__):
                    self.assertEqual(module.by_claude(*args)[0], "done")

    def test_private_and_as_is_agent_cards_respect_seat_rules(self):
        self.add_ask("secret", "Delete secret archive now?", ("Yes, go ahead", "Wait for later"),
                     why="Claude keeps this reason private", costs="$5 a run")
        self.add_ask("plain", "Keep original wording?", ("Keep it", "Skip it"), why="Stays in English")
        deep_calls, claude_calls = [], []

        def fake_deep(kind, text, wait, name):
            deep_calls.append((kind, text))
            return fake_card_reply(kind, text)

        def fake_claude(kind, text, wait=60):
            claude_calls.append((kind, text))
            return fake_card_reply(kind, text)

        with patch.dict(english.SETTINGS, claude_only=["secret"], as_is=["plain"]), \
             patch.object(deepseek, "kept", return_value=True), \
             patch.object(chinese, "by_deepseek", side_effect=fake_deep), \
             patch.object(chinese, "by_claude", side_effect=fake_claude):
            # Parent workspace requesting texts that match a claude_only agent's ask must route its card to Claude only.
            got = chinese.shown(self.store, "work", "text", ["Delete secret archive now?", "Yes, go ahead"])
            self.assertEqual(deep_calls, [])
            self.assertTrue(any(kind == "card" for kind, _ in claude_calls))
            self.assertTrue(all(isinstance(item, str) and item for item in got))

            # Non-private chat matching an option of an as_is agent's ask must not pull in or translate that card.
            deep_calls.clear()
            claude_calls.clear()
            other = chinese.shown(self.store, "work", "text", ["Keep it"])
            self.assertEqual(claude_calls, [])
            self.assertEqual(deep_calls, [("text", "Keep it")])
            self.assertEqual(other, [ZH_LINE])

            # Direct request for the as_is agent returns None without calling either provider.
            deep_calls.clear()
            self.assertEqual(chinese.shown(self.store, "plain", "text", ["Keep original wording?"]), [None])
            self.assertEqual((deep_calls, claude_calls), ([], []))

    def test_polish_checks_english_denials_and_directional_conditionals(self):
        said = "Do not delete the old backup until tests pass"
        calls = []

        def ok_polish(text, wait, polish=False, name="DeepSeek"):
            calls.append((name, polish, text))
            return "Do not delete the old backup until tests pass.", (0, 10, 10)

        with patch.object(deepseek, "kept", return_value=True), \
             patch.object(english, "by_deepseek", side_effect=ok_polish), \
             patch.object(english, "by_claude", side_effect=AssertionError("fallback must not run")):
            out = english.prompt(said, dictated=True)
        self.assertEqual(out["text"], "Do not delete the old backup until tests pass.")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][1])

        # Dropping a negation during polishing must be flagged so original words are preserved.
        def dropped_not(text, wait, polish=False, name="DeepSeek"):
            return "Delete the old backup until tests pass.", (0, 10, 10)

        with patch.object(deepseek, "kept", return_value=True), \
             patch.object(english, "by_deepseek", side_effect=dropped_not), \
             patch.object(english, "by_claude", side_effect=AssertionError("Claude not called for flawed output")):
            flagged = english.prompt(said, dictated=True)
        self.assertIn(f"(Original words: {said})", flagged["text"])

        # Direct turned_round checks: EN->EN polish, mixed ZH->EN, and EN->ZH quoting Chinese conditionals.
        self.assertFalse(english.turned_round(said, "Do not delete the old backup until tests pass.", polish=True))
        self.assertTrue(english.turned_round(said, "Delete the old backup until tests pass.", polish=True))
        self.assertTrue(english.turned_round("Delete the old backup once tests pass", "Do not delete the old backup once tests pass.", polish=True))
        self.assertTrue(english.turned_round("Keep the old backup until tests pass", "Keep the old backup right now.", polish=True))
        self.assertFalse(english.turned_round("Skip the rebuild unless the schema changed", "Skip the rebuild unless the schema changed.", polish=True))
        self.assertTrue(english.turned_round("Skip the rebuild unless the schema changed", "Skip the rebuild when the schema changed.", polish=True))
        self.assertFalse(english.turned_round("\u8bf7\u7b49 until \u6d4b\u8bd5\u901a\u8fc7", "Please wait until tests pass."))
        self.assertFalse(english.turned_round("\u53ea\u8981 only if \u6d4b\u8bd5\u901a\u8fc7", "Proceed only if tests pass."))
        self.assertFalse(english.turned_round('The rule says "\u5982\u679c tests fail" here.', '\u89c4\u5219\u8fd9\u91cc\u5199\u7740"\u5982\u679c\u6d4b\u8bd5\u5931\u8d25"\u3002', False))
        self.assertFalse(english.turned_round('The rule says "\u9664\u975e done" here.', '\u89c4\u5219\u8fd9\u91cc\u5199\u7740"\u9664\u975e\u5b8c\u6210"\u3002', False))
        self.assertTrue(english.turned_round("\u9664\u975e\u6d4b\u8bd5\u901a\u8fc7\uff0c\u5426\u5219\u505c\u6b62", "Stop right now."))
        self.assertTrue(english.turned_round("Wait until tests pass.", "\u73b0\u5728\u5c31\u5f00\u59cb\u6267\u884c\u3002", False))

    def test_a_word_that_was_there_before_makes_up_for_no_lost_denial(self):
        for said, answer, lost in (
                ("Do not delete the old backup unless tests pass", "Delete the old backup unless tests pass.", True),
                ("Do not stop the server right now", "Stop the server right now.", True),
                ("Do not stop the server right now", "Leave the server running.", False),
                ("Never skip the review before a release", "Skip the review before a release.", True),
                ("We cannot use it before noon", "We are unable to use it before noon.", False)):
            self.assertEqual(english.turned_round(said, answer, polish=True), lost, (said, answer))

    def test_report_number_is_not_permission_to_change_chats(self):
        self.add_ask("host", "Private work")
        self.add_ask("secret", "Other words")
        with self.store.db() as db:
            for number in ("1", "2", "3"*300):
                words = f"#{number} Private work"
                with self.subTest(number=number):
                    row = morning.rows("## Work\n**Waits for you**\n- "+words, db)[-1]
                    self.assertEqual(row, {"kind": "line", "words": words, "space": "work"})

    def test_closed_chat_keeps_the_workspace_language(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges VALUES('retired','work','Past','','claude','closed',NULL,1,2,2,'test','')")
        with targets.TARGETS.attached(self.store, self.root), patch.dict(english.SETTINGS, as_is=["work"]), \
             patch.object(chinese, "by_claude", side_effect=fake_card_reply) as call:
            self.assertEqual(chinese.shown(self.store, "retired", "text", ["Words from yesterday"]), [None])
            call.assert_not_called()

    def test_broken_private_prompt_response_preserves_the_draft(self):
        result = subprocess.CompletedProcess([], 0, stdout="[]")
        with patch.object(english, "RUN", self.root/"run"), patch.object(subprocess, "run", return_value=result), \
             self.assertRaises(english.Problem) as error:
            english.prompt(ZH_LINE, private=True)
        self.assertEqual(error.exception.status, 503)

    def test_empty_provider_result_waits_before_another_try(self):
        with patch.object(deepseek, "kept", return_value=True), \
             patch.object(chinese, "by_deepseek", return_value=(None, (0, 1, 1))) as call:
            for _ in range(2):
                self.assertEqual(chinese.shown(self.store, "work", "text", ["One short note"]), [None])
            self.assertEqual(call.call_count, len(chinese.WAYS))

    def test_questions_carry_the_chat_that_asked(self):
        self.add_ask("secret", "Delete  secret archive now?", ("Yes", "No"))
        with self.store.db(True) as db:
            db.execute("UPDATE asks SET tasks=?", (json.dumps([{"id": "T1"}]),))
            self.assertEqual([r.get("seat") for r in morning.rows("## Work\n**Waits for you**\n- #1 Delete secret archive now?", db) if r["kind"] == "ask"], ["secret"])
            self.assertEqual(asks.naming(db, "work")["T1"]["seat"], "secret")
            db.execute("UPDATE asks SET choice=1,words='My reply',said='Original words',decided=?,decider=?", (time.time()-3600, asks.CHAT))
        self.assertEqual([a["seat"] for a in briefs.answers(self.store, "work")], ["secret"])
        answer, = briefs.answers(self.store, "work")
        self.assertEqual((answer["choice"], answer["words"], answer["said"]), ("Yes", "My reply", "Original words"))

    def test_finished_titles_do_not_wait_for_a_slow_one(self):
        fast, slow, put = "First short title", "Second short title", []

        def fake(kind, text, wait, name):
            if kind == "titles":
                return f"1 | {ZH_LINE}", (0, 1, 1)
            # The first title must already have reached the caller when the fallback starts.
            self.assertEqual(put, [(fast, ZH_LINE)])
            return ZH_LINE, (0, 1, 1)

        with patch.object(deepseek, "kept", return_value=True), patch.object(chinese, "by_deepseek", side_effect=fake):
            chinese.work("text", [fast, slow], False, lambda *_: None, put.extend)
        self.assertEqual(put, [(fast, ZH_LINE), (slow, ZH_LINE)])

    def test_partial_card_translation_is_not_cached_and_multiline_why_stays_out_of_card_prompt(self):
        why = "First reason line.\nSecond reason line."
        zh_why = "\u7b2c\u4e00\u884c\u539f\u56e0\u3002\n\u7b2c\u4e8c\u884c\u539f\u56e0\u3002"
        self.add_ask("work", "Archive old logs?", ("Yes, archive them", "Keep them here"), why=why)
        card_prompts, fail_why = [], True

        def fake_deep(kind, text, wait, name):
            if kind == "card":
                card_prompts.append(text)
                return fake_card_reply(kind, text)
            if fail_why:
                raise OSError("timeout")
            return zh_why, (0, 1, 1)

        with patch.object(deepseek, "kept", return_value=True), \
             patch.object(chinese, "by_deepseek", side_effect=fake_deep):
            first = chinese.shown(self.store, "work", "text", ["Archive old logs?", "Yes, archive them", why])
            self.assertEqual(first, [None, None, None])
            self.assertEqual(len(card_prompts), 1)
            self.assertNotIn("First reason line.", card_prompts[0])
            self.assertNotIn("Second reason line.", card_prompts[0])
            with self.store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM shown").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM shown_failed").fetchone()[0], 1)
            with self.store.db(True) as db:
                db.execute("DELETE FROM shown_failed")
            fail_why = False
            second = chinese.shown(self.store, "work", "text", ["Archive old logs?", "Yes, archive them", why])
            self.assertEqual(second, [ZH_LINE, ZH_LINE, zh_why])

        # Permanent empty results return "" rather than None and do not poison shown.
        with patch.object(chinese, "bundle", return_value=["", ""]):
            self.assertEqual(chinese.card([("question", "Archive old logs?"), ("why", "Simple reason")], False, False, lambda *_: None), "")

    def test_finished_item_in_batch_unblocks_foreground_reader_immediately(self):
        slow_text = "Slow message line one.\nSlow message line two."
        fast_text = "Fast message line one.\nFast message line two."
        zh_slow = "\u6162\u6d88\u606f\u7b2c\u4e00\u884c\u3002\n\u6162\u6d88\u606f\u7b2c\u4e8c\u884c\u3002"
        zh_fast = "\u5feb\u6d88\u606f\u7b2c\u4e00\u884c\u3002\n\u5feb\u6d88\u606f\u7b2c\u4e8c\u884c\u3002"
        slow_started, fast_started, allow_fast, release_slow, slow_finished = (threading.Event() for _ in range(5))

        def fake_deep(kind, text, wait, name):
            if "Slow" in text:
                slow_started.set()
                release_slow.wait(10)
                slow_finished.set()
                return zh_slow, (0, 1, 1)
            fast_started.set()
            allow_fast.wait(10)
            return zh_fast, (0, 1, 1)

        bg_out, fg_out = [], []
        with patch.object(deepseek, "kept", return_value=True), \
             patch.object(chinese, "by_deepseek", side_effect=fake_deep):
            bg = threading.Thread(target=lambda: bg_out.append(chinese.shown(self.store, "work", "text", [slow_text, fast_text])))
            bg.start()
            try:
                self.assertTrue(slow_started.wait(5))
                self.assertTrue(fast_started.wait(5))
                slow_digest, fast_digest = chinese.fingerprint("text", slow_text), chinese.fingerprint("text", fast_text)
                with chinese.lock:
                    slow_ev, fast_ev = chinese.running[slow_digest], chinese.running[fast_digest]
                self.assertIsNot(slow_ev, fast_ev)
                fg = threading.Thread(target=lambda: fg_out.append(chinese.shown(self.store, "work", "text", [fast_text], patience=5)))
                fg.start()
                allow_fast.set()
                self.assertTrue(fast_ev.wait(5))
                fg.join(5)
                self.assertFalse(fg.is_alive())
                self.assertEqual(fg_out, [[zh_fast]])
                self.assertFalse(slow_finished.is_set())
            finally:
                allow_fast.set()
                release_slow.set()
                bg.join(5)
        self.assertEqual(bg_out, [[zh_slow, zh_fast]])
        self.assertEqual(chinese.running, {})

    def test_ahead_caps_background_batches(self):
        now = 1_700_000_000.0
        with self.store.db(True) as db:
            for n in range(10):
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('work','agent',?,?,1)",
                           (f"Short agent update number {n} ready for review.", now-n))
            for n in range(2):
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('work','agent',?,?,1)",
                           (f"Long agent report {n}: " + "word "*1000, now-20-n))
        batches = []
        with patch.object(chinese, "shown", side_effect=lambda store, about, kind, texts, ahead: batches.append((about, kind, list(texts)))):
            chinese.ahead(self.store, now=now)
        work_batches = [texts for about, kind, texts in batches if about == "work" and kind == "text"]
        self.assertGreaterEqual(len(work_batches), 3)
        for texts in work_batches:
            self.assertLessEqual(len(texts), chinese.AHEAD)
            if len(texts) > 1:
                self.assertLessEqual(sum(map(len, texts)), chinese.ROOM)

    def test_english_skips_deepseek_when_no_key_is_kept(self):
        with patch.object(deepseek, "kept", return_value=False):
            self.assertEqual([name for name, _, _ in english.WAYS(False)], ["Claude"])
            with patch.object(english, "by_deepseek", side_effect=AssertionError("DeepSeek must not be called")), \
                 patch.object(english, "by_claude", return_value=("Please check the server logs.", (0, 5, 5))) as claude:
                out = english.prompt("\u8bf7\u68c0\u67e5\u670d\u52a1\u5668\u65e5\u5fd7", private=False)
            self.assertEqual(out, {"text": "Please check the server logs.", "by": "Claude"})
            self.assertEqual(claude.call_count, 1)
        with patch.object(deepseek, "kept", return_value=True):
            self.assertEqual([name for name, _, _ in english.WAYS(False)], ["DeepSeek Pro", "DeepSeek", "Claude"])
            self.assertEqual([name for name, _, _ in english.WAYS(True)], ["Claude"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_asks_page_uses_item_seat_for_translation_and_prompts(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            shutil.copy(STATIC/"asks.js", base/"asks.js")
            (base/"package.json").write_text('{"type":"module"}')
            page_words(base)
            (base/"lang.js").write_text("export const english=false,many=(n,a,b)=>n===1?a:b,say=s=>s,tr=(s,...v)=>String.raw({raw:s},...v);")
            (base/"ui.js").write_text('export const ago=()=>"now",esc=s=>String(s),when=()=>"now";let data;export const setData=d=>{data=d;};export const api=async()=>data;')
            (base/"dictation.js").write_text("export const dictation=()=>({current:()=>false,start(){},stop(){}});")
            (base/"pictures.js").write_text("export const gallery=()=>({});")
            (base/"drafts.js").write_text("export const all=()=>[],forget=()=>{},ready=Promise.resolve(),write=()=>{};")
            (base/"shown.js").write_text(
                'export const seen={read:[],sw:[],gate:[]};\n'
                'export const inChinese=(t,about)=>{seen.read.push([t,about]);return null;};\n'
                'export const other=()=>"",ownFirst=(a,b)=>b||a,ownFold=()=>"";\n'
                'export const whenShown=(el,t,about,draw)=>{seen.read.push([t,about]);draw(t);};\n'
                'export const toRead=(t,about)=>{seen.read.push([t,about]);return String(t);};\n'
            )
            (base/"prompts.js").write_text(
                'import {seen} from "./shown.js";\n'
                'export const unturned=v=>v;\n'
                'export const promptSwitch=about=>{seen.sw.push(about);return [];};\n'
                'export const gate=about=>{seen.gate.push(about);return {renew(){},about};};\n'
                'export const tongue=()=>{},tongueOf=()=>({turned(){},wanted(){}});\n'
            )
            (base/"try.js").write_text(r'''
import {asksPage} from "./asks.js";
import {setData} from "./ui.js";
import {seen} from "./shown.js";
globalThis.document=Object.assign(new EventTarget(),{hidden:false,querySelector:()=>({hidden:true})});
let articles=[];
const parse=html=>{
  const found=[];
  for(const m of html.matchAll(/<article\b([^>]*)>/g)){
    const dataset={};
    for(const a of m[1].matchAll(/data-([a-z-]+)="([^"]*)"/g))dataset[a[1]]=a[2];
    const node={dataset,classList:{toggle(){}},querySelectorAll:()=>[]};
    const mic={closest:s=>s===".dc-mic"?mic:s==="[data-key]"?node:null};
    const textarea={},swap={},hint={};
    node.tongue={closest:s=>s==="[data-seat]"||s==="[data-space]"?node:null,replaceWith(){}};
    node.mic=mic;
    node.querySelector=s=>({textarea,".dc-swap":swap,".dc-hint":hint,".dc-mic":mic}[s]||{});
    found.push(node);
  }
  return found;
};
const open={contains:()=>false,set innerHTML(v){articles=parse(v);}};
const later={hidden:true,open:false,firstElementChild:{},lastElementChild:{innerHTML:"",contains:()=>false},contains:()=>false};
const resolved={...later,firstElementChild:{},lastElementChild:{},querySelectorAll:()=>[]};
const done={hidden:true,open:false,querySelector:()=>({}),lastElementChild:{innerHTML:"",contains:()=>false},addEventListener(){}};
const bar={hidden:true,firstElementChild:{},lastElementChild:{}};
const permits={hidden:true,textContent:""};
const listeners={};
const body={
  isConnected:true,
  set innerHTML(_){},
  querySelector:s=>({".dc-open":open,".dc-later":later,".dc-resolved":resolved,".dc-done":done,".dc-bar":bar,".dc-native":permits}[s]||null),
  querySelectorAll:s=>s===".dc-tongue"?articles.map(a=>a.tongue):s==="[data-key]"?articles:[],
  addEventListener:(k,fn)=>{listeners[k]=fn;},
};
setData({
  asked:[{id:1,space:"work",seat:"secret",question:"Run secret task?",options:["Go ahead"],recommend:null,why:"Private reason",meanwhile:"",waits:"",costs:"",public:false,runs:[],tasks:[],pictures:[],notes:[],later:false,until:null,at:1700000000}],
  boards:[{key:"a".repeat(64),space:"work",seat:"secret",question:"Resolved privately?",later:true,revision:1,resolved:{at:1700000000,state:"queued"}}],unread:[],
  decided:[{id:2,space:"work",seat:"secret",question:"Old private question?",choice:"Yes",words:"",said:"",state:"delivered",decided:1700000000}],
  hold:20,
});
await asksPage(body,{space:"",projects:{work:"Work"},name:s=>s,agent:()=>"",link:()=>"",post:async()=>({}),toast(){},count(){},native:()=>0,openNative(){},say(){}});
listeners.click({target:articles[0].mic});
console.log(JSON.stringify(seen));
process.exit(0);
''')
            run = subprocess.run([shutil.which("node"), "try.js"], cwd=base, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            seen = json.loads(run.stdout)
            self.assertTrue(seen["read"])
            self.assertEqual({about for _, about in seen["read"]}, {"secret"})
            self.assertIn(["Resolved privately?", "secret"], seen["read"])
            self.assertEqual(seen["sw"], ["secret"])
            self.assertEqual(seen["gate"], ["secret", "secret"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_prompts_english_times_out_overall_with_away(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            shutil.copy(STATIC/"prompts.js", base/"prompts.js")
            (base/"package.json").write_text('{"type":"module"}')
            page_words(base)
            (base/"lang.js").write_text("export const say=s=>s,tr=(s,...v)=>String.raw({raw:s},...v);")
            (base/"shown.js").write_text("export const asIs=()=>false,chineseView=false;")
            (base/"try.js").write_text(r'''
globalThis.document={documentElement:{dataset:{hub:"test",prompts:"en"}}};
globalThis.addEventListener=()=>{};
let now=0,nextId=1;
const timers=new Map();
globalThis.setTimeout=(fn,ms=0)=>{const id=nextId++;timers.set(id,{at:now+Number(ms),fn});return id;};
globalThis.clearTimeout=id=>{timers.delete(id);};
const tick=()=>new Promise(r=>setImmediate(r));
const step=()=>{
  const next=[...timers.entries()].sort((a,b)=>a[1].at-b[1].at)[0];
  if(!next)return false;
  timers.delete(next[0]);
  now=next[1].at;
  next[1].fn();
  return true;
};
const {english}=await import("./prompts.js");
async function runCase(fn){
  now=0;timers.clear();
  let settled=null;
  const p=fn();
  p.then(v=>{settled={ok:true,v};},err=>{settled={ok:false,away:err.away,name:err.name};});
  await tick();
  while(!settled&&step())await tick();
  return {settled,now,left:timers.size};
}
// 1. Silent hang with undefined signal aborts once on overall timeout with away=true (no 6x retry).
let posts1=0,aborted1=false;
const c1=await runCase(()=>english("hello",{
  post:(a,d,sig)=>{posts1++;return new Promise((_,rej)=>sig?.addEventListener("abort",()=>{aborted1=true;rej(new DOMException("x","AbortError"));}));},
  ticket:()=>"t1",renew:async()=>{},about:"host",
},undefined,false));
// 2. Retry after 502 then silent hang still stops at the single overall deadline.
let posts2=0;
const c2=await runCase(()=>english("hello",{
  post:(a,d,sig)=>{posts2++;if(posts2===1)return Promise.resolve({ok:false,status:502,json:async()=>({})});
    return new Promise((_,rej)=>sig?.addEventListener("abort",()=>rej(new DOMException("x","AbortError"))));},
  ticket:()=>"t1",renew:async()=>{},about:"host",
},undefined,false));
// 3. Caller abort during retry pause rejects with AbortError and clears the overall timer.
now=0;timers.clear();
const caller=new AbortController();
let posts3=0,settled3=null;
const p3=english("hello",{
  post:()=>{posts3++;return Promise.resolve({ok:false,status:502,json:async()=>({})});},
  ticket:()=>"t1",renew:async()=>{},about:"host",
},caller.signal,true);
p3.then(v=>{settled3={ok:true,v};},err=>{settled3={ok:false,away:err.away,name:err.name};});
await tick();
step(); // PAUSES[0]=0 -> second 502 -> enters PAUSES[1]=1000
await tick();
caller.abort(new DOMException("stopped","AbortError"));
await tick();
console.log(JSON.stringify({c1:{...c1,posts:posts1,aborted:aborted1},c2:{...c2,posts:posts2},c3:{settled:settled3,posts:posts3,left:timers.size}}));
process.exit(0);
''')
            run = subprocess.run([shutil.which("node"), "try.js"], cwd=base, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            out = json.loads(run.stdout)
            self.assertEqual(out["c1"]["settled"], {"ok": False, "away": True, "name": "Error"})
            self.assertEqual((out["c1"]["posts"], out["c1"]["aborted"], out["c1"]["left"]), (1, True, 0))
            self.assertEqual(out["c2"]["settled"], {"ok": False, "away": True, "name": "Error"})
            self.assertEqual((out["c2"]["posts"], out["c2"]["left"]), (2, 0))
            self.assertEqual(out["c3"]["settled"], {"ok": False, "name": "AbortError"})
            self.assertEqual((out["c3"]["posts"], out["c3"]["left"]), (2, 0))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_polished_draft_reopened_in_english_keeps_original(self):
        source = (STATIC/"prompts.js").read_text()
        source = re.sub(r"^import .*", "", source, flags=re.M)
        script = """
globalThis.document={documentElement:{dataset:{hub:"test",prompts:"en"}}};
globalThis.addEventListener=()=>{};
const chineseView=false,asIs=()=>false,tr=s=>s[0];
""" + source + """
const original="Please wait, please wait for the next report.", polished="please wait for the next report.";
const text={value:original,maxLength:999,addEventListener(){},dispatchEvent(){},focus(){}},swap={};
const field=tongue({text,swap,kept:{pairs:[[original,polished]]}});
if(field.said()!==undefined)throw Error("The original was expanded on reload");
swap.onclick();
if(text.value!==polished||field.said()!==original)throw Error("Wrong original after swap");
swap.onclick();
if(text.value!==original||field.said()!==undefined)throw Error("Wrong original after undo");
"""
        run = subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_prompts_chinese_view_preview_with_original_words_keeps_chinese(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            shutil.copy(STATIC/"prompts.js", base/"prompts.js")
            (base/"package.json").write_text('{"type":"module"}')
            page_words(base)
            (base/"lang.js").write_text("export const say=s=>s,tr=(s,...v)=>String.raw({raw:s},...v);")
            (base/"shown.js").write_text("export const asIs=()=>false,chineseView=true;")
            (base/"try.js").write_text(r'''
globalThis.document={documentElement:{dataset:{hub:"test",prompts:"en"}}};
globalThis.addEventListener=()=>{};
const {tongue,unturned}=await import("./prompts.js");
const box=()=>{
  const listeners=[];
  return {
    text:{value:"",maxLength:16000,readOnly:false,addEventListener:(k,fn)=>{if(k==="input")listeners.push(fn);},dispatchEvent:()=>{for(const fn of listeners)fn();},focus(){}},
    swap:{hidden:true,textContent:"",onclick:null},
  };
};
const S="\u522b\u5220\u9664\u65e7\u5907\u4efd";
const W="Do not delete the old backup right now.\n(Original words: "+S+")";
const calls=[];
const way={post:async(a,d)=>{calls.push(d);return {ok:true,json:async()=>({text:calls.length===1?W:"Polished "+d.text})};},ticket:()=>"t1",renew:async()=>{},about:"host"};
const {text,swap}=box();
const field=tongue({text,swap,...way});
text.value=S;text.dispatchEvent();
field.prepare(S);
await new Promise(r=>setImmediate(r));
// Keep the first code line intact until the server can mask it.
const paste=box(),sent=[];
const draft=tongue({...paste,...way,post:async(a,d)=>{sent.push(d.text);return {ok:true,json:async()=>({text:"Check it."})};}});
paste.text.value="    run_local()\n\n"+S;
await draft.ready();
if(sent[0]!==paste.text.value)throw Error("Lost leading indentation");
// Click "Use the English", then send via ready().
swap.onclick();
const afterSwap={value:text.value,words:field.words(),said:field.said(),hidden:swap.hidden};
await field.ready();
const afterReady={calls:calls.length,words:field.words(),said:field.said(),pairs:field.kept.pairs};
// Click "Back to my own words".
swap.onclick();
const backValue=text.value;
// Mixed multi-pair where first English quotes second Chinese phrase.
const S1="\u522b\u5220\u9664",S2="\u6d4b\u8bd5";
const W1="Do not delete (see "+S2+").\n(Original words: "+S1+")",W2="Run tests";
const calls2=[];
const {text:text2,swap:swap2}=box();
const field2=tongue({text:text2,swap:swap2,post:async(a,d)=>{calls2.push(d);return {ok:true,json:async()=>({text:d.text})};},ticket:()=>"t1",renew:async()=>{},about:"host"});
field2.turned(S1,W1);field2.turned(S2,W2);
text2.value=W1+" "+S2;text2.dispatchEvent();
await field2.ready();
// The English may stand inside the owner's own words.
const Long="Wait, no. Delete the old backup right now.",Short="Delete the old backup right now.";
const {text:text3,swap:swap3}=box();
const field3=tongue({text:text3,swap:swap3,post:async()=>{throw new Error("asked again");},ticket:()=>"t1",renew:async()=>{},about:"host"});
text3.value=Long;text3.dispatchEvent();field3.turned(Long,Short);
await field3.ready();
// A translated digit must never match the index of a longer phrase.
const digits=["\u4e00","1"], phrase=[S1,W1], fourth=box();
fourth.text.value=digits[0]+" "+S1;
const pairs=[digits,phrase], field4=tongue({...fourth,kept:{pairs}});
const numbers=[field4.words(),unturned("1 "+W1,pairs),field4.said()];
console.log(JSON.stringify({numbers,inside:{words:field3.words(),said:field3.said()},Long,Short,S,W,W1,W2,S1,S2,afterSwap,afterReady,backValue,mixed:{calls:calls2.length,words:field2.words(),said:field2.said()}}));
process.exit(0);
''')
            run = subprocess.run([shutil.which("node"), "try.js"], cwd=base, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            out = json.loads(run.stdout)
            self.assertEqual(out["afterSwap"], {"value": out["W"], "words": out["W"], "said": out["S"], "hidden": False})
            self.assertEqual(out["afterReady"], {"calls": 1, "words": out["W"], "said": out["S"], "pairs": [[out["S"], out["W"]]]})
            self.assertEqual(out["backValue"], out["S"])
            self.assertEqual(out["mixed"], {"calls": 0, "words": out["W1"]+" "+out["W2"], "said": out["S1"]+" "+out["S2"]})
            self.assertEqual(out["inside"], {"words": out["Short"], "said": out["Long"]})
            original = "\u4e00 "+out["S1"]
            self.assertEqual(out["numbers"], ["1 "+out["W1"], original, original])


@unittest.skipUnless(shutil.which("node"), "needs node")
class FailureWords(unittest.TestCase):
    def test_original_words_replace_old_translation_once_and_stay_chinese(self):
        self.check_page(r"""
            document.documentElement.dataset={hub:"test",prompts:"as-said",shown:"zh"};
            document.addEventListener=globalThis.addEventListener=()=>{};
            globalThis.IntersectionObserver=class {};
            const saved=new Map([["test-english","en"]]);
            globalThis.localStorage={getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,String(v))};
            const p=await import("./prompts.js"),[button]=p.promptSwitch("host");
            const text={value:"\u4fdd\u7559 API",maxLength:200,addEventListener(){}}, swap={};
            const field=p.tongue({text,swap,about:"host",post:()=>assert.fail("unexpected translation")});
            assert.equal(p.state(),"off");
            assert.equal(field.wanted(text.value,true),false);
            assert.equal(field.wanted(text.value,false),false);
            await field.ready();
            assert.equal(field.words(),"\u4fdd\u7559 API");
            button.onclick();
            assert.equal(field.wanted(text.value,true),true);
            assert.equal((await import("./prompts.js?reload")).state(),"on");
            button.onclick();
            document.documentElement.dataset.prompts="en";
            assert.equal((await import("./prompts.js?another")).state(),"off");
        """)

    def test_prompt_switch_and_spoken_retry_keep_the_right_seat(self):
        self.check_page(r"""
            document.documentElement.dataset={hub:"test",prompts:"en"};
            document.addEventListener=globalThis.addEventListener=()=>{};
            globalThis.IntersectionObserver=class {};
            const saved=new Map();
            globalThis.localStorage={getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,String(v))};
            const p=await import("./prompts.js"),[button]=p.promptSwitch("host");
            const before=[button.title,button.textContent],line="\u7b49";
            button.onclick();
            assert.equal(p.state(),"off");
            assert.equal(p.off(line,"host"),true);
            assert.equal(p.off("Wait","host"),false);
            assert.equal(saved.get("test-english"),"as-said");
            assert.notEqual(button.title,before[0]);
            assert.notEqual(button.textContent,before[1]);
            button.onclick();
            assert.equal(saved.get("test-english"),"en");
            assert.deepEqual([button.title,button.textContent],before);
            const calls=[];
            let ticket="";
            const way={about:"map",ticket:()=>ticket,renew:async()=>{ticket+="t";},post:async(a,d)=>{
              calls.push([a,d.ticket,d.about,d.text,d.spoken]);
              return {ok:calls.length===2,status:409,json:async()=>({text:"Wait"})};
            }};
            assert.equal(await p.english(line,way,undefined,true),"Wait");
            assert.deepEqual(calls,["t","tt"].map(t=>["voice",t,"map",line,"yes"]));
            const field=p.tongue({text:{value:"",addEventListener(){}},swap:{},...way});
            assert.equal(field.wanted("one two three four",true),false);
            assert.equal(field.wanted("one two three four five",true),true);
            assert.equal(field.wanted("one two three four five",false),false);
        """)

    def test_project_keeps_chinese_on_both_pages(self):
        self.check_page(r"""
            document.documentElement.dataset={hub:"test",prompts:"en",shown:"zh",asIs:"work"};
            document.addEventListener=globalThis.addEventListener=()=>{};
            globalThis.IntersectionObserver=class {};
            const {targets}=await import("./targets.js");
            targets.push({id:"child",parent:"work"});
            const {tongue,promptSwitch}=await import("./prompts.js");
            const {toRead,alsoCalled}=await import("./shown.js");
            const {searchFor}=await import("./ui.js");
            const value="\u4fdd\u7559 API and old files";
            for(const about of ["work","child","other"]){
              const text={value,maxLength:1000,addEventListener(){}};
              const field=tongue({about,text,swap:{}});
              assert.equal(field.wanted(value,true),about==="other");
              if(about==="other")continue;
              assert.deepEqual(promptSwitch(about),[]);
              await field.ready();
              assert.equal(field.words(),value);
              assert.equal(field.said(),undefined);
              assert.equal(toRead(value,about),value);
              assert.equal(toRead(value,about,{kind:"gist"}),"");
              assert.equal(alsoCalled(value,about,"\u4fdd"),"");
              assert(searchFor("\u4fdd\u7559 api")([value]));
            }
        """)

    def test_voice_retry_does_not_guess_why_or_ask_for_more_after_stop(self):
        self.check_page("""
            const source=fs.readFileSync("dictation.js","utf8");
            const active={context:{},cancel:new AbortController(),pieces:0};
            const ticket=()=>1,pcm=async()=>"",STALLED=30000,PATIENCE=60;
            const notes=[],hint=text=>{if(notes.at(-1)!==text)notes.push(text);},setTimeout=done=>done();
            let waiting;
            const post=async()=>{
              if(waiting===null)throw new DOMException("","TimeoutError");
              return waiting--?new Response("{}",{status:503}):Response.json({text:"ok"});
            };
            const recognize=eval("("+source.slice(source.indexOf("async function recognize("),
                                                  source.indexOf("async function pump("))+")");
            for(const stopping of [true,false]){
              active.stopping=stopping;waiting=2;notes.length=0;
              assert.equal(await recognize(active,[]),"ok");
              assert.equal(notes.length,2);
              assert.equal((en?/keep talking/i:/\u7ee7\u7eed\u8bf4/).test(notes[0]),!stopping);
              assert.equal((en?/go on|continue|keep talking/i:/\u7ee7\u7eed\u8bf4/).test(notes[1]),!stopping);
              assert.match(notes[0],en?/trying again/i:/\u6b63\u5728\u91cd\u8bd5/);
            }
            active.lost=performance.now()-61000;
            waiting=null;
            await assert.rejects(recognize(active,[]),en?/check.*draft/i:/\u6838\u5bf9.*\u8349\u7a3f/);
        """)

    def check_page(self, code):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("lang", "uploads", "dictation", "prompts", "shown", "ui"):
                shutil.copy(STATIC/(name+".js"), root)
            (root/"targets.js").write_text("export const targets=[]")
            page_words(root)
            (root/"package.json").write_text('{"type":"module"}')
            for lang in ("en", "zh"):
                with self.subTest(lang=lang):
                    run = subprocess.run(["node", "--input-type=module", "-", lang], cwd=root, input="""
                        import assert from "node:assert/strict";
                        import fs from "node:fs";
                        const lang=process.argv[2],en=lang==="en";
                        globalThis.document={documentElement:{lang},
                          createElement:()=>({dataset:{},children:[],setAttribute(){},append(...c){this.children.push(...c)}})};
                        const {say,tr}=await import("./lang.js");
                    """+code, text=True, capture_output=True, timeout=15)
                    self.assertEqual(run.returncode, 0, run.stderr)

    def test_first_upload_checks_the_receipt_even_without_a_progress_event(self):
        self.check_page("""
            const {sender}=await import("./uploads.js");
            const good={id:"0123456789abcdef",name:"notes.pdf",size:12};
            const file={name:good.name,size:good.size},sizes=[];
            const send=sender("demo",()=>1),signal=new AbortController().signal;
            let reply,cut=false;
            globalThis.XMLHttpRequest=class{
              upload={};open(){}setRequestHeader(){}
              send(body){
                sizes.push(body.size);
                if(cut){cut=false;this.onerror();}
                else{this.status=200;this.responseText=JSON.stringify(reply);this.onload();}
                this.onloadend();
              }
            };
            for(reply of [{...good,size:11},{...good,size:null},{...good,id:"bad"},{...good,name:""}])
              await assert.rejects(send(file,signal,()=>{}),{status:200});
            assert.deepEqual(sizes,[12,12,12,12]);
            sizes.length=0;
            // The file arrived but neither progress nor a reply reached the phone.
            globalThis.setTimeout=fn=>queueMicrotask(fn);
            cut=true;reply=good;
            assert.deepEqual(await send(file,signal,()=>{}),good);
            assert.deepEqual(sizes,[12,0]);
        """)

    def test_upload_with_no_receipt_can_be_retried_in_place(self):
        self.check_page("""
            const {uploads,sender}=await import("./uploads.js");
            const sent=[];
            let reply={};
            globalThis.XMLHttpRequest=class{
              upload={};headers={};open(){}setRequestHeader(k,v){this.headers[k]=v;}
              send(body){
                sent.push([body.size,this.headers["X-Upload"],this.headers["X-Check"]]);
                this.status=200;this.responseText=JSON.stringify(reply);this.onload();this.onloadend();
              }
            };
            const live={children:[],append(node){this.children.push(node);node.remove=()=>this.children.pop();}};
            const list=uploads(sender("demo",()=>1),()=>{},live);
            list.add([{name:"a.pdf",size:12}]);
            await new Promise(setImmediate);
            const row=list.rows(false)[0].children;
            assert.equal(list.ready(),false);
            list.rows(false);
            assert.deepEqual(live.children.map(n=>n.textContent),["a.pdf "+row[1].textContent]);
            assert.match(row[1].textContent,en?/unconfirmed.*Check the attachment list.*Retry.*remove/i:/\u672a\u786e\u8ba4.*\u6838\u5bf9\u9644\u4ef6.*\u91cd\u8bd5.*\u79fb\u9664/);
            // Retry checks the same pick without sending the file again. A wrong size cannot confirm it.
            reply={id:"0123456789abcdef",name:"a.pdf",size:11};row[3].onclick();await new Promise(setImmediate);
            assert.equal(list.ready(),false);
            reply.size=12;list.rows(false)[0].children[3].onclick();await new Promise(setImmediate);
            const key=sent[0][1];
            assert.ok(key);
            assert.deepEqual(sent,[[12,key,undefined],[0,key,"1"],[0,key,"1"]]);
            assert.equal(list.ready(),true);
            assert.equal(list.rows(false)[0].dataset.failed,undefined);
            assert.equal(live.children.length,0);
        """)


if __name__ == "__main__":
    unittest.main()
