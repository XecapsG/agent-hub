"""Fixed-route HTTP API shared by the UNIX and loopback transports."""
import gzip
import hashlib
import io
import json
import os
import re
import socket
import socketserver
import sqlite3
import stat
import struct
import sys
import threading
import traceback
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import alignment, asks, client, collaboration, contexts, engines, files, health, look, machine, pictures, plugins, reports, rules, targets, usage, wallpapers
from .config import StartupError, either
from .dashboard import Sampler, mark_boot, web_dashboard
from .extras import coded, owner_pages
from .names import BRAND, HOSTNAME, ORIGIN, RUN, SETTINGS, SLUG
from .store import Problem, require

# Addresses of pages that /ultra has replaced. The browser keeps the part after the #.
MOVED = ("/", "/collaboration")
ASSETS = {"/app.css": ("app.css", "text/css")}
for module in ("ui.js", "clock.js", "views.js", "plan.js", "chat.js", "lane.js", "dictation.js", "hearing.js", "prompts.js", "recorder.js", "uploads.js", "timeline.js", "attention.js", "shown.js", "media.js", "rules.js", "accounts.js", "usage.js", "usage-sums.js", "contexts.js", "pictures.js", "newproject.js", "shift.js", "plugins.js"):
    ASSETS["/"+module] = (module, "text/javascript")
ASSETS["/ultra"] = ("ultra.html", "text/html")
for module in ("boot.js", "putaway.js", "ultra.js", "ultra-host.js", "ultra-viewer.js", "look.js", "motion.js", "scenes.js", "backgrounds.js", "faces.js", "load.js", "repos.js", "files.js", "mcp.js", "ultra.css", "load.css", "repos.css", "files.css"):
    ASSETS["/"+module] = (module, "text/css" if module.endswith(".css") else "text/javascript")
for module in ("reports.js", "places.js", "asks.js", "drafts.js", "stop.js", "chatlist.js", "chat-history.js", "reports.css"):
    ASSETS["/"+module] = (module, "text/css" if module.endswith(".css") else "text/javascript")
ASSETS["/app.webmanifest"] = ("app.webmanifest", "application/manifest+json")
for module in ("settings.js", "cloud.js", "asked.js", "locks.js", "locks.css", "floating.js", "helper.js", "spring.js", "film.js", "touch.js", "phone.js", "manner.js", "sparks.js", "ring.js", "desktop.js", "devices.js", "glass.js", "floating.css", "ring.css", "devices.css", "phone.css"):
    ASSETS["/"+module] = (module, "text/css" if module.endswith(".css") else "text/javascript")
for size in ("192", "512"):
    ASSETS[f"/app-{size}.png"] = (f"img/app-{size}.png", "image/png")
ASSETS["/pieces.js"], ASSETS["/pieces.css"] = ("pieces.js", "text/javascript"), ("pieces.css", "text/css")
ASSETS["/shift.css"] = ("shift.css", "text/css")
ASSETS["/thumbs.js"], ASSETS["/thumbs.css"] = ("thumbs.js", "text/javascript"), ("thumbs.css", "text/css")
ASSETS["/overview.js"], ASSETS["/overview.css"] = ("overview.js", "text/javascript"), ("overview.css", "text/css")
for module in ("lang.js", "chinese.js", "brief.js", "health.js", "switcher.js", "brief.css", "health.css", "switcher.css"):
    ASSETS["/"+module] = (module, "text/css" if module.endswith(".css") else "text/javascript")


# Optional modules of one installation. Without the folder private/ the page never asks for them.
OWN = Path(__file__).resolve().parent.parent/"private"
if targets.CODED:
    ASSETS["/ultra-studio.js"] = (OWN/"ultra-studio.js", "text/javascript")
    ASSETS["/own-replies.js"] = (OWN/"own-replies.js", "text/javascript")
    ASSETS["/own-staff.js"] = (OWN/"own-staff.js", "text/javascript")
    ASSETS["/own-brief.js"] = (OWN/"own-brief.js", "text/javascript")
    ASSETS["/own-chinese.js"] = (OWN/"chinese.js", "text/javascript")


def entry(path, cfg):
    if cfg.get("ultra_default") is True and path in ("/studio.html", "/studio", "/tasks"):
        return ASSETS["/ultra"]
    return ASSETS.get(path)


STATIC = Path(__file__).parent / "static"
NAMED = ("ultra.html", "app.webmanifest")


