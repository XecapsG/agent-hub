"""Translate live Codex server requests into narrowly scoped human decisions."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import select
import sys
import time

from hub.targets import BUILT_IN, told
from .windows import TARGETS

# Native review handles complex grants and potentially sensitive details.
PRIVATE = re.compile(r"(?ai)(?:\.ssh|\.env\b|password|passwd|private.key|bearer |cookie|secret|"
                     r"token|api.key|credential|authorization:|\$[\w{]|\b\w+=\S|[\w-]{40,})")


# Additional safeguards on visible requests. Not a shell parser or an OS policy.
ADMIN = re.compile(r"(?i)(?<![\w.-])(?:sudo(?:edit)?|pkexec|doas|su|runuser)(?![\w.-])")
HIGH_IMPACT = re.compile(
    r"(?i)(?<![\w.-])(?:rm|rmdir|unlink|shred|truncate|mkfs(?:\.\w+)?|wipefs|"
    r"dd|chmod|chown|mount|umount|shutdown|reboot|kill(?:all)?|pkill|"
    r"push|publish|deploy|reset|clean|force|systemctl|service|crontab)(?![\w.-])")


def scope(event):
    # For suppressing duplicate reminders only. Never grants a permission.
    # Questions from two different steps can legitimately have the same wording.
    skip = () if event["method"] == "item/tool/requestUserInput" else ("itemId", "approvalId")
    params = {k:v for k,v in event["params"].items() if k not in skip}
    data = json.dumps([event["method"],params], sort_keys=True, separators=(",",":"))
    return hashlib.sha256(data.encode()).hexdigest()


def safe(text, limit=1200):
    return (isinstance(text, str) and 0 < len(text) <= limit and not PRIVATE.search(text)
            and not re.search(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", text))


def questions(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
        return []
    result = []
    for q in raw:
        if not isinstance(q,dict) or q.get("isSecret"):
            return []
        label = q.get("question") or q.get("title")
        opts = q.get("options") or []
        if not safe(label) or not isinstance(opts,list) or len(opts)>20:
            return []
        items = []
        for option in opts:
            item = option if isinstance(option,dict) else {"label":option}
            name, note = item.get("label"), item.get("description") or ""
            if not safe(name) or (note and not safe(note)):
                return []
            items.append({"label":name,"description":note})
        result.append({"title":label,"options":items,"free":not opts or bool(q.get("isOther"))})
    return result


def command_purpose(command):
    """Explain only exact invocations of this Hub's fixed launcher."""
    script = str(BUILT_IN["host"].folder/"bin/codex-window")
    match = re.fullmatch(r"(?:" + re.escape(script) + r"|" + re.escape(told(BUILT_IN["host"].folder/"bin/codex-window")) + r") "
                         r"(" + "|".join(TARGETS) + r") (manager|worker|reviewer)"
                         r"((?: --workspace-only --folder [\w./~-]+)?(?: --standby)?| --standby --workspace-only --folder [\w./~-]+| --flags)", command)
    if not match:
        return "Allow this?"
    project, role, option = match.groups()
    studio = "the server" if project == "host" else BUILT_IN[project].short or BUILT_IN[project].title
    seat = {"manager": "controller", "worker": "worker", "reviewer": "reviewer"}[role]
    restricted = "--workspace-only" in option
    if restricted and (project == "host" or role == "manager"):
        return "Allow this?"
    if "--standby" in option:
        access = ("It can read the project, but not its keys or anything else on this computer. It can only write in its own task folder, and Codex "
                  "reviews that automatically." if restricted
                  else "It can only write in the workspace, and Codex reviews that automatically." if project == "host"
                  else "It can reach the files and networks of the normal account, and Codex reviews that automatically.")
        return (f"Open a standby chat for the {seat} of {studio} to check how much it can read at once. {access} It uses quota for one AI chat and "
                "assigns no work yet. Allow it?")
    return f"Look up how much the {seat} of {studio} is planned to read at once. This only reads settings and starts no AI. Allow it?"


