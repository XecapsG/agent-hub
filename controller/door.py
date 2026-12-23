"""The sign-in `device`: one person, their own server, each computer lets itself in with a key of its own (hub/devices.py).

Every request passes parse_request() below before anything else of the Hub sees it: first place(), whether it came by way of the
address in the settings and from a page of the Hub, then the key in its cookie. Nothing that a proxy says about a person counts.
The way `tailscale` never comes here.
"""
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import re
import socket
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit

from hub import devices, qr
from hub.names import BRAND, ORIGIN, SLUG, WAY
from hub.server import ASSETS, MOVED, PUBLIC, STATIC, Handler, entry, named, serve as run
from hub.store import Problem, require
from .gateway import OwnerHandler

DAYS = 400  # That long a browser keeps the cookie at most. Every visit starts the time again.
# Connections without a key that may be open together, and the seconds each of them has for everything. The oldest makes room for a new
# one, so a crowd of silent ones does not keep the owner out: a browser says who it is within a moment.
STRANGERS, PATIENCE = 200, 60
SLOW = 20000  # Bytes a second. A device that sends its request more slowly than this, on the whole, is cut off.
BUSY = "The database is busy. Try again."
ASTRAY = "Open the Hub at the address in config/hub.json. A proxy has to pass on Host and X-Forwarded-Proto: https."
LOOK = 3  # Seconds until a device that was removed in the terminal is cut off.
# What a stranger may read: the sign-in page and the icons. A browser asks for the manifest without a cookie.
OPEN = {**PUBLIC, "/login": ("login.html", "text/html"), "/login.css": ("login.css", "text/css"), "/login.js": ("login.js", "text/javascript"),
        "/login-chinese.js": ("login-chinese.js", "text/javascript"),
        **{path: ASSETS[path] for path in ("/app.webmanifest", "/app-192.png", "/app-512.png")}}
# Tells the page that it has devices to show.
MARK = b'<meta name="sign-in" content="device">\n<link rel="stylesheet" href="/devices.css">\n'
BOOT = b'<script src="/boot.js">'


def listen(origin, owners, tcp=None):
    """Where to listen: 127.0.0.1:PORT, or None for the UNIX socket. Refuses what would carry the key in the open."""
    def fits(ok, what):
        if not ok:
            raise ValueError("config/hub.json is wrong: "+what)
    fits(len(owners) == 1, "with the sign-in `device` there is one person, so owners holds one name.")
    local = re.fullmatch(r"http://(127\.0\.0\.1:([1-9][0-9]{0,4}))", origin)
    fits(local and int(local[2]) <= 65535 or re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(:[1-9][0-9]{0,4})?", origin),
         "with the sign-in `device`, address is https://NAME, or http://127.0.0.1:PORT for this server alone or an SSH tunnel. Plain http is not for other computers.")
    fits(not origin.endswith(":443" if origin.startswith("https") else ":80"), "leave the usual port 443 or 80 out of address, because a browser does not send it.")
    if local:
        if tcp not in (None, local[1]):
            raise ValueError(f"--tcp has to be the same as address in config/hub.json: {local[1]}")
        return local[1]
    return tcp


class Door:
    """What the running server knows besides the database: open connections, the last use of each device, and who guessed."""

    def __init__(self, store, origin):
        self.store, self.origin, self.host, self.https = store, origin, urlsplit(origin).netloc, origin.startswith("https://")
        # `__Host-`: no other host can set it. The end tells installations apart, because ports do not separate cookies.
        self.cookie = "__Host-"*self.https+SLUG+"-device-"+devices.prepare(store)
        # Each open connection, oldest first, with the hash of the key it has shown and the moment when its request has to be complete.
        self.lock, self.open, self.seen = threading.Lock(), {}, {}

    def baked(self, key):
        return ("Set-Cookie", f"{self.cookie}={key}; Path=/; Max-Age={DAYS*86400 if key else 0}; HttpOnly; SameSite=Strict"+("; Secure" if self.https else ""))

    def keys(self, headers):
        """More than one only when somebody else has put one of the same name beside ours."""
        pairs = (part.strip().partition("=") for line in headers.get_all("Cookie", []) for part in line.split(";"))
        return [value for name, _, value in pairs if name == self.cookie and value][:5]

    def enter(self, connection):
        with self.lock:
            self.open[connection] = None, time.monotonic()+PATIENCE
            crowd = [link for link, (mark, _) in self.open.items() if not mark][:-STRANGERS]
        for link in crowd:
            end(link)

    def known(self, connection, keys, due=None):
        """The key and the row of the device that asks. Its connection is noted before the look into the database: whoever removes
        the device deletes first and cuts then, so no request slips through between the two."""
        for key in keys:
            mark = devices.digest(key)
            with self.lock:
                before = self.open.get(connection)
                self.open[connection] = mark, due
            row = devices.find(self.store, mark)
            if row:
                if abs(time.time()-row["used"]) > 300:
                    with self.lock:
                        self.seen[row["id"]] = time.time()
                return key, row
            with self.lock:
                self.open[connection] = before or (None, due)
        return None, None

    def leave(self, connection):
        with self.lock:
            self.open.pop(connection, None)

    def complete(self, connection):
        """The request is here. The answer may take as long as it likes, also days."""
        with self.lock:
            if connection in self.open:
                self.open[connection] = self.open[connection][0], None

    def cut(self):
        """Ends every connection whose device is no longer there."""
        with self.lock:
            links = [(link, mark) for link, (mark, _) in self.open.items() if mark]
        left = devices.marks(self.store) if links else ()
        for link, mark in links:
            if mark not in left:
                end(link)

    def tidy(self):
        """Ends every connection that has had its time. The limit of http.server begins anew with each byte."""
        now = time.monotonic()
        with self.lock:
            late = [link for link, (_, due) in self.open.items() if due and due < now]
        for link in late:
            end(link)

    def note(self):
        """The last use is written here, so that no request has to wait for another writer."""
        with self.lock:
            seen, self.seen = self.seen, {}
        try:
            if seen:
                devices.used(self.store, seen)
        except sqlite3.Error:
            with self.lock:
                self.seen = {**seen, **self.seen}

    def keep(self):
        while True:
            time.sleep(LOOK)
            for step in (self.tidy, self.cut, self.note):
                try:
                    step()
                except Exception as exc:  # Whatever it is, the next round comes.
                    print("devices:", step.__name__, type(exc).__name__, file=sys.stderr, flush=True)


