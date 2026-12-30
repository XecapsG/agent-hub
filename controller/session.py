"""Private client bound to the configured controller, with no arbitrary RPC."""
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from .transport import connect
from hub import machine
from hub.names import RUN, SLUG
from .context_stats import digest
from .windows import resume_params
from . import feed, targets, media

ROOT = Path(__file__).resolve().parent.parent
CODEX, CLAUDE = (f"{who}-{RUN.name}.service" for who in ("codex", "claude"))
POINTER = Path.home()/".config"/RUN.name/"codex-thread"
OPUS_SEAT = Path.home()/f".config/systemd/user/{CLAUDE}.d/90-{SLUG}-opus.conf"
UNKNOWN = "Disconnected. Delivery unconfirmed. Check the original app."


class Unavailable(Exception):
    pass


def claude_holds():
    """Whether Claude has the host chat. Only a server where Codex once had it has a pointer to that session, and there a file says who has it now."""
    return not machine.SYSTEMD or OPUS_SEAT.exists() or not POINTER.exists()


def duty():
    # systemd can still report the shared tmux server active after Codex left.
    if not machine.SYSTEMD:
        raise Unavailable("The Codex host seat needs Linux and systemd.")
    if OPUS_SEAT.exists():
        raise Unavailable("Host controller changed. Old session not connected. Open the current chat in the Hub.")
    services = subprocess.run(
        ["/usr/bin/systemctl", "--user", "is-active", CODEX, CLAUDE],
        env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}, capture_output=True, timeout=3)
    if services.stdout.splitlines() != [b"active", b"inactive"]:
        raise Unavailable("Sole controller unconfirmed. Sending paused. Check the duty record.")
    thread = POINTER.read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", thread):
        raise Unavailable("Controller session not registered. No connection made. Check session registration.")
    return thread


def check(meta, thread, target="host"):
    correct = targets.matches(meta, target) if target != "host" else meta.get("cwd") == str(ROOT)
    if not correct or meta.get("id") != thread or meta.get("archived") or meta.get("parentThreadId"):
        raise Unavailable("Controller session differs from registration. No connection made. Check registration.")
    state = meta["status"]["type"]
    if state not in ("idle", "active"):
        raise Unavailable("Controller not ready. No connection made. Try again later.")
    return state


def current(client, thread, target="host", timing=None):
    ids = targets.loaded(client)
    if thread not in ids:
        raise Unavailable("Duty session offline. No new session created. Check the controller connection.")
    info = client.call("thread/read", {"threadId": thread, "includeTurns": False})["thread"]
    if timing is not None:
        timing["createdAt"]=info.get("createdAt")
    return check(info, thread, target)


def inspect(client, thread, target="host", catalog=True, verified=None):
    timing = {"createdAt":(verified or {}).get("createdAt"),"turnStartedAt":None}
    state = check(verified,thread,target) if verified else current(client, thread, target, timing)
    active = None
    if state == "active":
        turns = client.call("thread/turns/list", {"threadId": thread, "limit": 1,
                                                 "sortDirection": "desc", "itemsView": "notLoaded"})["data"]
        if turns and turns[0]["status"] == "inProgress":
            active = turns[0]["id"]
            timing["turnStartedAt"] = turns[0].get("startedAt")
    models = {}
    if not catalog:
        return {**timing,"state":state,"activeTurn":active,"models":models}
    for item in client.call("model/list", {})["data"]:
        if not item.get("hidden") and "text" in item.get("inputModalities", ["text"]):
            models[item["model"]] = {"label": item["displayName"],
                "levels": [v["reasoningEffort"] for v in item["supportedReasoningEfforts"]]}
    return {**timing,"state": state, "models": models, "activeTurn": active}


def reply(client, thread, turn):
    # Only live assistant text from the accepted web turn can leave this process.
    deadline = time.monotonic() + 3600
    client.sock.settimeout(3600)
    while time.monotonic() < deadline:
        event = client.receive()
        method = event.get("method")
        p = event.get("params") or {}
        if not isinstance(p, dict) or p.get("threadId") != thread:
            continue
        if method == "turn/completed" and isinstance(p.get("turn"), dict) and p["turn"].get("id") == turn:
            if p["turn"].get("status") != "completed":
                raise Unavailable("Turn interrupted. Reply may be incomplete. Check the original app.")
            yield {"done": True}
            return
        if p.get("turnId") != turn:
            continue
        if method == "item/agentMessage/delta":
            if feed.valid_id(p.get("itemId")) and isinstance(p.get("delta"), str):
                yield {"item": p["itemId"], "delta": p["delta"]}
        elif method == "item/completed" and isinstance(item := p.get("item"), dict) and item.get("type") == "agentMessage":
            if feed.valid_id(item.get("id")) and isinstance(item.get("text"), str):
                yield {"item": item["id"], "text": item["text"]}
        elif "id" in event:
            yield {"notice": "Controller waiting for confirmation. No answer sent. Check the original app."}
    raise TimeoutError