def describe(method,p):
    native = {"kind":"native","title":"The details cannot be shown here. Open the Codex app and decide in the chat it came from."}
    reason = p.get("reason") or ""
    if method == "item/commandExecution/requestApproval":
        command = p.get("command")
        if isinstance(command, str) and ADMIN.search(command):
            card = {"kind":"owner", "title":"This step needs administrator rights, so only you can do it.",
                    "impact":"First check the purpose, the effect, the steps, how to verify it and how to undo it. Never type a password into a chat."}
            if safe(reason):
                card["reason"] = reason
            return card
    if reason and not safe(reason):
        return native
    if method == "item/tool/requestUserInput":
        qs = questions(p.get("questions"))
        if qs and len({q.get("id") for q in p["questions"] if isinstance(q.get("id"),str)}) == len(qs):
            return {"kind":"input","title":"Choose or write an answer, then send it to this controller.","questions":qs}
    if method == "item/commandExecution/requestApproval":
        cmd, cwd = p.get("command"), p.get("cwd")
        decisions = p.get("availableDecisions")
        if (safe(cmd,2000) and "\n" not in cmd and safe(cwd) and "\n" not in cwd and not p.get("additionalPermissions")
                and not p.get("networkApprovalContext") and (decisions is None or
                ("accept" in decisions and "decline" in decisions))):
            title = command_purpose(cmd)
            card = {"kind":"command","title":title,"command":cmd,"cwd":cwd,"reason":reason}
            if HIGH_IMPACT.search(cmd):
                card.update(kind="native", title="This may affect files, services or what is published. Check in the original chat what is allowed, "
                                                 "what it changes and how to undo it.")
            elif title != "Allow this?" and "--standby" not in cmd.split():
                card.update(impact="Only reads the settings of the role and opens no chat.")
            return card
    if method == "item/permissions/requestApproval":
        permissions = {k:v for k,v in (p.get("permissions") or {}).items() if v is not None}
        if permissions == {"network":{"enabled":True}}:
            return {"kind":"network","title":"Allow this controller to go online until this task ends?","reason":reason}
    return native


def answer(card, params, value):
    if card["kind"] in ("command","network") and value in ("accept","decline"):
        if card["kind"] == "command":
            return {"decision":value}
        return {"permissions":{"network":{"enabled":True}} if value=="accept" else {}, "scope":"turn"}
    if card["kind"] == "input" and isinstance(value,list) and len(value)==len(card["questions"]):
        answers = {}
        for q, raw, choice in zip(card["questions"],params["questions"],value):
            if type(choice) is int and 0 <= choice < len(q["options"]):
                text = q["options"][choice]["label"]
            elif q["free"] and safe(choice,500) and choice.strip():
                text = choice.strip()
            else:
                return None
            answers[raw["id"]] = {"answers":[text]}
        return {"answers":answers}
    return None


class Pipe:
    """Line reader over raw stdin that reads in chunks without stranding buffered lines behind select()."""
    def __init__(self, stream=None):
        self.stream = stream
        self.buf = bytearray()
        self.eof = False

    def raw(self):
        stream = sys.stdin.buffer if self.stream is None else self.stream
        return getattr(stream, "raw", stream)

    def ready(self, limit=None):
        return b"\n" in self.buf or (limit is not None and len(self.buf) >= limit) or self.eof

    def pull(self, size=65536):
        chunk = self.raw().read(size)
        if chunk == b"":
            self.eof = True
        elif chunk:
            self.buf.extend(chunk)

    def take(self, limit=None):
        end = self.buf.find(b"\n")
        if limit is not None and (end >= limit or end < 0 and len(self.buf) >= limit):
            raise ValueError("answer too long")
        if end >= 0:
            line = bytes(self.buf[:end+1])
            del self.buf[:end+1]
            return line
        if self.eof:
            line = bytes(self.buf)
            self.buf.clear()
            return line
        return None

    def readline(self):
        pos = 0
        while self.buf.find(b"\n", pos) < 0 and not self.eof:
            pos = len(self.buf)
            self.pull()
        return self.take()