def end(connection):
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # It has ended by itself.


class Body:
    """What a signed-in device sends after its headers. After every piece the device is looked up again, so a request that was begun before
    a removal and finished after it is refused. Every changing route of the Hub reads its body before it does anything. A write that
    had passed its last look when the removal came is still stored. What gives a new way in looks again inside the write, see writing()."""

    def __init__(self, handler, length):
        self.handler, self.source, self.left = handler, handler.rfile, length

    def read(self, size=-1):
        data = self.source.read(self.left if size < 0 else min(size, self.left))
        self.left -= len(data)
        try:
            there = devices.find(self.handler.door.store, devices.digest(self.handler.key))
        except sqlite3.Error:
            raise Problem(503, BUSY) from None
        if not there:
            raise Problem(401, devices.GONE)
        if not self.left:
            self.handler.door.complete(self.handler.connection)
        return data

    def close(self):
        self.source.close()


class DeviceHandler(OwnerHandler):
    door, extra = None, ()

    def setup(self):
        super().setup()
        self.door.enter(self.connection)

    def finish(self):
        self.door.leave(self.connection)
        super().finish()

    def end_headers(self):
        for name, value in self.extra:
            self.send_header(name, value)
        super().end_headers()

    @contextmanager
    def told(self):
        """What goes wrong inside is the answer."""
        try:
            yield
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except (ValueError, RecursionError):
            self.reply(400, {"error": "Invalid input"})
        except sqlite3.Error:
            self.reply(503, {"error": BUSY})

    def place(self):
        """Refuses what did not come by way of the address in the settings, and what a page of somebody else has sent."""
        door, h = self.door, self.headers
        host, named_, scheme = (h.get_all(name, []) for name in ("Host", "X-Forwarded-Host", "X-Forwarded-Proto"))
        if door.https:
            # A proxy passes the name on as it is, or, like Tailscale Serve, as localhost with the true one beside it.
            right = scheme == ["https"] and (host == [door.host] and named_ in ([], [door.host]) or host == ["localhost"] and named_ == [door.host])
        else:
            right = host == [door.host] and not any(h.get_all(name) for name in ("X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-For", "Forwarded"))
        if not right:
            raise Problem(403, ASTRAY)
        site = h.get_all("Sec-Fetch-Site", ["same-origin"])
        if self.command == "GET":
            # A link on another page may lead here. Such a page may not load anything from here into itself.
            right = site in (["same-origin"], ["none"]) or h.get_all("Sec-Fetch-Mode") == ["navigate"]
        else:
            right = site == ["same-origin"] and h.get_all("Origin") == [door.origin] and h.get_all("X-Hub") == ["1"]
        if not right:
            raise Problem(403, "Only requests from the pages of this site are accepted.")

    def parse_request(self):
        # The one of http.server. The one of hub/server.py in between asks for the login of Tailscale.
        if not super(Handler, self).parse_request():
            return False
        self.cacheable = False
        with self.told():
            path = urlsplit(self.path).path
            try:
                self.place()
            except Problem as exc:
                if self.command != "GET" or path != "/login" and path not in MOVED and not self.page(path):
                    raise
                # For a person who is still setting it up.
                self.reply(403, str(exc).encode(), "text/plain")
                return False
            if self.command == "GET" and path in OPEN:
                filename, mime = OPEN[path]
                content = (STATIC/filename).read_bytes()
                self.reply(200, named(content) if filename in ("login.html", "app.webmanifest") else content, mime)
                return False
            if self.command == "POST" and path == "/login":
                self.sign_in()
                return False
            length = re.fullmatch("[0-9]{1,12}", self.headers.get("Content-Length", "")) if self.command != "GET" else None
            length = int(length[0]) if length else 0
            due = time.monotonic()+PATIENCE+length/SLOW if self.command != "GET" else None
            self.key, self.device = self.door.known(self.connection, self.door.keys(self.headers), due)
            if self.command == "GET" and path == "/login/known":
                self.reply(200, {"known": bool(self.device)})
            elif self.device:
                self.actor = self.server.cfg["owners"][0]
                if self.command != "GET":
                    self.rfile = Body(self, length)
                return True
            elif self.command == "GET" and (path in MOVED or self.page(path)):
                self.extra = [("Location", "/login")]
                self.reply(302, b"", "text/plain")
            else:
                raise Problem(401, devices.GONE)
        return False

    def trust(self):
        """parse_request() has checked the key already. The place is checked once more, right before a message goes to an AI."""
        self.place()

    def page(self, path):
        return entry(path, self.server.cfg) == ASSETS["/ultra"]

    def body(self):
        h = self.headers
        lengths = h.get_all("Content-Length", [])
        require(h.get_all("Content-Type") == ["application/json"] and not h.get_all("Transfer-Encoding") and len(lengths) == 1
                and re.fullmatch("[0-9]{1,3}", lengths[0]))
        body = json.loads(self.rfile.read(int(lengths[0])))
        require(isinstance(body, dict))
        return body

    def sign_in(self):
        body = self.body()
        require(set(body) == {"code"} and isinstance(body["code"], str))
        key = devices.redeem(self.server.store, body["code"], self.headers.get("User-Agent", ""), self.door.keys(self.headers))
        if not key:
            raise Problem(403, "This code is wrong, used up or older than ten minutes. Get a new one.")
        self.extra = [self.door.baked(key)]
        self.reply(200, {})

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.page(path):
            self.extra = [self.door.baked(self.key)]
            return self.reply(200, named((STATIC/"ultra.html").read_bytes()).replace(BOOT, MARK+BOOT, 1), "text/html")
        if path == "/login/devices":
            with self.told():
                self.reply(200, listing(self.server.store, self.device["id"]))
            return
        super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path != "/login/devices":
            return super().do_POST()
        with self.told():
            body = self.body()
            answer = change(self.server.store, self.door.origin, self.device["id"], body)
            if body["op"] in ("remove", "leave") and not devices.find(self.server.store, devices.digest(self.key)):
                self.extra = [self.door.baked("")]
            try:
                self.reply(200, answer)
            finally:
                if body["op"] in ("remove", "leave"):
                    self.door.cut()


