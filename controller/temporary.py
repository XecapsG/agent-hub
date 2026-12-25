"""Short-lived owner consultations. Never adopt, resume or stop an existing thread."""
from dataclasses import dataclass, field
import json
import re
import sqlite3
import threading
import time

from hub.deliveries import fingerprint
from hub.store import Problem, require, string
from hub.targets import TARGETS
from . import english, windows
from .transport import connect


@dataclass
class Room:
    model: str
    at: float
    channel: object = None
    client: object = None
    thread: str = ""
    busy: bool = False
    uncertain: bool = False
    promoted: bool = False
    dirty: bool = False
    metadata: dict = field(default_factory=dict, repr=False)
    store: object = field(default=None, repr=False)
    cache_key: str = field(default="", repr=False)


def prefix(actor, target):
    return "consult/"+fingerprint(actor)+"/"+target+"/"


def snapshot(room, state, *, archived=None):
    if not room.store:
        return None
    now = time.time()
    room.metadata.update(state=state, updated=now)
    if archived is not None:
        room.metadata["archived"] = archived
    return room.store, room.cache_key, now, dict(room.metadata)


def remember(room, state, *, archived=None):
    if saved := snapshot(room, state, archived=archived):
        saved[0].cache_put(*saved[1:])


def subscribed(client):
    account = client.call("account/read", {"refreshToken": False}).get("account")
    return bool(account and account.get("type") == "chatgpt")


