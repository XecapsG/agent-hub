"""What the server of the demo says, and how it changes with every step, taken from the real one. For export.py.

    python3 -m demo.record LANGUAGE [--probe] [--only send/host] [--ends]     prints one JSON document

Every answer that a page can read is a document. The clock stands still while something is tried: a message, an answer to a question,
another AI for a chat, a new project. After each step all documents are read again, and what differs is kept. demo/page/alone.js puts
the same differences in, at the same distance in time. Nothing here knows what the story says, so a new story needs no change here.

In the documents a text that begins with \\x01 stands for a value that the page works out:
    b12.5  this many seconds after the story began      t3   after the step that brings it      n-4  before now, whenever it is read
    B T N  the same in milliseconds                     iso… the same written as a date          w7   number 7 of `waves`, a reading that moves
Numbers from 7100000 on are ids that were made during the recording. The page gives its own.
"""
import base64
from datetime import datetime
import hashlib
import heapq
import io
import itertools
import json
import os
import re
import sys
import time

from . import __main__ as start

DAY = 86400
WAVES = 12  # Readings of the computer, ten seconds apart. The page goes through them again and again.
# Where the ids of things begin that are made while recording. Table: first number.
FRESH = {"seat_messages": 7100000, "reports": 7200000, "asks": 7300000, "ask_notes": 7400000, "todos": 7500000, "shifts": 7600000}
TASKS = 7700000
WORDS = ("ZqAqZ", "ZqBqZ", "ZqCqZ")  # Stand for what a visitor types.
MARK = "\x01"
KEYS = ("id", "key", "ref", "space", "seat", "ident", "name", "project", "unit", "path", "label", "pin")


# ---- differences between two documents

def keyed(rows):
    """The field by which the entries of a list can be told apart."""
    if rows and all(isinstance(row, dict) for row in rows):
        for key in KEYS:
            names = [row.get(key) for row in rows]
            if all(isinstance(name, (str, int)) for name in names) and len(set(names)) == len(names):
                return key
    return None


def difference(old, new):
    """None when equal, else what alone.js understands: = value, + number, { fields, [ entries of a list, < more at the end, > more in front."""
    if type(old) is type(new) and old == new:
        return None
    if isinstance(old, dict) and isinstance(new, dict):
        out = {"{": {k: d for k in new if k in old and (d := difference(old[k], new[k])) is not None}}
        if more := {k: v for k, v in new.items() if k not in old}:
            out["*"] = more
        if gone := [k for k in old if k not in new]:
            out["-"] = gone
        return out
    if isinstance(old, list) and isinstance(new, list):
        key = keyed(old+[]) if not new else keyed(new) if not old else keyed(old) if keyed(old) == keyed(new) else None
        if key:
            return entries(old, new, key)
        if len(new) > len(old) and new[:len(old)] == old:
            return {"<": new[len(old):]}
        if len(new) > len(old) and new[-len(old):] == old:
            return {">": new[:len(new)-len(old)]}
    number = (int, float)
    if type(old) in number and type(new) in number and max(abs(old), abs(new)) < 1e9 and not any(FRESH["seat_messages"] <= v < TASKS+100000 for v in (old, new)):
        return {"+": round(new-old, 6)}
    return {"=": new}


def entries(old, new, key):
    before, after = {row[key]: row for row in old}, {row[key]: row for row in new}
    out = {"[": key, "{": {}, "-": [k for k in before if k not in after], "at": []}
    for name, row in after.items():
        if name in before and (d := difference(before[name], row)) is not None:
            out["{"][name] = d
    # Entries that stay in their order keep their place. All others are put behind the one that stands before them.
    stay, line, best = [k for k in after if k in before], [k for k in before if k in after], {}
    for name in stay:
        place = line.index(name)
        prior = max((v for k, v in best.items() if k < place), key=len, default=[])
        if len(prior)+1 > len(best.get(place, [])):
            best[place] = prior+[name]
    still, last = set(max(best.values(), key=len, default=[])), None
    places = list(after)
    end = max((places.index(name) for name in still), default=-1)
    for at, (name, row) in enumerate(after.items()):
        if name not in still:
            # True: at the end, whatever else has been added there in the meantime.
            out["at"].append([name, True if 0 <= end < at else last, *([row] if name not in before else [])])
        last = name
    out["{"] = [[k, d] for k, d in out["{"].items()]
    return {k: v for k, v in out.items() if v or k == "["}