class Requests:
    def __init__(self, thread, duty, stdin=None):
        self.thread, self.duty = thread, duty
        self.stdin = stdin or Pipe()
        self.pending = {}
        self.submitted = set()
        self.absent = set()
        self.flags = {}
        self.watching = False
        self.groups = {}
        self.declined = set()

    def add(self,event):
        p = event["params"]
        if any(rid == event["id"] for _,rid,_,_ in self.pending.values()):
            return {}
        key = secrets.token_hex(16)
        card = describe(event["method"],p)
        private = {}
        if (event["method"] in ("item/commandExecution/requestApproval","item/permissions/requestApproval")
                or (card["kind"] == "input" and p.get("itemId"))):
            tag = scope(event)
            group = self.groups.setdefault(tag, secrets.token_hex(12))
            card["group"] = group
            if card["kind"] in ("command","network","input"):
                if group in self.declined or any(c.get("group")==group for *_,c in self.pending.values()):
                    card.update(kind="blocked", title="The same request is already waiting in this turn, or you turned it down. It was not asked again.")
                else:
                    private["_scope"] = tag
        self.flags[key] = ("waitingOnUserInput" if event["method"]=="item/tool/requestUserInput"
                           else "waitingOnApproval" if event["method"].endswith("/requestApproval")
                           else None)
        self.pending[key] = (time.monotonic()+300, event["id"], p, card)
        return {"request":{**card,"key":key}, **private}

    def drop(self,key):
        self.pending.pop(key,None)
        self.submitted.discard(key)
        self.absent.discard(key)
        self.flags.pop(key,None)
        return {"resolved":key}

    def resolve(self,ident):
        for key,(_,rid,_,_) in list(self.pending.items()):
            if rid == ident:
                return self.drop(key)
        return {}

    def completed(self,turn,item_id):
        if not item_id:
            return
        for key,(_,_,p,_) in list(self.pending.items()):
            if p.get("turnId")==turn and p.get("itemId")==item_id:
                yield self.drop(key)

    def reconcile(self,status):
        """Only revoke after two authoritative reads. Missing flags are unknown."""
        if status.get("type")=="idle":
            for key in list(self.pending):
                yield self.drop(key)
            yield {"needsInput":False}
            return
        flags=status.get("activeFlags")
        if status.get("type")!="active" or not isinstance(flags,list):
            self.absent.clear()
            return
        waiting=any(k in flags for k in ("waitingOnApproval","waitingOnUserInput"))
        for key,flag in list(self.flags.items()):
            if flag in flags or (flag is None and waiting):
                self.absent.discard(key)
            elif key in self.absent:
                yield self.drop(key)
            else:
                self.absent.add(key)
        yield {"needsInput":waiting}

    def respond(self,client,record,turn):
        key = record.get("key")
        entry = self.pending.get(key)
        if not entry or key in self.submitted:
            return {}
        expiry,ident,p,card = entry
        result = answer(card,p,record.get("value"))
        if (result is None or expiry<time.monotonic() or not turn or turn!=p.get("turnId")
                or p.get("threadId")!=self.thread or self.duty()!=self.thread):
            return {**self.drop(key),"notice":"The request has changed or the answer cannot be used, so nothing was sent. Please check in the Codex app."}
        self.submitted.add(key)
        if card["kind"] in ("command","network") and record.get("value") == "decline":
            self.declined.add(card["group"])
        client.send({"id":ident,"result":result})
        # Wait for serverRequest/resolved. A concurrent desktop answer wins.
        return {"submitted":key}

    def next(self,client,turn):
        if client.pending:
            return client.next_event(0)
        if self.stdin.ready(4097):
            if select.select([client.sock],[],[],0)[0]:
                return client.next_event(0)
        else:
            raw = self.stdin.raw()
            readable = select.select([client.sock,raw],[],[],1 if self.watching else 5)[0]
            if client.sock in readable:
                return client.next_event(0)
            if raw not in readable:
                return None
            self.stdin.pull()
        line = self.stdin.take(4097)
        if line is None:
            return None
        if not line:
            return {"method":"thread/closed","params":{"threadId":self.thread}}
        return {"answerResult":self.respond(client,json.loads(line),turn)}
