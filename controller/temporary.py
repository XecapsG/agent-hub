"""Short-lived owner consultations. Never adopt, resume or stop an existing thread."""
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
import queue
import re
import sqlite3
import subprocess
import threading
import time

from hub.deliveries import fingerprint
from hub.names import SLUG
from hub.store import Problem, require, string
from hub.targets import TARGETS
from . import english, stand_in, windows
from .transport import Refused, connect

PROFILE = "consult"
DISABLED = ("shell_tool", "apps", "plugins", "browser_use", "browser_use_external", "computer_use")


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


def no_connectors(client):
    listed = client.call("mcpServerStatus/list", {})
    rows = listed.get("data")
    return (isinstance(rows, list) and not listed.get("nextCursor") and not any(
        not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"]
        or any(row.get(k) for k in ("serverInfo", "serverCapabilities", "tools", "toolsError", "resources", "resourceTemplates"))
        for row in rows))


def flags(root, target, servers, rows):
    pairs = {**windows.settings(target if target in windows.TARGETS else "host", "worker"),
             "default_permissions": PROFILE, "approval_policy": "never",
             "check_for_update_on_startup": False, "web_search": "disabled", "project_doc_max_bytes": 0,
             "shell_environment_policy.inherit": "core",
             **{f"features.{name}": False for name in DISABLED}}
    args = [f"{k}={json.dumps(v)}" for k, v in pairs.items()]
    if servers:
        args.append("mcp_servers={"+",".join(f"{json.dumps(name, ensure_ascii=False)}={{enabled=false}}" for name in servers)+"}")
    args += [f"permissions.{PROFILE}.filesystem={stand_in.table(rows)}",
             f"permissions.{PROFILE}.network={{enabled=false}}",
             "projects={"+json.dumps(str(root), ensure_ascii=False)+'={trust_level="untrusted"}}']
    return [part for row in args for part in ("-c", row)]


class PipeClient:
    """JSON-RPC client over one dedicated Codex app-server subprocess."""
    def __init__(self, child, patience=20):
        self.child, self.patience = child, patience
        self.serial, self.capture = 0, False
        self.pending = deque(maxlen=1024)
        self.lines = queue.Queue()
        try:
            threading.Thread(target=self._read, daemon=True).start()
        except RuntimeError:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.child.stdout:
                if line.strip():
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        self.lines.put(obj)
        except (OSError, ValueError):
            pass
        finally:
            self.lines.put(None)

    def send(self, obj):
        self.child.stdin.write(json.dumps(obj, ensure_ascii=False)+"\n")
        self.child.stdin.flush()

    def call(self, method, params):
        self.serial += 1
        self.send({"method": method, "id": self.serial, "params": params})
        deadline = time.monotonic()+self.patience
        while True:
            left = deadline-time.monotonic()
            if left <= 0:
                raise TimeoutError()
            try:
                msg = self.lines.get(timeout=left)
            except queue.Empty:
                raise TimeoutError() from None
            if msg is None:
                raise OSError("disconnected")
            if msg.get("id") == self.serial and "method" not in msg:
                if isinstance(msg.get("error"), dict) and "result" not in msg:
                    raise Refused("request rejected")
                if "error" in msg or not isinstance(msg.get("result"), dict):
                    raise ValueError("invalid response")
                return msg["result"]
            if self.capture and "method" in msg:
                self.pending.append(msg)

    def next_event(self, timeout):
        if self.pending:
            return self.pending.popleft()
        try:
            msg = self.lines.get(timeout=timeout)
        except queue.Empty:
            return None
        if msg is None:
            raise OSError("disconnected")
        return msg

    def close(self):
        try:
            if hasattr(self.child.stdin, "close"):
                self.child.stdin.close()
        except OSError:
            pass
        try:
            if self.child.poll() is None:
                self.child.terminate()
            self.child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            try:
                self.child.wait(timeout=5)
            except OSError:
                pass
        except OSError:
            pass
        try:
            if hasattr(self.child.stdout, "close"):
                self.child.stdout.close()
        except OSError:
            pass


_spawner_lock = threading.Lock()
_spawner_queue = None


def _spawn_loop(inbox):
    while True:
        fn, args, kwargs, done = inbox.get()
        try:
            done.put((True, fn(*args, **kwargs)))
        except BaseException as exc:
            done.put((False, exc))


def _spawn(fn, *args, **kwargs):
    global _spawner_queue
    with _spawner_lock:
        if _spawner_queue is None:
            inbox = queue.Queue()
            threading.Thread(target=_spawn_loop, args=(inbox,), daemon=True).start()
            _spawner_queue = inbox
        inbox = _spawner_queue
    done = queue.Queue(1)
    inbox.put((fn, args, kwargs, done))
    ok, value = done.get()
    if not ok:
        raise value
    return value


