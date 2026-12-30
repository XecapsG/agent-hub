"""Check the columns SQLite uses and the fields the page reads against a real temporary Hub."""
import ast
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from empty_db import fresh_store
from hub.store import PRIORITIES, REQUEST_STATES, STATUSES
from hub import asks, briefs, cloud, devices, health, load, resources, server, targets, usage

NOW = 1800000000


class DataTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"test.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.root))
        self.enterContext(patch.object(usage, "BALANCE", self.root/"missing.json"))
        self.cfg = dict(project_root=str(self.root), projects={}, exclude=[])

    def api(self, path, body=None):
        data = server.api(self.store, self.cfg, "owner", "GET" if body is None else "POST", "/api/"+path, body or {})
        return json.loads(json.dumps(data))

    def fields(self, data, *modules):
        for module in modules:
            source = (server.STATIC/module).read_text()
            keys = set(re.findall(r"\bdata\??\.([a-zA-Z_]\w*)", source))
            self.assertTrue(keys, module)
            self.assertFalse(keys-data.keys(), (module, keys-data.keys()))

    def test_rule_and_request_retries_after_a_lost_reply(self):
        from hub import rules
        from hub.store import Problem, REQUEST_FIELDS, Store
        for path, fields, field in (("rules", dict.fromkeys(rules.FIELDS, "Review"), "title"),
                                    ("requests", dict.fromkeys(REQUEST_FIELDS, "Review"), "purpose")):
            with self.subTest(path=path):
                if path == "rules":
                    fields["status"] = "On trial"
                data = dict(fields, key="first")
                first = self.api(path, data)
                self.store = Store(self.store.path)
                self.assertEqual(self.api(path, data), first)
                with self.assertRaises(Problem) as conflict:
                    self.api(path, {**data, field: "Other"})
                self.assertEqual(conflict.exception.status, 409)
                self.assertNotEqual(self.api(path, dict(data, key="next")), first)

    def test_partial_surrogate_is_rejected_before_storage(self):
        from hub.store import Problem, string
        with self.assertRaises(Problem):
            string("\ud800", 10)

    def test_old_request_page_cannot_reopen_a_closed_request(self):
        from hub.store import Problem, REQUEST_FIELDS
        item = self.api("requests", dict.fromkeys(REQUEST_FIELDS, "Review"))
        def change(status):
            server.api(self.store, self.cfg, "owner", "PATCH", f"/api/requests/{item['id']}",
                       {"status": status, "seen": REQUEST_STATES[0]})

        change(REQUEST_STATES[2])
        before = self.store.requests()
        with self.assertRaises(Problem) as conflict:
            change(REQUEST_STATES[1])
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(self.store.requests(), before)
        item["id"] += 1
        with self.assertRaises(Problem) as missing:
            change(REQUEST_STATES[1])
        self.assertEqual(missing.exception.status, 404)

    def test_page_choices_survive_a_save_and_reload(self):
        def choices(source, name):
            values = re.search(name+r"\s*=\s*\[([^\]]+)\]", source)[1]
            return re.findall(r'[`"]([^`"]+)[`"]', values)

        ui = (server.STATIC/"ui.js").read_text()
        views = (server.STATIC/"views.js").read_text()
        for key, name, allowed in (("status", "statuses", STATUSES), ("priority", "priorities", PRIORITIES)):
            options = choices(ui, name)
            self.assertEqual(options, list(allowed))
            for value in options:
                plan = self.api("plans", dict(key=key+value, fields={"title": "Review", key: value}))
                self.assertEqual(self.api(f"plans/{plan['id']}")["history"][0]["after"][key], value)
        form = re.search(r"const fields=\{([^}]+)\}", views)[1]
        fields = {key: key for key in re.findall(r"(\w+):", form)}
        item = self.api("requests", fields)
        states = choices(views, "requestStates")
        self.assertEqual(states, list(REQUEST_STATES))
        for state in states:
            server.api(self.store, self.cfg, "owner", "PATCH", f"/api/requests/{item['id']}", {"status": state})
            row, = self.store.requests()
            self.assertEqual(row["status"], state)
            self.assertEqual({k: row[k] for k in fields}, fields)

    def test_brief_sections_keep_their_values_in_the_page_and_history(self):
        sections = {key: [key] for key in briefs.LISTS}
        sections["decided"] = ["2026-01-02 Keep the copies"]
        number = briefs.write(self.store, "cli", "host", dict(sections, goal="Review"))["id"]
        briefs.write(self.store, "cli", "host", {"goal": "Next"})
        data = self.api("brief/host")
        self.assertEqual(data["space"], "host")
        old = self.api(f"brief/host/{number}")
        sections["decided"] = [{"date": "2026-01-02", "text": "Keep the copies"}]
        for key, expected in sections.items():
            self.assertEqual(old[key], expected)
            self.assertEqual(data["brief"][key], expected)

    def test_usage_form_reads_the_configured_project(self):
        with patch.dict(usage.PAID, payer="Lab", hide=[]), patch("hub.usage.time.time", return_value=NOW):
            usage.BALANCE.write_text(json.dumps(dict(at=NOW, currency="USD", total=12)))
            usage.save_sample(self.store, {}, {}, ["Art", "Lab"], NOW)
            data = self.api("usage")
            self.fields(data, "usage.js", "usage-sums.js")
            self.assertEqual(data["payer"], "Lab")
            self.assertEqual(self.api("brief/host")["quota"]["deepseek"]["balance"], data["balance"])

    def test_every_project_offered_for_entry_can_be_saved(self):
        with self.assertRaises(ValueError):
            targets.built_in(dict(id="lab", folder="lab", title="Lab", links=[{"label": "Lab", "url": "https://example.com"}]*7))
        usage.save_sample(self.store, {"codex": {"rows": [usage.Counter("one", "Former", 20)]}}, {}, ["Lab", usage.UNKNOWN], NOW)
        data = self.api("usage")
        self.assertIn("Lab", data["projects"])
        self.assertEqual(data["sources"]["codex"]["totals"]["Former"], 20)
        for name in data["projects"]:
            self.api("usage", dict(provider="gemini", project=name, total=5, previous=None))

    def test_typed_increase_belongs_to_the_time_of_entry(self):
        usage.save_sample(self.store, {}, {}, ["Lab"], NOW-600)
        with patch("hub.usage.time.time", return_value=NOW-60):
            self.api("usage", dict(provider="gemini", project="Lab", total=5, previous=None))
        with patch("hub.usage.time.time", return_value=NOW+10):
            self.api("usage", dict(provider="gemini", project="Lab", total=15, previous=5))
            data = self.api("usage")
        for unit in ("minutes", "hours"):
            self.assertEqual(data[unit]["gemini"]["Lab"][0][:2], [NOW, 10])

    def test_decisions_load_and_session_fields(self):
        asks.add(self.store, self.cfg, "cli", "host", "Which day?")
        self.fields(self.api("asks"), "asks.js")
        proc = self.root/"proc"
        proc.mkdir()
        reader = resources.Reader(proc=proc, run=lambda args: "", line=self.root/"queue", groups=self.root/"groups")
        with patch("hub.helpers.folder", return_value=None):
            load.Watch(self.store, self.cfg, reader, self.root, lambda: []).look(NOW)
        self.fields(self.api("load"), "load.js")
        with patch.object(cloud, "installed", return_value=True), patch.object(cloud, "status", return_value={"late": True}):
            (self.root/"second-copy.json").write_text("{}")
            self.fields(health.route(self.store, []), "health.js")

    def test_failed_first_install_rolls_back_the_schema(self):
        from hub import store
        path = self.root/"new.db"
        with patch("hub.rules.seed", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                store.Store(path)
        with store.sqlite3.connect(path) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone())
        db.close()
        store.Store(path)
        with store.sqlite3.connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            store.Store(path)
        db.close()

    def test_literal_sql_prepares_after_startup(self):
        devices.prepare(self.store)
        root = server.STATIC.parents[1]
        with self.store.db() as db:
            for folder in ("hub", "controller"):
                for path in (root/folder).rglob("*.py"):
                    for call in ast.walk(ast.parse(path.read_text())):
                        if not isinstance(call, ast.Call) or getattr(call.func, "attr", "") not in ("execute", "executemany"):
                            continue
                        sql = call.args[0]
                        # The owner's Tasks limits make staff_jobs. hub/usage.py looks first whether it is there.
                        if isinstance(sql, ast.Constant) and isinstance(sql.value, str) and "staff_jobs" not in sql.value:
                            with self.subTest(file=path.name, line=call.lineno):
                                names = set(re.findall(r":(\w+)", sql.value))
                                params = dict.fromkeys(names) if names else [None]*sql.value.count("?")
                                db.execute("EXPLAIN "+sql.value, params)
