"""Owner-only controller routes, mounted exclusively at the production UNIX entry."""
from functools import partial
import hashlib
import base64
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sqlite3
import struct
import subprocess
import threading
import time
from urllib.parse import unquote

from .temporary import Consultations
from . import accounts, bridge, chinese, english, tasks, evidence, seat, session, speech, uploads, workspaces
from . import media as attachments
from .lanes import MARK, Lanes, Packed, packs
from hub.names import HOST, ORIGIN
from hub.server import Handler
from hub import asked, asks, collaboration, going, locks, plugins, prompting, seal, shifts, thumbnails, wallpapers
from hub.extras import extra, owner_pages
from hub.store import DISK_FULL, Problem, disk_full, locked, require, string
from hub.targets import BUILT_IN, TARGETS, agent, bridged

ROOT = Path(__file__).resolve().parent.parent


def owner_origin(headers):
    # Tailscale Serve uses Host: localhost over a Unix socket. It replaces the
    # forwarding headers with the original authority and TLS scheme. Trust this
    # shape only after checking the socket peer and Tailscale login.
    host = headers.get_all("Host", [])
    forwarded = headers.get_all("X-Forwarded-Host", [])
    proto = headers.get_all("X-Forwarded-Proto", [])
    direct = host == [HOST] and not forwarded and not proto
    proxied = host in (["localhost"], [HOST]) and forwarded == [HOST] and proto == ["https"]
    return (bool(HOST) and (direct or proxied) and headers.get_all("Origin") == [ORIGIN]
            and headers.get_all("Sec-Fetch-Site", ["same-origin"]) == ["same-origin"])