@contextmanager
def launch(root, cli_flags, spawn=subprocess.Popen):
    # Spawn from a persistent daemon thread so Linux PR_SET_PDEATHSIG (setpriv) tracks the server, not one HTTP request thread.
    child = _spawn(spawn, [*stand_in.TIED, str(stand_in.CODEX), "app-server", *cli_flags],
                   cwd=str(root), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                   text=True, encoding="utf-8", errors="replace", bufsize=1,
                   env={**os.environ, "CODEX_HOME": str(stand_in.codex_home())})
    client = PipeClient(child)
    try:
        client.call("initialize", {"clientInfo": {"name": SLUG+"_consult", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
        client.send({"method": "initialized"})
        yield client
    finally:
        client.close()


class Consultations:
    """All identifiers, active subscriptions and replay guards are process-local."""
    def __init__(self, factory=connect, clock=time.monotonic, timeout=1800, runner=None):
        self.factory, self.clock, self.timeout = factory, clock, timeout
        self.runner = runner or (launch if factory is connect else lambda root, cli_flags: factory(experimental=True, flags=cli_flags))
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
            timer = threading.Timer(min(60, self.timeout), self.sweep)
            timer.daemon = True
            timer.start()
            self.timer = timer

    def start(self, room, target):
        if room.model not in self.available():
            raise Problem(409, "This subscription does not confirm the model. No other helper was used.")
        try:
            servers = stand_in.connectors()
        except stand_in.Refused:
            raise Problem(409, "The model or the read-only limit of the quick question was not confirmed. Nothing was sent.") from None
        root = TARGETS[target].folder
        rows = {":minimal": "read", **dict.fromkeys(stand_in.reserved(), "deny")}
        # Run a dedicated short-lived app-server with connectors and tools disabled at startup.
        channel = self.runner(root, flags(root, target, servers, rows))
        client = channel.__enter__()
        try:
            if not no_connectors(client):
                raise Problem(409, "The model or the read-only limit of the quick question was not confirmed. Nothing was sent.")
            # Consultation has no assignment, no approval surface, no file access beyond :minimal and no write authority.
            config = {**windows.settings(target if target in windows.TARGETS else "host", "worker"),
                      "default_permissions": PROFILE,
                      "permissions": {PROFILE: {"filesystem": rows, "network": {"enabled": False}}},
                      "projects": {str(root): {"trust_level": "untrusted"}},
                      "web_search": "disabled",
                      **{f"features.{name}": False for name in DISABLED},
                      **({"mcp_servers": {name: {"enabled": False} for name in servers}} if servers else {})}
            client.capture = True
            result = client.call("thread/start", {
                "cwd": str(root), "model": room.model, "ephemeral": True,
                "permissions": PROFILE, "approvalPolicy": "never", "config": config,
                "developerInstructions": "Text-only consultation. No tools, filesystem, shell, network, "
                                         "dispatch, approval, spending, writes or project actions."})
            meta, box = result["thread"], result.get("sandbox")
            profile = result.get("activePermissionProfile")
            access = box.get("access") if isinstance(box, dict) else None
            if (not meta.get("id") or meta.get("ephemeral") is not True or meta.get("archived")
                    or meta.get("parentThreadId") or meta.get("cwd") != str(root)
                    or meta["status"]["type"] != "idle" or result.get("model") != room.model
                    or not isinstance(profile, dict) or profile.get("id") != PROFILE
                    or result.get("approvalPolicy") != "never" or not isinstance(box, dict)
                    or box.get("type") != "readOnly" or box.get("networkAccess") is not False
                    or box.get("writableRoots") or box.get("readableRoots")
                    or access is not None and (not isinstance(access, dict) or access.get("type") != "restricted"
                                               or access.get("readableRoots"))):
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
        try:
            result = client.call("turn/start", {"threadId": room.thread, "model": room.model,
                                                "input": [{"type": "text", "text": text}]})
        except Refused:
            # Only an explicit rejection proves no turn began. Keep the request number spent.
            room.uncertain = False
            raise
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
                raise Problem(409, "This was already sent. See first whether there is an answer, and do not send it twice",
                              uncertain=bool(room and (room.uncertain or room.busy)), recorded=bool(room))
            if room and (not room.client or room.busy or room.uncertain or room.promoted):
                raise Problem(409, "The earlier quick question is closed, busy or not confirmed. Please do not send it twice.",
                              uncertain=room.uncertain or room.busy, recorded=True)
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
                        raise Problem(409, "This quick question is already on record. No second helper started",
                                      uncertain=False, recorded=False)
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
        failed = True
        try:
            answer = self.ask(room, target, text)
            failed = False
            return {"text": answer, "state": "answered", "model": room.model}
        except Problem as exc:
            raise Problem(exc.status, str(exc), uncertain=room.uncertain, recorded=True) from None
        except (OSError, sqlite3.Error, subprocess.SubprocessError, TypeError, ValueError, KeyError, AttributeError):
            raise Problem(503, "Could not confirm the connection or result. No other helper was used. Do not send again.",
                          uncertain=room.uncertain, recorded=True) from None
        finally:
            channel = None
            with self.lock:
                if room.uncertain or (failed and room.client is not None):
                    channel = room.channel
                    room.client = room.channel = None
                    room.thread = ""
                state = "unknown" if room.uncertain else ("failed" if fresh else "released") if failed else "answered"
                saved = snapshot(room, state)
            if channel is not None:
                try:
                    channel.__exit__(None, None, None)
                except OSError:
                    pass
            try:
                self.persist(room, saved)
            except (sqlite3.Error, OSError):
                pass
            finally:
                with self.lock:
                    room.busy = False
                    room.at = self.clock()
                    self.schedule()
