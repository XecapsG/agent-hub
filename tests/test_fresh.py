"""A fresh installation: the program without private/, with config/example.json as its settings and one ordinary project."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from hub.server import STATIC
import ground

ROOT = Path(__file__).resolve().parents[1]
# Serves the real handler on a free port, without the collectors that would look at this computer.
ASK = r'''
import http.client, json, sys, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path
from hub import server
from hub.config import load_config
from hub.extras import extra
from hub.store import Store
from hub.targets import TARGETS
from controller import desk, door, seat, terminal, workspaces
from hub import devices
from hub.names import HOST, ORIGIN
root = Path.cwd()
cfg, store = load_config(root), Store(root/"data/hub.sqlite3")
TARGETS.attach(store, Path.home())
devices.prepare(store)
entrance = door.Door(store, ORIGIN)
web = ThreadingHTTPServer(("127.0.0.1", 0), type("Entrance", (door.DeviceHandler,), {"door": entrance}))
web.store, web.cfg = store, cfg
threading.Thread(target=web.serve_forever, daemon=True).start()
key = devices.redeem(store, devices.make_code(store), "")
def get(path, host=HOST, key=key):
    link = http.client.HTTPConnection(*web.server_address)
    link.request("GET", path, headers={"Host": host, "Cookie": entrance.cookie+"="+key})
    answer = link.getresponse()
    return [answer.status, answer.read().decode("utf-8", "replace")]
paths = ["/ultra", "/targets.js", "/app.webmanifest", *("/api/"+p for p in (
    "ultra/host/dashboard", "ultra/host/index", "ultra/first/index", "ultra/first/A/messages", "collaboration/first/A", "overview", "overview/first", "brief/first",
    "brief/first/export", "alignment/first", "reports", "asks", "rules", "usage", "contexts", "load", "git", "files", "mcp", "pet", "look", "collaboration", "health/sessions"))]
out = {"pages": {p: get(p) for p in paths}, "assets": {p: get(p)[0] for p in server.ASSETS},
       "none": [get(p)[0] for p in ("/ultra-studio.js", "/api/ultra/first/tools/report", "/api/ultra/other/index")],
       "hosts": [get("/api/look", h)[0] for h in ("127.0.0.1:8190", "localhost:8190", "evil.example")], "stranger": get("/api/look", key="x")[0],
       "role": desk.role("first"), "host": desk.role("host"), "unit": workspaces.unit("first"), "lock": str(seat.lock("first")),
       "title": terminal.title("host"), "private": sorted(m for m in sys.modules if m.split(".")[0] == "private")}
print(json.dumps(out))
'''


@unittest.skipIf((ROOT/"tools/public_copy.py").exists(), "check the finished public tree")
class Package(unittest.TestCase):
    def test_readme_links(self):
        for name in ("README.md", "README.zh.md"):
            text = (ROOT/name).read_text()
            for link in re.findall(r'(?:\]\(|src="|href=")([^)"#]+)', text):
                if ":" not in link:
                    self.assertTrue((ROOT/link).is_file(), link)

    def test_no_voice_controls_without_recognition(self):
        self.assertIn("#mic,.dc-mic,.project-mic {display:none!important}", (STATIC/"ultra.css").read_text())
        for page in ("chat", "asks", "plugins", "usage", "ultra"):
            text = (STATIC/(page+".js")).read_text().lower()
            for promise in ("type or speak", "write or say", "typing or speaking", "say or type", "speech becomes text", "speech to text"):
                self.assertNotIn(promise, text, page)

    def test_page_files(self):
        from controller.door import OPEN, MARK
        from hub.server import ASSETS
        routes = {**OPEN, **ASSETS}
        self.assertEqual([path for path in routes if path.startswith("/own-")], [])  # Optional modules.
        for path, (name, _) in routes.items():
            self.assertTrue((STATIC/name).is_file(), name)
            if name.endswith(".js"):
                for module in re.findall(r"""(?:from\s*|import\s*\(?\s*)["']\./([\w-]+\.js)""", (STATIC/name).read_text()):
                    if not module.startswith("own-") and module not in ("ultra-studio.js", "targets.js"):  # Optional modules, and one that the server makes.
                        self.assertIn("/"+module, OPEN if path in OPEN else routes, name)
        for name in ("ultra.html", "login.html", "403.html"):
            html = (STATIC/name).read_text() + (MARK.decode() if name == "ultra.html" else "")
            for link in re.findall(r'(?:src|href)="(/[^"]+)"', html):
                self.assertIn(link, routes if name == "ultra.html" else OPEN)
        manifest = json.loads((STATIC/"app.webmanifest").read_text())
        self.assertIn(manifest["start_url"], ASSETS)
        for icon in manifest["icons"]:
            self.assertIn(icon["src"], OPEN)
        self.assertEqual(manifest["lang"], re.search(r'<html lang="([^"]+)"', (STATIC/"ultra.html").read_text())[1])

    @unittest.skipUnless((ROOT/"bin/hub.cmd").exists(), "Windows branch only")
    def test_windows_jobs_cover_the_public_tests(self):
        from annotate import GROUPS
        workflow = (ROOT/".github/workflows/windows.yml").read_text()
        matrix = re.search(r"tests:\s*\[([^]]+)\]", workflow)[1]
        jobs = [name for group in matrix.replace(",", " ").split() for name in GROUPS.get(group, [group])]
        # annotate.py explicitly omits the private Android suite.
        files = [path.stem[5:] for path in (ROOT/"tests").glob("test_*.py")]
        self.assertCountEqual([name for name in jobs if name != "android"], files)

    def test_gallery(self):
        index = json.loads((STATIC/"img/bg/index.json").read_text())
        pictures = {p["id"] for p in index["pictures"]}
        self.assertLessEqual(set(index["defaults"].values()), pictures)
        for name in pictures:
            for shape in ("p", "l"):
                for size in ("", "-small"):
                    path = STATIC/f"img/bg/{name}-{shape}{size}.webp"
                    self.assertTrue(path.is_file(), path.name)
        for model, numbers in index["faces"].items():
            for number in numbers:
                path = STATIC/f"img/face_{model}_{number}.webp"
                self.assertTrue(path.is_file(), path.name)


class PublicGuides(unittest.TestCase):
    public = ROOT/"docs/public" if (ROOT/"docs/public").is_dir() else ROOT

    def pair(self, name):
        return [(self.public/(name+suffix)).read_text() for suffix in (".md", ".zh.md")]

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_public_language_module_parses(self):
        folder = ROOT/"tools/public/files/hub/static" if self.public != ROOT else STATIC
        check = subprocess.run(["node", "--input-type=module", "--check"], input=(folder/"lang.js").read_bytes(),
                               capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr.decode())

    def test_first_screen_and_demo(self):
        english, chinese = self.pair("README")
        for text in (english, chinese):
            intro = text.split("![", 1)[0]
            for word in ("Linux", "Git", "Python 3.12", "Claude Code", "data/"):
                self.assertIn(word, intro)
            self.assertIn("localhost", text.split("--export")[1].split("##")[0])
        self.assertIn("microphone", english.split("##")[0])
        self.assertIn("file uploads", english.split("--export")[1].split("##")[0])
        demo = english.split("--port 8191")[1].split("--export")[0]
        for limit in ("wallpaper uploads", "translation", "device sign-in"):
            self.assertIn(limit, demo)

    def test_restore_controls_in_both_guides_and_change_lists(self):
        table = STATIC/("english.js" if self.public != ROOT else "chinese.js")
        pairs = re.findall(r'^"([^"]+)":"([^"]+)"', table.read_text(), re.M)
        translations = {b: a for a, b in pairs} if self.public != ROOT else dict(pairs)
        for name in ("README", "CHANGELOG"):
            english, chinese = self.pair(name)
            for label in ("Take back", "Remove from the left", "Put back", "Restore picture"):
                self.assertIn(label, english)
                self.assertIn(translations[label], chinese)
            for text in (english, chinese):
                self.assertIn("(docs/session-bridge.md)", text)
        language = ROOT/("tools/public/files/docs/language.md" if self.public != ROOT else "docs/language.md")
        self.assertIn("Settings → Language → More", language.read_text())

    def test_codex_access(self):
        for text in self.pair("README"):
            for option in ("bin/codex-window", "--workspace-only", "--folder"):
                self.assertIn(option, text.split("config/stand-in.json")[0])
            self.assertIn('`"full"`', text.split("config/stand-in.json")[1].split("\n\n")[0])
            self.assertIn("`ops/closed-paths.txt`", text)

    def test_offline_retries(self):
        limit = re.search(r"const TRIES=(\d+)", (STATIC/"chat.js").read_text())[1]
        for text in self.pair("README"):
            phone = text.split("#a-computer-is-lost")[1].split("<p align")[0]
            self.assertIn(limit, phone)

    def test_balance_and_language(self):
        for text in self.pair("README"):
            self.assertIn("DeepSeek", text.split("stand-in.webp")[1].split("![")[0])
            self.assertIn("bin/hub plugin language off", text)
            self.assertIn("Simplified Chinese", text)

    def test_manual_settings(self):
        guide = (ROOT/"docs/setup.md").read_text()
        self.assertNotIn("The Android app needs", guide)
        self.assertNotIn("holds two templates", guide)
        self.assertIn("SLUG-hub/deepseek.key", guide)
        guide = ROOT/"tools/public/files/docs/language.md" if self.public != ROOT else ROOT/"docs/language.md"
        self.assertNotIn("say or type", guide.read_text())
        self.assertIn("unittest discover -s tests -p test_chinese.py -k has_its_chinese", guide.read_text())

    def test_translation_spending(self):
        guide = ROOT/"tools/public/files/docs/language.md" if self.public != ROOT else ROOT/"docs/language.md"
        english, chinese = self.pair("README")
        for text in (english, guide.read_text()):
            self.assertIn("$3", text)
            self.assertIn("already", text.split("$3", 1)[1][:180])
        self.assertIn("$3", chinese)

    def test_export_destination(self):
        for text in self.pair("README"):
            self.assertIn("index.html", text.split("--export")[1][:200])
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "demo", "--help"], cwd=ROOT,
                                capture_output=True, text=True, check=True)
        self.assertIn("new or empty folder", " ".join(result.stdout.split()))

    def test_backup_scope(self):
        for text in self.pair("README"):
            storage = text.split("`data/hub.sqlite3`")[1].split("agents/board.json")[0]
            for path in ("`data/`", "`data/backups`", "`config/hub.json`"):
                self.assertIn(path, storage)

    def test_recovery_settings(self):
        for text in self.pair("README"):
            after = text.split("<!-- disk restore -->")[1].split("```")[-1]
            self.assertIn("`address`", after)
            self.assertIn('"copy_folder": false', after)

    def test_copy_lifetime(self):
        for text in self.pair("README"):
            instructions = text.split("11:30")[1].split("20 GB")[0]
            self.assertRegex(instructions, r"14\D+8\D+12")
            self.assertIn("ionice", text.split("11:30")[0])

    def test_remove_copy_timer(self):
        text = (ROOT/"docs/setup.md").read_text()
        for unit in (ROOT/"config/units").glob("copy.*"):
            name = "agents-"+unit.name
            self.assertIn(name, text.split("**Update.**")[0])
            self.assertIn(name, text.split("**Remove from use.**")[1])
        self.assertIn("disable --now agents-copy.timer", text)
        self.assertIn("start agents-copy.timer", text)
        self.assertIn("[translation](language.md)", text)

    def test_helper_task_id(self):
        from controller import desk
        self.assertIn("end the description with the task ID", desk.ROLE)
        self.assertIn("Put the task ID", self.pair("CHANGELOG")[0])

    def test_device_instructions(self):
        from hub import qr
        text = (ROOT/"docs/security.md").read_text()
        self.assertIn(f"{max(n for n, _ in qr.ROOM.values())-2} bytes", text)
        self.assertIn("four seconds", text)
        self.assertIn("Settings → Access → Devices → Add a device", text)
        self.assertIn("Settings → Access → Devices → Remove", text)
        self.assertIn("Click again", text)
        for readme in self.pair("README"):
            self.assertIn("docs/security.md#a-computer-is-lost", readme)

    def test_grok_commands(self):
        from hub.providers import BY_ID
        for text in ((ROOT/"docs/providers.md").read_text(), self.pair("README")[1]):
            for program in BY_ID["grok"].programs:
                self.assertIn(program+" "+BY_ID["grok"].login, text)

    def test_session_guide(self):
        from controller import bridge
        text = (ROOT/"docs/session-bridge.md").read_text()
        self.assertEqual(bridge.link({"state":"offline", "sign":1}, bridge.SILENT+2)["link"], "offline")
        self.assertIn("stays offline", text)
        self.assertNotIn("with files, dictation", text)
        self.assertIn("100 characters", text)

    @unittest.skipUnless(Path("/bin/sh").exists(), "needs a Unix shell")
    def test_session_example_preserves_replies(self):
        script = (ROOT/"docs/session-bridge.md").read_text().split("```sh")[1].split("```")[0]
        self.assertIn("set -C", script)
        self.assertIn(".again == false", script)
        self.assertRegex(script, r'session say .*--key "answer-[$]id" [|][|] exit 1')
        subprocess.run(["/bin/sh", "-n"], input=script, text=True, check=True)

    def test_update_commands(self):
        for text in self.pair("CHANGELOG"):
            self.assertIn("git pull --ff-only", text)
            self.assertIn("docs/setup.md", text)


class FreshTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.hub, self.speaks = base/"home", base/"home/hub", "zh_CN.UTF-8"
        for name in ("hub", "controller"):
            shutil.copytree(ROOT/name, self.hub/name, ignore=shutil.ignore_patterns("__pycache__", "img"))
        try:
            (self.hub/"hub/static/img").symlink_to(STATIC/"img")
        except OSError:  # Windows lets only some accounts make a link.
            shutil.copytree(STATIC/"img", self.hub/"hub/static/img")
        (self.hub/"config").mkdir()
        self.settings = self.hub/"config/hub.json"
        shutil.copy(ROOT/"config/example.json", self.settings)
        board = self.home/"first-project/agents/board.json"
        board.parent.mkdir(parents=True)
        board.write_text(json.dumps({"tasks": [{"id": "A", "state": "active", "title": "The first card", "owner": "Codex", "updatedAt": 1.7e9}], "events": []}))

    def run_hub(self, *args):
        return subprocess.run([*ground.PYTHON, "-s", "-B", *args], cwd=self.hub, capture_output=True, text=True, timeout=60,
                              env=ground.surroundings(self.home, LANG=self.speaks))

    def test_session_help(self):
        for args, words in (((), "Offline stays offline"), (("say",), "100 characters")):
            result = self.run_hub("-m", "hub", "session", *args, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(words, " ".join(result.stdout.split()))

    def test_help_for_the_original_message_removed_chats_and_wallpapers(self):
        for args, words in ((("pass",), "Take back"), (("owner",), "Take back"),
                            (("session", "next"), "Exit code 4"), (("session", "open"), "Removed → Put back"),
                            (("wallpapers",), "Restore picture"), (("setup",), "Claude")):
            # bin/hub starts the setup wizard in a separate module.
            command = ("controller.setup",) if args == ("setup",) else ("hub", *args)
            result = self.run_hub("-m", *command, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(words, " ".join(result.stdout.split()))

    def test_todo_help_distinguishes_changes(self):
        for verb in ("add", "note", "start"):
            result = self.run_hub("-m", "hub", "todo", verb, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
            text = " ".join(result.stdout.split())
            self.assertEqual("0 for a task" in text, verb == "add")
            self.assertEqual("keep the current worker" in text, verb != "add")

    def test_everything_starts_and_works_with_an_ordinary_workspace(self):
        done = self.run_hub("-c", ASK)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual({p: code for p, (code, _) in out["pages"].items() if code != 200}, {})
        self.assertEqual({p: code for p, code in out["assets"].items() if code not in (200, 302)}, {})
        self.assertEqual((out["none"], out["hosts"], out["stranger"], out["private"]), ([404, 404, 404], [200, 403, 403], 401, []))
        page = {p: text for p, (_, text) in out["pages"].items()}
        self.assertEqual([r["title"] for r in json.loads(page["/api/ultra/first/index"])["rows"]], ["The first card"])
        self.assertIn('data-hub="agents"', page["/ultra"])
        self.assertNotRegex(page["/ultra"]+page["/app.webmanifest"], "%[A-Z]+%")
        self.assertIn("private Agent Hub workspace", " ".join(out["role"].split()))
        self.assertIn("`~/hub/bin/hub report first", out["role"])
        self.assertEqual((out["unit"], out["lock"], out["title"]), ("agents-seat@first.service", str(self.home/".local/run/agents-hub/seat-first.lock"), "Agent Hub · Opus 5.6 controller"))
        everything = " ".join([*page.values(), out["role"], out["host"]]).lower()
        self.assertNotIn("{", out["host"])


    def test_the_settings_must_name_an_owner_and_fit(self):
        good = json.loads(self.settings.read_text())
        self.settings.unlink()
        for change, words in ((None, "owners"), ({"owners": []}, "owners"), ({"slug": "../x"}, "slug"), ({"address": "http://x/y"}, "address"),
                              ({"sign_in": "none"}, '"sign_in": "device"'), ({"sign_in": None}, '"sign_in": "device"'), ({"workspaces": [{**good["workspaces"][0], "code": "special"}]}, "private/special.py")):
            if change is not None:
                self.settings.write_text(json.dumps({**good, **change}))
            done = self.run_hub("-m", "hub", "plan", "list")
            self.assertNotEqual(done.returncode, 0, change)
            self.assertIn(words, done.stderr.strip().splitlines()[-1])
        self.assertFalse((self.hub/"data").exists())
        self.settings.write_text(json.dumps(good))
        self.assertEqual(self.run_hub("-m", "hub", "plan", "list").stdout, "[]\n")

    def test_the_server_does_not_start_where_a_key_would_travel_in_the_open(self):
        good = json.loads(self.settings.read_text())
        for change, args, words in (({"address": "http://box.lan:8190"}, (), "Use https://NAME or http://127.0.0.1:PORT"), ({"address": ""}, (), "Use https://NAME or http://127.0.0.1:PORT"), ({"owners": ["a", "b"]}, (), "Put one name in owners"),
                                    ({}, ("--tcp", "127.0.0.1:9000"), "--tcp"), ({"address": "https://box.example.net"}, ("--tcp", "0.0.0.0:9000"), "127.0.0.1"),
                                    # Everybody on this computer could write the header that this way trusts.
                                    ({"address": "https://box.example.net", "sign_in": "tailscale"}, ("--tcp", "127.0.0.1:9000"), "UNIX"),
                                    ({"sign_in": None}, ("--tcp", "127.0.0.1:8190"), '"sign_in": "device"')):
            self.settings.write_text(json.dumps({**good, **change}))
            done = self.run_hub("-m", "hub", "serve", *args)
            self.assertEqual((done.returncode, len(done.stderr.splitlines())), (1, 1), done.stderr)
            self.assertIn(words, done.stderr)

    def test_the_terminal_gives_a_link_and_the_list(self):
        done = self.run_hub("-m", "hub", "login")
        self.assertRegex(done.stdout, "http://127.0.0.1:8190/login#[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}\n")
        self.assertEqual((done.returncode, done.stderr, self.run_hub("-m", "hub", "login", "--list").stdout), (0, "", "No device is signed in.\n"))
        # Any other terminal reads English, also why the Hub does not start.
        for self.speaks in ("en_US.UTF-8", "C.UTF-8"):
            self.assertIn("It works once, for 10 minutes", self.run_hub("-m", "hub", "login").stdout)
            self.assertEqual(self.run_hub("-m", "hub", "login", "--list").stdout, "No device is signed in.\n")
        self.settings.write_text("{}")
        self.assertIn("names no owners", self.run_hub("-m", "hub", "serve").stderr)


@unittest.skipUnless((ROOT/"tools/ready.py").is_file(), "host checks only")
class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def test_empty_suite(self):
        from tools import tests
        with patch.object(sys, "path", sys.path.copy()), patch.object(tests, "ROOT", self.root), patch.object(tests, "TIMES", self.root/"times"):
            self.assertTrue(tests.main([]))
        self.assertNotIn("OK", self.output.getvalue())

    def group(self, code, text):
        from tools import tests
        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, stderr=text)):
            return tests.group(1, ["sample"], Path(folder))[0]

    def test_fast_cases_do_not_leave_an_empty_group(self):
        from tools import tests
        times = self.root/"times"
        times.write_text('{"first":0,"second":0}')
        with patch.object(sys, "path", sys.path.copy()), patch.object(tests, "TIMES", times), \
                patch.object(tests, "group", return_value=([], [], "")) as run:
            self.assertFalse(tests.main(["first", "second"]))
        self.assertEqual(sorted(c.args[1] for c in run.call_args_list), [["first"], ["second"]])

    def test_slow_jobs_start_early_until_measured(self):
        from tools import tests
        case = "test_delivery_window.WindowSeat.test_a_seat_killed_at_any_step_loses_and_repeats_nothing"
        names = ["sample", case, "test_stand_in", "test_heavy"]
        with patch.object(sys, "path", sys.path.copy()), patch.object(tests, "TIMES", self.root/"times"), \
                patch.object(tests, "GROUPS", 1), patch.object(tests, "group", return_value=([], [], "")) as run:
            self.assertFalse(tests.main(names))
            self.assertEqual(run.call_args.args[1], [case, *names[2:], "sample"])
            tests.TIMES.write_text('{"sample":60}')
            self.assertFalse(tests.main(names))
            self.assertEqual(run.call_args.args[1], ["sample", case, *names[2:]])

        # Share a long file only when the selected files already fill the pool.
        with patch.object(sys, "path", sys.path.copy()), patch.object(tests, "TIMES", self.root/"batch"), \
                patch.object(tests, "group", return_value=([], [], "")) as run:
            self.assertFalse(tests.main(["test_stand_in", "sample"]))
            self.assertEqual(sorted(c.args[1] for c in run.call_args_list), [["sample"], ["test_stand_in"]])
            run.reset_mock()
            with patch.object(tests, "GROUPS", 2):
                self.assertFalse(tests.main(["test_stand_in", "sample"]))
            cases = tests.single(unittest.defaultTestLoader.loadTestsFromName("test_stand_in"))
            groups = [c.args[1] for c in run.call_args_list]
            self.assertEqual(len(groups), 2)
            self.assertTrue(all(len(group) > 1 for group in groups))
            self.assertCountEqual([name for group in groups for name in group], ["sample", *cases])

    def test_one_case_keeps_the_time_of_the_whole_file(self):
        from tools import tests
        times = self.root/"times"
        times.write_text('{"sample":20}')
        case = "sample.Check.test_one"
        with patch.object(sys, "path", sys.path.copy()), patch.object(tests, "TIMES", times), \
                patch.object(tests, "group", return_value=([], [(0.1, case)], "")):
            self.assertFalse(tests.main([case]))
            self.assertEqual(json.loads(times.read_text())["sample"], 20)
            self.assertFalse(tests.main(["sample"]))
            self.assertEqual(json.loads(times.read_text())["sample"], 0.1)

    def test_group_reports_skipped_checks(self):
        self.assertFalse(self.group(0, "Ran 3 tests in 0.001s\n\nOK (skipped=2)"))
        self.assertIn("2 skipped", self.output.getvalue())

    def test_invalid_group_results(self):
        for code, summary in ((0, "Ran 0 tests in 0.000s\n\nOK"),
                              (2, "Ran 1 test in 0.100s\n\nOK"),
                              (0, "stopped before summary")):
            with self.subTest(code=code, summary=summary):
                self.output.seek(0)
                self.output.truncate()
                self.assertTrue(self.group(code, summary))
                self.assertIn("FAILED", self.output.getvalue())

    def test_busy_copy_after_closed_descriptor(self):
        from tools import ready
        copy = self.root/"copy"
        folder = Mock()
        folder.iterdir.return_value = ["gone", "open"]
        with patch.object(Path, "glob", return_value=[folder]), patch.object(os, "readlink", side_effect=[FileNotFoundError(), str(copy)+"-wal"]):
            self.assertTrue(ready.held(copy))

    def test_failed_probe_after_summary(self):
        from tools import ready
        tree = self.root/"tree"
        tree.mkdir()
        done = subprocess.CompletedProcess([], 1, '{"wrong": []}', "private detail")
        with patch.object(Path, "home", return_value=self.root), patch.object(subprocess, "run", return_value=done):
            result = ready.box(tree, tree, self.root, "new")
        self.assertTrue(result["wrong"])
        self.assertNotIn("private detail", str(result))

    def test_copy_with_a_quoted_name(self):
        from tools import ready
        copy = self.root/"batch#2.sqlite"
        with closing(sqlite3.connect(copy)) as db:
            db.execute("CREATE TABLE sample(id)")
        self.assertEqual(ready.counts(copy), (True, {"sample": 0}))

    def test_detached_attachment_cannot_prove_an_upgrade(self):
        from tools import ready
        from hub.store import Store
        path = self.root/"copy"
        store = Store(path)
        with store.db() as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO seat_files VALUES(42,1,x'00')")
        self.assertFalse(ready.counts(path)[0])

    def test_empty_copy_cannot_prove_an_upgrade(self):
        from tools import ready
        copy = self.root/"empty.sqlite"
        copy.touch()
        self.assertFalse(ready.counts(copy)[0])

    def test_copy_with_a_detached_write_ahead_log(self):
        from tools import ready
        live = self.root/"live"
        (live/"data").mkdir(parents=True)
        (live/"data/hub.sqlite3").touch()
        copy = self.root/"copy"
        with closing(sqlite3.connect(self.root/"source")) as db:
            db.execute("CREATE TABLE plans(title)")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO plans VALUES('saved')")
            db.commit()
            shutil.copyfile(self.root/"source", copy)
            shutil.copyfile(self.root/"source-wal", self.root/"copy-wal")
        errors = io.StringIO()
        with patch.object(ready, "held", return_value=False), patch("sys.stderr", errors), self.assertRaises(SystemExit):
            ready.main([str(copy), "--live", str(live)])
        self.assertIn("copy has a journal", errors.getvalue())
        self.assertEqual(ready.counts(copy), (True, {"plans": 1}))

    def rehearsal(self, second=None, changed=False, added=False):
        from tools import ready
        live = self.root/"live"
        for folder in (live, self.root):
            (folder/"config").mkdir(parents=True)
            (folder/"config/hub.json").write_text('{"workspaces":[]}')
        (live/"data").mkdir()
        (live/"data/hub.sqlite3").touch()
        copy = self.root/"copy"
        copy.touch()
        reply = dict(wrong=[], answers=1, chats=1, spaces=["one"], address="example.com")
        counts = [(True, {"rows": n}) for n in (1, 1, 0 if changed else 1)]
        if added:
            counts[1][1]["new_table"] = 1
        with patch.object(ready, "ROOT", self.root), patch.object(ready, "held", return_value=False), \
                patch.object(ready, "counts", side_effect=counts), patch.object(ready, "box", side_effect=[reply, second or reply]):
            return ready.main([str(copy), "--live", str(live)])

    def test_rollback_lost_row(self):
        self.assertTrue(self.rehearsal(changed=True))
        self.assertIn("FAIL  ", self.output.getvalue())
        self.assertIn("NOT READY", self.output.getvalue())
        self.assertIn("rows: 1, now 0", self.output.getvalue())

    def test_rollback_drops_table_added_on_upgrade(self):
        self.assertTrue(self.rehearsal(added=True))
        self.assertIn("new_table: 1, now gone", self.output.getvalue())

    def test_clean_rollback(self):
        self.assertFalse(self.rehearsal())
        self.assertEqual(self.output.getvalue().splitlines()[-1], "READY")

    def test_empty_rollback(self):
        self.assertTrue(self.rehearsal(dict(wrong=[], address="example.com")))

    def test_a_public_guide_has_no_dead_link_and_is_not_the_private_draft(self):
        from tools import public_copy
        self.assertEqual(public_copy.PLACE["docs/groups.md"], "docs/public/groups.md")
        (self.root/"docs").mkdir(exist_ok=True)
        (self.root/"docs/setup.md").write_text("[here](setup.md#first), [web](https://example.com/x.md), [gone](groups.md)\n")
        issues = public_copy.check(self.root, re.compile("absent"), [], set())
        self.assertEqual([i for i in issues if i.startswith("docs/setup.md")], ["docs/setup.md: groups.md is not in the copy"])

    def test_public_search_examples_pass_the_language_check(self):
        from tools.public_copy import chinese
        name = "tests/test_pages.py"
        self.assertEqual(list(chinese(name, ROOT/"tools/public/files"/name)), [])

    def test_empty_public_suite(self):
        from tools import public_copy
        good, summary, _ = public_copy.run_tests(self.root)
        self.assertFalse(good)
        self.assertIn("FAILED", summary)

    def test_missing_public_files(self):
        from tools import public_copy
        with patch.object(public_copy, "TAKE", ["README.md"]):
            issues = public_copy.check(self.root, re.compile("absent"), [], {"hub/words.py"})
            self.assertEqual([issue.split(":")[0] for issue in issues], ["README.md", "hub/words.py"])

    def test_private_match_stays_out_of_log(self):
        from tools import public_copy
        issues = list(public_copy.look("sample.py", b"sample_person", re.compile("sample_person")))
        self.assertTrue(issues)
        self.assertNotIn("sample_person", str(issues))
        (self.root/"sample_person.py").touch()
        issues = public_copy.check(self.root, re.compile("sample_person"), [], set())
        self.assertTrue(issues)
        self.assertNotIn("sample_person", str(issues))

    def test_project_link_only_in_the_two_readmes(self):
        from tools import public_copy
        with patch.object(public_copy, "HOME", "https://example.com/sample_person/project"):
            def issues(name):
                return list(public_copy.look(name, public_copy.HOME.encode(), re.compile("sample_person")))
            self.assertEqual(issues("README.md")+issues("README.zh.md"), [])
            self.assertEqual(issues("sample.js"), ["sample.js:1: name"])

    def test_public_faces_keep_their_pixels(self):
        from tools.public_copy import FIGURES, figure
        from zlib import crc32
        # Original RGBA pixels, independent of the image encoder.
        self.assertEqual([crc32(figure(FIGURES["claude"], state=state, plain=state == "idle"))
                          for state in ("idle", "sleep", "error")], [2061821952, 2445280262, 663400106])

    def test_picture_notes(self):
        from tools import public_copy
        self.assertTrue(list(public_copy.look("sample.png", b"prefix iTXt note", re.compile("absent"))))

    def test_demo_keeps_each_value(self):
        from tools.english_source import Texts
        texts = Texts.__new__(Texts)
        texts.problems, texts.choose, texts.twice = [], {}, {}
        texts.table("demo/chinese.py", {"{0} {1}": "Only {1}"})
        self.assertIn("leaves out {0}", " ".join(texts.problems))


if __name__ == "__main__":
    unittest.main()
