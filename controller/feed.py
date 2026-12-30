"""Project only the owner's text and assistant replies from the bound thread."""
import json
import re
import time

from hub.names import SLUG
from .decisions import Requests, questions
from . import media
from .windows import resume_params


def visible_text(text):
    if not isinstance(text, str):
        return ""
    # Session setup, execution traces and voice control messages are not chat.
    if text.lstrip().startswith(("# AGENTS.md instructions", f"You are the Codex {SLUG} hub,",
                                 "<environment_context>", "<system_instruction>",
                                 "<permissions instructions>", "<turn_aborted>", "<subagent_notification>")):
        return ""
    if text.lstrip().startswith("<send_user_message_question_reply>"):
        try:
            replies = json.loads(text.strip().split(">",1)[1].split("</send_user_message_question_reply>",1)[0])
            if not isinstance(replies,list):
                return ""
            return "\n".join(r["answer"] for r in replies if isinstance(r,dict) and isinstance(r.get("answer"),str))
        except (ValueError,IndexError):
            return ""
    if "<realtime_delegation>" in text:
        speech = re.search(r"<input>(.*?)</input>", text, re.S)
        if not speech or "<source>" in text:
            return ""
        text = speech[1]
    if text.startswith(("[STATUS] ", "[COMPLETE] ")):
        text = text.split(" ", 1)[1]
    return text.removeprefix("::codex-realtime-inline{}").strip()


def valid_id(value):
    return isinstance(value, str) and bool(value)


def row(item, root=None):
    if not isinstance(item, dict) or not valid_id(item.get("id")):
        return None
    kind = item.get("type")
    if kind == "userMessage":
        parts = item.get("content")
        if not isinstance(parts, list):
            return None
        item = {**item, "content": [part for part in parts if isinstance(part, dict)]}
        text = "\n".join(visible_text(c.get("text")) for c in item.get("content", [])
                         if c.get("type") == "text")
    elif kind == "agentMessage":
        if not isinstance(item.get("text"), str):
            return None
        text = visible_text(item["text"])
    elif kind == "imageGeneration":
        text = ""
    else:
        return None
    files = [media.described(info,source,root) for info,source in media.sources(item,root)][:24] if root else []
    if text.strip() or files:
        result = {"role": "owner" if kind == "userMessage" else "agent",
                  "id": item["id"], "text": text.strip(), "at": item.get("startedAtMs")}
        if files:
            result["files"] = files
        return result


def _items(client, thread, turn, after=None):
    """Read a turn in bounded pages. Discard non-chat items as we go."""
    params = {"threadId":thread, "turnId":turn, "sortDirection":"asc", "limit":64}
    if after:
        params["cursor"] = {"type":"item","itemId":after}
    cursors = set()
    while True:
        page = client.call("thread/items/list", params)
        for record in page["data"]:
            if record.get("turnId") != turn:
                raise ValueError("wrong turn in item page")
            item = record.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                continue
            if not item.get("startedAtMs"):
                item["startedAtMs"] = record.get("startedAtMs")
            if item.get("completedAtMs") is None:
                item["completedAtMs"] = record.get("completedAtMs")
            yield item
        cursor = page.get("nextCursor")
        if not cursor:
            return
        if cursor in cursors:
            raise ValueError("repeated item cursor")
        cursors.add(cursor)
        params["cursor"] = cursor


IN_PROGRESS = (None, "", "inProgress", "in_progress", "generating")


def _incomplete(item):
    kind = item.get("type")
    if kind not in ("agentMessage", "imageGeneration"):
        return False
    done = bool(item.get("completedAtMs"))
    if kind == "imageGeneration":
        status = item.get("status")
        return status in IN_PROGRESS or (not done and status not in ("failed", "cancelled"))
    return not done


def _messages(client, thread, turn, tail=None):
    after = tail.get("anchor") if tail is not None else None
    messages = {}
    # Live events can be older than the cursor. Rebuild drafts from the
    # saved item order at the cursor plus the items that follow it.
    if tail is not None:
        tail["questions"] = tail.get("anchorQuestions", [])
    advance = True
    for item in _items(client, thread, turn, after):
        if tail is not None:
            # Keep the final item as an anchor only. No tool or message text
            # is needed to recover notifications missed during a subscription.
            if _incomplete(item):
                advance = False
            if item["type"] == "userMessage":
                tail["questions"] = []
            elif item["type"] == "agentMessage" and item.get("questions"):
                tail["questions"] = questions(item["questions"])
            if advance and valid_id(item.get("id")):
                tail["anchor"] = item["id"]
                tail["anchorQuestions"] = tail["questions"]
        message = row(item, getattr(client,"media_root",None))
        if message:
            if tail is not None and message["role"] == "agent" and not item.get("completedAtMs"):
                message["complete"] = False
            messages[message["id"]] = message
    return list(messages.values())


