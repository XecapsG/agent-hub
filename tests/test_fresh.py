"""A fresh installation: the program without private/, with config/example.json as its settings and one ordinary project."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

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
        for change, args, words in (({"address": "http://box.lan:8190"}, (), "Plain http"), ({"address": ""}, (), "Plain http"), ({"owners": ["a", "b"]}, (), "one name"),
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


if __name__ == "__main__":
    unittest.main()
