"""The demo stays in its folder: every page and route is asked for while an independent hook writes down each file, program,
connection and database that Python touches. The demo has a guard of its own (demo/guard.py), which is not trusted here."""
import json
import os
from pathlib import Path
import re
import socket
import sys
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib import error, request

from hub.server import ASSETS
import ground

ROOT = Path(__file__).resolve().parents[1]
SPACES = ("host", "weather", "journal", "pixel")
CHATS = (*SPACES, "paint", "taste", "data", "tester")

# Runs in the process of the demo, before anything of it is loaded.
WATCH = '''
import json, os, sys, sysconfig, urllib.parse
root, seen, count = sys.argv[1], [], {}
same = os.path.normcase  # On Windows one file has many spellings.
library = {sys.base_prefix} if os.name == "nt" else {sysconfig.get_path(n) for n in ("stdlib", "platstdlib")}
library = [same(os.path.realpath(p)) for p in library]
closed = [os.path.join(same(root), name) for name in ("data", "config", ".work", ".git")]
def below(path, place):
    return path == place or path.startswith(place.rstrip(os.sep)+os.sep)
FILES = ("open", "os.listdir", "os.scandir", "os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.link", "os.symlink", "os.utime", "os.chmod",
         "os.truncate", "sqlite3.connect", "shutil.copyfile", "shutil.rmtree", "stat")
OUT = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty", "socket.connect", "socket.sendto", "socket.sendmsg",
       "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.gethostname", "urllib.Request", "ctypes.dlopen")
def mine(path):
    if below(path, same(os.environ["TMPDIR"])) or path in ("/dev/null", "/dev/urandom"):
        return True
    if below(path, same(root)):
        return not any(below(path, c) for c in closed)
    return any(below(path, place) for place in library)
def watch(event, args):
    # Without a name it is the process itself, which "import ctypes" always opens.
    if event in OUT and not (event == "ctypes.dlopen" and args[0] is None):
        seen.append([event, repr(args)[:200]])
    if event not in FILES or not args or args[0] is None or isinstance(args[0], int):
        return
    name = os.fsdecode(args[0])
    if event == "sqlite3.connect":
        if name.startswith("file:"):
            from urllib.request import url2pathname
            name = url2pathname(name[5:].split("?")[0].split("#")[0].removeprefix("//"))
        if name == ":memory:":
            return
    count[event] = count.get(event, 0)+1
    # The folders above an allowed one are looked at to find it.
    path = same(os.path.normpath(os.path.join(os.getcwd(), name)))
    if not mine(path) and not (event == "stat" and (below(same(root), path) or below(same(os.environ["TMPDIR"]), path))):
        seen.append([event, path])
sys.path[:] = [p for p in sys.path if p]
sys.path.insert(0, root)
os.chdir(root)
from demo import __main__ as demo
play = demo.play
def begin(*args):
    # Asking for the size or date of a file raises no audit event, so these are wrapped.
    for name in ("stat", "lstat", "readlink", "access"):
        def wrapped(path, *rest, real=getattr(os, name), **more):
            watch("stat", (path,))
            return real(path, *rest, **more)
        setattr(os, name, wrapped)
    sys.addaudithook(watch)
    return play(*args)
demo.play = begin
code = demo.main(sys.argv[2:])
print("WATCHED "+json.dumps({"code": code, "seen": seen, "count": count}), flush=True)
'''
GUARD = '''
import json, os, socket, sqlite3, subprocess, sys, urllib.request
sys.path.insert(0, sys.argv[1])
from demo.guard import Guard, Outside
guard = Guard(sys.argv[2]).close()
home = sys.argv[3]
def by_file():
    # Windows has no such sockets.
    if not hasattr(socket, "AF_UNIX"):
        raise Outside()
    socket.socket(socket.AF_UNIX).connect(home+"/hub.sock")
tries = {
    "file": lambda: open(home+"/.claude/one"), "write": lambda: open(home+"/new", "w"), "list": lambda: os.listdir(home),
    "scan": lambda: list(os.scandir("/proc")), "process": lambda: open("/proc/1/stat"), "live data": lambda: sqlite3.connect(sys.argv[1]+"/data/hub.sqlite3"),
    "read only": lambda: sqlite3.connect("file:"+home+"/x.sqlite3?mode=ro", uri=True), "live settings": lambda: open(sys.argv[1]+"/config/hub.json"),
    "up and out": lambda: open(sys.argv[2]+"/../elsewhere"), "program": lambda: subprocess.run(["/usr/bin/true"]), "shell": lambda: os.system("true"),
    "network": lambda: socket.create_connection(("127.0.0.1", 9)), "name": lambda: socket.getaddrinfo("localhost", 80),
    "socket file": by_file, "all addresses": lambda: socket.socket().bind(("0.0.0.0", 0)),
    "web": lambda: urllib.request.urlopen("http://127.0.0.1:9/"), "remove": lambda: os.remove(home+"/.claude/one"), "copy out": lambda: os.rename(sys.argv[2]+"/a", home+"/a")}
out = {}
for name, attempt in tries.items():
    try:
        attempt()
        out[name] = "done"
    except Outside:
        out[name] = "refused"
    except Exception as exc:
        out[name] = "refused" if isinstance(exc.__context__, Outside) or "may not do this" in str(exc) else repr(exc)
open(sys.argv[2]+"/own", "w").close()
sqlite3.connect(sys.argv[2]+"/own.sqlite3").close()
import xml.dom.minidom
print(json.dumps(out))
'''