def page(client, thread, cursor=None, tail=None):
    # Turn summaries often contain just the first prompt and one reply. Fetch
    # the full sequence of visible items, including follow-ups in long turns.
    params = {"threadId":thread, "itemsView":"notLoaded", "sortDirection":"desc", "limit":12}
    if cursor:
        params["cursor"] = cursor
    response = client.call("thread/turns/list", params)
    latest = response["data"][0] if response["data"] else {}
    tail = {} if tail is None else tail
    tail["lastTurn"] = latest.get("id")
    active = latest.get("id") if latest.get("status") == "inProgress" else None
    turns = []
    for turn in reversed(response["data"]):
        key = turn["id"]
        messages = _messages(client,thread,key,tail if key==active else None)
        if messages:
            turns.append({"id":key, "messages":messages})
    return {"turns":turns, "cursor":response.get("nextCursor"), "questionDrafts":tail.get("questions",[]),
            "activeTurn":active, "turnStartedAt":latest.get("startedAt") if active else None, "syncedAt":int(time.time()*1000)}


def reconcile(client, thread, active, tail):
    # A whole turn can be missed just before a new start. Check the chain
    # back to the last known head in the same read, within one page.
    prior = tail.pop("prior", [])
    data = client.call("thread/turns/list", {"threadId":thread,"itemsView":"notLoaded",
                                            "sortDirection":"desc","limit":1+len(prior)})["data"]
    if prior and [t["id"] for t in data[1:]] != [key for key in prior if key]:
        return None
    head = data[0] if data else {}
    current = head.get("id") if head.get("status") == "inProgress" else None
    if active != current or (not active and head.get("id") != tail.get("lastTurn")):
        return None
    previous = tail.get("questions",[])
    extra = _messages(client,thread,active,tail) if active else []
    result = {"catchup":extra,"activeTurn":active,"syncedAt":int(time.time()*1000)}
    if previous != tail.get("questions",[]):
        result["questionDrafts"] = tail.get("questions",[])
    return result


def initial_status(client,thread,tail):
    """A background watch needs the current state and prompts, not 12 turns."""
    heads = client.call("thread/turns/list", {"threadId":thread,"itemsView":"summary",
                                             "sortDirection":"desc","limit":1})["data"]
    head = heads[0] if heads else {}
    active = head.get("id") if head.get("status") == "inProgress" else None
    tail["lastTurn"] = head.get("id")
    drafts = []
    if active:
        # A summary can still contain the old question but omit the owner's
        # mid-turn reply. Use the latest actual item order, never that summary.
        # Leave anchor unset: a truncated tail slice cannot prove earlier items are complete.
        if any(i.get("questions") for i in head.get("items",[])):
            recent = client.call("thread/items/list", {"threadId":thread,"turnId":active,
                                                      "sortDirection":"desc","limit":24})["data"]
            for record in recent:
                if record.get("turnId")!=active:
                    raise ValueError("wrong turn in background watch")
                item=record["item"]
                if item.get("type")=="userMessage":
                    break
                if item.get("type")=="agentMessage" and item.get("questions"):
                    drafts=questions(item["questions"])
                    break
    tail["questions"]=drafts
    return {"background":True,"activeTurn":active,"turnStartedAt":head.get("startedAt") if active else None,"questionDrafts":drafts}