def listing(store, here):
    return {"devices": devices.listing(store, here), "waiting": devices.waiting(store)}


def change(store, origin, here, body):
    """What the part Devices of the settings can do. The demo uses it too."""
    op = body.get("op")
    require(op in ("add", "name", "remove", "leave") and set(body) == {"op"}|{"name": {"id", "name"}, "remove": {"id"}}.get(op, set()))
    if op == "add":
        code = devices.make_code(store, here)
        link = origin+"/login#"+code
        return {"link": link, "code": code, "minutes": devices.LIFE//60, "qr": qr.matrix(link)}
    if op == "name":
        devices.rename(store, body["id"], body["name"], here)
    elif op == "remove":
        devices.remove(store, devices.numbered(body["id"]), here)
    else:
        devices.remove(store, None, here)
    return listing(store, here)


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 512  # As in UnixServer.


def serve(store, cfg, tcp=None):
    tcp = listen(ORIGIN, cfg["owners"], tcp)
    door = Door(store, ORIGIN)
    threading.Thread(target=door.keep, daemon=True).start()
    handler = type("Entrance", (DeviceHandler,), {"door": door})
    run(store, cfg, tcp, unix_handler=handler, local=lambda place: LocalServer(place, handler))


def command(store, cfg, args, out=sys.stdout):
    """`bin/hub login`: a link for a new device, the list, or the way to throw one out. Works without the server and any device."""
    require(WAY == "device", "This server does not use bin/hub login: sign_in in config/hub.json is not device.")
    listen(ORIGIN, cfg["owners"])
    devices.prepare(store)
    if args.remove:
        require(args.remove == "all" or re.fullmatch("[1-9][0-9]{0,15}", args.remove), "Give a number from --list, or all.")
        devices.remove(store, None if args.remove == "all" else int(args.remove))
    if args.remove or args.list:
        rows = [f"{row['id']}  {row['name']}  last used {time.strftime('%Y-%m-%d %H:%M', time.localtime(row['used']))}" for row in devices.listing(store)]
        print("\n".join(rows) or "No device is signed in.", file=out)
        return 0
    code = devices.make_code(store)
    link = ORIGIN+"/login#"+code
    print(f"Open this link on the computer or phone that you want to sign in. It works once, for {devices.LIFE//60} minutes, and the device is remembered:"+f"\n\n  {link}\n", file=out)
    if out.isatty() and (drawn := qr.terminal(link)):
        print(drawn+"\n", file=out)
    print(f"Or open {ORIGIN}/login and type the code {code}. {BRAND} has to be running.", file=out)
    return 0
