"""hub/machine.py holds every difference between Linux and Windows. Here it is tried as Linux and, as far as that goes, as Windows."""
import ast
import base64
import contextlib
from datetime import datetime
import errno
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib import request
from zoneinfo import ZoneInfoNotFoundError

from hub import machine
import ground
import test_demo

ROOT = Path(__file__).resolve().parents[1]
# Python has these on one of the two systems only.
MODULES = {"fcntl", "pwd", "grp", "resource", "termios", "pty", "tty", "msvcrt", "winreg", "_winapi"}
# These run on one server only and are not in a public copy.
OWN = {f"world_{name}.py" for name in ("host", "runtime", "v2", "window")}
IMITATE = str(ROOT/"tests/like_windows.py")
IMITATION = [sys.executable, "-B", "-X", "utf8", IMITATE]
PERSON = {name: value for name, value in os.environ.items() if name != "HOME"} | {"USERPROFILE": str(Path.home())}  # What a terminal of Windows has.


class Groups(unittest.TestCase):
    @unittest.skipUnless((ROOT/".github/workflows/windows.yml").is_file(), "only where the run on GitHub is described")
    def test_every_public_test_file_runs_on_windows(self):
        import annotate
        jobs = re.search(r"\n +tests: \[(.*?)\]", (ROOT/".github/workflows/windows.yml").read_text(), re.S)[1]
        named = {word for job in jobs.split(",") for name in job.split() for word in annotate.GROUPS.get(name, [name])}
        if (ROOT/"tools/public_copy.py").is_file():
            from tools import public_copy
            files = {Path(name).stem for name in public_copy.TAKE if re.fullmatch(r"tests/test_\w+\.py", name)}
        else:
            files = {path.stem for path in (ROOT/"tests").glob("test_*.py")}
        self.assertEqual({name.removeprefix("test_") for name in files}-named, set())