def exchange(request, *, observer_factory=None, recover=None, read_pin=None, stdin=None):
    attempted = False
    action = request.get("action")
    try:
        target = request.get("target","host")
        host_id = duty() if target == "host" else None
        if host_id and action and request.get("thread") != host_id:
            raise Unavailable("Controller session changed. Action stopped. Reload the chat.")
        with connect() as client:
            pin = read_pin(target) if read_pin else None
            if recover and not action and "text" not in request:
                recovered = recover(client, target, host_id, ROOT)
                if pin and pin != recovered:
                    raise Unavailable("Controller registration changed. Action stopped. Check the duty record.")
                pin = recovered
                if host_id and duty() != host_id:
                    raise Unavailable("Controller session changed. Action stopped. Reload the chat.")
            verified = {}
            def registered():
                if target == "host":
                    return duty()
                candidate = targets.resolve(client,target,verified)
                if not candidate or (pin and digest(candidate) != pin):
                    raise Unavailable("Controller offline or name shared. Session unchanged. Check the session list.")
                return candidate
            thread = host_id or registered()
            if pin and digest(thread) != pin:
                raise Unavailable("Controller registration differs from session. Connection closed. Check registration.")
            client.media_root = ROOT if target=="host" else targets.STUDIOS[target][0]
            if action:
                if request["thread"] != thread:
                    raise Unavailable("Controller session changed. Action stopped. Reload the chat.")
                if thread in verified:
                    check(verified[thread],thread,target)
                else:
                    current(client, thread, target)
                if action == "history":
                    yield feed.page(client, thread, request["cursor"])
                elif action == "watch":
                    observer = observer_factory(target, thread) if observer_factory else None
                    yield from feed.follow(client, thread, lambda m,t: check(m,t,target), registered,
                                           interactive=request.get("interactive",False),
                                           mode=request.get("mode",""), observer=observer, target=target, stdin=stdin)
                elif action == "stop":
                    # The daemon ends this turn only. One that has begun since then has another number.
                    if (inspect(client, thread, target, catalog=False, verified=verified.get(thread))["activeTurn"] != request["expectedTurn"]
                            or registered() != thread):
                        raise Unavailable("That turn ended or changed. Nothing was stopped. Check the chat.")
                    client.call("turn/interrupt", {"threadId": thread, "turnId": request["expectedTurn"]})
                    yield {"stopped": True}
                elif action == "asset":
                    yield media.fetch(client,thread,request["reference"],client.media_root)
                return
            status = inspect(client, thread, target, catalog=("text" not in request and not request.get("renew")) or bool(request.get("model")), verified=verified.get(thread))
            if "text" not in request:
                yield {**status, "thread": thread, "canStop": True}
                return
            if request["thread"] != thread:
                raise Unavailable("Controller session changed. Action stopped. Reload the chat.")
            inputs = [{"type":"text","text":request["text"]}] if request["text"].strip() else []
            inputs.extend({"type":"image","url":url} for url in request.get("images",[]))
            params = {"threadId":thread,"input":inputs}
            model, effort = request["model"], request["effort"]
            expected = request.get("expectedTurn")
            if expected:
                if model or effort or status["activeTurn"] != expected or registered() != thread:
                    raise Unavailable("Task changed. Follow-up not sent. Draft kept. Check the current task.")
                # The daemon atomically checks the precondition at delivery.
                # Never turn a failed steer into a new task or retry it.
                attempted = True
                result = client.call("turn/steer", {**params, "expectedTurnId": expected})
                if result.get("turnId") != expected:
                    raise ValueError("unexpected turn")
                yield {"accepted": True, "turn": expected, "steered": True}
                return
            if status["state"] != "idle":
                raise Unavailable("Controller on next turn. Follow-up not sent. Check the draft.")
            if model:
                if model not in status["models"]:
                    raise Unavailable("Model unavailable. No switch made. Reload the model list.")
                params["model"] = model
            if effort:
                if not model or effort not in status["models"][model]["levels"]:
                    raise Unavailable("Effort unsupported by this model. No switch made. Choose another effort.")
                params["effort"] = effort
            # Subscribe to the already loaded thread without requesting prior turns.
            info = client.call("thread/resume", resume_params(thread, target, "manager"))
            if check(info["thread"], thread, target) != "idle" or registered() != thread:
                raise Unavailable("Controller status changed. Message not sent. Check the current controller.")
            attempted = True
            result = client.call("turn/start", params)
            turn = result["turn"]["id"]
            if not isinstance(turn, str) or not turn:
                raise ValueError("missing turn id")
            yield {"accepted": True, "turn": turn}
            # New clients already receive the reply on their watch connection.
            if expected is None:
                yield from reply(client, thread, turn)
    except Unavailable as exc:
        yield {"error": str(exc), "attempted": attempted}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, subprocess.SubprocessError):
        if action == "asset":
            yield {"error":"Attachment moved, too large or unavailable. File skipped. Choose the attachment again."}
            return
        elif action:
            yield {"error": "Sync interrupted. Latest changes unconfirmed. Reconnect."}
            return
        yield {"error": UNKNOWN if attempted else "Controller unavailable. Message not sent. Check the controller connection.", "attempted": attempted}
