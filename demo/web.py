"""The server of the demo: the real one of hub/server.py and controller/gateway.py on 127.0.0.1, without login. With --address the
private network can hand on requests as well, and only for the owners of this installation."""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import socketserver
import threading
from urllib.parse import urlsplit

from controller import door
from controller.gateway import OwnerHandler
from hub import devices, server
from hub.store import Problem
from . import clock, content, words

PAGE = Path(__file__).resolve().parent/"page"
EXTRA = {"/demo.js": "text/javascript", "/demo.css": "text/css"}
# The picture behind each workspace. Moving ones are not part of the repository, so all stand still.
WALLS = {"host": "salt-mirror", "weather": "mountain-break", "journal": "dunes-river", "pixel": "lava-aurora"}

# What demo/page/alone.js and start.js say when the page stands without this server, see record.py.
ALONE = {
    "cannot": "This trial page has no server behind it. Try this step in a real installation.",
    "sent": "The decision has already reached the chat and cannot be undone. To change it, write one more line there.",
    "settled": "This one has been answered already.",
    "question": "Write down your question first.",
    "folder": "Name the folder with 2 to 24 small letters, digits or hyphens. Begin with a letter.",
    "taken": "This name is taken. Please choose another one.",
    "missing": "This entry was not found.",
    "newer": "This entry was changed elsewhere just now. Refresh, then change it.",
    "empty": "Something is still empty. Fill it in, then save.",
    "percent": "The share that is used lies between 0 and 100 percent.",
    "reset": "The reset has to be within the next 8 days.",
    "sign": "The demo has no sign-in. Try this step in a real installation.",
    "picture": "There is no small picture here.",
    "shift": "The AI was changed just now. Look who is on duty.",
    "part": "This trial page does not have this part.",
    "starting": "It is still starting. Please wait a few seconds.",
    "speech": "This trial page does not recognize speech. Please type instead.",
    "files": "This trial page cannot take files. Please write instead.",
    "wrong": "Something went wrong on this trial page.",
    "close": "Got it",
    "again": "Start again",
    "note": "This is a demo with invented projects, chats and numbers. Click and write what you like. Nothing you type leaves this page.",
    "mark": "Demo",
    "about": "The projects, chats and numbers here are invented. No AI or account is connected.",
}


class Handler(OwnerHandler):
    def local(self):
        """Where the page has to come from: opened on this computer, or by an owner at the private address. Another web page in the
        same browser cannot reach it, also not by a name of its own that leads to 127.0.0.1."""
        port, address, given = self.server.server_address[1], self.server.address, self.headers.get_all
        host = given("Host", [])
        if any(name.lower().startswith(("x-forwarded-", "tailscale-")) for name in self.headers):
            known = address and host == [address] and given("X-Forwarded-Host", [address]) == [address] and given("X-Forwarded-Proto") == ["https"]
            login = given("Tailscale-User-Login", [])
            return "https://"+address if known and len(login) == 1 and login[0] in self.server.owners else None
        return "http://"+host[0] if host in ([f"127.0.0.1:{port}"], [f"localhost:{port}"]) else None

    def who(self):
        if not self.local() or self.command != "GET" and self.headers.get_all("X-Hub", []) != ["1"]:
            raise Problem(403, "The demo only opens on this computer.")
        return content.ME

    def trust(self):
        if not (page := self.local()) or self.headers.get_all("Origin") != [page]:
            raise Problem(403, "The demo only opens on this computer.")

    def do_GET(self):
        path = urlsplit(self.path).path
        self.cacheable = False
        if path in EXTRA:
            data = (PAGE/path[1:]).read_bytes()
            if path == "/demo.js":
                data = b"const START="+json.dumps({"now": clock.now(), "still": clock.still is not None, "run": self.server.run, "again": bool(self.server.address),
                                                           "mark": words.mark()}).encode()+b";\n"+data
            return self.reply(200, data, EXTRA[path])
        if path in ("/ultra", "/studio.html", "/studio", "/tasks"):
            self.server.stage.first_look()
            page = server.named((server.STATIC/"ultra.html").read_bytes(), self.server.store).replace(door.BOOT, door.MARK+door.BOOT, 1)
            page = page.replace(b'<html ', b'<html data-language="'+self.server.language.encode()+b'" ', 1)
            return self.reply(200, page.replace(b'<script src="/boot.js">', b'<link rel="stylesheet" href="/demo.css">\n<script src="/demo.js"></script>\n'
                                                b'<script src="/boot.js">', 1), "text/html")
        if path == "/img/bg/index.json":
            return self.reply(200, self.server.pictures)
        if path == "/login/devices":
            return self.reply(200, door.listing(self.server.store, 1))
        super().do_GET()

    def do_POST(self):
        if self.path == "/demo/again" and self.server.address:
            try:
                self.trust()
            except Problem as exc:
                return self.reply(exc.status, {"error": str(exc)})
            # The service starts it again, with a new story.
            self.reply(200, {"ok": True})
            return threading.Thread(target=self.server.shutdown).start()
        if self.path == "/controller/wallpaper":
            return self.reply(403, {"error": "Pictures cannot be uploaded in the demo."})
        if self.path == "/controller/plugins":
            return self.reply(409, {"error": "The demo is connected to no AI, so it translates nothing. Try this step in a real installation."})
        if self.path != "/login/devices":
            return super().do_POST()
        # Names can be changed and the others removed. The demo has no sign-in that a new device could use.
        try:
            self.trust()
            body = self.body()
            if body.get("op") not in ("name", "remove") or body.get("id") == 1:
                raise Problem(409, "The demo has no sign-in. Try this step in a real installation.")
            self.reply(200, door.change(self.server.store, "", 1, body))
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except ValueError:
            self.reply(400, {"error": "Invalid input"})

    body = door.DeviceHandler.body


def known(store, now):
    """Invented devices for the settings. The first one is the browser that looks."""
    devices.prepare(store)
    day = 86400
    with store.db(True) as db:
        db.executemany("INSERT INTO devices(key,name,made,used) VALUES(?,?,?,?)", [
            ("one", "Chrome · Windows", now-41*day, now), ("two", "Safari · iPhone", now-40*day, now-3*3600), ("three", "Firefox · Linux", now-12*day, now-6*day)])


def pictures():
    index = json.loads((server.STATIC/"img/bg/index.json").read_text())
    for picture in index["pictures"]:
        for name in ("films", "acts"):
            picture.pop(name, None)
        for shape in "pl":
            picture.get(shape, {}).pop("video", None)
    index["defaults"] = WALLS
    return index


class Site:
    """The handler also serves in-memory requests while recording, without a socket."""
    def __init__(self, port, stage, run, address, owners, language):
        self.address, self.owners, self.language = address, owners, language
        self.store, self.cfg, self.stage, self.run, self.pictures = stage.store, stage.cfg, stage, run, pictures()
        known(self.store, clock.now())
        self.server_port = port
        self.server_address = ("127.0.0.1", port)


class Server(Site, ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 512  # One page asks for more than twenty files at once.

    def __init__(self, port, stage, run, address="", owners=(), language="en"):
        super().__init__(port, stage, run, address, owners, language)
        ThreadingHTTPServer.__init__(self, self.server_address, Handler)

    def server_bind(self):
        # The usual one asks the network for the name of this computer.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address
