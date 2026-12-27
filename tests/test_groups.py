"""Public GitHub data, without a network or a real workspace."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hub import groups, plugins
from hub.store import Store

REPO = "sample/kit"
ISSUE = dict(number=2, title="<b>Fix</b>", assignees=[dict(login="Sam")], body="never keep",
             updated_at="2026-01-01T00:00:00Z", html_url="https://example.com")
PULL = dict(ISSUE, number=3, assignees=[], requested_reviewers=[dict(login="sam")],
            user=dict(login="Pat"), head=dict(sha="a"*40), draft=False)


class GroupTests(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.store = Store(Path(room.name)/"data/hub.sqlite3")
        self.enterContext(patch.dict(groups.ROWS, {"host": {"github": REPO, "github_user": "Sam"}}, clear=True))
        self.fetch = self.enterContext(patch.object(groups, "fetch"))
        self.fetch.side_effect = [(200, '"i"', [ISSUE, dict(PULL, pull_request={})]), (200, '"p"', [PULL]),
                                 (200, '"c"', dict(total_count=1, check_runs=[dict(status="completed", conclusion="failure")]))]

    def switch(self, on=True):
        plugins.save(self.store, "owner", dict(id="group", parts=dict(read=on)), cli=True)

    def test_group_is_cli_only(self):
        from hub.store import Problem
        with self.assertRaises(Problem):
            plugins.save(self.store, "owner", dict(id="group", parts=dict(read=True)))
        self.assertFalse(plugins.group(self.store))

    def test_off_and_restart(self):
        groups.collect(self.store)
        self.fetch.assert_not_called()
        self.assertIsNone(groups.view(self.store, "host"))
        self.switch()
        groups.collect(self.store)
        again = Store(self.store.path)
        groups.collect(again)
        self.assertEqual(self.fetch.call_count, 3)
        self.assertIn("If-None-Match", groups.headers('"i"'))
        data = groups.view(again, "host")
        issue, pull = data["rows"]
        self.assertEqual(issue["names"], ["Sam"])
        self.assertTrue(issue["mine"] and pull["mine"])
        self.assertEqual(pull["checks"], "failed")
        self.assertEqual(pull["url"], "https://github.com/sample/kit/pull/3")
        self.assertNotRegex(json.dumps(again.cache("group/"+REPO)[1]), "never keep|example.com")
        self.switch(False)
        self.assertIsNone(groups.view(again, "host"))

    def test_revalidate_then_hide_private_even_with_old_cache(self):
        self.switch()
        with patch.object(groups.time, "time", return_value=1000) as clock:
            groups.collect(self.store)
            self.fetch.side_effect = [(304, "", None)]*3 + [(404, "", None)]
            clock.return_value += 599
            groups.collect(self.store)
            self.assertEqual(self.fetch.call_count, 3)
            clock.return_value += 1
            groups.collect(self.store)
            self.assertEqual([call.args[1] for call in self.fetch.call_args_list[3:]], ['"i"', '"p"', '"c"'])
            self.assertEqual(groups.view(self.store, "host")["at"], 1600)
            clock.return_value += 600
            groups.collect(self.store)
            self.assertEqual(groups.view(self.store, "host"), {"error": "private"})

    def test_bounds_and_untrusted_input(self):
        for bad in ("../..", "org/.", "org/../other", "org/x?next", "https://example.com/repo", "org/x\n"):
            self.assertIsNone(groups.repository({"github": bad}))
        rows = groups.items([dict(ISSUE, title="s"*200, assignees=ISSUE["assignees"]*20)]*100)
        self.assertEqual((len(rows), len(rows[0]["title"]), len(rows[0]["names"])), (12, 140, 10))
        self.assertEqual(groups.checks(dict(total_count=101, check_runs=[])), "unknown")
        self.assertEqual(groups.checks(dict(total_count=0, check_runs=[])), "none")
        for state, result in (("completed", "passed"), ("queued", "pending")):
            self.assertEqual(groups.checks(dict(total_count=1, check_runs=[dict(status=state, conclusion="success")])), result)

    def test_missing_check_run_does_not_hide_the_board(self):
        self.switch()
        self.fetch.side_effect = [(200, "", [ISSUE]), (200, "", [PULL]), (404, "", None)]
        groups.collect(self.store)
        self.assertEqual(groups.view(self.store, "host")["rows"][1]["checks"], "unknown")

    def test_errors_do_not_retry_or_show_bodies(self):
        self.switch()
        self.fetch.side_effect = TimeoutError("never keep")
        groups.collect(self.store)
        groups.collect(self.store)
        self.fetch.assert_called_once()
        self.assertEqual(groups.view(self.store, "host"), {"error": "offline"})

    def test_four_projects_share_the_anonymous_hour(self):
        self.switch()
        pulls = [dict(PULL, number=i+1, head=dict(sha=str(i)*40)) for i in range(4)]
        self.fetch.side_effect = lambda path, tag: (200, "", pulls if "/pulls?" in path else
                                                   [] if "/issues?" in path else dict(total_count=0, check_runs=[]))
        with patch.dict(groups.ROWS, {str(i): {"github": f"sample/kit{i}"} for i in range(4)}, clear=True), \
                patch.object(groups.time, "time") as clock:
            for minute in range(0, 60, 10):
                clock.return_value = 1000+60*minute
                groups.collect(self.store)
        self.assertEqual(self.fetch.call_count, 48)

    def test_sidebar_is_separate_from_tasks_even_on_same_stamp(self):
        from hub.ultra import index
        with patch("hub.ultra.tasks.linked", return_value=({"tasks": []}, [], [])), \
                patch("hub.ultra.tasks.roster", return_value={}), patch("hub.ultra.pictures.summary", return_value=None):
            before = index(self.store, {}, "owner", "host")
            self.assertNotIn("group", before)
            self.switch()
            groups.collect(self.store)
            after = index(self.store, {}, "owner", "host", have=before["stamp"])
            self.assertTrue(after["same"])
            self.assertEqual((after["rows"], len(after["group"]["rows"])), ([], 2))
            self.assertEqual(self.fetch.call_count, 3)


class TransportTests(unittest.TestCase):
    def test_fixed_destination_conditional_get_and_read_limit(self):
        with patch("http.client.HTTPSConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.getheader.return_value = '"new"'
            response.read.return_value = b'[]'
            path = "sample/kit/issues"
            self.assertEqual(groups.fetch(path, '"old"'), (200, '"new"', []))
            connect.assert_called_once_with("api.github.com", timeout=8)
            conn.request.assert_called_once_with("GET", "/repos/"+path, headers=groups.headers('"old"'))
            response.read.assert_called_once_with(groups.LIMIT+1)
            response.read.return_value = b" "*(groups.LIMIT+1)
            with self.assertRaises(ValueError):
                groups.fetch(path, "")
            response.status = 302
            self.assertEqual(groups.fetch(path, ""), (302, "", None))
            self.assertEqual(conn.request.call_count, 3)
            self.assertEqual(conn.close.call_count, 3)