def follow(client, thread, verify, duty, interactive=False, mode="", observer=None, target="host", stdin=None):
    client.capture = True
    info = client.call("thread/resume", resume_params(thread, target, "manager"))
    state = verify(info["thread"], thread)
    tail = {}
    snapshot = initial_status(client,thread,tail) if mode=="background" else page(client,thread,tail=tail)
    if duty() != thread:
        return
    active = snapshot.get("activeTurn")
    if observer is not None:
        observer.start(info.get("model"))
        snapshot["contextStats"] = observer.watch_turn(active, info)
    prompts = Requests(thread,duty,stdin=stdin) if interactive else None
    flags = info["thread"]["status"].get("activeFlags", [])
    waiting=any(k in flags for k in ("waitingOnApproval","waitingOnUserInput"))
    yield {**snapshot, "waitingForOwner": waiting, "state": state, "model": info.get("model"), "effort": info.get("reasoningEffort")}
    # A new subscription periodically reconciles missed events and settings.
    deadline = time.monotonic() + (600 if mode else 90)
    recheck = time.monotonic() + 10
    verify_pending = time.monotonic() + 2
    while time.monotonic() < deadline or (prompts and prompts.pending):
        if prompts:
            prompts.watching=bool(waiting or prompts.pending or tail.get("questions"))
        event = prompts.next(client,active) if prompts else client.next_event(10)
        if prompts:
            for key, (expiry, _, _, _) in list(prompts.pending.items()):
                if time.monotonic() >= expiry:
                    yield {**prompts.drop(key),
                           "notice":"Request timed out. Outcome unknown. Check the original request."}
        if event and "answerResult" in event:
            yield event["answerResult"]
            continue
        if prompts and prompts.watching and time.monotonic() >= verify_pending:
            if waiting or prompts.pending:
                meta=client.call("thread/read",{"threadId":thread,"includeTurns":False})["thread"]
                verify(meta,thread)
                for change in prompts.reconcile(meta["status"]):
                    if "needsInput" in change:
                        waiting=change["needsInput"]
                    yield change
            if tail.get("questions"):
                recheck=0
            verify_pending=time.monotonic()+2
        if time.monotonic() >= recheck:
            if duty() != thread:
                return
            update = reconcile(client,thread,active,tail)
            if update is None:
                return
            yield update
            recheck = time.monotonic() + 10
        if not event:
            yield {"waiting": True}
            continue
        p = event.get("params") or {}
        if not isinstance(p, dict) or p.get("threadId") != thread:
            continue
        method = event.get("method")
        if not isinstance(method, str):
            continue
        if observer is not None and method in ("thread/tokenUsage/updated", "item/completed",
                                               "thread/settings/updated", "model/rerouted"):
            metrics = observer.record(method, p)
            if metrics is not None:
                yield {"contextStats": metrics}
        if method == "turn/completed":
            if not isinstance(p.get("turn", {}), dict):
                continue
            finished = p.get("turn",{}).get("id")
            if active and finished and finished != active:
                continue
            stats = {"contextStats":observer.watch_turn(None)} if observer else {}
            if not mode or not active or finished != active or (prompts and prompts.pending):
                yield {"state":"idle", **stats}
                return
            # One final incremental read closes any gap before the idle state.
            previous = tail.get("questions", [])
            extra = _messages(client,thread,active,tail)
            yield {"state":"idle","activeTurn":active,"catchup":extra,"syncedAt":int(time.time()*1000),
                   **({"questionDrafts":tail.get("questions",[])} if previous != tail.get("questions",[]) else {}),**stats}
            tail = {"lastTurn":active, "prior":tail.get("prior", [])}
            active = None
            continue
        if method in ("thread/closed", "thread/archived"):
            return
        if method == "turn/started":
            if not isinstance(p.get("turn"), dict) or not valid_id(p["turn"].get("id")):
                continue
            # Resume can buffer a start already included in the history read.
            if p["turn"]["id"] == tail.get("lastTurn"):
                if active:
                    yield {"state": "active", "activeTurn": active, "turnStartedAt": p["turn"].get("startedAt")}
                continue
            if active and not (prompts and prompts.pending):
                # The previous end never arrived. Reload both turns before losing its cursor.
                return
            prior = [tail.get("lastTurn"), *tail.get("prior", [])][:11]
            active = p["turn"]["id"]
            if prompts:
                for key in list(prompts.pending):
                    if prompts.pending[key][2].get("turnId")!=active:
                        yield prompts.drop(key)
            tail = {"lastTurn":active, "prior":prior}
            waiting=False
            stats = {"contextStats":observer.watch_turn(active)} if observer else {}
            yield {"state": "active", "activeTurn": active,"turnStartedAt":p["turn"].get("startedAt"),
                   "needsInput":False,"questionDrafts":[],**stats}
        elif method == "serverRequest/resolved" and prompts:
            result=prompts.resolve(p.get("requestId"))
            yield result or {"needsInput":bool(prompts.pending)}
            waiting=bool(prompts.pending)
            verify_pending=time.monotonic()+2
        elif method == "thread/status/changed":
            status = p.get("status")
            if not isinstance(status, dict) or not isinstance(status.get("activeFlags", []), list):
                continue
            flags = status.get("activeFlags", [])
            waiting=any(k in flags for k in ("waitingOnApproval","waitingOnUserInput"))
            yield {"needsInput":waiting}
        elif "id" in event and p.get("turnId"):
            if prompts and p["turnId"]==active:
                yield prompts.add(event)
            else:
                yield {"notice": "Controller waiting for confirmation. No answer sent. Check the original app."}
        elif p.get("turnId"):
            if method == "item/agentMessage/delta":
                if valid_id(p.get("itemId")) and isinstance(p.get("delta"), str):
                    yield {"turn": p["turnId"], "item": p["itemId"], "delta": p["delta"]}
            elif method in ("item/started", "item/completed"):
                item = p.get("item")
                if not isinstance(item, dict):
                    continue
                if prompts and method=="item/completed":
                    yield from prompts.completed(p["turnId"],item.get("id"))
                current = p["turnId"] == active
                if current and method == "item/completed" and item.get("type") == "agentMessage" and item.get("questions"):
                    tail["questions"]=questions(item["questions"])
                    yield {"questionDrafts":tail["questions"]}
                if current and item.get("type")=="userMessage" and tail.get("questions"):
                    tail["questions"]=[]
                    yield {"questionDrafts":[]}
                message = row(item, getattr(client,"media_root",None))
                if message:
                    if method == "item/started":
                        message["complete"] = False
                    if active and not current and message["role"] == "owner":
                        # A live reply dismisses the current draft. History belongs to its own turn.
                        yield {"activeTurn": p["turnId"], "catchup": [message]}
                    else:
                        yield {"turn": p["turnId"], "message": message}