def worker(payload):
    # Fixed executable, fixed arguments, no shell. The message stays off argv.
    with subprocess.Popen(["/usr/bin/python3", "-m", "controller"], cwd=ROOT,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        try:
            interactive = payload.get("action") == "watch"
            if interactive:
                payload = {**payload,"interactive":True}
            child.stdin.write(json.dumps(payload).encode() + b"\n")
            child.stdin.flush()
            if not interactive:
                child.stdin.close()
            pending = bytearray()
            while True:
                # Keep the HTTP stream alive during long stretches of tool work.
                if not select.select([child.stdout], [], [], 20)[0]:
                    if not payload.get("action") and "text" not in payload:
                        raise Problem(503, "Controller check timed out. Connection unknown. Check the original chat.")
                    yield {"waiting": True}
                    continue
                chunk = os.read(child.stdout.fileno(), 65536)
                if not chunk:
                    return
                pending.extend(chunk)
                if b"\n" not in chunk:
                    continue
                lines = pending.split(b"\n")
                pending = lines.pop()
                for line in lines:
                    event = json.loads(line)
                    if interactive and "request" in event:
                        event["_reply"] = child.stdin
                    yield event
        finally:
            if child.poll() is None:
                child.terminate()


def opus(target):
    return session.claude_holds() if target == "host" else seat.seated(target)


def controller(payload):
    """Reach whoever holds the seat."""
    target = payload.get("target", "host")
    if bridged(target):
        return bridge.exchange(payload)
    if opus(target):
        return seat.exchange(payload)
    # Search only the Hub inbox. Never forward a query to a legacy session.
    require("read" not in payload)
    return worker({k: v for k, v in payload.items() if k != "files"})


# File keys and history cursors live only as long as this process.
FIRST = 2048  # Safari may hold an answer back until so many bytes of it have come.
BOOT = secrets.token_hex(6)


class Gateway:
    def __init__(self, run=worker, target="host"):
        self.run = run if target == "host" else lambda body: run({**body, "target":target})
        self.whom = TARGETS[target].called
        self.answers = {}
        # Opaque, temporary suppression only. Never share an answer across requests.
        self.quiet = {}
        self.lock = threading.Lock()
        self.grants = {}
        self.consult_grants = {}
        self.voice_grants = {}
        self.target = target
        self.pages = {}
        self.files = {}
        self.handles = {}
        self.sending = False
        self.thread = self.binding = None

    def status(self, actor, renew=False):
        results = list(self.run({"renew":True} if renew else {}))
        if len(results) != 1:
            raise Problem(503, "Connection status unknown. Result unconfirmed. Check the original chat.")
        result = results[0]
        if "error" in result:
            raise Problem(503, result["error"])
        key = secrets.token_hex(16)
        now = time.monotonic()
        with self.lock:
            thread = result.pop("thread")
            if self.thread != thread:
                self.grants.clear()
                self.consult_grants.clear()
                self.pages.clear()
                self.files.clear()
                self.handles.clear()
                self.answers.clear()
                self.quiet.clear()
                # The same conversation keeps its mark across a restart of the Hub, so open pages just go on.
                self.binding = hashlib.sha256(("binding "+str(thread)).encode()).hexdigest()[:24]
                self.thread = thread
            self.grants = {k:v for k,v in self.grants.items() if v[0] > now}
            if len(self.grants) >= 64:
                self.grants.pop(next(iter(self.grants)))
            if self.sending:
                result["state"] = "active"
            self.grants[key] = (now + 300, actor, thread)
            result.setdefault("agent", "Codex")
            return {**result, "renewed": renew and not result.get("models"), "ticket": key, "binding": self.binding, "boot": BOOT, "canSteer": True, "media": True, "lazy": True}

    def add_files(self, actor, event):
        # Retain identifiers only. No image data, file path or chat text in the gateway.
        def register(turn, messages):
            for message in messages:
                for i, attachment in enumerate(message.get("files", [])):
                    ref = (actor,self.thread,turn,message["id"],i)
                    if ref not in self.handles:
                        if len(self.files) >= 1024:
                            self.handles.pop(self.files.pop(next(iter(self.files))))
                        key = secrets.token_hex(16)
                        self.files[key] = ref
                        self.handles[ref] = key
                    attachment["key"] = self.handles[ref]
        for turn in event.get("turns", []):
            register(turn["id"],turn["messages"])
        if "message" in event:
            register(event["turn"],[event["message"]])
        if event.get("catchup"):
            register(event["activeTurn"],event["catchup"])

    def consult_ticket(self, actor):
        """A quick question and its translation need no live controller. This ticket grants no chat actions."""
        key, now = secrets.token_hex(16), time.monotonic()
        with self.lock:
            self.consult_grants = {k: v for k, v in self.consult_grants.items() if v[0] > now}
            if len(self.consult_grants) >= 64:
                self.consult_grants.pop(next(iter(self.consult_grants)))
            self.consult_grants[key] = (now+300, actor, self.thread)
        return {"ticket": key}

    def voice_ticket(self, actor, about):
        """Drafts outside a chat need only local speech and translation for that field."""
        require(isinstance(about, str) and 0 < len(about) <= 128)
        key, now = secrets.token_hex(16), time.monotonic()
        with self.lock:
            self.voice_grants = {k: v for k, v in self.voice_grants.items() if v[0] > now}
            if len(self.voice_grants) >= 64:
                self.voice_grants.pop(next(iter(self.voice_grants)))
            self.voice_grants[key] = (now+300, actor, about)
        return {"ticket": key}

    def admit(self, actor, ticket):
        grant = self.grants.get(ticket)
        if not grant or grant[0] <= time.monotonic() or grant[1] != actor:
            raise Problem(409, "Connection lost. Result unconfirmed. Reconnect.")
        return grant

    def voice(self, actor, body, private=False, count=lambda *used: None, offered=True):
        """Words for the draft: of a recording, or the English of what the draft says. Neither reaches a controller or is kept."""
        if "sdp" in body:
            print("voice page needs a refresh", flush=True)
            raise Problem(409, "Page updated. Recording not processed. Reload the page.")
        if "report" in body:
            require(set(body) == {"ticket", "report"})
            print("voice", speech.report(body["report"]), flush=True)
            return {}
        if "text" in body and "about" not in body:
            # Never guess: the words of a private project would go to another company.
            raise Problem(400, "Chat missing. Nothing translated. Reopen the chat.")
        require(set(body) in ({"ticket", "audio"}, {"ticket", "text", "about"}, {"ticket", "text", "about", "spoken"}) and all(isinstance(v, str) for v in body.values()))
        with self.lock:
            ticket, now = body["ticket"], time.monotonic()
            draft = self.voice_grants.get(ticket)
            consult = self.consult_grants.get(ticket) if body.get("about") == self.target else None
            if not (draft and draft[0] > now and draft[1] == actor and ("audio" in body or draft[2] == body["about"]) or
                    consult and consult[0] > now and consult[1:] == (actor, self.thread)):
                self.admit(actor, ticket)
        if "text" in body and (not offered or english.as_is(body["about"])):  # `offered`: an older page may still ask after the owner switched it off.
            return {"text": body["text"], "by": ""}
        if "text" in body:
            # `about` names the chat that the words are for. An answer to a question comes by the host's gateway.
            return english.prompt(body["text"], private or english.alone(body["about"]), "spoken" in body, count)
        return {"text": speech.transcribe(body["audio"])}

    def stream(self, actor, action, body):
        fields = {"history":{"cursor"}, "watch":set(), "asset":{"key"}}[action]
        reading = action == "history" and "cursor" not in body
        if reading:
            fields = {"around"} if "around" in body else {"find", "start", "end", "before"}
        if action=="watch":
            if "mode" in body:
                require(body["mode"] in ("visible","background"))
                fields = fields | {"mode"}
            if "since" in body:
                require(isinstance(body["since"], str) and bool(re.fullmatch(r"[1-9][0-9]{0,17}", body["since"])))
                fields = fields | {"since"}
        require(set(body) == fields | {"ticket"} and all(isinstance(v, str) for v in body.values()))
        with self.lock:
            grant = self.admit(actor, body["ticket"])
            payload = {"action": action, "thread": grant[2]}
            if reading:
                number = body.get("around", body.get("before"))
                require(number == "" and "before" in body or re.fullmatch(r"[1-9][0-9]{0,17}", number))
                if "find" in body:
                    string(body["find"], 160)
                    if body["start"] or body["end"]:
                        require(all(re.fullmatch(r"-?[0-9]{1,15}", body[k]) for k in ("start", "end"))
                                and 0 < int(body["end"])-int(body["start"]) <= 27*3600000)
                payload["read"] = {k: body[k] for k in fields}
            if action=="asset":
                ref = self.files.get(body["key"])
                if not ref or ref[:2] != (actor,grant[2]):
                    raise Problem(409,"Attachment link expired. File not opened. Reload the chat.")
                payload["reference"] = ref[2:]
            if action=="watch":
                if "mode" in body:
                    payload["mode"]=body["mode"]
                if "since" in body:
                    payload["since"]=int(body["since"])
            if action=="history" and not reading:
                payload["cursor"] = None
                if body["cursor"]:
                    entry = self.pages.get(body["cursor"])
                    if not entry or entry[:2] != (actor, grant[2]):
                        raise Problem(409, "History page expired. Records not loaded. Reload the page.")
                    payload["cursor"] = entry[2]
        handles = set()
        try:
            for event in self.run(payload):
                with self.lock:
                    if self.thread != grant[2]:
                        return
                    self.add_files(actor,event)
                    pipe = event.pop("_reply",None)
                    tag = event.pop("_scope", None)
                    card = event.get("request", {})
                    if pipe and card.get("kind") in ("command","network","input"):
                        key = card["key"]
                        now = time.monotonic()
                        scope = (actor,grant[2],tag) if tag else None
                        if scope and (self.quiet.get(scope,0)>now or
                                      any(a[4]==scope and a[3]>now and not a[2].closed for a in self.answers.values())):
                            card.update(kind="blocked",title="Request already submitted or active elsewhere. Nothing resubmitted. Check the original chat.")
                        else:
                            self.answers[key] = (actor,grant[2],pipe,now+300,scope)
                        handles.add(key)
                    if "resolved" in event:
                        self.answers.pop(event["resolved"],None)
                    if event.get("cursor"):
                        key = secrets.token_hex(16)
                        if len(self.pages) >= 256:
                            self.pages.pop(next(iter(self.pages)))
                        self.pages[key] = (actor, self.thread, event["cursor"])
                        event["cursor"] = key
                yield event
        finally:
            with self.lock:
                for key in handles:
                    self.answers.pop(key,None)

    def answer(self, actor, body):
        require(set(body) == {"key","value"} and isinstance(body["key"],str))
        value = body["value"]
        require(value in ("accept","decline") or isinstance(value,list) and 1 <= len(value) <= 8
                and all(type(v) in (int,str) for v in value))
        line = json.dumps(body,ensure_ascii=False).encode()+b"\n"
        require(len(line) <= 4096)
        with self.lock:
            entry = self.answers.get(body["key"])
            if (not entry or entry[:2] != (actor,self.thread) or entry[3] <= time.monotonic()
                    or entry[2].closed):
                raise Problem(409,"Request expired. Outcome unknown. Check the original session.")
            del self.answers[body["key"]]
            if entry[4]:
                # Fail closed even when the pipe breaks after a partial write.
                now = time.monotonic()
                self.quiet = {k:v for k,v in self.quiet.items() if v>now}
                if len(self.quiet) >= 512:
                    self.quiet.pop(next(iter(self.quiet)))
                self.quiet[entry[4]] = float("inf") if value == "decline" else now + 300
            try:
                entry[2].write(line)
                entry[2].flush()
            except (OSError,ValueError):
                raise Problem(409,"Connection closed. Result unconfirmed. Check the original request.") from None
        return {"submitted":True}

    def upload(self, actor, ticket, store, target, name, size, source, pick=None, check=False):
        require(isinstance(ticket, str) and 0 < len(name) <= 1000)
        with self.lock:
            self.admit(actor, ticket)
        if pick is not None:
            require(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", pick))
        require(not check or (pick and size == 0))
        item = uploads.save(store, target, name, size, source, pick=(actor, pick) if pick else None, check=check)
        if not item:
            return {"missing": True}
        if seat.inline_files(store, target):
            item["codex"] = ("text" if Path(item["name"]).suffix.lower() in uploads.INLINE_TEXT
                             and item["size"] <= uploads.INLINE_BYTES else "stored")
        return item

    def send(self, actor, body, attached=(), note=""):
        fields = {"ticket", "text", "model", "effort"}
        require(fields <= set(body) <= fields | {"expectedTurn","images","request","said"})
        require(len(body.get("said", "")) <= 16000)
        require(all(isinstance(v, str) and "\x00" not in v for k,v in body.items() if k!="images"))
        attachments.validate(body.get("images",[]))
        if body.get("expectedTurn"):
            require(len(body["expectedTurn"]) <= 128 and not body["model"] and not body["effort"])
        require(len(body["ticket"]) == 32 and len(body["model"]) <= 128 and len(body["effort"]) <= 32)
        require((body["text"].strip() or body.get("images") or attached) and len(body["text"]) <= 16000)
        body["text"].encode("utf-8")
        with self.lock:
            grant = self.grants.pop(body["ticket"], None)
            if not grant or grant[0] <= time.monotonic() or grant[1] != actor:
                raise Problem(409, "Send request expired or already used. No repeat sent. Check the chat.")
            if self.sending:
                raise Problem(409, "Controller replying. Message not sent. Send it when the reply ends.")
            self.sending = True
        try:
            payload = {k: v for k, v in body.items() if k != "ticket"}
            if attached:
                # Only after accepting the owner's send. The translator never sees uploaded text.
                trailer = note() if callable(note) else note
                payload.update(text=payload["text"].strip()+trailer, files=[row["id"] for row in attached])
            for event in self.run({**payload, "thread": grant[2]}):
                if event.get("locked"):
                    with self.lock:
                        # A refresh in another tab may already have revoked this ticket.
                        if self.thread == grant[2]:
                            self.grants[body["ticket"]] = grant
                yield event
        finally:
            with self.lock:
                self.sending = False


    def stop(self, actor, body):
        """End the turn that the page shows. A ticket allows one request, as for a message."""
        require(set(body) == {"ticket", "expectedTurn"} and all(isinstance(v, str) for v in body.values()) and 0 < len(body["expectedTurn"]) <= 128)
        with self.lock:
            grant = self.grants.pop(body["ticket"], None)
            if not grant or grant[0] <= time.monotonic() or grant[1] != actor:
                raise Problem(409, "Page out of date. Nothing stopped. Check the current chat.")
        said = [e for e in self.run({"action": "stop", "thread": grant[2], "expectedTurn": body["expectedTurn"]}) if "waiting" not in e]
        if not said or not said[-1].get("stopped"):
            raise Problem(409, said[-1].get("error", seat.NOT_STOPPED) if said else seat.NOT_STOPPED)
        reply = {"stopped": True}
        if said[-1].get("turn") == body["expectedTurn"]:
            reply["turn"] = body["expectedTurn"]
            if type(said[-1].get("waitingNote")) is int:
                reply["waitingNote"] = said[-1]["waitingNote"]
        return reply


class OwnerHandler(Handler):
    # The base handler has already checked Tailscale identity, host and X-Hub.
    consultations = Consultations()
    gateway = Gateway(controller)
    # Every chat besides the host's own: the projects and the agents. An added project joins on first use.
    studios = {key: Gateway(controller, key) for key in BUILT_IN if key != "host"}
    joining = threading.Lock()
    lanes = Lanes()

    def entrance(self, target):
        """The gateway of one chat. A project that was closed has none."""
        require(isinstance(target, str))
        if target == "host":
            return self.gateway
        require(target in (self.studios if target in BUILT_IN else TARGETS))
        with self.joining:
            if target not in self.studios:
                self.studios[target] = Gateway(controller, target)
            return self.studios[target]

    def upload(self):
        """One raw file. The name and ticket travel in headers so the body can stream to disk."""
        try:
            h = self.headers
            self.trust()
            require(h.get_all("Content-Type") == ["application/octet-stream"] and not h.get_all("Transfer-Encoding"))
            lengths, names, tickets = (h.get_all(k, []) for k in ("Content-Length", "X-Name", "X-Ticket"))
            require(len(lengths) == len(names) == len(tickets) == 1 and re.fullmatch(r"[0-9]{1,12}", lengths[0]))
            checks = h.get_all("X-Check", [])
            require(checks in ([], ["1"]) and len(h.get_all("X-Upload", [])) <= 1)
            target = h.get("X-Target", "host")
            gateway = self.entrance(target)
            self.connection.settimeout(60)
            self.reply(200, gateway.upload(self.actor, tickets[0], self.server.store, target,
                                           unquote(names[0], errors="strict"), int(lengths[0]), self.rfile,
                                           h.get("X-Upload"), bool(checks)))
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except ValueError:
            self.reply(400, {"error": "Invalid input. Nothing submitted. Check the form entries."})
        except (OSError, sqlite3.Error) as exc:
            self.reply(503, {"error": DISK_FULL if disk_full(exc) else "File save failed. Storage unconfirmed. Check the attachment list."})

    def wallpaper(self):
        """One picture for the gallery, made ready by the page. It is larger than any other request in JSON, so it has a limit of its own."""
        try:
            self.trust()
            h = self.headers
            lengths = h.get_all("Content-Length", [])
            require(h.get_all("Content-Type") == ["application/json"] and not h.get_all("Transfer-Encoding") and len(lengths) == 1 and
                    re.fullmatch(r"[0-9]{1,12}", lengths[0]))
            if int(lengths[0]) > wallpapers.BODY:
                raise Problem(413, "Image too large. Nothing processed. Choose a smaller image.")
            self.connection.settimeout(60)
            self.reply(200, wallpapers.add(self.server.store, json.loads(self.rfile.read(int(lengths[0])))))
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except (ValueError, RecursionError):
            self.reply(400, {"error": "Invalid input. Nothing submitted. Check the form entries."})
        except (OSError, sqlite3.Error):
            self.reply(503, {"error": "File save failed. Storage unconfirmed. Check the attachment list."})

    def separate_page(self):
        if (self.path not in ("/team", "/team/app.js", "/team/view.css", "/team/sky.webp", "/team/words.json", "/team/api")
                or self.server.cfg.get("sign_in") != "tailscale" or not (pages := owner_pages())):
            return False
        if getattr(self.connection, "family", None) != socket.AF_UNIX:
            raise Problem(403, "Access denied. Request blocked. Check the signed-in account.")
        self.check_peer()
        if self.command == "POST":
            self.trust()
        pages.team_request(self)
        return True

    def who(self):
        if getattr(self.connection, "family", None) != socket.AF_UNIX:
            raise Problem(403, "Access denied. Request blocked. Check the signed-in account.")
        return super().who()

    def trust(self):
        if (self.connection.family != socket.AF_UNIX or
                struct.unpack("3i", self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
                not in (0, os.getuid()) or
                not owner_origin(self.headers)):
            raise Problem(403, "Page not recognized. Controller not connected. Open the chat from the Hub.")

    def shift(self, body):
        """Who is on duty, and the owner's tap to change it. No ticket: it has to work when no controller answers."""
        target, op = body.get("target"), body.get("op")
        require(isinstance(target, str) and set(body)-({"keys"} if op == "codex" else set()) == {"target", "op"}|({"number"} if op != "form" else set()))
        if op == "form":
            require(shifts.offered(target) or shifts.can_enable(target), "This chat cannot switch controllers yet. Duty unchanged. Check controller status.")
            state, login = accounts.probe("codex", None)
            return {**shifts.form(self.server.store, target, seat.alive(target), state), "login": login}
        require(target in TARGETS)
        skip, online = op == "finish", seat.alive(target)
        # Probe outside the writer lock. The tap still has to match the shift under that lock.
        out = False
        if (online and op in ("claude", "codex") and shifts.able(self.server.store, target)
                and shifts.mark(self.server.store, target) == (body["number"], "on")):
            out = accounts.probe(op, accounts.installed(op))[1] == accounts.OUT
        absent = op in ("claude", "codex") and accounts.installed(op) is None
        choice = shifts.ask(self.server.store, self.actor, target, "claude" if skip else op, body["number"], skip_brief=skip,
                            keys=body.get("keys", []), signed_out=out, absent=absent)
        return {**choice, "online": online}

    def stored(self, target, body):
        """The answer for a message that an earlier try with the same number has stored."""
        request = body.get("request")
        if request is None:
            return None
        require(isinstance(request, str) and re.fullmatch(r"[0-9a-f-]{36}", request) and isinstance(body.get("text"), str))
        if not opus(target):
            # The Codex seat keeps no numbers.
            del body["request"]
            return None
        answer = seat.Log(self.server.store, target).repeated(request, body["text"], body.get("images", ()),
                                                                      body.get("files", ()), body.get("said", ""))
        return answer and json.dumps(answer, ensure_ascii=False).encode()+b"\n"

    def lines(self):
        """The headers of an answer that stays open, and then how to write a line and how to end it. In a lane the lane itself is packed."""
        packed = Packed(self.wfile.write) if "X-Lane" not in self.headers and packs(self.headers) else None
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        if packed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Connection", "close")
        self.end_headers()
        return (packed.write, packed.end) if packed else (self.wfile.write, lambda: None)

    def lane(self, body):
        """The one connection for all chats of a page, or the end of one stream in it."""
        name = body.get("lane")
        require(isinstance(name, str) and MARK.fullmatch(name+"/1"))
        if "drop" in body:
            require(set(body) == {"lane", "drop"} and type(body["drop"]) is int)
            self.lanes.drop(self.actor, name, body["drop"])
            return self.reply(200, {})
        require(set(body) == {"lane"})
        way = None

        def write(data):
            nonlocal way
            way = way or self.lines()
            way[0](data)
        try:
            self.lanes.serve(self.actor, name, write, 0 if packs(self.headers) else FIRST)
            way[1]()
        except OSError:
            pass  # The page left.

    def do_POST(self):
        if self.path == "/controller/upload":
            return self.upload()
        if self.path == "/controller/wallpaper":
            return self.wallpaper()
        if self.path == "/controller/watch" and "X-Lane" in self.headers:
            # The same checks and the same answer as without a lane, only on another way out.
            try:
                self.trust()
                return self.lanes.divert(self, self.headers["X-Lane"], self.answer_post)
            except Problem as exc:
                return self.reply(exc.status, {"error": str(exc)})
        self.answer_post()

    def answer_post(self):
        if self.path not in ("/controller/consult", "/controller/task", "/controller/status", "/controller/send", "/controller/stop", "/controller/history",
                             "/controller/watch", "/controller/voice", "/controller/answer", "/controller/asset", "/controller/accounts",
                             "/controller/new-session", "/controller/bridge-change", "/controller/chats", "/controller/project", "/controller/decide", "/controller/shift", "/controller/locks", "/controller/drop", "/controller/back", "/controller/lane", "/controller/shown", "/controller/plugins"):
            return super().do_POST()
        started, end = False, None
        try:
            h = self.headers
            self.trust()
            require(h.get_all("Content-Type") == ["application/json"] and not h.get_all("Transfer-Encoding"))
            lengths = h.get_all("Content-Length", [])
            limit = {"/controller/send": 4400000, "/controller/voice": 1400000, "/controller/decide": 5300000, "/controller/shown": 400000}.get(self.path, 50000)
            require(len(lengths) == 1 and lengths[0].isdigit() and 0 < int(lengths[0]) <= limit)
            body = json.loads(self.rfile.read(int(lengths[0])))
            require(isinstance(body, dict))
            if self.path == "/controller/lane":
                return self.lane(body)
            if self.path == "/controller/accounts":
                require(set(body)=={"verify"} and type(body["verify"]) is bool)
                return self.reply(200, accounts.catalog(body["verify"], self.server.store))
            if self.path == "/controller/decide":
                body.pop("target", None)
                return self.reply(200, asks.decide(self.server.store, self.server.cfg, self.actor, body))
            if self.path == "/controller/shown":
                require(set(body)-{"reply", "retry", "quick"} == {"about", "kind", "texts"})
                body.pop("reply", None)  # A page loaded before the Flash-only switch.
                return self.reply(200, chinese.shown_response(self.server.store, **body))
            if self.path == "/controller/plugins":
                return self.reply(200, plugins.save(self.server.store, self.actor, body))
            if self.path == "/controller/locks":
                return self.reply(200, locks.route(self.server.store, self.actor, body))
            if self.path == "/controller/drop":
                require({"target"} < set(body) <= {"target", "id", "message"} and isinstance(body["target"], str))
                return self.reply(200, asked.drop(self.server.store, self.server.cfg, body["target"], body.get("id"), body.get("message")))
            if self.path == "/controller/back":
                require(set(body) == {"target", "message", "to"} and isinstance(body["target"], str))
                return self.reply(200, seal.take_back(self.server.store, body["target"], body["message"], body["to"]))
            if self.path == "/controller/shift":
                return self.reply(200, self.shift(body))
            if self.path == "/controller/chats":
                return self.reply(200, bridge.owner(self.server.store, body))
            if self.path == "/controller/bridge-change":
                return self.reply(200, bridge.bridge_change.owner(self.server.store, self.actor, body))
            if self.path == "/controller/new-session":
                from . import renewal
                require(set(body) == {"target", "ready"} and isinstance(body["ready"], str))
                with self.server.store.db(True) as db:
                    renewal.request(db, body["target"], body["ready"])
                return self.reply(200, {"queued": True})
            if self.path == "/controller/project":
                return self.reply(200, workspaces.route(self.server.store, self.server.cfg, self.actor, body))
            if self.path in ("/controller/task", "/controller/consult"):
                require("target" in body)
            target = body.pop("target","host")
            gateway = self.entrance(target)
            # An agent has no task board and no consultations.
            require(not agent(target) or self.path not in ("/controller/task", "/controller/consult"))
            if self.path == "/controller/consult":
                if body == {"op": "ticket"}:
                    require(not english.alone(target), "Project access restricted. No quick question started. Use the project chat.")
                    return self.reply(200, gateway.consult_ticket(self.actor))
                if body.get("op") == "ask":
                    ticket = body.pop("ticket", None)
                    require(isinstance(ticket, str))
                    with gateway.lock:
                        grant = gateway.consult_grants.pop(ticket, None) or gateway.grants.pop(ticket, None)
                        if not grant or grant[0] <= time.monotonic() or grant[1:] != (self.actor, gateway.thread):
                            raise Problem(409, "Question already used or connection changed. Nothing sent. Check the original chat.", uncertain=False, recorded=False)
                return self.reply(200, self.consultations.call(self.actor, target, body, self.server.store))
            if self.path == "/controller/task":
                if body.get("action") == "lookup":
                    require(set(body) == {"action", "request"})
                    return self.reply(200, tasks.lookup(self.server.store, self.actor, target, body["request"])
                                      or {"space": target, "delivery": "unknown"})
                if body.get("action") == "thumb":
                    from hub.thumbnails import key
                    require(set(body) == {"action", "id", "pin"} and all(isinstance(v, str) for v in body.values()))
                    # Many deliveries have no preview. Ask for it before the far slower check of the task's records.
                    _, data = self.server.store.cache(key(target, body))
                    card = collaboration.detail(self.server.store, self.server.cfg, target, body["id"]) if data else {"history": ()}
                    if any(d["pin"] == body["pin"] and not d["conflict"] for d in card["history"]):
                        return self.reply(200, base64.b64decode(data, validate=True), "image/png")
                    raise Problem(404, "Preview not verified. Image not shown. Check again later.")
                if body.get("action") in ("preview", "model"):
                    if "archive" in body:
                        require(set(body) == {"action", "archive", "pin", "image"} and body["archive"] is True)
                        kind, data = extra(target).original(self.server.cfg, body["pin"], body["image"],
                                                             model=body["action"] == "model")
                        return self.reply(200, data, kind)
                    require(set(body) == {"action","id","pin","image"} and isinstance(body["id"],str))
                    require(type(body["image"]) is int)
                    card = collaboration.detail(self.server.store,self.server.cfg,target,body["id"])
                    mime, data = evidence.verify(self.server.store,self.server.cfg,card,body["pin"],image=body["image"],
                                                 model=body["action"]=="model")
                    return self.reply(200, data, mime)
                result = tasks.forward(self.server.store, self.server.cfg, gateway, self.actor, target, body)
                return self.reply(200, result)
            if self.path == "/controller/voice":
                going.typing(self.server.store, target)
                return self.reply(200, gateway.voice(self.actor, body, english.alone(target), partial(prompting.add, self.server.store),
                                                     bool(plugins.language(self.server.store, "prompts"))))
            if self.path == "/controller/stop":
                return self.reply(200, gateway.stop(self.actor, body))
            if self.path == "/controller/answer":
                return self.reply(200,gateway.answer(self.actor,body))
            if self.path == "/controller/status":
                if set(body) == {"voice"}:
                    return self.reply(200, gateway.voice_ticket(self.actor, body["voice"]))
                require(not body or set(body)=={"renew"} and body["renew"] is True)
                try:
                    return self.reply(200, gateway.status(self.actor,bool(body)))
                except Problem as exc:
                    # The owner can change who is on duty also when no controller answers.
                    return self.reply(exc.status, {"error": str(exc), "duty": {**shifts.view(self.server.store, target), "online": seat.alive(target)}})
            action = self.path.rsplit("/", 1)[1]
            # Only whether it should be small. Which file it is comes from the key, as for the large one.
            small = action == "asset" and "small" in body
            require(not small or body.pop("small") is True)
            if action == "send" and (before := self.stored(target, body)):
                # The page did not hear the first answer and asks again with the same number.
                return self.reply(200, before, "application/x-ndjson")
            attached = uploads.pending(self.server.store, target, body.pop("files")) if action == "send" and "files" in body else []
            def file_note():
                if seat.inline_files(self.server.store, target):
                    return uploads.for_codex(self.server.store, attached)
                return uploads.note(self.server.store, attached)

            stream = (gateway.send(self.actor, body, attached, file_note) if action == "send"
                      else gateway.stream(self.actor, action, body))
            for event in stream:
                if event.get("locked"):
                    stream.close()
                    return self.reply(423, {"error": event["error"]})
                if action == "asset":
                    if event.get("waiting"):
                        continue
                    if "content" not in event:
                        return self.reply(404, {"error":event.get("error","Attachment unavailable. Contents not shown. Reload the file list.")})
                    kind, data = event["mime"], base64.b64decode(event["content"], validate=True)
                    if small:
                        stream.close()
                        data = thumbnails.small(data) if kind in attachments.RASTER.values() else None
                        if not data:
                            return self.reply(415, {"error": "No thumbnail for this file. Preview skipped. Open the original."})
                        kind = "image/png"
                    return self.reply(200, data, kind)
                line = json.dumps(event,ensure_ascii=False,separators=(",",":")).encode("utf-8","replace")
                if not started:
                    started, (write, end) = True, self.lines()
                    # The lane already padded its own first line.
                    if not (action == "watch" and "X-Lane" in self.headers) and not packs(self.headers):
                        line = line.ljust(FIRST)
                write(line + b"\n")
                self.wfile.flush()
            if started:
                end()
            else:
                self.reply(503, {"error": "Connection failed. Delivery unknown. Check the original app."})
        except Problem as exc:
            if not started:
                self.reply(exc.status, {"error": str(exc), **exc.extra})
        except sqlite3.Error as exc:
            # 423 means one thing only: another writer held the database, nothing was stored, the same request may come again.
            waited, step = locked(exc, self.path), self.path.rsplit("/", 1)[1]
            if started:
                pass
            elif step in ("decide", "send", "voice") and disk_full(exc):
                self.reply(503, {"error": DISK_FULL})
            elif step == "decide":
                self.reply(423 if waited else 503, {"error": f"{'The server is busy' if waited else 'The database is not available right now'}. Save "
                                                             "failed. Content still here. Try again."})
            elif waited and step == "send":
                self.reply(423, {"error": seat.BUSY})
            elif step == "consult":
                self.reply(503, {"error": "No confirmation received. Outcome unknown. Check the chat.", "uncertain": False, "recorded": False})
            else:
                self.reply(503, {"error": "No confirmation received. Outcome unknown. Check the chat."})
        except (ValueError, RecursionError):
            if not started:
                self.reply(400, {"error": "Invalid input. Nothing submitted. Check the form entries."})
        except OSError:
            if not started:
                self.reply(503, {"error": "Controller disconnected. Delivery unknown. Check the original app."})
        except Exception as exc:
            if not started:
                self.fail(exc, "Server error. Delivery unconfirmed. Check the chat for the message.")