def named(content, store):
    """The files that carry the name of this Hub, with the names from config/hub.json. `store` has what the owner
    switched on, see hub/plugins.py. The pages for strangers go without: None. False: the settings alone count."""
    title = targets.BUILT_IN["host"].title
    whole = title if title == BRAND else BRAND+" "+title
    if store is not None:
        from . import cloud
        if cloud.installed(store):
            content = content.replace(b' data-hub="%SLUG%"', b' data-hub="%SLUG%" data-cloud="1"', 1)
        if SETTINGS["page"] in ("en", "zh"):
            # The language for a browser that has not chosen one, see boot.js.
            content = content.replace(b' data-hub="%SLUG%"', b' data-hub="%SLUG%" data-language="'+SETTINGS["page"].encode()+b'"', 1)
        choices = plugins.choices(store)
        if prompts := choices["prompts"]:
            # What is said or typed in Chinese can go out as an English prompt, see prompts.js.
            content = content.replace(b' data-hub="%SLUG%"', b' data-hub="%SLUG%" data-prompts="'+prompts.encode()+b'"', 1)
        if choices["shown"]:
            # A page in Chinese shows what the AIs wrote in Chinese too, see shown.js.
            content = content.replace(b' data-hub="%SLUG%"', b' data-hub="%SLUG%" data-shown="zh"', 1)
        if SETTINGS["as_is"]:
            # Projects whose people keep their own language: nothing of them is translated, neither way.
            content = content.replace(b' data-hub="%SLUG%"', b' data-hub="%SLUG%" data-as-is="'+" ".join(SETTINGS["as_is"]).encode()+b'"', 1)
    return content.replace(b"%HUB%", whole.encode()).replace(b"%BRAND%", BRAND.encode()).replace(b"%SLUG%", SLUG.encode())


assets = None, {}  # Last page scan. Publish the mark and file identities together.