# ---- values that depend on the time

def spelled(value):
    """A date written as text, in seconds. Only the form with a time and a zone."""
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)", value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    return None


def moment(value, kind, zero):
    """`value` as distance from `zero`, or None when it is no time near it."""
    if type(value) in (int, float):
        for scale, letter in ((1, kind), (1000, kind.upper())):
            if abs(value/scale-zero) < 400*DAY:
                return f"{MARK}{letter}{round(value/scale-zero, 3):g}" if abs(value/scale-zero) < 1e5 else f"{MARK}{letter}{round(value/scale-zero, 3)}"
    elif (at := spelled(value)) is not None:
        return f"{MARK}iso{kind}{round(at-zero, 3)}"
    return None


def walk(value, change, path=()):
    if isinstance(value, dict):
        return {k: walk(v, change, (*path, k)) for k, v in value.items()}
    if isinstance(value, list):
        return [walk(v, change, (*path, i)) for i, v in enumerate(value)]
    return change(value, path)


def seconds(value):
    return value if type(value) in (int, float) else spelled(value)


# ---- the server without a network

class Recorder:
    def __init__(self, args, home, probe, only=""):
        from hub.targets import BUILT_IN
        from . import clock, stage, web
        self.args, self.home, self.folder, self.clock, self.probe, self.only = args, home, home.parent, clock, probe, only
        self.life = life = start.begin(args, home)
        self.store, self.zero = life.store, args.at
        # Waiting is counted here, so that a minute of the story takes no minute.
        self.passed = 0.0
        stage.time = type("Time", (), {"time": staticmethod(time.time), "monotonic": staticmethod(lambda: self.passed)})
        life.rng.uniform = lambda low, high: (low+high)/2
        for ident in BUILT_IN:
            life.sit(ident)
        self.server = web.Site(8190, life, "record", "", [], args.lang)
        server = self.server

        class Direct(web.Handler):
            def __init__(self, raw):
                self.raw = raw
                super().__init__(None, ("127.0.0.1", 0), server)

            def setup(self):
                self.connection, self.rfile, self.wfile = self.request, io.BytesIO(self.raw), io.BytesIO()

            def finish(self):
                self.out = self.wfile.getvalue()

        self.direct = Direct
        self.ends = None  # With --ends the documents after each action are printed too, for the test.
        self.new, self.free = {WORDS[1].lower()}, next(life.numbers)
        self.assets, self.files = {}, {}
        self.begun = 0.0
        # The answers of the page wait a few seconds before they go out. That time passes here too.
        from hub import asks
        life.frozen = lambda: self.passed-self.begun >= asks.HOLD
        # The Hub looks at the workers in a thread and keeps the result for some seconds.
        from hub import crew
        crew.workers.current = lambda: tuple(life.story.people())
        life.refresh()

    def ask(self, path, body=None, method=None):
        data = b"" if body is None else json.dumps(body).encode()
        port = self.server.server_port
        head = (f"{method or ('GET' if body is None else 'POST')} {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
                f"X-Hub: 1\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n").encode()
        head, _, content = self.direct(head+data).out.partition(b"\r\n\r\n")
        return int(head.split()[1]), content, re.search(rb"(?im)^content-type: ([^;\r]+)", head)[1].decode()

    def json(self, path, body=None, method=None):
        code, content, _ = self.ask(path, body, method)
        if code != 200:
            raise ValueError(f"{path}: {code} {content[:300].decode()}")
        return json.loads(content.splitlines()[0])

    # ---- all documents

    def paths(self):
        """What the pages read, besides what each answer leads to. A page that asks for something else fails tests/test_export.py."""
        from hub.targets import TARGETS
        spaces = [t.id for t in TARGETS.values() if t.kind == "controller"]
        yield from ("ultra/host/dashboard", "usage", "contexts", "rules", "load", "asks", "reports", "overview", "pet", "client", "health/sessions", "git", "files", "mcp", "plugins")
        for space in spaces:
            yield from (f"ultra/{space}/index", f"alignment/{space}", f"alignment/{space}/others", f"overview/{space}", f"brief/{space}", f"brief/{space}/export",
                        f"reports/{space}")

    def further(self, docs):
        """Documents that others name."""
        for name, doc in list(docs.items()):
            kind, _, rest = name.partition("/")
            if kind == "ultra" and name.endswith("/index"):
                space = doc["space"]
                for row in doc["rows"]:
                    yield from (f"collaboration/{space}/{row['id']}", f"ultra/{space}/{row['id']}/messages")
            elif name == "rules":
                yield from (f"rules/{rule['id']}" for rule in doc["items"])
            elif name == "files":
                yield from (f"files/{project['key']}" for project in doc["projects"])
            elif kind == "files" and "/" not in rest:
                yield from (f"{name}/{file['id']}" for file in doc["files"])
            elif name == "ultra/host/dashboard":
                yield from (f"plans/{plan['id']}" for plan in doc["plans"])
            elif kind == "brief" and rest and "/" not in rest:
                yield from (f"brief/{rest}/{old['id']}" for old in doc.get("versions", ()))

    def documents(self):
        from hub import pictures, shifts
        from hub.targets import TARGETS
        docs = {}
        for name in self.paths():
            code, content, _ = self.ask("/api/"+name)
            # A new project is known a moment before all of its pages are.
            if code == 200:
                docs[name] = json.loads(content)
            elif not any(part in self.new for part in name.split("/")):
                raise ValueError(f"{name}: {code} {content[:200].decode()}")
        # These linked documents are reads. Keep the connection for the sweep,
        # but end each snapshot (a plan starts its own transaction).
        with self.store.db() as db:
            for name in self.further(docs):
                with db:
                    docs[name] = self.json("/api/"+name)
        for space in pictures.SPACES:
            docs[f"pictures/{space}"] = found = self.json(f"/api/pictures/{space}")
            for item in found["sets"]:
                docs[f"pictures/{space}/{item['id']}"] = self.json(f"/api/pictures/{space}/{item['id']}")
        docs["devices"] = self.json("/login/devices")
        docs["targets"] = json.loads(self.ask("/targets.js")[1].decode().splitlines()[0].partition("=")[2].rstrip(";"))
        docs["accounts"] = self.json("/controller/accounts", {"verify": True})
        docs["project/form"] = self.json("/controller/project", {"op": "form"})
        docs["project/progress"] = self.json("/controller/project", {"op": "progress"})
        for target in TARGETS.values():
            if target.id in self.new and self.ask("/controller/status", {"target": target.id})[0] != 200:
                continue  # Its controller starts a few seconds after the project.
            with self.store.db():
                docs["chat/"+target.id] = self.chat(target.id)
                if shifts.offered(target.id):
                    docs["shift/"+target.id] = self.json("/controller/shift", {"target": target.id, "op": "form"})
        self.galleries(docs)
        return docs

    def chat(self, target):
        """What the page hears when it opens a chat. Marks of this process are left out, the page has its own."""
        about = self.json("/controller/status", {"target": target})
        ticket = about.pop("ticket")
        for name in ("binding", "boot"):
            about.pop(name)
        page = self.json("/controller/history", {"target": target, "ticket": ticket, "cursor": ""})
        if page.pop("cursor"):
            raise ValueError("a chat of the story is longer than one page")
        page.pop("syncedAt")
        for turn in page["turns"]:
            for message in turn["messages"]:
                for number, file in enumerate(message.get("files", ())):
                    name = f"{target}/{message['id']}/{number}"
                    if name not in self.assets:
                        self.assets[name] = {size: self.keep(self.ask("/controller/asset", {"target": target, "ticket": ticket, "key": file["key"], **more}))
                                             for size, more in (("full", {}), ("small", {"small": True}))}
                    file["key"] = name
        return {"about": about, **page}

    def keep(self, answer):
        """A picture as a file of the export, by its content."""
        code, content, mime = answer
        if code != 200:
            raise ValueError(f"a picture is missing: {content[:200]}")
        name = hashlib.sha256(content).hexdigest()[:12]+{"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}[mime]
        self.files[name] = content
        return name

    def galleries(self, docs):
        """The pictures that pages show by their address."""
        found = [f"/pictures/{name.split('/')[1]}/{doc['id']}/{r}-{c}" for name, doc in docs.items() if name.startswith("pictures/") and "cells" in doc
                 for r, row in enumerate(doc["cells"]) for c, cell in enumerate(row) if cell]
        found += [f"/reports/{item['id']}/{n}" for item in docs["reports"]["items"] for n in range(len(item["pictures"]))]
        found += [f"/asks/{item['id']}/{n}" for item in docs["asks"]["asked"] for n in range(len(item["pictures"]))]
        for address in found:
            if address not in self.assets:
                self.assets[address] = {size: self.keep(self.ask(address+end)) for size, end in (("full", ""), ("small", "/small"))}

    # ---- the same start again and again

    def loose(self):
        """The files of this run that a step can change. A lock is held open, and pictures stay as they are."""
        for folder, _, files in self.folder.walk():
            for name in files:
                path = folder/name
                if path.suffix not in (".lock", ".jpg", ".png", ".webp", ".sqlite3-shm") and path.is_file():
                    yield path

    def save(self):
        life = self.life
        return ({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.loose()}, dict(life.busy), list(life.due), dict(life.seen), dict(life.story.asks),
                life.opened, self.passed, self.begun)

    def restore(self, saved):
        files, busy, due, seen, asked, opened, self.passed, self.begun = saved
        for path in list(self.loose()):
            if path not in files:
                path.unlink()
        kept = {parent for path in files for parent in path.parents}
        for path in sorted(self.folder.rglob("*"), reverse=True):
            if path.is_dir() and path not in kept and not any(path.iterdir()):
                path.rmdir()
        for path, (content, at) in files.items():
            if not path.exists() or path.stat().st_mtime_ns != at or path.read_bytes() != content:
                path.write_bytes(content)
                os.utime(path, ns=(at, at))
        life = self.life
        life.busy, life.due, life.seen, life.story.asks, life.opened = dict(busy), list(due), dict(seen), dict(asked), opened
        life.logs, life.numbers = {}, itertools.count(TASKS)

    def moved(self):
        """Changes with every write."""
        return [(path, (info := path.stat()).st_mtime_ns, info.st_size) for path in sorted(self.loose()) if path.suffix != ".jsonl"]

    # ---- one action with everything that follows

    def play(self, call, middle=False):
        """Do something and wait until nothing more happens. Returns the answer with its steps, all documents at the end and the state after the first step."""
        life, steps, self.begun = self.life, [], self.passed
        docs, busy, assets = self.now, {k for k, v in life.busy.items() if v}, set(self.assets)
        mark = self.moved()

        def look(always=False):
            nonlocal docs, busy, mark, assets
            working = {k for k, v in life.busy.items() if v}
            if (new := self.moved()) == mark and working == busy and not always:
                return False
            fresh = self.documents()
            mark = self.moved()
            step = {"t": round(self.passed-self.begun, 2), "d": {name: d for name in fresh if name in docs and (d := difference(docs[name], fresh[name])) is not None}}
            step["new"] = {name: doc for name, doc in fresh.items() if name not in docs}
            step["take"], step["free"] = sorted(working-busy), sorted(busy-working)
            step["files"] = {name: self.assets[name] for name in self.assets if name not in assets}
            docs, busy, assets = fresh, working, set(self.assets)
            steps.append({k: v for k, v in step.items() if v or k == "t"})
            return True
        answer = call()
        look(True)
        state = self.save() if middle else None
        last, tick = self.passed, 0
        while life.due or self.passed-last < 12:
            tick += 1
            target = self.begun+tick*.3
            while life.due and life.due[0][0] <= target:
                at, _, what, args = heapq.heappop(life.due)
                self.passed = max(self.passed, at)
                what(*args)
                last = self.passed if look() else last
            self.passed = target
            # One read connection per poll for all seats. Writes still use their own.
            with self.store.db():
                life.listen()
            last = self.passed if look() else last
            if tick % 3 == 0:
                with self.store.db():
                    life.duty()
                last = self.passed if look() else last
            if self.passed-self.begun > 200:
                raise ValueError("this never ends")
        return {"answer": answer, "steps": steps}, docs, state

    def send(self, target, text):
        ticket = self.json("/controller/status", {"target": target})["ticket"]
        return self.json("/controller/send", {"target": target, "ticket": ticket, "text": text, "model": "", "effort": ""})

    def decide(self, **body):
        return lambda: self.json("/controller/decide", {"target": "host", **body})

    def tries(self):
        return [row for row in self.all() if row[0].startswith(tuple(self.only.split(",")))]

    def all(self):
        """Everything a visitor can do that the story answers: name, what to do, what can be done right after it, what can be done at its end."""
        from hub import shifts
        from hub.targets import TARGETS
        from . import stage
        for target in TARGETS.values():
            if target.ai:
                change = lambda op, ident=target.id: lambda: self.json("/controller/chats", {"target": ident, "op": op})
                yield f"chats/{target.id}/look", change("look"), {}, {}
                yield f"chats/{target.id}/remove", change("remove"), {}, {f"chats/{target.id}/back": change("back")}
            for turn in self.now["chat/"+target.id]["turns"]:
                for message in turn["messages"]:
                    for to in message.get("passed", {}).get("to", []):
                        body = {"target": target.id, "message": int(message["id"]), "to": to["space"]}
                        yield f"back/{target.id}/{message['id']}/{to['space']}", lambda b=body: self.json("/controller/back", b), {}, {}
            for number, (words, _) in enumerate(stage.KNOWN.get(target.id, ())):
                yield f"send/{target.id}/{number}", lambda t=target.id, w=words: self.send(t, sent(w)), {}, {}
            if target.id not in stage.KNOWN or all(words for words, _ in stage.KNOWN[target.id]):
                yield f"send/{target.id}/-", lambda t=target.id: self.send(t, WORDS[0]), {}, {}
            if shifts.offered(target.id):
                duty = lambda t=target.id: self.json("/controller/status", {"target": t})["duty"]
                change = lambda t, holder, duty=duty: lambda: self.json("/controller/shift", {"target": t, "op": holder, "number": duty()["number"]})
                first, second = ("codex", "claude") if duty()["holder"] == "claude" else ("claude", "codex")
                yield f"shift/{target.id}/{first}", change(target.id, first), {}, {f"shift/{target.id}/{second}": change(target.id, second)}
        for item in self.now["asks"]["asked"]:
            ident = item["id"]
            for choice in (None, *range(1, len(item["options"])+1)):
                for words in ("", WORDS[0]):
                    if choice or words:
                        yield (f"decide/{ident}/{choice or 0}/{'w' if words else ''}", self.decide(answers=[{"id": ident, "choice": choice, "words": words}]),
                               {f"undo/{ident}": self.decide(undo=ident)}, {})
            revision = item.get("revision", 0)
            yield (f"resolved/{ident}/true", self.decide(entry=ident, resolved=True, revision=revision), {},
                   {f"resolved/{ident}/false": self.decide(entry=ident, resolved=False, revision=revision+1)})
            yield f"later/{ident}/true", self.decide(entry=ident, later=True), {}, {f"later/{ident}/false": self.decide(entry=ident, later=False)}
            yield f"ask/{ident}", self.decide(entry=ident, question=WORDS[0]), {}, {}
        for item in self.now["reports"]["items"]:
            if item["fresh"]:
                yield f"seen/{item['id']}", self.read(item["id"]), {}, {}
        for name, doc in self.now.items():
            if name.startswith("pictures/") and "sets" in doc:
                for item in doc["sets"][:1]:
                    path = f"{name}/{item['id']}"
                    mark = lambda body, path=path: lambda: self.json("/api/"+path, body)
                    yield f"{path}/seen", mark({"seen": True}), {}, {}
                    yield f"{path}/away", mark({"away": True}), {}, {f"{path}/back": mark({"away": False})}
        form = self.now["project/form"]
        yield "project", lambda: self.json("/controller/project", {"op": "submit", "title": WORDS[0], "folder": WORDS[1].lower(), "fresh": True, "purpose": WORDS[2],
                                                                   "model": form["model"], "effort": form["effort"]}), {}, {
            f"send/{WORDS[1].lower()}/-": lambda: self.send(WORDS[1].lower(), WORDS[0])}

    def read(self, number):
        return lambda: self.json(f"/api/reports/{number}", {"seen": True})

    def record(self, base):
        """All actions, each from the same state."""
        out = {}
        for name, call, middle, end in self.tries():
            self.restore(base)
            before = self.now
            found, docs, state = self.play(call, bool(middle))
            last = self.save()
            # A report that just came can be read as well.
            known = {item["id"] for item in before["reports"]["items"]}
            end = {**end, **{f"seen/{i['id']}": self.read(i["id"]) for i in docs["reports"]["items"] if i["id"] not in known}}
            for part, follow, kept, at in (("then", middle, state, None), ("last", end, last, docs)):
                for key, what in follow.items():
                    self.restore(kept)
                    self.now = at or self.documents()
                    found.setdefault(part, {})[key] = self.play(what)[0]
            self.now = before
            out[name] = found
            if self.ends is not None:
                self.ends[name] = docs
            print(name, *(step["t"] for step in found["steps"]), file=sys.stderr, flush=True)
        self.restore(base)
        return out

    # ---- everything

    def run(self):
        self.now, busy = self.documents(), sorted(k for k, v in self.life.busy.items() if v)
        first = self.now
        if self.probe:
            return {"docs": first}
        samples, base = [], self.save()
        for number in range(1, WAVES):
            self.clock.still = self.zero+10*number
            self.life.refresh()
            samples.append(self.documents())
        self.clock.still = self.zero
        self.restore(base)
        with self.store.db(True) as db:
            following = {str(number)[:2]: (db.execute(f"SELECT max(id) FROM {table}").fetchone()[0] or 0)+1 for table, number in FRESH.items()}
            for table, number in FRESH.items():
                if not db.execute("UPDATE sqlite_sequence SET seq=? WHERE name=?", (number, table)).rowcount:
                    db.execute("INSERT INTO sqlite_sequence VALUES(?,?)", (table, number))
        following[str(TASKS)[:2]] = self.free
        self.life.numbers = itertools.count(TASKS)
        early = self.save()
        from . import stage
        # An answer that tells how things stand is different before and after what happens by itself.
        sooner = {}
        for name, call, _, _ in self.tries():
            kind, chat, number, *_ = (*name.split("/"), "", "")
            if kind == "send" and number.isdigit() and any(live in text for live in stage.LIVE for _, text in stage.KNOWN[chat][int(number)][1]):
                self.restore(early)
                self.now = first
                sooner[name] = self.play(call)[0]
        self.restore(early)
        self.now = first
        story, docs, _ = self.play(self.life.first_look)
        late = self.save()
        self.now, story["last"] = docs, {}
        for item in docs["reports"]["items"]:
            if item["id"] >= FRESH["reports"]:
                self.restore(late)
                story["last"][f"seen/{item['id']}"] = self.play(self.read(item["id"]))[0]
        self.restore(late)
        actions = self.record(late)
        if (again := self.documents()) != docs:
            raise ValueError(f"the same moment looks different the second time: {[name for name in docs if docs[name] != again.get(name)]}")
        from hub.store import FIELDS, REQUEST_STATES
        from . import web
        return {"say": web.ALONE, "defaults": {"plan": FIELDS, "requests": REQUEST_STATES}, **({"ends": {"": docs, **self.ends}} if self.ends is not None else {}), "docs": first, "samples": samples, "story": story, "sooner": sooner, "actions": actions, "following": following, "busy": busy,
                "known": {chat: [words for words, _ in rows] for chat, rows in stage.KNOWN.items()}, "assets": self.assets,
                "files": {name: base64.b64encode(content).decode() for name, content in self.files.items()}}


def sent(words):
    """A message whose first line is the visitor's. The word that leads to the answer follows below it."""
    word = words.split("|")[0]
    return WORDS[0]+("\n\n"+word if word else "")


def main(argv):
    language, probe, only = argv[0], "--probe" in argv, argv[argv.index("--only")+1] if "--only" in argv else ""
    output, sys.stdout = sys.stdout, sys.stderr

    def play(args, home, closed):
        recorder = Recorder(args, home, probe, only)
        recorder.ends = {} if "--ends" in argv else None
        try:
            json.dump({**recorder.run(), "zero": args.at, "refused": [f"{event} {what}" for event, what in closed.refused]}, output, ensure_ascii=False)
        finally:
            recorder.life.locks.close()
        return 0
    start.play = play
    zero = start.clock.morning()+(7*DAY if probe else 0)
    return start.main(["--freeze", "--lang", language, "--at", time.strftime("%Y-%m-%d %H:%M", time.localtime(zero))])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
