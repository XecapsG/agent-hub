"""The sign-in `device`, tried the way the threats in docs/security.md would. Real handler, made-up database, no collectors."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import door, lanes
from controller.gateway import OwnerHandler
from hub import devices, machine, qr, server
from hub.store import Problem, Store
import ground

HTTPS, LOCAL = "https://box.example.net:8443", "http://127.0.0.1:8190"
JSON = {"X-Hub": "1", "Content-Type": "application/json"}


class Base(unittest.TestCase):
    origin = HTTPS

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        devices.prepare(self.store)
        self.door = door.Door(self.store, self.origin)
        self.log = self.enterContext(redirect_stderr(io.StringIO()))
        handler = type("Entrance", (door.DeviceHandler,), {"door": self.door})
        self.web = ground.listen(self.root, handler)
        self.web.cfg, self.web.store = {"owners": ["me"], "ultra_default": True}, self.store
        thread = threading.Thread(target=self.web.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.web.shutdown)

    def link(self, method, path, body=None, key=None, change=(), hold=False):
        """A connection with one request on it, as a browser behind a proxy sends it. `change` puts headers in or, with None, takes them out.
        `hold`: the body stays behind and is the second thing that comes back."""
        fields = {"Host": "box.example.net:8443", "X-Forwarded-Proto": "https", "X-Forwarded-For": "2001:db8::7"} if self.origin == HTTPS else {"Host": "127.0.0.1:8190"}
        fields |= {"Cookie": f"{self.door.cookie}={key}"} if key else {}
        data = b""
        if method != "GET":
            data = json.dumps(body).encode()
            fields |= {**JSON, "Origin": self.origin, "Sec-Fetch-Site": "same-origin", "Content-Length": len(data)}
        fields |= dict(change)
        link = ground.connect(self.web, lanes.BEAT+5)
        self.addCleanup(link.close)

        lines = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, values in fields.items() if values is not None for v in (values if isinstance(values, list) else [values]))]
        link.sendall("\r\n".join(lines).encode()+b"\r\n\r\n"+(b"" if hold else data))
        return (link, data) if hold else link

    def until(self, what):
        end = time.monotonic()+10
        while not what():
            self.assertLess(time.monotonic(), end)
            time.sleep(.01)

    def ask(self, method, path, body=None, key=None, **change):
        with self.link(method, path, body, key, {k.replace("_", "-"): v for k, v in change.items()}).makefile("rb") as file:
            head, _, data = file.read().partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        return SimpleNamespace(code=int(lines[0].split()[1]), data=data, heads=[tuple(line.split(": ", 1)) for line in lines[1:]])

    def sign_in(self, code=None, key=None, **change):
        """The key of the new device, or the number of the refusal."""
        got = self.ask("POST", "/login", {"code": code or devices.make_code(self.store)}, key, **change)
        if got.code != 200:
            return got.code
        return re.fullmatch(re.escape(self.door.cookie)+"=([^;]+);.*", dict(got.heads)["Set-Cookie"])[1]

    def names(self):
        return [row["name"] for row in devices.listing(self.store)]


class DoorTests(Base):
    def test_a_plugin_is_switched_by_the_page_of_an_owner_and_the_next_page_has_it(self):
        self.enterContext(patch.dict(server.SETTINGS, {"prompts": "", "shown": ""}))
        body, key = {"id": "language", "parts": {"prompts": True, "shown": True}}, self.sign_in()
        self.assertEqual(self.ask("POST", "/controller/plugins", body).code, 401)
        for wrong in ({"Origin": "https://evil.example"}, {"X_Hub": None}):
            self.assertEqual(self.ask("POST", "/controller/plugins", body, key, **wrong).code, 403)
        self.assertNotRegex(self.ask("GET", "/ultra", key=key).data, b"data-(prompts|shown)=")
        self.assertEqual(self.ask("POST", "/controller/plugins", body, key).code, 200)
        self.assertRegex(self.ask("GET", "/ultra", key=key).data, b'data-shown="zh" data-prompts="en"')
        self.assertTrue(json.loads(self.ask("GET", "/api/plugins", key=key).data)["plugins"][0]["parts"]["shown"])

    def test_a_stranger_sees_the_sign_in_page_and_nothing_else(self):
        for path in ("/", "/ultra", "/studio.html", "/tasks"):
            got = self.ask("GET", path)
            self.assertEqual((got.code, dict(got.heads)["Location"], got.data), (302, "/login", b""))
        for path in door.OPEN:
            self.assertEqual(self.ask("GET", path).code, 200, path)
        for path in (*set(server.ASSETS)-set(door.OPEN)-{"/ultra"}, "/targets.js", "/api/look", "/api/ultra/host/dashboard", "/login/devices", "/img/claude_idle.webp", "/films/x.mp4"):
            self.assertEqual(self.ask("GET", path).code, 401, path)
        for path in ("/api/look", "/controller/status", "/controller/lane", "/controller/send", "/controller/upload", "/login/devices", "/login/known"):
            self.assertEqual(self.ask("POST", path, {}).code, 401, path)
        self.assertNotIn(b"%BRAND%", self.ask("GET", "/login").data)

    def test_sign_in_hides_settings_with_language_plugin_enabled(self):
        self.enterContext(patch.dict(server.SETTINGS, {"page": "zh", "prompts": "en", "shown": "zh", "as_is": ["secret-project", "client-alpha"]}))
        key = self.sign_in()
        self.assertEqual(self.ask("POST", "/controller/plugins", {"id": "language", "parts": {"prompts": True, "shown": True}}, key).code, 200)
        login = self.ask("GET", "/login")
        self.assertEqual(login.code, 200)
        self.assertIn(b'data-hub="'+server.SLUG.encode()+b'"', login.data)
        self.assertNotRegex(login.data, b"data-(language|prompts|shown|as-is)=")
        for secret in (b"secret-project", b"client-alpha", b"%BRAND%", b"%SLUG%"):
            self.assertNotIn(secret, login.data)
        ultra = self.ask("GET", "/ultra", key=key).data
        for expected in (b'data-language="zh"', b'data-prompts="en"', b'data-shown="zh"', b'data-as-is="secret-project client-alpha"'):
            self.assertIn(expected, ultra)

    def test_the_sign_in_page_reveals_no_project_ids_or_language_settings(self):
        self.enterContext(patch.dict(server.SETTINGS, {"page": "zh", "prompts": "en", "shown": "zh", "as_is": ["private-lab"]}))
        login = self.ask("GET", "/login").data
        self.assertIn(b'data-hub="', login)
        self.assertNotIn(b"private-lab", login)
        self.assertNotRegex(login, b"data-(language|prompts|shown|as-is)=")
        key = self.sign_in()
        ultra = self.ask("GET", "/ultra", key=key).data
        for attr in (b'data-language="zh"', b'data-prompts="en"', b'data-shown="zh"', b'data-as-is="private-lab"'):
            self.assertIn(attr, ultra)

    def test_a_code_lets_one_browser_in_and_it_stays_in(self):
        code = devices.make_code(self.store)
        key = self.sign_in(code)
        self.assertEqual((len(key), self.sign_in(code)), (43, 403))
        page = self.ask("GET", "/ultra", key=key)
        self.assertEqual((page.code, page.data.count(door.MARK)), (200, 1))
        self.assertIn(self.door.baked(key), page.heads)  # Every visit starts the time of the cookie again.
        self.assertEqual(self.ask("GET", "/api/look", key=key).code, 200)
        self.assertEqual(self.ask("POST", "/api/look", {"shine": 5}, key).code, 200)
        # A server that starts anew knows it too.
        self.door.open.clear()
        self.assertTrue(door.Door(self.store, HTTPS).known(None, [key])[1])
        self.assertEqual(json.loads(self.ask("GET", "/login/known", key=key).data), {"known": True})
        self.assertEqual(json.loads(self.ask("GET", "/login/known").data), {"known": False})

    def test_the_cookie_and_what_is_stored(self):
        key = self.sign_in(User_Agent="Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/140.0 Safari/537.36")
        self.assertEqual(self.door.baked(key)[1], f"__Host-{door.SLUG}-device-{devices.prepare(self.store)}={key}; Path=/; Max-Age=34560000; HttpOnly; SameSite=Strict; Secure")
        plain = door.Door(self.store, LOCAL)
        self.assertEqual(plain.baked("x")[1], f"{door.SLUG}-device-{devices.prepare(self.store)}=x; Path=/; Max-Age=34560000; HttpOnly; SameSite=Strict")
        self.assertEqual(self.names(), ["Chrome · Windows"])
        code = devices.make_code(self.store)
        for text in (key, code, code.replace("-", ""), code[5:].replace("-", "")):
            self.assertNotIn(text.encode(), (self.root/"hub.sqlite3").read_bytes())

    def test_looking_at_a_link_does_not_use_it_up(self):
        code = devices.make_code(self.store)
        for method, path in (("GET", "/login"), ("GET", "/login?code="+code), ("HEAD", "/login"), ("GET", "/login/known")):
            self.ask(method, path)
        self.assertTrue(devices.waiting(self.store))
        self.assertEqual(len(self.sign_in(code)), 43)

    def test_only_the_address_of_the_settings_counts(self):
        key = self.sign_in()
        for change in ({"Host": "evil.example"}, {"Host": "box.example.net"}, {"Host": "localhost"}, {"Host": ["box.example.net:8443", "evil.example"]}, {"Host": None},
                       {"X_Forwarded_Proto": None}, {"X_Forwarded_Proto": "http"}, {"X_Forwarded_Proto": "https, http"}, {"X_Forwarded_Host": "evil.example"},
                       {"Host": "localhost", "X_Forwarded_Host": "evil.example"}):
            for path in ("/api/look", "/ultra", "/login"):
                self.assertEqual(self.ask("GET", path, key=key, **change).code, 403, change)
            self.assertEqual(self.sign_in(**change), 403)
        for change in ({"Host": "localhost", "X_Forwarded_Host": "box.example.net:8443"}, {"X_Forwarded_Host": "box.example.net:8443"}):
            self.assertEqual(self.ask("GET", "/api/look", key=key, **change).code, 200)
        self.assertIn("address in sign-in settings", self.ask("GET", "/ultra", X_Forwarded_Proto=None, Accept_Language="en").data.decode())

    def test_another_website_can_do_nothing(self):
        key, code = self.sign_in(), devices.make_code(self.store)
        for change in ({"Origin": "https://evil.example"}, {"Origin": None}, {"Origin": "null"}, {"Origin": "https://box.example.net"}, {"X_Hub": None},
                       {"Sec_Fetch_Site": "same-site"}, {"Sec_Fetch_Site": "cross-site"}):
            self.assertEqual(self.sign_in(code, **change), 403, change)
            for path, body in (("/login/devices", {"op": "leave"}), ("/api/look", {"shine": 1}), ("/controller/lane", {"lane": "a"*32})):
                self.assertEqual(self.ask("POST", path, body, key, **change).code, 403, change)
        self.assertNotEqual(self.sign_in(code, Content_Type="text/plain"), 200)
        # It cannot load a picture from here into itself, but a link may lead here.
        self.assertEqual(self.ask("GET", "/api/look", key=key, Sec_Fetch_Site="same-site", Sec_Fetch_Mode="no-cors").code, 403)
        self.assertEqual(self.ask("GET", "/ultra", key=key, Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate").code, 200)
        self.assertEqual(len(self.sign_in(code)), 43)

    def test_nobody_is_signed_in_by_a_header(self):
        for change in ({"Tailscale_User_Login": "me"}, {"X_Forwarded_User": "me"}, {"Remote_User": "me"}, {"Authorization": "Basic bWU6bWU="}, {"Cookie": self.door.cookie+"="},
                       {"Cookie": self.door.cookie+"=me"}, {"X_Forwarded_For": "127.0.0.1"}):
            self.assertEqual(self.ask("GET", "/api/look", **change).code, 401, change)

    def test_a_key_that_was_put_into_the_browser_is_never_taken_over(self):
        planted = "a"*43
        key = self.sign_in(key=planted)
        self.assertNotEqual(key, planted)
        self.assertEqual(self.ask("GET", "/api/look", key=planted).code, 401)
        # A second cookie of the same name does not keep the owner out.
        self.assertEqual(self.ask("GET", "/api/look", Cookie=f"{self.door.cookie}=x; {self.door.cookie}={key}").code, 200)
        # Signing in again ends the old key, so the list has no ghost of this browser.
        second = self.sign_in(key=key)
        self.assertEqual((self.ask("GET", "/api/look", key=key).code, self.ask("GET", "/api/look", key=second).code, len(self.names())), (401, 200, 1))

    def test_wrong_codes(self):
        code = devices.make_code(self.store)
        off = code[:8]+("0" if code[8] != "0" else "1")+code[9:]
        # Whoever does not know the whole name costs the owner nothing, also not with the first seven of its eight letters.
        for guess in (code[:4]+"-0000-0000", off, "?", "x"*300, "AAAA-AAAA-AAAA"):
            self.assertEqual({self.sign_in(guess) for _ in range(6)}, {403}, guess)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT wrong FROM device_code").fetchone()[0], 0)
        self.assertEqual(len(self.sign_in(code.lower().replace("-", " "))), 43)
        # Whoever does know it has five tries for the rest, all callers together.
        for tries, good in ((4, True), (5, False)):
            code = devices.make_code(self.store)
            bad = code[:10]+("0000" if code[10:] != "0000" else "1111")
            self.assertEqual({self.sign_in(bad) for _ in range(tries)}, {403})
            self.assertEqual(self.sign_in(code) != 403, good)
        # The terminal makes a new one at once.
        self.assertEqual(len(self.sign_in(devices.make_code(self.store))), 43)
        for body in ({}, {"code": 1}, {"code": "x", "name": "y"}, [], {"code": "x"*2000}):
            self.assertEqual(self.ask("POST", "/login", body).code, 400)

    def test_a_code_ends(self):
        real, boot = time.time(), devices.up()
        for wall, up, good in ((599, 599, True), (601, 601, False), (-86400, 10, True), (-86400, 601, False), (86400*400, 10, False), (10, -boot, False)):
            code = devices.make_code(self.store)
            with patch("hub.devices.time.time", return_value=real+wall), patch("hub.devices.up", return_value=devices.up()+up):
                self.assertEqual(devices.waiting(self.store), good, (wall, up))
                self.assertEqual(bool(devices.redeem(self.store, code, "")), good, (wall, up))
        old = devices.make_code(self.store)
        devices.make_code(self.store)
        self.assertEqual(self.sign_in(old), 403)

    def test_a_clock_that_jumps_signs_nobody_out(self):
        key = self.sign_in()
        for jump in (-86400*900, 86400*900):
            with patch("controller.door.time.time", return_value=time.time()+jump):
                self.assertEqual(self.ask("GET", "/api/look", key=key).code, 200)
                self.door.note()
        self.assertEqual(self.ask("GET", "/api/look", key=key).code, 200)
        self.door.note()
        self.assertLess(abs(devices.listing(self.store)[0]["used"]-time.time()), 5)

    def test_one_code_and_many_at_once(self):
        code, got = devices.make_code(self.store), []
        threads = [threading.Thread(target=lambda: got.append(self.sign_in(code))) for _ in range(9)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(got), got.count(403)), (9, 8))
        self.assertEqual(len(self.names()), 1)

    def test_a_locked_database_neither_lets_in_nor_throws_out(self):
        key, code = self.sign_in(), devices.make_code(self.store)
        self.store.patience = .1
        other = sqlite3.connect(self.store.path)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        self.assertEqual([self.ask("GET", path, key=key).code for path in ("/api/look", "/ultra", "/login/known")], [503]*3)
        self.assertEqual((self.sign_in(code), self.ask("GET", "/login").code), (503, 200))
        self.assertEqual(self.ask("POST", "/login/devices", {"op": "leave"}, key).code, 503)
        self.door.cut, self.door.seen = lambda: None, {1: 5.0}
        self.door.note()
        self.assertEqual(self.door.seen, {1: 5.0})
        other.rollback()
        self.assertEqual((self.ask("GET", "/api/look", key=key).code, len(self.sign_in(code))), (200, 43))

    def test_guesses_never_wait_for_a_writer(self):
        devices.make_code(self.store)
        other = sqlite3.connect(self.store.path)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        self.assertIsNone(devices.redeem(self.store, "UUUU-UUUU-0000", ""))

    def test_the_daily_copy_brings_no_device_back(self):
        self.sign_in()
        devices.make_code(self.store)
        copy = Store(self.store.backup())
        devices.prepare(copy)
        self.assertEqual((devices.listing(copy), devices.waiting(copy), len(self.names())), ([], False, 1))


class DeviceTests(Base):
    def test_a_removed_device_is_out_at_once_with_its_streams(self):
        first, second = self.sign_in(User_Agent="Firefox/140 Linux"), self.sign_in(User_Agent="iPhone Safari/605")
        sockets = {name: self.link("POST", "/controller/lane", {"lane": name*32}, key) for name, key in (("a", first), ("b", second))}
        self.assertGreater(sockets["a"].gettimeout(), lanes.BEAT)
        lane = {name: sock.makefile("rb") for name, sock in sockets.items()}
        for file in lane.values():
            self.addCleanup(file.close)
            while file.readline().strip() != b"{}":
                pass
        ask = lambda **body: self.ask("POST", "/login/devices", body, first)
        rows = json.loads(self.ask("GET", "/login/devices", key=first).data)["devices"]
        self.assertEqual({r["name"]: r["here"] for r in rows}, {"Firefox · Linux": True, "Safari · iPhone": False})
        number = next(r["id"] for r in rows if not r["here"])
        left = json.loads(ask(op="remove", id=number).data)["devices"]
        self.assertEqual([r["name"] for r in left], ["Firefox · Linux"])
        self.assertEqual(lane["b"].read(1), b"")  # Ends now, not at the next sign of life after five seconds.
        self.assertEqual((self.ask("GET", "/api/look", key=second).code, self.ask("GET", "/api/look", key=first).code), (401, 200))
        self.assertEqual(lane["a"].readline(), b"\n")
        # Removing it a second time, from another tab, changes nothing.
        self.assertEqual(ask(op="remove", id=number).code, 200)
        # In the terminal there is no connection to cut. The thread of the server does it.
        devices.remove(self.store)
        self.door.cut()
        self.assertEqual(lane["a"].read(1), b"")

    def test_the_way_out_and_names(self):
        first, second = self.sign_in(), self.sign_in()
        ask = lambda **body: self.ask("POST", "/login/devices", body, first)
        mine = next(r["id"] for r in json.loads(self.ask("GET", "/login/devices", key=first).data)["devices"] if r["here"])
        self.assertIn("Study computer", ask(op="name", id=mine, name=" Study computer ").data.decode("unicode_escape"))
        for body in ({"op": "name", "id": mine, "name": ""}, {"op": "name", "id": mine, "name": "x"*41}, {"op": "name", "id": mine, "name": "a\nb"}, {"op": "name", "id": "1", "name": "a"},
                     {"op": "remove"}, {"op": "remove", "id": None}, {"op": "remove", "id": True}, {"op": "x"}, {"op": "leave", "id": 1}, {"op": ["add"]}, {}):
            self.assertEqual(ask(**body).code, 400, body)
        made = json.loads(ask(op="add").data)
        self.assertEqual(made["link"], HTTPS+"/login#"+made["code"])
        self.assertEqual(made["qr"], qr.matrix(made["link"]))
        # Whoever is thrown out may have made a code before. It ends as well.
        out = ask(op="leave")
        self.assertIn(("Set-Cookie", self.door.baked("")[1]), out.heads)
        self.assertEqual((self.sign_in(made["code"]), self.names()), (403, []))
        self.assertEqual({self.ask("GET", "/api/look", key=k).code for k in (first, second)}, {401})

    def test_a_request_cannot_slip_through_while_its_device_is_removed(self):
        key = self.sign_in()
        ends = socket.socketpair()
        self.addCleanup(ends[0].close)
        self.addCleanup(ends[1].close)
        find = devices.find

        def slow(store, mark):
            row = find(store, mark)
            devices.remove(store)  # Exactly between the look and the answer.
            self.door.cut()
            return row
        with patch.object(door.devices, "find", slow):
            self.assertTrue(self.door.known(ends[0], [key])[1])
        self.assertEqual(ends[1].recv(1), b"")

    def test_finished_connections_are_forgotten(self):
        key = self.sign_in()
        self.ask("GET", "/api/look", key=key)
        self.until(lambda: not self.door.open)

    def test_a_request_begun_before_the_removal_changes_nothing_after_it(self):
        with self.store.db() as db:
            before = db.execute("SELECT count(*) FROM plans").fetchone()[0]
        plan = {"key": "late", "fields": {"title": "late"}}
        tries = (("POST", "/login/devices", {"op": "add"}, {}), ("POST", "/login/devices", {"op": "leave"}, {}), ("POST", "/api/plans", plan, {}), ("PATCH", "/api/plans/1", {}, {}),
                 ("POST", "/controller/lane", {"lane": "a"*32}, {}), ("POST", "/controller/status", {}, {}), ("POST", "/controller/decide", {}, {}))
        for method, path, body, change in tries:
            key = self.sign_in()
            link, data = self.link(method, path, body, key, change, hold=True)
            self.until(lambda: any(mark == devices.digest(key) for mark, _ in self.door.open.values()))
            time.sleep(.05)
            devices.remove(self.store)  # As the terminal does it. Nothing has been cut yet.
            mine = self.sign_in()
            link.sendall(data)
            with link.makefile("rb") as file:
                self.assertEqual(file.readline().split()[1], b"401", path)
            self.assertEqual((devices.waiting(self.store), self.ask("GET", "/api/look", key=mine).code), (False, 200))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM plans").fetchone()[0], before)

    def test_a_body_that_ends_too_early_is_no_way_round(self):
        key = self.sign_in()
        link, data = self.link("POST", "/login/devices", {"op": "add"}, key, {"Content-Length": 99}, hold=True)
        self.until(lambda: any(mark for mark, _ in self.door.open.values()))
        devices.remove(self.store)
        link.sendall(data)
        link.shutdown(socket.SHUT_WR)
        with link.makefile("rb") as file:
            self.assertEqual(file.readline().split()[1], b"401")
        self.assertFalse(devices.waiting(self.store))

    def test_an_upload_stops_with_the_device(self):
        key, got = self.sign_in(), []

        class Gateway:
            def upload(self, actor, ticket, store, target, name, size, source, pick=None, check=False):
                while size:
                    size -= len(source.read(min(size, 10)))
                    got.append(size)
                return {}
        with patch.object(door.DeviceHandler, "entrance", lambda self, target: Gateway()):
            heads = {"Content-Type": "application/octet-stream", "Content-Length": 30, "X-Name": "a", "X-Ticket": "b"}
            for removed in (False, True):
                link, _ = self.link("POST", "/controller/upload", None, key, heads, hold=True)
                got.clear()
                link.sendall(b"x"*10)
                self.until(lambda: got == [20])
                if removed:
                    devices.remove(self.store)
                link.sendall(b"x"*20)
                with link.makefile("rb") as file:
                    self.assertEqual(file.readline().split()[1], b"401" if removed else b"200")
                self.assertEqual(got, [20] if removed else [20, 10, 0])

    def test_no_code_is_made_for_a_device_that_has_just_gone(self):
        """The removal falls between the last look at the request and the write. Both are one step in the database."""
        key = self.sign_in()
        number = devices.listing(self.store)[0]["id"]
        devices.remove(self.store)
        self.sign_in()
        for body in ({"op": "add"}, {"op": "leave"}, {"op": "remove", "id": number+1}, {"op": "name", "id": number+1, "name": "x"}):
            with self.assertRaisesRegex(Problem, "removed"):
                door.change(self.store, HTTPS, number, body)
        self.assertEqual((devices.waiting(self.store), len(self.names())), (False, 1))
        self.assertTrue(key)

    def test_silent_strangers_do_not_keep_the_owner_out(self):
        key = self.sign_in()
        lane = self.link("POST", "/controller/lane", {"lane": "c"*32}, key).makefile("rb")
        self.assertIn(b"200", lane.readline())
        crowd, entered, enter = [], [], self.door.enter
        # On Windows a thread that waits for a silent browser does not notice that its connection was cut. It goes when its time is over.
        with patch.object(door, "STRANGERS", 5), patch.object(self.web.RequestHandlerClass, "timeout", 4 if machine.WINDOWS else 60), \
                patch.object(self.door, "enter", side_effect=lambda link: (enter(link), entered.append(link))):
            for _ in range(20):
                link = ground.connect(self.web, 30)
                self.addCleanup(link.close)
                link.sendall(b"GET /login HTTP/1.1\r\nX: ")
                crowd.append(link)
                self.until(lambda: len(entered) == len(crowd))  # Each has a thread of its own. On a busy computer a later one can be first.
            self.assertEqual([link.recv(1) for link in crowd[:15]], [b""]*15)  # The oldest had to go.
            self.assertEqual((self.ask("GET", "/api/look", key=key).code, self.ask("GET", "/login").code), (200, 200))
            self.until(lambda: len(self.door.open) <= 6)
            # A wrong key does not make anybody known.
            for _ in range(8):
                self.link("POST", "/login", {"code": "x"}, "wrong", hold=True)
            self.until(lambda: len(self.door.open) <= 6)
        self.assertTrue(lane.readline())  # A device that is signed in was not counted.

    def test_a_request_has_its_time_and_a_long_answer_has_more(self):
        key = self.sign_in()
        with patch.object(door, "PATIENCE", .3):
            lane = self.link("POST", "/controller/lane", {"lane": "d"*32}, key).makefile("rb")
            while lane.readline().strip() != b"{}":
                pass
            slow = [self.link("POST", "/login", {"code": "x"}, hold=True)[0], self.link("POST", "/login/devices", {"op": "add"}, key, hold=True)[0]]
            big, _ = self.link("POST", "/api/plans", {}, key, {"Content-Length": 600000}, hold=True)
            self.until(lambda: sum(mark is not None for mark, _ in self.door.open.values()) >= 3)
            for _ in range(5):  # A byte now and then does not help.
                time.sleep(.1)
                self.door.tidy()
                for link in slow:
                    try:
                        link.sendall(b" ")
                    except OSError:
                        pass
            for link in slow:
                self.assertEqual(self.rest(link), b"")
            self.until(lambda: len(self.door.open) == 2)  # The stream, and a big body that may take its thirty seconds.
        self.assertEqual(lane.readline(), b"\n")  # The next sign of life of the stream.
        self.assertTrue(big)

    @staticmethod
    def rest(link):
        try:
            return link.recv(100)
        except ConnectionError:
            return b""

    def test_bad_input_is_answered_and_leaves_no_trace(self):
        key = self.sign_in()
        for who in (None, key):
            self.assertEqual((self.ask("GET", "http://[", key=who).code, self.ask("POST", "http://[", {}, who).code), (400, 400))
        for number in (10**30, 2**63, 0, -1, 1.5):
            for body in ({"op": "remove", "id": number}, {"op": "name", "id": number, "name": "a"}):
                self.assertEqual(self.ask("POST", "/login/devices", body, key).code, 400, number)
        self.assertNotIn("Traceback", self.log.getvalue())
        self.assertEqual(len(self.names()), 1)

    def test_two_servers_of_the_same_name_do_not_share_a_key(self):
        other = Store(self.root/"other.sqlite3")
        self.assertNotEqual(door.Door(other, HTTPS).cookie, self.door.cookie)
        self.assertEqual(door.Door(self.store, HTTPS).cookie, self.door.cookie)  # The same one after a restart.


class LocalTests(Base):
    origin = LOCAL

    def test_plain_http_only_on_this_computer(self):
        key = self.sign_in()
        self.assertEqual(self.ask("GET", "/api/look", key=key).code, 200)
        for change in ({"Host": "localhost:8190"}, {"Host": "127.0.0.1"}, {"Host": "127.0.0.1:3000"}, {"Host": "rebound.example:8190"}, {"X_Forwarded_For": "2001:db8::1"},
                       {"X_Forwarded_Proto": "http"}, {"X_Forwarded_Host": "127.0.0.1:8190"}, {"Forwarded": "for=2001:db8::1"}):
            self.assertEqual(self.ask("GET", "/api/look", key=key, **change).code, 403, change)
        # A page of another program on this computer: the browser sends the cookie along, because it ignores ports.
        self.assertEqual(self.ask("POST", "/login/devices", {"op": "add"}, key, Origin="http://127.0.0.1:3000", Sec_Fetch_Site="same-site").code, 403)
        self.assertEqual(self.ask("GET", "/login/devices", key=key, Sec_Fetch_Site="same-site", Sec_Fetch_Mode="cors").code, 403)


class SettingsTests(unittest.TestCase):
    def test_device_link_issue_time_tracks_replacements(self):
        store = Store(Path(self.enterContext(tempfile.TemporaryDirectory()))/"test.sqlite3")
        devices.prepare(store)
        with store.db(True) as db:
            db.execute("INSERT INTO devices VALUES(1,'one','Phone',1,1)")
        with patch.object(devices.time, "time", return_value=100) as clock:
            made = door.change(store, "https://hub.example.com", 1, {"op":"add"})
            self.assertEqual(door.listing(store, 1)["issued"], made["issued"])
            clock.return_value += 60
            devices.make_code(store)
            self.assertNotEqual(door.listing(store, 1)["issued"], made["issued"])
            clock.return_value += devices.LIFE
            self.assertIsNone(door.listing(store, 1)["issued"])

    def test_busy_write_keeps_the_latest_visit(self):
        state = SimpleNamespace(lock=threading.Lock(), seen={1: 10, 2: 20}, store=object())

        def busy(store, seen):
            state.seen[1] = 30
            raise sqlite3.OperationalError("busy")

        with patch.object(devices, "used", busy):
            door.Door.note(state)
        self.assertEqual(state.seen, {1: 30, 2: 20})
        with patch.object(devices, "used") as used:
            door.Door.note(state)
        used.assert_called_once_with(state.store, {1: 30, 2: 20})
        self.assertEqual(state.seen, {})

    def test_only_an_overdue_request_is_closed(self):
        state = SimpleNamespace(lock=threading.Lock(), open={"slow": ("a", 8), "new": ("b", 12), "reply": ("c", 7)})
        door.Door.complete(state, "reply")
        with patch.object(door.time, "monotonic", return_value=10), patch.object(door, "end") as end:
            door.Door.tidy(state)
        end.assert_called_once_with("slow")

    def test_second_removal_leaves_a_new_link_alone(self):
        store = Store(Path(self.enterContext(tempfile.TemporaryDirectory()))/"test.sqlite3")
        devices.prepare(store)
        with store.db(True) as db:
            db.execute("INSERT INTO devices VALUES(1,'one','Phone',1,1)")
        devices.make_code(store)
        devices.remove(store, 1)
        self.assertFalse(devices.waiting(store))
        devices.make_code(store)
        devices.remove(store, 1)
        self.assertTrue(devices.waiting(store))
        devices.remove(store)
        self.assertFalse(devices.waiting(store))

    def test_device_order_and_current_device_after_a_tie(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(devices.TABLES)
        db.executemany("INSERT INTO devices(key,name,made,used) VALUES(?,?,1,?)",
                       [("a", "Phone", 10), ("b", "Desk", 10), ("c", "Tablet", 5)])
        store = SimpleNamespace(db=lambda: db)
        self.assertEqual([(r["id"], r["here"]) for r in devices.listing(store, 1)], [(2, False), (1, True), (3, False)])

    def test_where_the_server_may_listen(self):
        for address, tcp, place in ((LOCAL, None, "127.0.0.1:8190"), (LOCAL, "127.0.0.1:8190", "127.0.0.1:8190"), (HTTPS, None, None), (HTTPS, "127.0.0.1:9000", "127.0.0.1:9000"),
                                    ("https://hub.example.net", None, None)):
            self.assertEqual(door.listen(address, ["me"], tcp), place)
        for address, tcp in (("", None), ("http://box.lan:8190", None), ("http://box.example.net", None), ("http://0.0.0.0:8190", None), ("http://localhost:8190", None),
                             ("http://127.0.0.1", None), ("http://127.0.0.1:80", None), ("http://127.0.0.1:99999", None), ("https://box.example.net:443", None)):
            with self.assertRaisesRegex(ValueError, "config/hub.json"):
                door.listen(address, ["me"], tcp)
        with self.assertRaisesRegex(ValueError, r"config/hub\.json.*--tcp.*127\.0\.0\.1:8190"):
            door.listen(LOCAL, ["me"], "127.0.0.1:9000")
        for owners in ([], ["a", "b"]):
            with self.assertRaisesRegex(ValueError, "Put one name in owners"):
                door.listen(HTTPS, owners)
        with self.assertRaisesRegex(ValueError, "127.0.0.1"):
            server.serve(None, {"project_root": "", "projects": {}, "services": []}, "0.0.0.0:8190")

    def test_the_terminal(self):
        with tempfile.TemporaryDirectory() as folder:
            store, out = Store(Path(folder)/"db"), io.StringIO()
            devices.prepare(store)
            run = lambda **args: door.command(store, {"owners": ["me"]}, SimpleNamespace(**{"list": False, "remove": None, **args}), out)
            with patch.object(door, "WAY", "tailscale"), self.assertRaisesRegex(Problem, "No link created"):
                run()
            with patch.object(door, "WAY", "device"), patch.object(door, "ORIGIN", HTTPS):
                run()
                code = re.search(HTTPS+"/login#(.{14})\n", out.getvalue())[1]
                self.assertTrue(devices.redeem(store, code, "Chrome/1 Linux"))
                self.assertNotIn("▀", out.getvalue())  # Drawn only for eyes, not into a file.
                run(list=True)
                self.assertIn("1  Chrome · Linux", out.getvalue())
                with self.assertRaises(Problem):
                    run(remove="")
                run(remove="1")
                self.assertEqual(devices.listing(store), [])
                with self.assertRaises(Problem):
                    run(remove="x")

    def test_the_way_of_tailscale_does_not_come_here(self):
        self.assertIs(OwnerHandler.parse_request, server.Handler.parse_request)
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)/"db")
            with store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'device%'").fetchone()[0], 0)


PAGE = """
import {readFileSync} from "node:fs";
const element=()=>({hidden:true,value:"",textContent:"",innerHTML:"",focus(){},setAttribute(){}}),box=element(),button=element(),warning=element(),form={...element(),elements:{code:box},querySelector:s=>s==="button"?button:s==="output"?warning:element()},went=[];
const location={hash:process.argv[2],replace:to=>went.push(to)},history={replaceState:(a,b,to)=>{location.hash="";went.push("address "+to);}};
const answer={json:async()=>({known:process.argv[3]==="in"})};
// Sign-in is a classic script. Older WebViews lack Object.hasOwn.
delete Object.hasOwn;
const tongues=["zh","en"].map(value=>({...element(),value})),heading=element(),kept={...JSON.parse(process.argv[5]||"{}")};
const page={title:"Hub",documentElement:{dataset:{hub:"agents"}},querySelector:what=>what==="h1"?heading:form,querySelectorAll:()=>tongues};
const store={getItem:key=>kept[key]??null,setItem:(key,value)=>{kept[key]=value;}};
let read,reply;
const fetchPage=url=>url==="/login"?new Promise(resolve=>{reply=resolve;}):Promise.resolve(answer);
new Function("document","location","history","fetch","addEventListener","navigator","localStorage",readFileSync(process.argv[1],"utf8"))(page,location,history,fetchPage,(_,fn)=>{read=fn;},{language:process.argv[4]||"zh-CN"},store);
await new Promise(resolve=>setImmediate(resolve));  // Let the known-device check finish.
if(process.argv[3]==="paste"){
  location.origin="https://hub.example.com";
  const paste=text=>box.onpaste?.({clipboardData:{getData:()=>text},preventDefault(){}});
  paste("https://other.example.com/login#TEST-LINK-0001");
  if(box.value)throw Error("other address");
  paste('  "https://hub.example.com/login#TEST-LINK-0001"  ');
  if(reply)throw Error("submitted on paste");
}
if(process.argv[3]==="edit"){
  box.value="first";
  const pending=form.onsubmit({preventDefault(){}});
  reply({status:403,json:async()=>({error:"expired"})});
  await pending;
  const action=page.documentElement.lang==="en"?"Reload the page.":"\\u8bf7\\u5237\\u65b0\\u9875\\u9762\\u3002";
  if(!warning.textContent.endsWith(action)||warning.textContent.includes("expired"))throw Error("missing local warning");
  box.value="new";box.oninput?.();tongues[1].onclick();
  if(warning.textContent)throw Error("old warning on a new code");
}
if(process.argv[3]==="other-tab"){
  box.value="TEST-LINK-0001";
  const pending=form.onsubmit({preventDefault(){}});
  answer.json=async()=>({known:true});
  reply({status:403,json:async()=>({error:"expired"})});
  await pending;
}
if(process.argv[3]==="late"){
  box.value="first";
  const pending=form.onsubmit({preventDefault(){}});
  if(!button.disabled)throw Error("can submit again");
  location.hash="#TEST-LINK-0001";read();
  reply({status:403,json:async()=>({error:"expired"})});
  await pending;
}
const before=heading.textContent;tongues[1].onclick();
console.log(JSON.stringify(process.argv[4]&&process.argv[3]!=="edit"?{before,after:heading.textContent,title:page.title,lang:page.documentElement.lang,kept}:{went,code:box.value}));
"""


class PageTests(unittest.TestCase):
    def test_only_signed_in_html_gets_language_and_project_settings(self):
        with patch.dict(server.SETTINGS, {"page": "zh", "prompts": "en", "shown": "zh", "as_is": ["private-lab"]}):
            login = server.named((server.STATIC/"login.html").read_bytes(), None)
            self.assertNotRegex(login, b"data-(language|prompts|shown|as-is)=")
            self.assertNotIn(b"private-lab", login)
            page = server.named((server.STATIC/"ultra.html").read_bytes(), False)
            for field in (b'data-language="zh"', b'data-prompts="en"', b'data-shown="zh"', b'data-as-is="private-lab"'):
                self.assertIn(field, page)

    def opened(self, place, state, *more):
        done = subprocess.run(["node", "--input-type=module", "-e", PAGE, str(server.STATIC/"login.js"), place, state, *more], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_is_english_until_somebody_chooses(self):
        for browser, kept, before in (("zh-TW", "{}", "Sign in"), ("en-US", "{}", "Sign in"), ("zh", '{"agents-language":"en"}', "Sign in")):
            seen = self.opened("", "out", browser, kept)
            self.assertEqual((seen["before"], seen["after"], seen["title"], seen["lang"], seen["kept"]), (before, "Sign in", "Sign in · Hub", "en", {"agents-language": "en"}))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_paste_link(self):
        self.assertEqual(self.opened("", "paste"), {"went": [], "code": "TEST-LINK-0001"})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_edit_clears_the_old_code_warning(self):
        for language in ("zh", "en"):
            self.assertEqual(self.opened("", "edit", language)["code"], "new")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_another_tab_used_the_code_while_signing_in(self):
        self.assertEqual(self.opened("#chat/first", "other-tab")["went"], ["/ultra#chat/first"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_late_reply_keeps_the_new_link(self):
        self.assertEqual(self.opened("", "late")["code"], "TEST-LINK-0001")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_code_never_stays_in_the_address(self):
        opened = self.opened
        code = "7KQ2-M4XA-90TZ"
        self.assertEqual(opened("#"+code, "in")["went"], ["address /login", "/ultra"])
        self.assertEqual(opened("#"+code, "out"), {"went": ["address /login"], "code": code})
        self.assertEqual(opened("#chat/first", "in")["went"], ["/ultra#chat/first"])


class CodeTests(unittest.TestCase):
    def test_the_drawn_code_says_the_link(self):
        """Read back the way a phone does it. The drawing was also read by OpenCV once, for one link of each size."""
        for text in ("a", LOCAL+"/login#7KQ2-M4XA-90TZ", HTTPS+"/login#7KQ2-M4XA-90TZ", "x"*78, "y"*106):
            grid = qr.matrix(text)
            size, version = len(grid), (len(grid)-17)//4
            fixed = {(y, x) for y in range(size) for x in range(size) if y < 9 and (x < 9 or x > size-9) or y > size-9 and x < 9 or 6 in (y, x)
                     or version > 1 and abs(y-size+7) < 3 and abs(x-size+7) < 3}
            stream, up = "", True
            for right in [x for x in range(size-1, 0, -1) if x != 6][::2]:
                left = right-1
                for y in range(size)[::-1] if up else range(size):
                    stream += "".join(str(grid[y][x] ^ ((y+x) % 2 == 0)) for x in (right, left) if (y, x) not in fixed)
                up = not up
            length = int(stream[4:12], 2)
            self.assertEqual((stream[:4], bytes(int(stream[12+8*n:20+8*n], 2) for n in range(length)).decode()), ("0100", text))
            # Without a fault, the whole block is divided without a rest.
            words = [int(stream[at:at+8], 2) for at in range(0, 8*sum(qr.ROOM[version]), 8)]
            for power in qr.POWERS[:qr.ROOM[version][1]]:
                value = 0
                for word in words:
                    value = qr.times(value, power) ^ word
                self.assertEqual(value, 0)
        self.assertIsNone(qr.matrix("z"*107))
        drawn = qr.terminal("a").split("\n")
        self.assertEqual((len(drawn), {len(line) for line in drawn}), (15, {29+len("\033[30;107m\033[0m")}))


if __name__ == "__main__":
    unittest.main()