def identity(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def code():
    """Changes whenever a file of the page changes."""
    global assets
    rows, sources = [], {}
    for folder, suffix in ((STATIC, ""), (OWN, ".js")):
        try:
            with os.scandir(folder) as entries:
                files = [e for e in entries if "." in e.name and e.name.endswith(suffix)]
        except FileNotFoundError:
            continue  # The private folder is optional.
        for entry in sorted(files, key=lambda e: e.name):
            sources[entry.path] = identity(os.stat(entry.path))  # Not entry.stat(), which does not say on Windows which file it is.
            rows.append((entry.name, sources[entry.path]))
    mark = hashlib.sha256(repr(rows).encode()).hexdigest()[:12]
    assets = mark, sources
    return mark


def build(mark=None, script=None):
    """Changes with the files and with the table of workspaces, so an open page knows that it is outdated. It takes a new workspace
    in by itself, and tells by code() that nothing else is new."""
    return hashlib.sha256(((mark or code())+(targets.script() if script is None else script)).encode()).hexdigest()[:12]


@lru_cache(4)
def modules(mark):
    """Every module that the page needs before it can start, by following its imports. `mark` is code(): other files, another list."""
    found = ["ultra.js"]
    for name in found:
        text = (STATIC/name).read_text() if name != "targets.js" else ""
        found += [n for n in dict.fromkeys(re.findall(r'^import .*?from "\./([a-z-]+\.js)";', text, re.M)) if n not in found]
    return found


def versioned(page):
    """The page with addresses that carry its version. A browser keeps those files, so only a new version loads them again. The
    modules are named at once: found one import after the other, each step costs a phone the whole way to the server and back.
    boot.js adds the words, once it knows the language."""
    mark = code()
    place = b"/v/"+build(mark).encode()
    page = re.sub(rb'(href|src)="(/[a-z-]+\.(?:css|js))"', lambda m: m[1]+b'="'+place+m[2]+b'"', page)
    words = " ".join(n for n in re.findall(r'await import\("\./([a-z-]+\.js)"\)', (STATIC/"lang.js").read_text()) if "/"+n in ASSETS)
    page = page.replace(b'<html ', b'<html data-words="'+words.encode()+b'" ', 1)
    # ultra.css imports it, and nothing is drawn before both are there.
    page = page.replace(b'<link rel="stylesheet"', b'<link rel="preload" as="style" href="'+place+b'/app.css">\n<link rel="stylesheet"', 1)
    ahead = b"".join(b'<link rel="modulepreload" href="'+place+b"/"+name.encode()+b'">\n' for name in modules(mark))
    return page.replace(b'<script type="module"', ahead+b'<script type="module"', 1)


PUBLIC = {"/403.css": ("403.css", "text/css"), "/img/bg_403.webp": ("img/bg_403.webp", "image/webp")}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
# For a file that somebody else made. Opened by itself, it can load and run nothing.
SEALED = "default-src 'none'; frame-ancestors 'none'; sandbox"


def authorize(headers, method, owners):
    login = headers.get_all("Tailscale-User-Login", [])
    hosts = headers.get_all("Host", [])
    names = "|".join(map(re.escape, filter(None, ("localhost", HOSTNAME))))
    host_ok = len(hosts) == 1 and re.fullmatch(f"({names})(:[0-9]{{1,5}})?", hosts[0], re.IGNORECASE)
    if not host_ok or len(login) != 1 or login[0] not in owners:
        raise Problem(403, "Access denied. Request blocked. Check the signed-in account.")
    if method != "GET" and headers.get_all("X-Hub", []) != ["1"]:
        raise Problem(403, "This page cannot save changes. Nothing saved. Reopen it from the Hub.")
    return login[0]


def references(cfg):
    """The rules that projects publish themselves. The last workspace comes first, as the page shows them."""
    return [project.rules(cfg) for project in reversed(coded().values())] if cfg.get("project_root") else []


def api(store, cfg, actor, method, path, body):
    # Both are answered by an optional module.
    if path == "/api/owner/staffing":
        if method != "POST" or actor not in cfg.get("owners", ()) or not (pages := owner_pages()):
            raise Problem(404, "Workspace link missing. Nothing opened. Open it from the workspace list.")
        found = pages.staffing().configure(store, actor, body)
        return {**found, "lead": engines.offer(store, found["space"])}
    if path == "/api/owner/chat-export":
        if method != "POST" or actor not in cfg.get("owners", ()) or not (pages := owner_pages()):
            raise Problem(404, "Workspace link missing. Nothing opened. Open it from the workspace list.")
        return pages.chat_export(store, body)
    if path == "/api/cloud":
        from . import cloud
        require(method == "POST" and cloud.installed(store) and actor in cfg["owners"])
        try:
            answer = cloud.action(body, ORIGIN+"/ultra")
            if body.get("action") == "connect" and "id" in answer and not answer.pop("reused", False):
                threading.Thread(target=cloud.finish, args=(answer["id"],), daemon=True).start()
            return answer | dict(back=ORIGIN+"/ultra")
        except cloud.Stop as exc:
            return {"fault": str(exc) if str(exc) in cloud.ERRORS else "settings"}
        except Exception:
            return {"fault": "settings"}
    if path.startswith("/api/ultra/"):
        from . import ultra
        result = ultra.route(store, cfg, actor, method, path, body)
        # Storage progress can change independently of the short dashboard's stamp.
        if (method == "GET" and path == "/api/ultra/host/dashboard"
                and (body.get("short"), body.get("storage")) in ((None, "1"), ("1", "progress"))
                and actor in cfg.get("owners", ()) and (pages := owner_pages())):
            result["archive"] = pages.archive(store)
        return result
    if path == "/api/usage":
        if method == "GET":
            return usage.report(store, quarters=not body.get("short"))
        if method == "POST":
            if "earlyReset" in body:
                require(actor in cfg.get("owners", ()))
                return usage.set_reset(store, body)
            if "useBy" in body:
                return usage.use_by(store, body)
            if "share" in body:
                return usage.set_share(store, body)
            return usage.limit_by_hand(store,body) if "account" in body else usage.manual(store,body)
    if path == "/api/engine":
        require(method == "POST" and set(body) - {"seen"} == {"space", "model", "effort"} and
                all(isinstance(v, str) for v in body.values()))
        return engines.save(store, actor, body["space"], body["model"], body["effort"], body.get("seen"))
    if path == "/api/effort":
        from . import efforts
        require(method == "POST" and actor in cfg.get("owners", ()) and set(body) == {"space", "task", "effort"})
        return efforts.save(store, cfg, actor, body["space"], body["task"], body["effort"])
    if path == "/api/going":
        from . import going
        require(method == "POST" and actor in cfg.get("owners", ()))
        if set(body) == {"typing"}:
            require(isinstance(body["typing"], str))
            return going.typing(store, targets.workspace(body["typing"]))
        require(set(body) == {"space", "on"})
        return going.switch(store, actor, body["space"], body["on"])
    if path == "/api/look":
        return look.route(store, actor, method, body)
    if path == "/api/plugins" and method == "GET":
        return plugins.view(store)
    if path.startswith("/api/pictures/"):
        return pictures.route(store, cfg, actor, method, path, body)
    if path.startswith("/api/reports"):
        return reports.route(store, method, path, body)
    if path == "/api/asks" and method == "GET":
        require(not body.get("entry") or actor in cfg.get("owners", ()))
        return asks.overview(store, cfg, body.get("entry"))
    if path.startswith("/api/alignment/"):
        return alignment.route(store, cfg, method, path)
    if path.startswith("/api/overview"):
        from . import overview
        return overview.route(store, cfg, method, path, body.get("have"), body.get("day-start"), body.get("given"))
    if path == "/api/pet" and method == "GET":
        with store.db():
            return client.status(store)
    if path == "/api/client" and method == "GET":
        return client.installer(store)
    if path.startswith("/api/brief/"):
        from . import briefs
        with store.db():
            return briefs.route(store, cfg, method, path, short=body.get("short") == "1")
    if path == "/api/contexts":
        if method == "GET":
            with store.db():
                return contexts.listing(store)
        if method == "POST":
            require(set(body) == {"space", "role", "provider", "size"})
            return contexts.save(store, actor, body["space"], body["role"], body["provider"], body["size"])
    if path == "/api/project-rules":
        require(actor in cfg.get("owners", ()))
        if method == "POST":
            return rules.project_save(store,actor,body)
    if path == "/api/rules":
        if method == "GET":
            with store.db() as db:
                owned = {space:rules.project_list(db,space) for space in rules.projects()} if actor in cfg.get("owners", ()) else {}
            return {"projectRules":owned, "items": rules.listing(store), "guide": rules.ROUTING, "review": rules.REVIEW_SOURCE, "profiles": rules.PROFILE, "studios": references(cfg)}
        if method == "POST":
            return rules.save(store,actor,body)
    rule = re.fullmatch(r"/api/rules/([1-9][0-9]{0,17})",path)
    if rule:
        if method == "GET":
            return {"history":rules.listing(store,int(rule[1]))}
        if method == "PATCH":
            return rules.save(store,actor,body,int(rule[1]))
    if method == "GET" and path == "/api/collaboration":
        return collaboration.overview(store, cfg)
    page = re.fullmatch(r"/api/collaboration/([a-z0-9-]{1,24})/([a-zA-Z0-9_-]{1,30})/events/([1-9][0-9]{0,7}-[a-f0-9]{64})", path)
    if method == "GET" and page:
        return collaboration.detail(store, cfg, page[1], page[2], cursor=page[3])
    task = re.fullmatch(r"/api/collaboration/([a-z0-9-]{1,24})/([a-zA-Z0-9_-]{1,30})", path)
    if method == "GET" and task:
        return collaboration.detail(store, cfg, task[1], task[2], owner=True)
    if method == "GET" and path == "/api/load":
        from .load import view
        return view(store)
    if method == "GET" and path == "/api/git":
        from .git_lines import listing
        return listing(store, cfg)
    change = re.fullmatch(r"/api/git/([0-9a-f]{24})(?:/([0-9a-f]{24}))?", path)
    if method == "GET" and change:
        from .git_lines import detail
        return detail(store, cfg, *change.groups())
    if method == "GET" and path == "/api/mcp":
        from .mcp import view
        return view(store, cfg)
    if method == "GET" and path == "/api/files":
        return files.listing(cfg)
    # Two marks that this server made itself, never a path. See hub/files.py.
    shown = re.fullmatch(r"/api/files/([0-9a-f]{12})(?:/([0-9a-f]{24}))?", path)
    if method == "GET" and shown:
        return files.content(cfg, *shown.groups()) if shown[2] else files.view(store, cfg, shown[1])
    if method == "GET" and path == "/api/dashboard":
        return web_dashboard(store, cfg, actor)
    if method == "POST" and path == "/api/briefing/seen":
        mark_boot(store, actor, body.get("until"))
        return {}
    if method == "POST" and path == "/api/requests":
        return {"id": store.request_add(actor, body)}
    if method == "POST" and path == "/api/plans":
        require(isinstance(body.get("fields"), dict))
        return store.save(actor, body["fields"], key=body.get("key"))
    match = re.fullmatch(r"/api/(plans|requests)/([1-9][0-9]{0,17})", path)
    if match:
        kind, number = match[1], int(match[2])
        if kind == "plans":
            if method == "GET":
                return store.detail(number)
            if method == "DELETE":
                return store.save(actor, {}, number=number, version=body.get("version"), archive=True)
            if method == "PATCH":
                fields = body.get("fields", {})
                require(isinstance(fields, dict) and (fields or "archived" in body))
                require("archived" not in body or isinstance(body["archived"], bool))
                return store.save(actor, fields, number=number, version=body.get("version"), archive=body.get("archived"))
        if kind == "requests" and method == "PATCH":
            store.request_status(number, body.get("status"), body.get("seen"))
            return {}
    raise Problem(404, "Page not found. Nothing opened. Check the link on the home page.")


def pet_index(folder):
    """The list of movements, without those whose file is not there yet."""
    index = json.loads((folder/"pet.json").read_text())
    for states in index["characters"].values():
        for state, sheet in list(states.items()):
            try:
                info = (folder/Path(sheet["file"]).name).stat()
            except FileNotFoundError:
                info = None
            if info and info.st_size:
                sheet["v"] = int(info.st_mtime)
            else:
                del states[state]
    return index


PARTS = {".js": "text/javascript", ".webp": "image/webp"}


def films():
    """The names that the list of backgrounds gives to its films. Nothing else in their folder is served."""
    index = json.loads((STATIC/"img/bg/index.json").read_text())
    return {name for picture in index["pictures"] for name in picture.get("films", {})}


def blocks(content, size=256*1024):
    """Pieces of bytes or of an open file, so that a slow reader is judged piece by piece."""
    if isinstance(content, bytes):
        yield from (memoryview(content)[at:at+size] for at in range(0, len(content), size))
    else:
        with content:
            yield from iter(lambda: content.read(size), b"")


def accepts_gzip(header):
    offers = [part.replace(" ", "").replace("\t", "").lower().split(";") for part in header.split(",")]
    return any(name == "gzip" and not re.fullmatch(r"q=0(\.0*)?", "".join(rest)) for name, *rest in offers)


class Handler(BaseHTTPRequestHandler):
    # A client that sends nothing, or takes no piece of an answer, for a minute gives its thread back.
    timeout = 60

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            pass  # The client left. There is nobody to answer and nothing to log.

    def end_headers(self):
        for key, value in (("Content-Security-Policy", getattr(self, "policy", CSP)), ("X-Frame-Options", "DENY"),
                           ("X-Content-Type-Options", "nosniff"), ("Cross-Origin-Resource-Policy", "same-origin"),
                           ("Cache-Control", {"version": "private, max-age=2592000, immutable", True: "private, max-age=86400"}.get(
                               getattr(self, "cacheable", False), "no-store")),
                           # Not "no-referrer": Safari, and so every browser on an iPhone, then sends `Origin: null` with the page's own
                           # requests, and the gateway refuses them. Other sites are told nothing either way.
                           ("Referrer-Policy", "same-origin")):
            self.send_header(key, value)
        super().end_headers()

    def log_message(self, *args):
        pass

    def reply(self, status, content, mime="application/json", *, attachment=None):
        if mime == "application/json" and not isinstance(content, io.BufferedReader):
            content = json.dumps(content, ensure_ascii=True).encode()
        self.send_response(status)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        if isinstance(content, bytes) and (mime == "application/json" or mime.startswith("text/")):
            self.send_header("Vary", "Accept-Encoding")
            # Pictures are compressed already. Streams and parts of a file have their own way out.
            # Even a short board or dashboard comes hundreds of times a day.
            poll = mime == "application/json" and self.path.startswith("/api/ultra/") and self.path.endswith(("/index", "/dashboard"))
            limit = 384 if poll else 1400
            if len(content) > limit and accepts_gzip(self.headers.get("Accept-Encoding", "")):
                content = gzip.compress(content, 5, mtime=0)
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", mime if mime.startswith("image/") else mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(content) if isinstance(content, bytes) else os.fstat(content.fileno()).st_size))
        self.end_headers()
        if self.command != "HEAD":
            for block in blocks(content):
                self.wfile.write(block)

    def fail(self, exc, message="Server error. Changes unconfirmed. Check the latest record."):
        """An unexpected fault still gets an answer. The log names its kind and place, never the content."""
        spot = traceback.extract_tb(exc.__traceback__)[-1]
        print("request failed:", type(exc).__name__, f"{Path(spot.filename).name}:{spot.lineno}", self.command,
              ascii(urlsplit(self.path).path[:80]), file=sys.stderr, flush=True)
        self.reply(500, {"error": message})

    def stream(self, file, mime):
        """An open file in pieces, or the part of it that was asked for. Browsers fetch videos by parts."""
        with file:
            info = os.fstat(file.fileno())
            start, end, tag = 0, info.st_size-1, f'"{info.st_size:x}-{info.st_mtime_ns:x}"'
            asked = self.headers.get_all("Range", [])
            part = re.fullmatch(r"bytes=([0-9]{0,15})-([0-9]{0,15})", asked[0].strip()) if len(asked) == 1 else None
            first, last = part.groups() if part else ("", "")
            backwards = first and last and int(last) < int(first)
            # Several parts, another unit, nonsense or a part of an older file: the whole file is a valid answer.
            if (first or last) and not backwards and self.headers.get("If-Range", tag) == tag:
                if first:
                    start, end = int(first), min(end, int(last or end))
                else:
                    start = max(0, info.st_size-int(last))
                if start >= info.st_size:
                    self.cacheable = False
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{info.st_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{info.st_size}")
            else:
                self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", tag)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(end-start+1))
            self.end_headers()
            file.seek(start)
            left = end-start+1
            # A paused video stops reading until the time limit above. The browser then asks again for the rest.
            while left and (piece := file.read(min(left, 256*1024))):
                self.wfile.write(piece)
                left -= len(piece)

    def check_peer(self):
        if machine.SOCKETS and getattr(self.connection, "family", None) == socket.AF_UNIX:
            try:
                uid = struct.unpack("i2I", self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            except OSError:
                uid = -1
            if uid not in (0, os.getuid()):
                raise Problem(403, "Access denied. Request blocked. Check the signed-in account.")

    def who(self):
        """Ordinary routes remain owner-only."""
        self.check_peer()
        return authorize(self.headers, self.command, self.server.cfg["owners"])

    def separate_page(self):
        return False

    def parse_request(self):
        if not super().parse_request():
            return False
        try:
            # A separate page consumes its entire request here. It never dispatches
            # to a normal HTTP method or sets the actor for owner routes.
            if self.separate_page():
                return False
            self.actor = self.who()
        except Problem as exc:
            path = urlsplit(self.path).path
            self.cacheable = path in PUBLIC
            if self.command == "GET" and path in PUBLIC:
                # The refusal page's own stylesheet and picture carry nothing private.
                filename, mime = PUBLIC[path]
                self.reply(200, (STATIC/filename).read_bytes(), mime)
            elif self.command == "GET" and path == "/" and exc.status == 403:
                self.reply(403, named((STATIC/"403.html").read_bytes(), None), "text/html")
            else:
                self.reply(exc.status, {"error": str(exc)})
            return False
        return True

    def handle_route(self):
        self.cacheable = False
        try:
            path = urlsplit(self.path).path
            if self.command == "GET" and path.startswith("/owner/"):
                if self.actor not in self.server.cfg.get("owners", ()) or not (pages := owner_pages()):
                    raise Problem(404, "Workspace link missing. Nothing opened. Open it from the workspace list.")
                self.policy = SEALED
                return pages.serve(self, path)
            if self.command == "GET" and path in MOVED:
                self.send_response(302)
                self.send_header("Location", "/ultra")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            kept = re.fullmatch(r"/v/([0-9a-f]{12})(/[a-z-]+\.(?:css|js))", path)
            if self.command == "GET" and kept:
                path = kept[2]
            if self.command == "GET" and ((asset := entry(path, self.server.cfg)) or path == "/targets.js"):
                filename, mime = asset or ("targets.js", "text/javascript")
                mark, sources = assets
                if asset:
                    source = STATIC/filename
                    with source.open("rb") as file:
                        content = file.read()
                    # Never keep replacement bytes under the address of an earlier page. Asked after reading and like the scan did:
                    # on Windows an open file can answer with other numbers than its name.
                    if kept and sources.get(str(source)) == identity(os.stat(source)) and kept[1] == build(mark):
                        self.cacheable = "version"
                else:
                    script = targets.script()
                    content = script.encode()
                    if kept and kept[1] == build(mark, script):
                        self.cacheable = "version"
                if filename in NAMED:
                    content = named(content, self.server.store)
                if filename == "ultra.html":
                    content = versioned(content)
                self.reply(200, content, mime)
                return
            # Whoever asks with a mark of the content may keep the answer: another picture has another mark.
            marked = "version" if re.fullmatch(r"v=[0-9a-f]{1,16}", urlsplit(self.path).query) else True
            image = re.fullmatch(r"/img/([a-z0-9_]{1,40})\.webp", path)
            if self.command == "GET" and image and (STATIC/"img"/(image[1]+".webp")).is_file():
                self.cacheable = marked
                self.reply(200, (STATIC/"img"/(image[1]+".webp")).read_bytes(), "image/webp")
                return
            # Workspace backgrounds and the list of avatars.
            if self.command == "GET" and path == "/img/bg/index.json":
                self.reply(200, wallpapers.walls(self.server.store))
                return
            wallpaper = re.fullmatch(r"/img/bg/([a-z0-9-]{1,30}-[pl](?:-small)?)\.webp", path)
            if self.command == "GET" and wallpaper and (STATIC/"img/bg"/(wallpaper[1]+".webp")).is_file():
                self.cacheable = marked
                self.reply(200, (STATIC/"img/bg"/(wallpaper[1]+".webp")).read_bytes(), "image/webp")
                return
            # The owner's own ones lie beside the database.
            if self.command == "GET" and wallpaper and wallpaper[1].startswith("own-") and (data := wallpapers.file(self.server.store, wallpaper[1])):
                self.cacheable = marked
                self.reply(200, data, "image/webp")
                return
            # The drawn movements of the helper. Each file carries the time of its last change, so a browser may keep it.
            if self.command == "GET" and path == "/img/pet/pet.json":
                self.reply(200, pet_index(STATIC/"img/pet"))
                return
            sheet = re.fullmatch(r"/img/pet/([a-z0-9_]{1,40}\.webp)", path)
            if self.command == "GET" and sheet and (STATIC/"img/pet"/sheet[1]).is_file():
                self.cacheable = marked
                self.reply(200, (STATIC/"img/pet"/sheet[1]).read_bytes(), "image/webp")
                return
            # Moving backgrounds are too large for Git. They lie beside the database.
            if self.command == "GET" and path.startswith("/films/") and path[7:] in films():
                film = self.server.store.path.parent/"films"/path[7:]
                if film.is_file():
                    self.cacheable = "version"  # The names carry a mark of the content as well.
                    if film.suffix == ".mp4":
                        self.stream(film.open("rb"), "video/mp4")
                    else:  # The parts of a live scene are small.
                        self.reply(200, film.read_bytes(), PARTS.get(film.suffix, "text/plain"))
                    return
            picture = re.fullmatch(r"/pictures/([a-z0-9-]{1,24})/([a-z0-9-]{1,40})/([0-9]{1,2})-([0-9]{1,2})(/small)?", path)
            if self.command == "GET" and picture:
                space, ident, row, column, small = picture.groups()
                query = urlsplit(self.path).query
                tag = query[2:] if query.startswith("v=") else None
                mime, data = pictures.image(self.server.store, self.server.cfg, space, ident, int(row), int(column), bool(small), tag)
                self.cacheable = True
                self.reply(200, data, mime)
                return
            linked = re.fullmatch(r"/reports/([1-9][0-9]{0,17})/link/([0-9])(/download)?", path)
            if self.command == "GET" and linked:
                number, position = int(linked[1]), int(linked[2])
                mime, data = reports.opened(self.server.store, self.server.cfg, number, position, markdown=bool(linked[3]))
                if linked[3]:
                    self.reply(200, data, "text/markdown", attachment=f"report-{number}-file-{position+1}.md")
                else:
                    self.reply(200, data, mime)
                return
            result = re.fullmatch(r"/tasks/([a-z0-9-]{1,24})/([A-Za-z0-9_-]{1,30})/link/0", path)
            if self.command == "GET" and result:
                from . import asked
                mime, data = asked.file(self.server.store, self.server.cfg, *result.groups())
                self.reply(200, data, mime)
                return
            shown = re.fullmatch(r"/(report|ask)s/([1-9][0-9]{0,17})/([0-9])(/small)?", path)
            if self.command == "GET" and shown:
                mime, data = reports.image(self.server.store, shown[1]+"_pictures", int(shown[2]), int(shown[3]), bool(shown[4]))
                self.cacheable = True
                self.reply(200, data, mime)
                return
            # Sound and film in an answer. The last part changes with the file, so a browser never mixes two versions.
            heard = re.fullmatch(r"/plays/([a-z0-9-]{1,24})/([1-9][0-9]{0,17})/([0-9]{1,2})/([0-9a-f]{1,16}-[0-9a-f]{1,16})", path)
            if self.command == "GET" and heard:
                from controller import seat
                self.policy = SEALED
                file, mime = seat.played(self.server.store, heard[1], int(heard[2]), int(heard[3]), heard[4])
                self.cacheable = True
                self.stream(file, mime)
                return
            drawn = re.fullmatch(r"/files/([0-9a-f]{12})/([0-9a-f]{24})", path)
            if self.command == "GET" and drawn:
                file, mime = files.picture(self.server.cfg, *drawn.groups())
                self.policy = SEALED
                self.stream(file, mime)
                return
            if self.command == "GET" and path in client.FILES:
                try:
                    file, mime = client.download(self.server.store, path)
                except OSError:
                    raise Problem(404, "Installer unavailable. No download started. Check again later.") from None
                self.stream(file, mime)
                return
            if self.command == "GET" and path == "/api/health/sessions":
                query = parse_qsl(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=5)
                self.reply(200, health.route(self.server.store, query))
                return
            # What a page that asks every minute can do without, see hub/ultra.py.
            body = {name: value for name in ("short", "have", "storage", "entry", "day-start", "given") if (value := self.headers.get("X-"+name))}
            if self.command != "GET":
                lengths = self.headers.get_all("Content-Length", [])
                require(len(lengths) == 1 and re.fullmatch(r"[0-9]{1,7}", lengths[0])
                        and not self.headers.get("Transfer-Encoding"))
                length = int(lengths[0])
                if length > 700000:
                    raise Problem(413, "Content too long. Nothing submitted. Shorten the text.")
                require(self.headers.get_content_type() == "application/json", "Request format not recognized. Nothing processed. Reopen the page.")
                body = json.loads(self.rfile.read(length))
                require(isinstance(body, dict))
            self.reply(200, api(self.server.store, self.server.cfg, self.actor, self.command, path, body))
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except (ValueError, UnicodeError, RecursionError):
            self.reply(400, {"error": "Invalid input. Nothing submitted. Check the form entries."})
        except sqlite3.Error:
            self.reply(503, {"error": "Database unavailable. Changes unconfirmed. Check the records later."})
        except (ConnectionError, TimeoutError):
            raise
        except Exception as exc:
            self.fail(exc)

    do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = do_OPTIONS = handle_route


class UnixServer(socketserver.ThreadingMixIn, getattr(socketserver, "UnixStreamServer", socketserver.TCPServer)):
    daemon_threads = True
    # One page asks for more than twenty files at once. With the default queue of five, a busy machine refused some.
    request_queue_size = 512


def serve(store, cfg, tcp=None, directory=None, unix_handler=Handler, local=None):
    """`local` makes the server for 127.0.0.1. Without one there is none: who trusts a header must not be reachable by everybody on this computer."""
    machine.few_heaps()  # Every request has a thread of its own.
    sampler = Sampler(store, cfg)
    def run(server):
        with server:
            server.store, server.cfg = store, cfg
            from . import cloud
            try:
                if cloud.installed(store) and (ident := cloud.read("pending").get("id")):
                    threading.Thread(target=cloud.finish, args=(ident,), daemon=True).start()
            except (cloud.Stop, OSError, ValueError, AttributeError):
                pass  # A broken optional backup must not block the Hub.
            sampler.start()
            try:
                server.serve_forever()
            finally:
                sampler.stop.set()

    if tcp:
        if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", tcp) or not 0 < int(tcp.split(":")[1]) <= 65535:
            raise StartupError("Invalid address. Nothing started. Use 127.0.0.1 with a valid port for --tcp.")
        if not local:
            raise StartupError('With Tailscale the Hub uses a UNIX socket. Nothing started. Leave out --tcp.')
        run(local(("127.0.0.1", int(tcp.split(":")[1]))))
        return
    if not machine.SOCKETS:
        raise ValueError('On Windows the Hub listens on 127.0.0.1 only, where any program could write a login in the name of Tailscale. Write "sign_in": "device" in config/hub.json.')
    directory = directory or RUN
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        machine.hold(fd)
        if os.fstat(fd).st_uid != os.getuid():
            raise StartupError("Socket folder has a different owner. Nothing started. Check the service account.")
        os.fchmod(fd, 0o700)
        path = directory/"hub.sock"
        if path.is_symlink():
            raise StartupError("Socket path points to a link. Nothing started. Check the socket folder.")
        if path.exists():
            if not stat.S_ISSOCK(path.stat().st_mode):
                raise StartupError("Socket path occupied. File unchanged. Check the socket folder.")
            with socket.socket(socket.AF_UNIX) as client:
                try:
                    client.connect(str(path))
                except ConnectionRefusedError:
                    path.unlink()
                else:
                    raise StartupError("Socket in use. No second server started. Check the running Hub.")
        # Only the owner and root use this socket.
        mask = os.umask(0o177)
        try:
            server = UnixServer(str(path), unix_handler)
        finally:
            os.umask(mask)
        try:
            run(server)
        finally:
            server.server_close()
            path.unlink(missing_ok=True)
    finally:
        os.close(fd)
