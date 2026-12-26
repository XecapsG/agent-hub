"""The owner's own wallpapers: what is let in, where it lies, and the one list that everybody reads."""
import base64
import json
from pathlib import Path
import re
import socket
import struct
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import door
from empty_db import fresh_store
from hub import colours, devices, look, server, wallpapers
from hub.store import Problem, Store

ORIGIN = "https://box.example.net:8443"
coded = lambda data: base64.b64encode(data).decode()


def webp(width, height, more=b""):
    """The first bytes of a WebP of this size. Nothing here draws it."""
    frame = b"\0\0\0\x9d\x01\x2a"+struct.pack("<HH", width, height)+more
    return b"RIFF"+struct.pack("<I", 12+len(frame))+b"WEBPVP8 "+struct.pack("<I", len(frame))+frame


def body(**change):
    return {"title": "Agate river", "large": coded(webp(2560, 1440)), "small": coded(webp(480, 270)), "raw": coded(bytes((40, 60, 200))*3600), **change}


class Wallpapers(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"hub.sqlite3")
        self.folder = self.root/"wallpapers"

    def files(self):
        return sorted(path.name for path in self.folder.iterdir()) if self.folder.exists() else []

    def test_face_zero_survives_a_change_in_another_tab(self):
        look.route(self.store, "owner", "POST", {"lead": {"codex": 0}})
        choice = look.route(self.store, "owner", "POST", {"lead": {"claude": 1}})["choice"]
        self.assertEqual(choice["lead"], {"codex": 0, "claude": 1})

    def test_sync_error_keeps_the_picture_out_of_the_daily_list(self):
        for step in range(4):
            with self.subTest(step=step), patch("os.fsync", side_effect=[None]*step+[OSError(28, "full")]):
                with self.assertRaises(OSError):
                    wallpapers.add(self.store, body())
                self.assertEqual(wallpapers.own(self.store), [])
                self.assertEqual(self.files(), [])

    def test_failed_add_keeps_a_file_that_was_already_there(self):
        self.folder.mkdir()
        old = self.folder/"own-123456789abc-l-small.webp"
        old.write_bytes(b"old")
        with patch.object(wallpapers.secrets, "token_hex", return_value="123456789abc"), self.assertRaises(FileExistsError):
            wallpapers.add(self.store, body())
        self.assertEqual(self.files(), [old.name])
        self.assertEqual(old.read_bytes(), b"old")

    def test_a_picture_joins_the_list_at_its_end_in_the_form_of_the_others(self):
        first, second = (wallpapers.add(self.store, body(title=title))["picture"] for title in ("one", "two"))
        listed = wallpapers.walls(self.store)
        built = json.loads(wallpapers.INDEX.read_text())["pictures"]
        self.assertEqual(listed["pictures"], [*built, first, second])
        self.assertRegex(first["id"], "^own-[0-9a-f]{12}$")
        self.assertTrue(look.PICTURE.fullmatch(first["id"]))
        self.assertEqual((first["l"], first["who"], "p" in first), ({"v": 1, "x": 50, "y": 50, "ratio": 1.778}, [], False))
        self.assertEqual(self.files(), sorted(f"{p['id']}-l{end}.webp" for p in (first, second) for end in ("", "-small")))
        self.assertEqual({path.stat().st_mode & 0o777 for path in self.folder.iterdir()}, {0o600})
        tall = wallpapers.add(self.store, body(large=coded(webp(1080, 1920)), small=coded(webp(270, 480))))["picture"]
        self.assertEqual((tall["p"]["ratio"], "l" in tall), (.562, False))

    def test_small_grey_text_can_be_read_on_the_colours_of_any_picture(self):
        rgb = lambda text: tuple(int(text[n:n+2], 16)/255 for n in (1, 3, 5))
        for colour in ((255, 255, 255), (0, 0, 0), (255, 230, 0), (250, 120, 180), (20, 200, 90)):
            found = wallpapers.add(self.store, body(raw=coded(bytes(colour)*3600)))["picture"]["palette"]
            self.assertGreater(colours.contrast(rgb(found["surface"]), rgb(colours.MUTED)), 4.5, colour)
            self.assertGreater(colours.contrast(rgb(found["surface"]), rgb(found["glow"])), 4.5, colour)

    def test_only_two_webp_files_that_belong_together_are_let_in(self):
        png = coded(b"\x89PNG\r\n\x1a\n"+b"\0"*40)
        for change in ({"large": png}, {"small": png}, {"large": coded(webp(700, 400))}, {"large": coded(webp(2561, 1440))}, {"small": coded(webp(481, 270))},
                       {"small": coded(webp(270, 480))}, {"large": coded(webp(2560, 0))}, {"large": coded(b"RIFF    WEBP")}, {"large": ""}, {"large": None},
                       {"raw": coded(b"\0"*10)}, {"raw": 5}, {"title": 5}, {"title": None}, {"id": "own-000000000000"}):
            with self.subTest(change), self.assertRaises(Problem) as told:
                wallpapers.add(self.store, body(**change))
            self.assertEqual(told.exception.status, 400)
        for change in ({"large": "not base64!"}, {"raw": "ü"}):
            with self.assertRaises(ValueError):
                wallpapers.add(self.store, body(**change))
        for wrong in ([], None, {}, {"title": "x"}):
            with self.assertRaises(Problem):
                wallpapers.add(self.store, wrong)
        self.assertEqual((self.files(), wallpapers.own(self.store)), ([], []))

    def test_a_title_is_one_short_line_and_never_a_path(self):
        for given, kept in (("../../etc/passwd", ".. .. etc passwd"), ("a\n\tb\0c\u202ed", "a b c d"), ("é"*50, "é"*30), ("  ", "My wallpaper"), ("", "My wallpaper"),
                            ("<b>Lake</b>", "b Lake b"), ('C:\\x|y?"z*', "C x y z")):
            self.assertEqual(wallpapers.named(given), kept)

    def test_there_is_room_for_so_many_and_a_refused_one_leaves_nothing(self):
        with patch.object(wallpapers, "MOST", 2):
            for _ in range(2):
                wallpapers.add(self.store, body())
            before = self.files()
            with self.assertRaises(Problem) as told:
                wallpapers.add(self.store, body())
        self.assertEqual((told.exception.status, self.files()), (413, before))
        with patch.object(wallpapers, "ROOM", 100), self.assertRaises(Problem):
            wallpapers.add(self.store, body())
        with patch.object(wallpapers.os, "open", side_effect=OSError("full")), self.assertRaises(OSError):
            wallpapers.add(self.store, body())
        self.assertEqual(self.files(), before)

    def test_only_a_name_of_the_list_leads_to_a_file(self):
        ident = wallpapers.add(self.store, body())["picture"]["id"]
        (self.folder/"own-ffffffffffff-l.webp").write_bytes(b"left over")
        self.assertEqual(wallpapers.file(self.store, ident+"-l"), webp(2560, 1440))
        self.assertEqual(wallpapers.file(self.store, ident+"-l-small"), webp(480, 270))
        for name in (ident+"-p", ident, "own-ffffffffffff-l", "own-"):
            self.assertIsNone(wallpapers.file(self.store, name))

    def test_a_link_cannot_replace_a_listed_picture(self):
        name = wallpapers.add(self.store, body())["picture"]["id"]+"-l"
        place = self.folder/(name+".webp")
        moved = place.rename(self.root/"moved.webp")
        place.symlink_to(moved)
        self.assertIsNone(wallpapers.file(self.store, name))

    def test_add_refuses_a_linked_folder(self):
        moved = self.root/"moved"
        moved.mkdir()
        self.folder.symlink_to(moved)
        with self.assertRaises(OSError):
            wallpapers.add(self.store, body())
        self.assertEqual(list(moved.iterdir()), [])

    def test_an_own_picture_can_be_taken_out_and_put_back_like_any_other(self):
        ident = wallpapers.add(self.store, body())["picture"]["id"]
        look.route(self.store, "me", "POST", {"gone": {ident: True}})
        self.assertEqual(look.deleted(self.store, ["me"]), [{"id": ident, "title": "Agate river"}])
        self.assertEqual(len(self.files()), 2)
        look.route(self.store, "me", "POST", {"gone": {ident: None}})
        self.assertEqual(look.deleted(self.store, ["me"]), [])