class Consultations:
    """All identifiers, active subscriptions and replay guards are process-local."""
    def __init__(self, factory=connect, clock=time.monotonic, timeout=1800):
        self.factory, self.clock, self.timeout = factory, clock, timeout
        self.rooms = {}
        self.requests = {}
        self.lock = threading.Lock()
        self.timer = None

    def available(self):
        with self.factory(experimental=True) as client:
            if not subscribed(client):
                return []
            return [windows.ASTRA] if any(
                row.get("model") == windows.ASTRA and not row.get("hidden") and
                "text" in row.get("inputModalities", ["text"])
                for row in client.call("model/list", {})["data"]) else []

    def persist(self, room, saved):
        if not saved:
            return
        try:
            saved[0].cache_put(*saved[1:])
        except (sqlite3.Error, OSError):
            with self.lock:
                room.dirty = True
            raise
        with self.lock:
            if room.metadata.get("updated") == saved[2]:
                room.dirty = False

    def flush(self, room):
        with self.lock:
            if room.busy or not room.dirty or not room.store:
                return
            saved = (room.store, room.cache_key, room.metadata["updated"], dict(room.metadata))
            room.busy = True
        try:
            self.persist(room, saved)
        finally:
            with self.lock:
                room.busy = False

    def release(self, room, *, archived=None, expired=False):
        """Unsubscribe only this connection. An unknown turn must never be interrupted."""
        with self.lock:
            if room.busy or room.uncertain or room.promoted or (expired and self.clock()-room.at < self.timeout):
                return False
            if room.client is None:
                if archived is None:
                    return True
                client = channel = None
                thread = ""
                saved = snapshot(room, "released", archived=archived)
                ok = True
            else:
                client, channel, thread = room.client, room.channel, room.thread
                room.client = room.channel = None
                room.thread = ""
            room.busy = True
        try:
            if client is not None:
                uncertain = False
                try:
                    reply = client.call("thread/unsubscribe", {"threadId": thread})
                    if reply.get("status") not in ("unsubscribed", "notSubscribed", "threadNotFound"):
                        raise ValueError()
                except (OSError, ValueError, KeyError, TypeError):
                    uncertain = True
                finally:
                    if channel is not None:
                        try:
                            channel.__exit__(None, None, None)
                        except OSError:
                            pass
                with self.lock:
                    if uncertain:
                        room.uncertain = True
                    saved = snapshot(room, "unknown" if room.uncertain else "released",
                                     archived=archived if not room.uncertain else None)
                    ok = not room.uncertain
            self.persist(room, saved)
            return ok
        finally:
            with self.lock:
                room.busy = False

    def sweep(self):
        try:
            with self.lock:
                self.timer = None
                expired = [room for room in self.rooms.values()
                           if room.client and not room.busy and not room.uncertain and not room.promoted
                           and self.clock()-room.at >= self.timeout]
                seen = {id(room) for room in expired}
                dirty = [room for room in self.rooms.values()
                         if room.dirty and not room.busy and id(room) not in seen]
            for room in expired:
                try:
                    self.release(room, expired=True)
                except (sqlite3.Error, OSError):
                    pass
            for room in dirty:
                try:
                    self.flush(room)
                except (sqlite3.Error, OSError):
                    pass
        finally:
            with self.lock:
                self.schedule()

    def schedule(self):
        if self.timer is None and any((r.client and not r.uncertain) or r.dirty for r in self.rooms.values()):
            self.timer = threading.Timer(min(60, self.timeout), self.sweep)
            self.timer.daemon = True
            self.timer.start()

    def start(self, room, target):
        if room.model not in self.available():
            raise Problem(409, "The current subscription does not confirm this model. No other assistant was used.")
        channel = self.factory(experimental=True)
        client = channel.__enter__()
        try:
            root = TARGETS[target].folder
            # Consultation has no assignment, no approval surface and no write authority.
            client.capture = True
            result = client.call("thread/start", {
                "cwd": str(root), "model": room.model, "ephemeral": True, "sandbox": "read-only",
                "approvalPolicy": "on-request", "approvalsReviewer": "auto_review",
                "config": {**windows.settings(target if target in windows.TARGETS else "host", "worker"), "web_search": "disabled",
                           "features.shell_tool": False, "features.apps": False},
                "developerInstructions": "Text-only consultation. No tools, filesystem, shell, network, "
                                         "dispatch, approval, spending, writes or project actions."})
            meta = result["thread"]
            if (not meta.get("id") or meta.get("ephemeral") is not True or meta.get("archived")
                    or meta.get("parentThreadId") or meta.get("cwd") != str(root)
                    or meta["status"]["type"] != "idle" or result.get("model") != room.model
                    or result.get("approvalsReviewer") != "auto_review" or result.get("approvalPolicy") != "on-request"
                    or result["sandbox"]["type"] != "readOnly" or result["sandbox"].get("networkAccess") is not False):
                raise Problem(409, "The model or the read-only limit of the quick question was not confirmed. Nothing was sent.")
            room.thread, room.client, room.channel = meta["id"], client, channel
        except Exception:
            channel.__exit__(None, None, None)
            raise

    def ask(self, room, target, text):
        if not room.client:
            self.start(room, target)
        client = room.client
        if not subscribed(client):
            raise Problem(409, "The subscription needs checking. Nothing was sent")
        room.uncertain = True
        result = client.call("turn/start", {"threadId": room.thread, "model": room.model,
                                            "input": [{"type": "text", "text": text}]})
        turn = result["turn"]["id"]
        received = []
        deadline = self.clock()+180
        while self.clock() < deadline:
            event = client.next_event(4)
            if not event:
                continue
            data = event.get("params") or {}
            if data.get("threadId") != room.thread:
                continue
            if "id" in event and "method" in event:
                raise Problem(409, "Quick questions cannot handle permission requests, so there is no answer. Please check in the client.")
            if event.get("method") == "turn/completed" and data["turn"]["id"] == turn:
                room.uncertain = False
                if data["turn"]["status"] != "completed" or not received:
                    raise Problem(503, "This turn did not finish properly, so there is no answer to show.")
                return "\n".join(received)
            if data.get("turnId") == turn and event.get("method") == "item/completed":
                item = data["item"]
                if item["type"] == "agentMessage":
                    received.append(item["text"])
        raise TimeoutError()

    def records(self, store, actor, target):
        with store.db() as db:
            rows = db.execute("SELECT value FROM cache WHERE name GLOB ? ORDER BY at DESC", (prefix(actor, target)+"*",))
            records = [json.loads(row["value"]) for row in rows]
        with self.lock:
            for i, row in enumerate(records):
                room = self.rooms.get((actor, target, row["room"]))
                if room and room.dirty:
                    records[i] = dict(room.metadata)
                elif row["state"] in ("busy", "answered") and not room:
                    row["state"] = "detached"
        return {"items": records}

    def call(self, actor, target, body, store=None):
        op = body.get("op")
        if body == {"op": "index"} and store:
            return self.records(store, actor, target)
        # What only Claude may read goes to no other maker. The page hides the entry.
        if english.alone(target):
            require(op != "ask", "Only Claude may read this project, so quick questions are not available.")
            if body == {"op": "models"}:
                return {"models": [], "timeout": self.timeout, "private": True}
        if body == {"op": "models"}:
            return {"models": self.available(), "timeout": self.timeout}
        require(op in ("ask", "status", "release", "restore"))
        fields = {"op", "room"}
        require(set(body) == (fields | {"request", "model", "text"} if op == "ask" else fields))
        require(re.fullmatch("[0-9a-f]{32}", string(body["room"], 32)))
        key = (actor, target, body["room"])
        if op == "status":
            with self.lock:
                room = self.rooms.get(key)
                return {"state": ("absent" if not room else "busy" if room.busy else "unknown" if room.uncertain
                                  else "active" if room.client else "closed")}
        if op in ("restore", "release"):
            with self.lock:
                room = self.rooms.get(key)
                if op == "restore" and room:
                    if room.busy:
                        raise Problem(409, "The chat is still working, was handed on, or is not confirmed as ended. It was not forced to close.")
                    room.busy = True
                    metadata = dict(room.metadata) if room.dirty else None
                else:
                    metadata = None
            if op == "restore" or (not room and store):
                try:
                    require(store is not None)
                    cache_key = prefix(actor, target)+body["room"]
                    if metadata is None:
                        _, metadata = store.cache(cache_key)
                    require(metadata and metadata["state"] in ("released", "failed"), "Only quick questions that are confirmed as ended can be tidied up")
                    metadata.update(archived=op == "release", updated=time.time())
                    store.cache_put(cache_key, metadata["updated"], metadata)
                    if room:
                        with self.lock:
                            room.metadata = metadata
                            room.dirty = False
                    return {"state": "closed"}
                finally:
                    if op == "restore" and room:
                        with self.lock:
                            room.busy = False
            try:
                ok = bool(room) and self.release(room, archived=True)
            finally:
                if room:
                    with self.lock:
                        self.schedule()
            if not ok:
                raise Problem(409, "The chat is still working, was handed on, or is not confirmed as ended. It was not forced to close.")
            return {"state": "closed"}
        require(body["model"] == windows.ASTRA and re.fullmatch("[0-9a-f]{32}", string(body["request"], 32)))
        text = string(body["text"], 4000, True)
        with self.lock:
            room = self.rooms.get(key)
            if key in self.requests and body["request"] in self.requests[key]:
                raise Problem(409, "This was already sent. See first whether there is an answer, and do not send it twice")
            if room and (not room.client or room.busy or room.uncertain or room.promoted):
                raise Problem(409, "The earlier quick question is closed, busy or not confirmed. Please do not send it twice.")
            fresh = room is None
            if fresh:
                require(sum(1 for r in self.rooms.values() if r.client or r.busy) < 8,
                        "All quick questions are in use. Tidy up, then try again")
                room = Room(body["model"], self.clock(), busy=True)
                saved = None
                if store:
                    now = time.time()
                    room.store = store
                    room.cache_key = prefix(actor, target)+body["room"]
                    room.metadata = {"room": body["room"], "model": room.model, "created": now, "updated": now,
                                     "archived": False, "state": "busy"}
                    saved = (store, room.cache_key, now, dict(room.metadata))
                self.rooms[key] = room
            else:
                room.busy = True
                if room.store:
                    now = time.time()
                    saved = (room.store, room.cache_key, now, {**room.metadata, "state": "busy", "updated": now})
                else:
                    saved = None
            self.requests.setdefault(key, set()).add(body["request"])
        if saved:
            try:
                if fresh:
                    if saved[0].claim_index(saved[1], saved[3]) is not None:
                        raise Problem(409, "This quick question is already on record. No second assistant was started")
                else:
                    saved[0].cache_put(*saved[1:])
                    with self.lock:
                        room.metadata = saved[3]
                        room.dirty = False
            except Exception:
                with self.lock:
                    if fresh and self.rooms.get(key) is room:
                        del self.rooms[key]
                    if key in self.requests:
                        self.requests[key].discard(body["request"])
                        if not self.requests[key]:
                            del self.requests[key]
                    room.busy = False
                raise
        try:
            return {"text": self.ask(room, target, text), "state": "answered", "model": room.model}
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            raise Problem(503, "The connection or the result could not be confirmed. No other assistant was used. Please do not send it twice.") from None
        finally:
            channel = None
            with self.lock:
                if room.uncertain:
                    channel = room.channel
                    room.client = room.channel = None
                    room.thread = ""
                saved = snapshot(room, "unknown" if room.uncertain else "answered" if room.client else "failed")
            if channel is not None:
                try:
                    channel.__exit__(None, None, None)
                except OSError:
                    pass
            try:
                self.persist(room, saved)
            finally:
                with self.lock:
                    room.busy = False
                    room.at = self.clock()
                    self.schedule()