class Demo:
    """One run of the demo with the hook in its process."""
    program = ground.PYTHON

    def __init__(self, folder, *args, speaks):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.folder = Path(folder)
        self.errors = open(self.folder/"errors", "w+", encoding="utf-8")
        self.process = subprocess.Popen(
            [*self.program[:1], "-s", "-E", "-B", *self.program[1:], "-c", WATCH, str(ROOT), "--port", str(self.port), "--at", "2026-12-22 10:24", *args],
            stdout=subprocess.PIPE, stderr=self.errors, text=True, encoding="utf-8", env=ground.surroundings(self.folder, path="/usr/bin", LANG=speaks), **ground.APART)
        first = self.process.stdout.readline()
        if str(self.port) not in first:
            raise AssertionError("the demo did not start: "+self.said())

    def said(self):
        self.errors.seek(0)
        return self.errors.read()

    def ask(self, path, body=None, method=None, headers=(), raw=False):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        given = {} if body is None else {"X-Hub": "1", "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        call = request.Request(f"http://127.0.0.1:{self.port}{path}", data, {**given, **dict(headers)}, method=method)
        try:
            with request.build_opener(NoRedirect).open(call, timeout=20) as answer:
                text = answer.read()
                return answer.status, text if raw else text.decode("utf-8", "replace")
        except error.HTTPError as answer:
            return answer.code, answer.read().decode("utf-8", "replace")

    def json(self, path, body=None, **more):
        code, text = self.ask(path, body, **more)
        if code != 200:
            raise AssertionError(f"{path}: {code} {text[:300]}")
        lines = [json.loads(line) for line in text.splitlines() if line]
        return lines[0] if len(lines) == 1 else lines

    def words(self, path):
        return json.dumps(self.json(path), ensure_ascii=False)

    def until(self, look, what, seconds=30):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            if found := look():
                return found
            time.sleep(.2)
        raise AssertionError("never came: "+what+" "+self.said())

    def texts(self, chat):
        ticket = self.json("/controller/status", {"target": chat})["ticket"]
        page = self.json("/controller/history", {"target": chat, "ticket": ticket, "cursor": ""})
        return " ".join(m["text"] for turn in page["turns"] for m in turn["messages"])

    def end(self):
        if self.process.poll() is None:
            ground.interrupt(self.process)
        out, _ = self.process.communicate(timeout=30)
        self.errors.close()
        return json.loads(out.split("WATCHED ", 1)[1])


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def content_begun():
    from controller import stand_in
    return stand_in.BEGUN


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name).resolve()

    def test_demo_private_address_needs_named_owners(self):
        import contextlib
        import io
        from demo import __main__ as demo
        settings = self.folder/"config/hub.json"
        settings.parent.mkdir()
        args = ["--address", "box.example.test:8445"]
        with patch.object(demo, "__file__", str(self.folder/"demo/__main__.py")):
            for data in ("{", "{}", "null", '{"owners":[]}', '{"owners":"Ada"}', '{"owners":[" "]}'):
                settings.write_text(data)
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stopped:
                    demo.arguments(args)
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn("owners", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())
                self.assertEqual(demo.arguments([]).owners, [])
            settings.write_text('{"owners":["Ada"]}')
            self.assertEqual(demo.arguments(args).owners, ["Ada"])

    def test_restored_guest_waits_for_its_program(self):
        from types import SimpleNamespace
        from controller import bridge
        from demo.stage import Stage
        from empty_db import fresh_store
        from hub.targets import TARGETS
        store = fresh_store(self.folder/"guest.sqlite")
        with TARGETS.attached(store, self.folder):
            life = Stage(SimpleNamespace(store=store, cfg={}, seed=1))
            bridge.open_session(store, "owner", "host", "critic", "Critic", "gemini")
            bridge.tell(store, "critic", "idle")
            life.log("critic").add("owner", "Still waiting")
            for op in ("remove", "back"):
                bridge.owner(store, {"target": "critic", "op": op})
            life.listen()
            self.assertFalse(life.busy.get("critic"))
            bridge.tell(store, "critic", "idle")
            life.listen()
            self.assertTrue(life.busy["critic"])

    def run_demo(self, *args, speaks="zh_CN.UTF-8"):
        demo = Demo(self.folder, *args, speaks=speaks)

        def stop():
            if demo.process.poll() is None:
                demo.process.kill()
                demo.process.wait()
            demo.process.stdout.close()
            demo.errors.close()
        self.addCleanup(stop)
        return demo

    def test_every_page_and_a_day_of_clicks_stay_inside(self):
        demo = self.run_demo("--speed", "10")
        code, page = demo.ask("/ultra")
        self.assertIn('src="/demo.js"', page)
        self.assertIn("Demo", demo.ask("/demo.js")[1])
        self.assertIn("Agent Hub", page)

        # Everything a page can read.
        answers = {}
        api = ["ultra/host/dashboard", "usage", "look", "contexts", "rules", "rules/1", "collaboration", "load", "git", "files", "mcp", "dashboard", "asks", "reports", "overview", "pet", "client",
               "health/sessions", "pictures/pixel", "pictures/pixel/hero-1", "plans/1",
               *(f"{name}/{space}" for name in ("alignment", "overview", "brief") for space in SPACES),
               *(f"{name}/{space}/{end}" for space in SPACES for name, end in (("ultra", "index"), ("alignment", "others"), ("brief", "export")))]
        for path in ["/ultra", "/targets.js", "/app.webmanifest", "/img/pet/pet.json", "/img/bg/index.json", *("/api/"+p for p in api)]:
            code, answers[path] = demo.ask(path)
            self.assertEqual(code, 200, path+" "+answers[path][:200])
        # The demo has none of the optional modules.
        self.assertEqual(demo.ask("/own-replies.js", raw=True)[0], 404)
        self.assertEqual(demo.ask("/own-staff.js", raw=True)[0], 404)
        for path in [path for path in ASSETS if not path.startswith(("/own-", "/ultra-studio."))]:  # Optional modules.
            code, _ = demo.ask(path, raw=True)
            self.assertIn(code, (200, 302), path)
        index = json.loads(answers["/img/bg/index.json"])
        self.assertEqual(set(index["defaults"]), set(SPACES))
        self.assertNotIn("films", answers["/img/bg/index.json"])
        for space in SPACES[1:]:
            for task in json.loads(answers[f"/api/ultra/{space}/index"])["rows"][:4]:
                path = f"/api/collaboration/{space}/{task['id']}"
                code, answers[path] = demo.ask(path)
                self.assertEqual(code, 200, path)
        for path in ("/pictures/pixel/hero-1/0-1", "/pictures/pixel/hero-1/0-1/small", "/reports/1/0", "/reports/1/0/small", "/asks/1/0", "/asks/1/0/small"):
            self.assertEqual(demo.ask(path, raw=True)[0], 200, path)

        # Every chat, and a message with its answer in steps.
        for chat in CHATS:
            self.assertGreater(len(demo.texts(chat)), 20, chat)
        status = demo.json("/controller/status", {"target": "host"})
        self.assertIsNotNone(status["createdAt"])
        self.assertEqual((status["contextStats"]["observed"], status["contextStats"]["before"], status["contextStats"]["after"]), (2, 480000, 60000))
        journal = demo.json("/controller/status", {"target": "journal"})
        self.assertIsNotNone(journal["createdAt"])
        self.assertEqual(journal["contextStats"]["observed"], 0)
        sent = {"target": "host", "ticket": status["ticket"], "text": "How long will the Claude quota last?", "model": "", "effort": ""}
        self.assertIn("accepted", json.dumps(demo.json("/controller/send", sent)))
        demo.until(lambda: "lasts until this afternoon" in demo.texts("host"), "the answer")
        status = demo.json("/controller/status", {"target": "weather"})
        demo.json("/controller/send", {"target": "weather", "ticket": status["ticket"], "text": "Add a UV warning", "model": "", "effort": ""})
        demo.until(lambda: "UV warning" in demo.words("/api/ultra/weather/index"), "a new task", 40)

        # The page hears a chat through the shared connection.
        given = {"X-Hub": "1", "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{demo.port}"}
        name = "0123456789abcdef"*2
        lane = request.urlopen(request.Request(f"http://127.0.0.1:{demo.port}/controller/lane", json.dumps({"lane": name}).encode(), given), timeout=20)
        self.assertEqual(json.loads(lane.readline()), {})
        ticket = demo.json("/controller/status", {"target": "pixel"})["ticket"]
        self.assertEqual(demo.ask("/controller/watch", {"target": "pixel", "ticket": ticket}, headers={"X-Lane": name+"/3"})[0], 202)
        self.assertEqual(json.loads(lane.readline()), {"id": 3, "status": 200})
        # Anywhere in the chat, because the story may have added a message of its own by now.
        turns = json.loads(json.loads(lane.readline())["data"])["turns"]
        self.assertIn("Little Cape", " ".join(m["text"] for turn in turns for m in turn["messages"]))
        lane.close()

        # A decision, a question back, another AI for a chat, a new project, and what the demo does not offer.
        asked = {item["question"]: item["id"] for item in demo.json("/api/asks")["asked"]}
        demo.json("/controller/decide", {"answers": [{"id": asked["Which hero should we use?"], "choice": 2, "words": ""}]})
        demo.json("/controller/decide", {"entry": asked["Which weather data should we use?"], "question": "Can we change it later?"})
        demo.until(lambda: "Settled: **B Little Cape**" in demo.texts("pixel"), "the answer to a decision", 40)
        demo.until(lambda: "The new hero is in" in demo.words("/api/reports"), "the report after a decision")
        demo.until(lambda: "Both can be changed later" in demo.words("/api/asks"), "the explanation")
        self.assertEqual(demo.ask("/controller/voice", {"target": "host", "ticket": demo.json("/controller/status", {"target": "host"})["ticket"], "audio": "AAAA"})[0], 409)
        self.assertEqual(demo.json("/controller/accounts", {"verify": True})["checked"], True)
        form = demo.json("/controller/project", {"op": "form"})
        demo.json("/controller/project", {"op": "submit", "title": "Reading Corner", "folder": "reading-corner", "fresh": True, "purpose": "Keep track of the books I read", "model": form["model"],
                                          "effort": form["effort"]})
        demo.until(lambda: "reading-corner" in demo.ask("/targets.js")[1], "the new project", 40)
        demo.until(lambda: "Keep track of the books I read" in demo.texts("reading-corner"), "its first message", 40)
        demo.until(lambda: "The scene for level 2 is finished" in demo.words("/api/reports"), "a report by itself", 40)

        # Another web page in the same browser gets nothing.
        self.assertEqual(demo.ask("/api/usage", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(demo.ask("/controller/status", {"target": "host"}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(demo.ask("/api/look", {"x": 1}, method="POST", headers={"X-Hub": "0"})[0], 403)

        said, result = demo.said(), demo.end()
        self.assertEqual(result["seen"], [])
        self.assertEqual(said, "")
        self.assertEqual(result["code"], 0)
        # The hook did see the work. The smallest count is three times os.listdir under tests/like_windows.py, where /proc is not listed.
        for event in ("open", "stat", "sqlite3.connect", "os.listdir"):
            self.assertGreater(result["count"].get(event, 0), 2, event)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["errors"])

    def test_the_english_demo_says_nothing_in_chinese(self):
        demo = self.run_demo("--speed", "10", speaks="en_US.UTF-8")
        chinese = re.compile(r".*[\u3400-\u9fff].*")
        self.assertIn('<html data-language="en"', demo.ask("/ultra")[1])
        # Words that the page translates. tests/test_chinese.py knows that each of them has its English.
        self.assertIn('"mark": ["Demo"', demo.ask("/demo.js")[1])
        ticket = lambda chat: demo.json("/controller/status", {"target": chat})["ticket"]
        for chat, text, answer in (("host", "How long will the Claude quota last?", "lasts until this afternoon"),
                                   ("host", "What is the current status of the Weather Site?", "How **Weather Site** stands:"),
                                   ("host", "Please think about a friendly welcome page that explains the three projects to new visitors", "a friendly welcome page that explains…"),
                                   ("weather", "Add a UV warning for sunny days", "It is on the board as task"),
                                   ("journal", "Why is a crooked sticker so hard to straighten?", "snaps gently"), ("pixel", "How is it going?", "How **Pixel Game** stands:"), ("pixel", "Level 2 should be easier", "ten more games")):
            demo.json("/controller/send", {"target": chat, "ticket": ticket(chat), "text": text, "model": "", "effort": ""})
            demo.until(lambda: answer in demo.texts(chat), answer, 40)
        asked = {item["question"]: item["id"] for item in demo.json("/api/asks")["asked"]}
        demo.json("/controller/decide", {"answers": [{"id": asked["Which hero should we use?"], "choice": 2, "words": ""}]})
        demo.until(lambda: "Settled: **B Little Cape**" in demo.texts("pixel"), "the answer to a decision", 40)
        demo.until(lambda: "The new hero is in" in demo.words("/api/reports"), "the report after a decision")
        demo.until(lambda: "The scene for level 2 is finished" in demo.words("/api/reports"), "a report by itself", 40)
        said = {chat: demo.texts(chat) for chat in CHATS}
        # The notes of the Hub about a stand-in are sentences of the server.
        said["journal"] = said["journal"].replace(content_begun(), "")
        self.assertEqual({chat: chinese.findall(text) for chat, text in said.items() if chinese.search(text)}, {})
        for report in demo.json("/api/reports")["items"]:
            self.assertNotRegex(report["title"]+report["summary"], chinese)
        self.assertEqual(demo.end()["seen"], [])

    @unittest.skipUnless((ROOT/"config/hub.json").is_file(), "a public copy has no settings yet")
    def test_at_a_private_address_only_an_owner_gets_in_and_can_begin_again(self):
        name, owner = "box.example.ts.net:8445", json.loads((ROOT/"config/hub.json").read_text())["owners"][0]
        demo = self.run_demo("--address", name)
        came = {"Host": name, "X-Forwarded-Host": name, "X-Forwarded-Proto": "https", "Tailscale-User-Login": owner}
        self.assertEqual(demo.ask("/ultra", headers=came)[0], 200)
        self.assertIn('"again": true', demo.ask("/demo.js", headers=came)[1])
        self.assertEqual(demo.ask("/controller/status", {"target": "host"}, headers={**came, "Origin": "https://"+name})[0], 200)
        local = f"127.0.0.1:{demo.port}"
        for wrong in ({"Tailscale-User-Login": "somebody@example.invalid"}, {"Tailscale-User-Login": ""}, {"X-Forwarded-Proto": "http"},
                      {"Host": "evil.example"}, {"X-Forwarded-Host": "evil.example"}, {"Host": local}, {"Host": local, "X-Forwarded-Host": local}):
            for path in ("/ultra", "/api/usage", "/targets.js", "/demo/lane?page=0123456789abcdef"):
                with self.subTest(wrong, path=path):
                    self.assertEqual(demo.ask(path, headers={**came, **wrong})[0], 403)
        self.assertEqual(demo.ask("/ultra", headers={"Host": name})[0], 403)
        self.assertEqual(demo.ask("/controller/status", {"target": "host"}, headers={**came, "Origin": "http://"+local})[0], 403)
        lane = {**came, "X-Lane": "0123456789abcdef/0"}
        self.assertEqual(demo.ask("/demo/again", {}, headers={**lane, "Origin": "https://evil.example"})[0], 403)
        self.assertIsNone(demo.process.poll())
        self.assertEqual(demo.ask("/demo/again", {}, headers={**lane, "Origin": "https://"+name})[0], 200)
        demo.process.wait(20)
        demo.end()

    def test_the_guard_refuses_what_lies_outside(self):
        own, home = self.folder/"own", self.folder/"home"
        own.mkdir()
        (home/".claude").mkdir(parents=True)
        (home/".claude/one").write_text("private")
        out = json.loads(subprocess.run([*ground.PYTHON, "-s", "-E", "-B", "-c", GUARD, str(ROOT), str(own), str(home)], capture_output=True, text=True,
                                        check=True, timeout=30).stdout)
        self.assertEqual({name for name, result in out.items() if result != "refused"}, set(), out)
        self.assertEqual((home/".claude/one").read_text(), "private")

    def test_the_guard_allows_encoded_sqlite_uris_in_paths_with_spaces_or_non_ascii(self):
        from demo import guard
        root = (self.folder/"My Projects"/"café"/"agent-hub").resolve()
        own = (self.folder/"My Run"/"café").resolve()
        (root/"demo/data").mkdir(parents=True)
        (root/"data").mkdir(parents=True)
        own.mkdir(parents=True)
        g = guard.Guard(own)
        with patch.object(guard, "ROOT", root):
            self.assertTrue(g.allows("sqlite3.connect", ((root/"demo/data/hub.sqlite3").as_uri()+"?mode=ro",)))
            self.assertTrue(g.allows("sqlite3.connect", ((own/"hub.sqlite3").as_uri()+"?mode=ro",)))
            self.assertFalse(g.allows("sqlite3.connect", ((root/"data/hub.sqlite3").as_uri()+"?mode=ro",)))
            self.assertFalse(g.allows("sqlite3.connect", ((own/"hub.sqlite3").as_uri().replace("hub.sqlite3", "..%2foutside.sqlite3")+"?mode=ro",)))

    def test_the_watch_hook_decodes_encoded_sqlite_uris(self):
        root = (self.folder/"My Projects"/"café"/"agent-hub").resolve()
        own = (self.folder/"My Run"/"café").resolve()
        code = WATCH.split("\nsys.path[:]", 1)[0]
        ns = {}
        with patch.object(sys, "argv", ["", str(root)]), patch.dict(os.environ, {"TMPDIR": str(own)}):
            exec(code, ns)
            ns["watch"]("sqlite3.connect", ((root/"demo/data/hub.sqlite3").as_uri()+"?mode=ro",))
            ns["watch"]("sqlite3.connect", ((own/"hub.sqlite3").as_uri()+"?mode=ro",))
            self.assertEqual(ns["seen"], [])
            ns["watch"]("sqlite3.connect", ((root/"data/hub.sqlite3").as_uri()+"?mode=ro",))
            ns["watch"]("sqlite3.connect", ((own/"hub.sqlite3").as_uri().replace("hub.sqlite3", "..%2foutside.sqlite3")+"?mode=ro",))
        self.assertEqual(len(ns["seen"]), 2)

    def test_the_same_seed_tells_the_same_story_and_the_clock_can_stand_still(self):
        def story(seed):
            demo = self.run_demo("--freeze", "--seed", seed)
            out = [demo.json(path) for path in ("/api/usage", "/api/reports", "/api/asks", "/api/load", "/api/ultra/weather/index")]
            out.append([demo.texts(chat) for chat in CHATS])
            time.sleep(1.2)
            out.append(demo.json("/api/usage")["at"])
            demo.end()
            return json.dumps(out, sort_keys=True)
        first = story("7")
        self.assertEqual(first, story("7"))
        self.assertNotEqual(first, story("8"))

    def test_the_table_of_workspaces_comes_from_the_settings(self):
        table = "import json; from hub import targets as t; print(json.dumps([[*t.BUILT_IN], t.BRAND, sorted(t.CODED)]))"
        read = lambda before: json.loads(subprocess.run([*ground.PYTHON, "-B", "-c", before+table], capture_output=True, text=True, check=True, cwd=ROOT).stdout)
        settings = ROOT/"config/hub.json"
        given = json.loads(settings.read_text()) if settings.is_file() else {"brand": "Agent Hub", "workspaces": [{"id": "host"}]}
        rows = given["workspaces"]
        self.assertEqual(read(""), [[r["id"] for r in rows], given["brand"], [r["id"] for r in rows if "code" in r]])
        self.assertEqual(read("from pathlib import Path; from hub import config; config.FOLDER=Path('demo/config').resolve(); "),
                         [["host", "weather", "journal", "pixel", "paint"], "Agent Hub", []])

    def test_demo_offline_seat_stays_inside_guard(self):
        code = (
            "import json, os, sys; from pathlib import Path; "
            "root, own = Path(sys.argv[1]), Path(sys.argv[2]); "
            "home = own/'home'; home.mkdir(); "
            "sys.path.insert(0, str(root)); "
            "from hub import machine; import tempfile; "
            "os.environ.update(machine.nest(home, own)); tempfile.tempdir = str(own); os.chdir(own); "
            "from demo import guard, words; "
            "closed = guard.Guard(own).close(); "
            "from hub import config, providers; "
            "config.FOLDER = words.use('en'); "
            "providers.find = lambda row, home=None: None; "
            "from hub.store import Store; from hub.targets import TARGETS; "
            "from controller import seat, setup; from demo import outside; "
            "store = Store(own/'hub.sqlite3'); TARGETS.attach(store, home); "
            "outside.replace(store); "
            "setup.SYSTEMD = own; setup._MANAGED = None; seat.OPUS_HUB = own/'none'; "
            "msg = seat.offline('host'); "
            "print(json.dumps({'msg': msg, 'refused': closed.refused}))"
        )
        child = subprocess.run(
            [*ground.PYTHON, "-s", "-E", "-B", "-c", code, str(ROOT), str(self.folder)],
            capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(child.returncode, 0, child.stderr)
        out = json.loads(child.stdout)
        self.assertEqual(out["refused"], [])
        self.assertNotIn("systemctl", out["msg"])
        self.assertIn("-m controller.desk host", out["msg"])
        from hub import machine
        if machine.WINDOWS:
            self.assertIn("-X utf8", out["msg"])
            self.assertNotIn("/usr/bin", out["msg"])


if __name__ == "__main__":
    unittest.main()