class Entrance(unittest.TestCase):
    """The same through the door that a browser uses."""
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        devices.prepare(self.store)
        self.door = door.Door(self.store, ORIGIN)
        self.web = server.UnixServer(str(self.root/"web.sock"), type("Entrance", (door.DeviceHandler,), {"door": self.door}))
        self.web.cfg, self.web.store = {"owners": ["me"], "ultra_default": True}, self.store
        thread = threading.Thread(target=self.web.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.web.shutdown)
        self.key = re.search("=([^;]+);", dict(self.ask("POST", "/login", {"code": devices.make_code(self.store)}).heads)["Set-Cookie"])[1]

    def ask(self, method, path, given=None, key=None, change=(), send=True):
        # Without `send` only the head goes out: whoever is refused there is refused unread.
        data = json.dumps(given).encode() if method == "POST" else b""
        fields = {"Host": "box.example.net:8443", "X-Forwarded-Proto": "https", "X-Forwarded-For": "2001:db8::7"}
        fields |= {"Cookie": f"{self.door.cookie}={key}"} if key else {}
        if method == "POST":
            fields |= {"X-Hub": "1", "Content-Type": "application/json", "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", "Content-Length": len(data)}
        fields |= dict(change)
        with socket.socket(socket.AF_UNIX) as link:
            link.settimeout(5)
            link.connect(str(self.root/"web.sock"))
            head = "\r\n".join([f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in fields.items() if v is not None)])+"\r\n\r\n"
            link.sendall(head.encode()+(data if send else b""))
            with link.makefile("rb") as file:
                head, _, data = file.read().partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        return SimpleNamespace(code=int(lines[0].split()[1]), data=data, heads=[tuple(line.split(": ", 1)) for line in lines[1:]])

    def test_from_the_browser_to_the_list_and_back(self):
        got = self.ask("POST", "/controller/wallpaper", body(), self.key)
        self.assertEqual(got.code, 200, got.data)
        ident = json.loads(got.data)["picture"]["id"]
        listed = json.loads(self.ask("GET", "/img/bg/index.json", key=self.key).data)
        self.assertEqual((listed["pictures"][-1]["id"], listed["add"]), (ident, True))
        served = self.ask("GET", f"/img/bg/{ident}-l.webp", key=self.key)
        self.assertEqual((served.code, dict(served.heads)["Content-Type"], served.data), (200, "image/webp", webp(2560, 1440)))
        for path in (f"/img/bg/{ident}-p.webp", "/img/bg/own-ffffffffffff-l.webp", "/img/bg/own-..%2F..%2Fhub-l.webp", "/img/bg/own-../hub.sqlite3"):
            self.assertEqual(self.ask("GET", path, key=self.key).code, 404, path)
        self.assertNotEqual(self.ask("GET", f"/img/bg/{ident}-l.webp").code, 200)

    def test_nobody_else_and_no_other_page_gets_in(self):
        post = lambda key=self.key, **change: self.ask("POST", "/controller/wallpaper", body(), key, {k.replace("_", "-"): v for k, v in change.items()}, send=False).code
        self.assertEqual((post(None), post("x"*43)), (401, 401))
        self.assertEqual((post(X_Hub=None), post(Origin="https://evil.example"), post(Sec_Fetch_Site="cross-site")), (403,)*3)
        self.assertEqual(post(Content_Type="text/plain"), 400)
        self.assertEqual(wallpapers.own(self.store), [])

    def test_a_body_that_is_too_large_is_refused_unread(self):
        got = self.ask("POST", "/controller/wallpaper", body(), self.key, {"Content-Length": wallpapers.BODY+1}, send=False)
        self.assertEqual(got.code, 413)
        self.assertEqual(self.ask("POST", "/controller/wallpaper", body(), self.key, {"Content-Length": "-1"}, send=False).code, 400)


if __name__ == "__main__":
    unittest.main()
