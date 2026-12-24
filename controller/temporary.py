"""Short-lived owner consultations. Never adopt, resume or stop an existing thread."""
from dataclasses import dataclass, field
from pathlib import Path
import json
import re
import threading
import time

from hub.deliveries import fingerprint
from hub.store import Problem, require, string
from hub.targets import BUILT_IN, TARGETS
from . import english, windows
from .targets import STUDIOS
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
    metadata: dict = field(default_factory=dict, repr=False)
    store: object = field(default=None, repr=False)
    cache_key: str = field(default="", repr=False)


def prefix(actor, target):
    return "consult/"+fingerprint(actor)+"/"+target+"/"


def remember(room, state, *, archived=None):
    if not room.store:
        return
    now = time.time()
    room.metadata.update(state=state, updated=now)
    if archived is not None:
        room.metadata["archived"] = archived
    room.store.cache_put(room.cache_key, now, room.metadata)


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

    def release(self, room):
        """Unsubscribe only this connection. An unknown turn must never be interrupted."""
        if room.busy or room.uncertain or room.promoted:
            return False
        if room.client is None:
            return True
        try:
            reply = room.client.call("thread/unsubscribe", {"threadId": room.thread})
            if reply.get("status") not in ("unsubscribed", "notSubscribed", "threadNotFound"):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            room.uncertain = True
        finally:
            room.channel.__exit__(None, None, None)
            room.client = room.channel = None
            room.thread = ""
        remember(room, "unknown" if room.uncertain else "released")
        return not room.uncertain

    def sweep(self):
        with self.lock:
            self.timer = None
            for room in self.rooms.values():
                if room.client and self.clock()-room.at >= self.timeout:
                    self.release(room)
            self.schedule()

    def schedule(self):
        if self.timer is None and any(r.client and not r.uncertain for r in self.rooms.values()):
            self.timer = threading.Timer(min(60, self.timeout), self.sweep)
            self.timer.daemon = True
            self.timer.start()

    def start(self, room, target):
        if room.model not in self.available():
            raise Problem(409, "The current subscription does not confirm this model. No other assistant was used.")
        channel = self.factory(experimental=True)
        client = channel.__enter__()
        try:
            added = target not in BUILT_IN
            root = (TARGETS[target].folder if added else STUDIOS[target][0] if target in STUDIOS
                    else Path(__file__).resolve().parents[1])
            # Consultation has no assignment, no approval surface and no write authority.
            client.capture = True
            result = client.call("thread/start", {
                "cwd": str(root), "model": room.model, "ephemeral": True, "sandbox": "read-only",
                "approvalPolicy": "on-request", "approvalsReviewer": "auto_review",
                "config": {**windows.settings("host" if added else target, "worker"), "web_search": "disabled",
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
            for row in records:
                if row["state"] in ("busy", "answered") and (actor, target, row["room"]) not in self.rooms:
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
        with self.lock:
            room = self.rooms.get(key)
            if op == "status":
                return {"state": ("absent" if not room else "busy" if room.busy else "unknown" if room.uncertain
                                  else "active" if room.client else "closed")}
            if op == "restore" or (op == "release" and not room and store):
                require(store is not None)
                cache_key = prefix(actor, target)+body["room"]
                _, metadata = store.cache(cache_key)
                require(metadata and metadata["state"] in ("released", "failed"), "Only quick questions that are confirmed as ended can be tidied up")
                metadata.update(archived=op == "release", updated=time.time())
                store.cache_put(cache_key, metadata["updated"], metadata)
                if room:
                    room.metadata = metadata
                return {"state": "closed"}
            if op == "release":
                if not room or not self.release(room):
                    raise Problem(409, "The chat is still working, was handed on, or is not confirmed as ended. It was not forced to close.")
                remember(room, "released", archived=True)
                return {"state": "closed"}
            require(body["model"] == windows.ASTRA and re.fullmatch("[0-9a-f]{32}", string(body["request"], 32)))
            text = string(body["text"], 4000, True)
            if key in self.requests and body["request"] in self.requests[key]:
                raise Problem(409, "This was already sent. See first whether there is an answer, and do not send it twice")
            if room and (not room.client or room.busy or room.uncertain or room.promoted):
                raise Problem(409, "The earlier quick question is closed, busy or not confirmed. Please do not send it twice.")
            if not room:
                require(sum(1 for r in self.rooms.values() if r.client or r.busy) < 8,
                        "All quick questions are in use. Tidy up, then try again")
                room = Room(body["model"], self.clock())
                if store:
                    now = time.time()
                    room.store = store
                    room.cache_key = prefix(actor, target)+body["room"]
                    room.metadata = {"room": body["room"], "model": room.model, "created": now, "updated": now,
                                     "archived": False, "state": "busy"}
                    if store.claim_index(room.cache_key, room.metadata) is not None:
                        raise Problem(409, "This quick question is already on record. No second assistant was started")
                self.rooms[key] = room
            else:
                remember(room, "busy")
            self.requests.setdefault(key, set()).add(body["request"])
            room.busy = True
        try:
            return {"text": self.ask(room, target, text), "state": "answered", "model": room.model}
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            raise Problem(503, "The connection or the result could not be confirmed. No other assistant was used. Please do not send it twice.") from None
        finally:
            with self.lock:
                room.busy = False
                room.at = self.clock()
                self.schedule()
                remember(room, "unknown" if room.uncertain else "answered" if room.client else "failed")