class Boundary(unittest.TestCase):
    @unittest.skipIf(machine.WINDOWS, "Git Bash is exercised by the Windows service tests")
    def test_git_bash_dispatch_before_linux_probe(self):
        script = ROOT/"bin/hub"
        source = script.read_text()
        self.assertLess(source.index('exec "${COMSPEC:-cmd}"'), source.index("/proc/version"))
        with tempfile.TemporaryDirectory() as folder:
            cmd = Path(folder)/"cmd"
            cmd.write_text('#!/bin/sh\nprintf "%s\\n" "$@" "$HUB_WORDS"\n')
            cmd.chmod(0o700)
            words = ["todo", "add", "Fish & chips", "a\nb"]
            out = subprocess.check_output(["sh", script, *words], env={**os.environ, "OS": "Windows_NT", "COMSPEC": str(cmd)}, text=True)
            *args, encoded = out.splitlines()
            self.assertEqual(args, ["//d", "//c", r"bin\hub.cmd", "--words"])
            self.assertEqual(base64.b64decode(encoded), ("\0".join(words)+"\0").encode())

    def sources(self):
        for folder in ("hub", "controller", "demo"):
            for path in sorted((ROOT/folder).glob("*.py")):
                if path.name not in OWN and path != ROOT/"hub/machine.py":
                    yield path, ast.parse(path.read_text())

    def test_only_one_file_knows_the_system(self):
        found = []
        for path, tree in self.sources():
            for node in ast.walk(tree):
                names = [n.name for n in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                found += [f"{path.name}:{node.lineno}: {name}" for name in names if name.split(".")[0] in MODULES]
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and (node.value.id, node.attr) in {("os", "name"), ("sys", "platform")}:
                    found.append(f"{path.name}:{node.lineno}: asks which system this is")
        self.assertEqual(found, [])

    @unittest.skipIf(machine.WINDOWS, "this is the real one")
    def test_every_part_can_be_loaded_without_linux(self):
        modules = [f"{path.parent.name}.{path.stem}" for path, _ in self.sources() if path.stem not in ("__main__", "__init__", "speech_engine")
                   and not (path.parent.name == "demo" and path.stem == "export")]
        self.assertGreater(len(modules), 60)
        code = "import importlib, sys\nfor name in sys.argv[1:]: importlib.import_module(name)\nprint('all')"
        done = subprocess.run([*IMITATION, "-c", code, *modules], capture_output=True, text=True, cwd=ROOT, timeout=60, env=PERSON)
        self.assertEqual((done.stdout, done.stderr), ("all\n", ""))


class Caller(unittest.TestCase):
    def test_a_session_names_its_chat_where_no_process_proves_it(self):
        from empty_db import fresh_store
        from hub import caller, shifts
        store = fresh_store(Path(self.enterContext(tempfile.TemporaryDirectory()))/"hub.sqlite3")

        def chat(**given):
            kept = {name: value for name, value in os.environ.items() if not name.startswith("HUB_")}
            with patch.object(machine, "WINDOWS", True), patch.dict(os.environ, {**kept, **given}, clear=True), store.db() as db:
                return caller.chat(db)
        with store.db() as db:
            number = shifts.current(db, "host")["id"]
        self.assertEqual(chat(HUB_CALL="local", HUB_CHAT=f"{number}.host"), "host")
        self.assertEqual(chat(HUB_CALL="local", HUB_CHAT=""), "unknown")
        self.assertEqual(chat(HUB_CALL="local", HUB_CHAT="0.nobody"), "unknown")
        self.assertIsNone(chat())  # A person at the terminal.
        with store.db(True) as db:
            shifts.begin(db, "host", "claude", "test", "test")
        self.assertEqual(chat(HUB_CALL="local", HUB_CHAT=f"{number}.host"), caller.OFF)


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_a_lock_holds_until_the_file_is_closed(self):
        path = self.folder/"lock"
        first, second = (os.open(path, os.O_RDWR | os.O_CREAT | machine.OURS, 0o600) for _ in range(2))
        machine.hold(first)
        for shared in (False, True):
            with self.assertRaises(BlockingIOError):
                machine.hold(second, shared)
        os.close(first)
        machine.hold(second, True)
        os.close(second)

    def test_the_lock_of_a_program_that_was_ended_is_free(self):
        path = self.folder/"lock"
        code = "import os, sys, time\nfrom hub import machine\nfd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT | machine.OURS)\nmachine.hold(fd)\nprint('held', flush=True)\ntime.sleep(60)"
        child = subprocess.Popen([*ground.PYTHON, "-B", "-c", code, str(path)], cwd=ROOT, stdout=subprocess.PIPE, text=True, **machine.APART)
        self.addCleanup(child.stdout.close)
        self.assertEqual(child.stdout.readline(), "held\n")
        fd = os.open(path, os.O_RDWR | machine.OURS)
        self.addCleanup(os.close, fd)
        self.assertRaises(BlockingIOError, machine.hold, fd, True)
        machine.end_all(child)
        child.wait(10)
        end = time.monotonic()+10
        while True:  # Windows says that it may take a moment.
            try:
                machine.hold(fd)
                break
            except BlockingIOError:
                self.assertLess(time.monotonic(), end)
                time.sleep(.05)

    def test_a_file_is_replaced_although_somebody_reads_the_old_one(self):
        path, draft = self.folder/"a", self.folder/"b"
        path.write_text("old")
        draft.write_text("new")
        file = path.open()
        threading.Timer(.3, file.close).start()
        machine.replace(draft, path)
        self.assertEqual((path.read_text(), draft.exists()), ("new", False))
        file.close()

    def test_only_a_plain_file_below_the_folder_is_opened(self):
        (self.folder/"docs/inner").mkdir(parents=True)
        (self.folder/"docs/inner/letter.txt").write_text("x")
        (self.folder/"secret.txt").write_text("y")
        with os.fdopen(machine.beneath(self.folder, Path("docs/inner/letter.txt"))) as file:
            self.assertEqual(file.read(), "x")
        wrong = ["docs/none.txt", "docs/inner/letter.txt/x"]
        try:
            (self.folder/"docs/link.txt").symlink_to(self.folder/"secret.txt")
            (self.folder/"docs/way").symlink_to(self.folder/"docs/inner", target_is_directory=True)
            wrong += ["docs/link.txt", "docs/way/letter.txt"]
        except OSError as exc:  # Windows lets only some accounts make a link.
            self.assertEqual(exc.winerror, 1314)
        if machine.WINDOWS:
            # Other spellings of the same file, and a junction, which anybody can make.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.folder/"docs/join"), str(self.folder/"docs/inner")], check=True, capture_output=True)
            wrong += ["docs/join/letter.txt", "docs/inner/letter.txt.", "docs/inner/letter.txt ", "docs/inner/letter.txt::$DATA", "docs/../secret.txt", "docs/inner/NUL", "docs/inner/nul.txt", "docs/CON/letter.txt"]
        for name in wrong:
            with self.subTest(name), self.assertRaises(OSError):
                os.close(machine.beneath(self.folder, Path(name)))

    def test_moved_private_project_with_a_windows_device_path(self):
        from pathlib import PureWindowsPath
        from hub import targets
        home = PureWindowsPath("C:/srv")
        for dest in (r"\\?\C:\srv\Archive", r"\\?\UNC\server\share\Archive"):
            root = home if "UNC" not in dest else PureWindowsPath("//server/share")
            with (targets.TARGETS.attached(None, root), patch.object(machine, "WINDOWS", True),
                  patch.object(PureWindowsPath, "readlink", return_value=PureWindowsPath(dest), create=True)):
                self.assertTrue(targets.private("Archive", {"Diary"}))

    def test_session_junctions_are_left_out(self):
        from hub import claude_usage, load, projects
        base = self.folder/".claude/projects"
        project = base/"-srv-lab"
        project.mkdir(parents=True)
        (project/"sample.jsonl").touch()
        for link in (base.parent, base, project):
            with self.subTest(link=link.name), patch.object(machine, "WINDOWS", True), patch.object(Path, "is_junction", lambda path: path == link):
                self.assertEqual(claude_usage.files(self.folder), [])
                self.assertIsNone(load.written(self.folder, "/srv/lab", "sample"))
                rows = projects.claude_sessions([dict(name="lab", path="/srv/lab")], base)
                self.assertEqual(rows["lab"]["count"], 0 if link == project else None)

    def test_windows_refuses_a_linked_root(self):
        root = self.folder/"root"
        target = self.folder/"target"
        target.mkdir()
        (target/"file").write_bytes(b"fixture")
        ground.link(root, target)
        with patch.object(machine, "WINDOWS", True), self.assertRaises(OSError):
            os.close(machine.beneath(root, Path("file")))

    def test_names_that_mean_something_else_there(self):
        for name in ("NUL", "con", "Aux.txt", "COM1", "com1.tar.gz", "LPT\u00b2", "CONIN$", "nul .txt", "a.", "a ", "a:b", "a*", "a\nb"):
            self.assertTrue(machine.reserved(name), name)
        for name in ("null", "console.txt", "COM", "COM10", "a.nul", ".env", "a b.txt", "\u9879\u76ee.md"):
            self.assertFalse(machine.reserved(name), name)

    def test_windows_clock_keeps_events_within_one_millisecond_in_order(self):
        import ctypes
        samples = iter((100000001, 100000002))

        def tick(out):
            out._obj.value = next(samples)
        with (patch.object(machine, "WINDOWS", True), patch.object(machine, "ctypes", ctypes, create=True),
              patch.object(machine, "TICKS", lambda: 5000, create=True), patch.object(machine, "FINE", tick, create=True)):
            self.assertEqual((machine.up(), machine.up()), (10.0000001, 10.0000002))
            with patch.object(machine, "FINE", None):
                self.assertEqual(machine.up(), 5)

    @unittest.skipUnless(machine.WINDOWS, "a clock of Windows")
    def test_windows_has_the_fine_clock_and_both_agree(self):
        self.assertIsNotNone(machine.FINE)
        self.assertAlmostEqual(machine.up(), machine.TICKS()/1000, delta=1)
        self.assertGreater(len({machine.up() for _ in range(200)}), 20)

    def test_the_clock_that_nobody_can_set(self):
        first = machine.up()
        time.sleep(.05)
        self.assertTrue(0 < machine.up()-first < 5)
        done = subprocess.run([*ground.PYTHON, "-B", "-c", "from hub import machine; print(machine.up())"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertTrue(0 < float(done.stdout)-first < 30, done.stderr)

    def test_the_morning_report_without_a_list_of_time_zones(self):
        from hub import morning
        with patch.dict(morning.SETTINGS, morning={"at": "08:00", "zone": "America/Los_Angeles"}), patch.object(machine, "WINDOWS", True), patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError):
            self.assertIsNone(machine.zone("America/Los_Angeles"))
            for day in ("2026-07-01", "2026-12-04"):
                # The clock of this computer, whatever it shows, and no sign in the date that only Linux knows.
                due, name = morning.hour(datetime.fromisoformat(day+"T03:00").timestamp())
                self.assertEqual((due, name), (datetime.fromisoformat(day+"T08:00").timestamp(), day))
                self.assertEqual(morning.clock(due), datetime.fromtimestamp(due).astimezone().isoformat(timespec="minutes"))
        with patch.object(machine, "WINDOWS", False), self.assertRaises(ZoneInfoNotFoundError):
            machine.zone("Nowhere/Land")

    def test_chinese_reaches_the_program_that_puts_it_into_english(self):
        from controller import english
        # In the place of the real one, which would need a key.
        echo = "import json, sys\nprint(json.dumps({'text': ascii(sys.stdin.read()), 'used': [0, 0, 0]}))"
        with patch.object(machine, "PYTHON", (*ground.PYTHON, "-c", echo)):
            self.assertEqual(english.by_deepseek("\u4e2d\u6587", 20), (ascii("\u4e2d\u6587"), [0, 0, 0]))

    def test_a_program_ends_with_what_it_has_started(self):
        code = "import subprocess, sys, time\nchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdout=sys.stdout)\nprint('begun', flush=True)\ntime.sleep(60)"
        parent = subprocess.Popen([*ground.PYTHON, "-c", code], stdout=subprocess.PIPE, text=True, **machine.APART)
        self.assertEqual(parent.stdout.readline(), "begun\n")
        machine.end_all(parent)
        began = time.monotonic()
        # The child holds the other end of this pipe, so reading ends with the child.
        self.assertEqual(parent.stdout.read(), "")
        self.assertLess(time.monotonic()-began, 20)
        parent.stdout.close()
        parent.wait(10)

    def test_the_way_somebody_writes_a_file(self):
        root = Path(r"C:\Users\me\my weather") if machine.WINDOWS else Path("/home/x/weather")
        self.assertEqual(machine.plain("art/a.png", root), "art/a.png")
        self.assertEqual(machine.plain(r"art\a.png", root), "art/a.png" if machine.WINDOWS else r"art\a.png")
        if machine.WINDOWS:
            for text in (r"C:\Users\me\my weather\art\a.png", "c:/users/me/My Weather/art/a.png", "/c/Users/me/my weather/art/a.png"):
                self.assertEqual(machine.plain(text, root), "art/a.png")
            self.assertEqual(machine.plain(r"D:\art\a.png", root), "D:/art/a.png")  # media.relative() refuses the colon.

    def test_every_write_to_the_database_shows(self):
        from hub.store import Store
        store = Store(self.folder/"hub.sqlite3")
        with patch.object(machine, "WINDOWS", True):  # On Linux its other way is tried here too: nobody has the file open.
            seen = [machine.version(store.path)]
            for n in range(20):  # As another process does it, and faster than a clock counts.
                with contextlib.closing(sqlite3.connect(store.path)) as db, db:
                    db.execute("INSERT INTO cache(name,at,value) VALUES(?,1,'1')", (str(n),))
                seen.append(machine.version(store.path))
            self.assertEqual((len(set(seen)), machine.version(store.path)), (21, seen[-1]))
        with store.db() as db, contextlib.closing(sqlite3.connect(store.path, timeout=0)) as other:
            db.execute("SELECT count(*) FROM cache").fetchone()
            other.execute("BEGIN IMMEDIATE")  # Reading the stamp must not end a lock that somebody holds.
            store.stamp()
            with contextlib.closing(sqlite3.connect(store.path, timeout=0)) as third, self.assertRaises(sqlite3.OperationalError):
                third.execute("BEGIN IMMEDIATE")

    def test_a_file_of_the_page_is_known_again(self):
        """Only then a browser may keep it. In a list of names Windows does not say which file one is."""
        code = ("import os\nfrom hub import server\nserver.code()\npath = server.STATIC/'ultra.js'\nwith path.open('rb') as file:\n"
                "    print(server.assets[1][str(path)] == server.identity(os.fstat(file.fileno())))\n"
                "print({entry.stat().st_ino for entry in os.scandir(server.STATIC)})")
        done = subprocess.run([*(ground.PYTHON if machine.WINDOWS else IMITATION), "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=60, env=PERSON)
        self.assertEqual((done.stdout, done.stderr), ("True\n{0}\n", ""))

    def test_nobody_is_sent_to_the_services_of_linux(self):
        from hub import crew
        with patch.object(machine, "SYSTEMD", False), patch("subprocess.run", side_effect=AssertionError):
            self.assertEqual(crew.started("host"), [])
        self.assertIsNone(crew.started("host", lambda args, timeout: None))

    def test_a_folder_belongs_to_its_project_however_it_is_written(self):
        from hub.projects import project_for
        root = self.folder/"weather"
        rows = [{"name": "weather", "path": str(root)}]
        for folder, name in ((str(root), "weather"), (str(root/"src"/"a"), "weather"), (root.as_posix()+"/src/", "weather"), (str(root)+"-two", None)):
            self.assertEqual(project_for(folder, rows), name)
        if machine.WINDOWS:
            self.assertEqual(project_for(str(root/"src").upper(), rows), "weather")

    def test_the_line_for_a_terminal(self):
        home = Path("/home/x")
        with patch.object(machine, "WINDOWS", False):
            self.assertEqual([machine.there(folder, home, "claude mcp list") for folder in (home/"a b", PurePosixPath("/srv/it's"))],
                             ["cd ~/'a b' && claude mcp list", "cd '/srv/it'\"'\"'s' && claude mcp list"])
        with patch.object(machine, "WINDOWS", True):
            self.assertEqual(machine.there(home/"it's", home, "claude mcp list"), f"cd '{home/"it''s"}'; claude mcp list")

    def test_an_https_address_is_refused_where_nothing_would_listen(self):
        from controller import door, setup
        address = "https://box.example.ts.net:8443"
        with patch.object(machine, "free", return_value=True):  # Something else may use this port here.
            self.assertEqual(setup.an_address("http://127.0.0.1:8190"), "http://127.0.0.1:8190")
        with patch.object(machine, "SOCKETS", True):
            self.assertEqual(setup.an_address(address), address)
        with patch.object(machine, "SOCKETS", False), patch.object(door, "ORIGIN", address), patch.object(door, "run") as run, patch("threading.Thread"):
            for call in (lambda: setup.an_address(address), lambda: door.serve(None, {"owners": ["me"]})):
                with self.assertRaisesRegex(ValueError, "--tcp 127.0.0.1"):
                    call()
            with patch.object(door, "Door"):
                door.serve(None, {"owners": ["me"]}, "127.0.0.1:8190")
            self.assertEqual(run.call_args[0][2], "127.0.0.1:8190")

    def test_a_port_is_taken_by_one_server_only(self):
        from http.server import BaseHTTPRequestHandler
        from controller.door import LocalServer
        with LocalServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as first:
            with self.assertRaises(OSError) as caught:
                LocalServer(("127.0.0.1", first.server_port), BaseHTTPRequestHandler).server_close()
            self.assertIn(caught.exception.errno, (errno.EADDRINUSE, errno.EACCES))


@unittest.skipIf(machine.WINDOWS, "tests/test_demo.py runs on the real one")
class DemoLikeWindows(unittest.TestCase):
    """The demo on Linux, without what Windows does not have."""
    def test_it_tells_its_story_and_leaves_nothing(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        Imitated = type("Imitated", (test_demo.Demo,), {"program": IMITATION})
        demo = Imitated(folder, "--speed", "10", speaks="en_US.UTF-8")
        self.addCleanup(lambda: (demo.process.poll() is None and demo.process.kill(), demo.process.wait(), demo.process.stdout.close(), demo.errors.close()))
        for path in ("/ultra", "/targets.js", "/api/ultra/host/dashboard", "/api/ultra/weather/index", "/reports/1/0", "/reports/1/0/small", "/pictures/pixel/hero-1/0-1"):
            self.assertEqual(demo.ask(path, raw=True)[0], 200, path)
        status = demo.json("/controller/status", {"target": "weather"})
        demo.json("/controller/send", {"target": "weather", "ticket": status["ticket"], "text": "Add a UV warning for sunny days", "model": "", "effort": ""})
        demo.until(lambda: "It is on the board as task" in demo.texts("weather"), "the answer", 40)
        # A picture in a chat goes through machine.beneath().
        page = demo.json("/controller/history", {"target": "weather", "ticket": demo.json("/controller/status", {"target": "weather"})["ticket"], "cursor": ""})
        keys = re.findall(r'"key": "([0-9a-f]+)"', json.dumps(page))
        ticket = demo.json("/controller/status", {"target": "weather"})["ticket"]
        self.assertEqual([demo.ask("/controller/asset", {"target": "weather", "ticket": ticket, "key": key}, raw=True)[0] for key in keys[:2]], [200]*len(keys[:2]))
        self.assertTrue(keys)
        said, result = demo.said(), demo.end()
        self.assertEqual((result["seen"], said, result["code"]), ([], "", 0))
        self.assertEqual([p.name for p in folder.iterdir()], ["errors"])

    def test_without_utf8_it_does_not_start(self):
        done = subprocess.run([sys.executable, "-B", "-X", "utf8=0", IMITATE, "-m", "demo", "--port", "0"], capture_output=True, text=True, cwd=ROOT, timeout=30, env=PERSON)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("bin\\hub.cmd", done.stderr)

    def test_a_header_names_nobody_there(self):
        code = "from hub import server\ntry:\n    server.serve(None, {'owners': ['me']})\nexcept ValueError as exc:\n    print(exc)"
        done = subprocess.run([*IMITATION, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=30, env={**PERSON, "LC_ALL": "C.UTF-8"})
        self.assertIn('Write "sign_in": "device"', done.stdout, done.stderr)


@unittest.skipUnless(os.name == "nt", "needs a real Windows")
class Start(unittest.TestCase):
    """bin/hub.cmd, as somebody types it."""
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # The Hub in a folder with a name that a careless line of a batch file falls over.
        self.hub = self.folder/"Ann & Lee (50%) \u9879\u76ee"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.hub), str(ROOT)], check=True, capture_output=True)
        self.addCleanup(os.rmdir, self.hub)  # The way there, not what lies in it.
        self.place = self.folder/"temporary"
        self.place.mkdir()

    def demo(self, *line):
        env = {**ground.surroundings(self.folder, self.place), "PSModulePath": os.environ.get("PSModulePath", "")}
        with subprocess.Popen(line, cwd=self.hub, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", **ground.APART) as demo:
            try:
                first = demo.stdout.readline()
                address = re.search(r"http://127\.0\.0\.1:\d+/", first)
                self.assertTrue(address, first+(demo.stderr.read() if not address else ""))
                for path in ("ultra", "targets.js", "api/ultra/host/dashboard", "reports/1/0"):
                    with request.urlopen(address[0]+path, timeout=20) as answer:
                        self.assertEqual(answer.status, 200)
                        self.assertGreater(len(answer.read()), 100)
                self.assertEqual(len(list(self.place.glob("hub-demo-*"))), 1)
                ground.interrupt(demo)
                said, wrong = demo.communicate(timeout=30)
            finally:
                machine.end_all(demo)
        self.assertIn("The demo has ended.", said)
        self.assertEqual(wrong, "")
        self.assertEqual(list(self.place.glob("hub-demo-*")), [])

    def test_the_demo_from_a_strange_folder(self):
        self.demo(str(self.hub/"bin/hub.cmd"), "demo", "--port", "0")

    def test_the_demo_as_the_readme_says_it(self):
        self.demo("powershell", "-NoProfile", "-Command", r"bin\hub.cmd demo --port 0")

    def test_what_it_says_when_it_cannot_start(self):
        run = lambda *args, **more: subprocess.run([str(self.hub/"bin/hub.cmd"), *args], capture_output=True, text=True, encoding="utf-8", timeout=60, **more)
        setup = run("setup", input="")
        self.assertEqual((setup.returncode, setup.stderr), (1, ""))
        self.assertIn("To see only what is missing: bin\\hub.cmd setup --check", setup.stdout)
        system = os.path.join(os.environ["SYSTEMROOT"], "System32")
        nothing = run("demo", env={**machine.needed(), "PATH": system})
        self.assertEqual((nothing.returncode, nothing.stdout), (1, ""))
        self.assertIn("needs Python 3.12 or newer", nothing.stderr)


if __name__ == "__main__":
    unittest.main()
