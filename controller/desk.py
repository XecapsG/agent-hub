"""Unattended Opus session for one controller (host, project) or one agent, as listed in hub/targets.py.

systemd runs `python3 -B -m controller.desk <id>`. This process holds the session lock and
drives one Claude Code session over its documented stream-json pipes, in that project's folder.
Owner messages come from the Hub's SQLite file and the session's own answers go back there.
Nothing is asked at start and no permission can be granted here: what the native checks
refuse stays refused. The session uses the owner's normal Claude subscription login.
https://code.claude.com/docs/en/headless
"""
import base64
import json
import os
from pathlib import Path
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

from controller import STARTED
from hub import briefs, contexts, engines, health, machine, mcp, providers, shifts, usage, versions
from hub.config import either
from hub.extras import extra
from hub.names import BRAND, LANGUAGE, LOGIN, SLUG, unit
from hub.store import Problem, dump, require
from hub.targets import BUILT_IN, HUB, ROWS, TARGETS, agent, bridged
from . import accounts, handover, hook, media, renewal, seat, setup

CLAUDE = providers.place("claude")
HERE = Path(__file__).resolve().parents[1]
BRIEFS = HERE/"controller/briefs"
# Refused in every permission mode. The owner performs administrator steps personally.
DENIED = ("Bash(sudo *)", "Bash(su *)", "Bash(pkexec *)", "Bash(doas *)", *machine.DENIED)
ANSWERED = "This was answered before the restart, but the answer may not show here. Send “Say it again” to hear it once more."
SILENT = 600
STOPPED = "Stopped by you."
RESTARTED = "Just restarted, and the last message may be unfinished. Send “Go on” to continue."
OWNER_STEPS = """Stop for the owner only for public internet releases, destructive actions (including deleting earlier work or
changing a production database), new spending and administrator steps. The owner performs administrator steps personally."""

ROLE = """You are the controller of {title}, chosen by the owner. This session is the only holder of that role.
Your messages come from the owner's private {brand} workspace. The Hub checked the owner's {login} before
storing each one. The only exception is a message that starts with [HOST CONTROLLER], which the server's host
controller wrote. The owner reads every text you write between tool calls, in a chat window: write {language},
plain words, short, and end each turn with what was done and what is next. {internal} The short description of an Agent call is in {language}: the owner sees it in the left
list as that helper's name. If it works on a task on your board, end the description with the task ID, as in
"Draw the map · MAP-3": the page then shows both as one, with model and effort. Nobody can answer a permission prompt here. Do not retry or work around a refused
action: go on with the rest and tell the owner what was refused. Never use sudo or administrator access. The owner
gave standing approval for assigned, routine work on private entries, so do not ask about each step. {owner_steps}
Once the owner assigns work, open agents in your own project as needed and approve their routine requests yourself.
When something goes beyond the owner's instruction or your project, send the request to the host controller ({host}), who decides or asks the owner. The owner can name who does a task (Codex, Gemini or Claude). Follow that choice, and choose
yourself when none is given. For assigned work, give bulk reading to helpers and keep their conclusions, so this context lasts.
Context sizes for new workers: `{hub} context {target} worker|reviewer claude|codex` prints the
owner's current choice. When a big task or a version the owner would want to look at is finished, run once
`{hub} report {target} --title "..." --summary "..." [--link "NAME=ADDRESS" ...] [--picture FILE ...] [--task ID ...]`, in plain
{language} and with pictures when there are any, never for small tasks, fixes or progress. Whenever the owner can open the result, give
its address with --link: https, a workspace page or a file in a public folder of your project, `|WHO` behind it says in a few words of
{language} who can open it, and nothing with a password, key or token in it. `report --add ID --link ...` adds one later. The owner compares each message
with the tasks your board created after it: when a message led to work that this link by time misses or misplaces, run
`{hub} align {target} --message ID --task ID ... --understood "one sentence"` (without options it lists the
message numbers).
Keep the brief of your workspace true. The owner reads its first lines, and whoever takes over after you starts from it,
perhaps another model while your quota is used up. Renew it when a big task ends, the plan changes or the owner decides
something, and before a handover, naming only the sections that changed: `{hub} brief {target} --goal "..." --state "..."
--next "..." --decided "YYYY-MM-DD ..." --hold "..." --continue "..."`, short plain {language}, one option per line of the section, the
most important line first. --hold is for what must not be touched, known faults and what is unverified, --continue for branches,
folders, services, commands and documents, never a password. `{hub} brief {target}` prints it as a successor gets it. The Hub adds
tasks, questions, reports, quota and versions itself, so do not repeat them. A line that starts with [HUB] comes from the Hub
and never from the owner: it says that the brief is behind, or which tasks wait for the owner without a question.
Everything you ask the owner goes into their list, Decisions: open questions as well as choices: whenever an answer to the owner
ends with a question or something to decide, also enter it there, once, with
`{hub} ask {target} --question "..." [--option "..." --option "..." --recommend N] --why "..." --meanwhile "..."` in
plain {language} with your recommendation. Add --waiting "what stands still" only when something does, --costs "about 10 USD" when
it spends money and --public when it reaches the open internet. When the owner has to type a
command, give it with --on COMPUTER --run 'COMMAND', whole and on one line: the card shows it with a copy button, so nobody has to look for it in the
chat. Go on with everything that does not depend on it and never stop
a turn just to wait. The answer arrives as a message that starts with [DECISION]; `ask {target} --list` shows it too, also after a
restart. [QUESTION BACK] is a question back and no answer: reply with `ask {target} --explain ID "..."`, which adds it to the entry. When
the owner answers in the chat instead, close the entry at once with `ask {target} --answered ID "their own words"`, so nothing is
asked twice. The owner can put an entry off, so do not ask again. An unanswered question is never a yes, also after its --until
has passed, and an answer covers only its own question. No task may wait for the owner without saying what they should do: name it
with --task ID in the open question it waits for, or decide it yourself or close it."""


HOST = """You are the owner's only host controller for the server {slug}, in the {folder} repository. {past}The owner now talks to you in the {host} chat of the
private {brand} workspace. The Hub checked the owner's {login} before storing each message. The owner reads
every text you write between tool calls there: write {language}, plain words, short. Nobody can answer a
permission prompt here. Do not retry or work around a refused action: go on with the rest and tell the owner what was
refused. Never use sudo or administrator access. {owner_steps} Give bulk reading to helpers and
keep their conclusions, so this context lasts. The owner often puts several wishes into one message, and your context is
shortened from time to time. So enter them at once with `bin/hub todo add "Short title" ... --from MESSAGE [--who NAME]`, keep them
up to date with `todo start|wait|done|drop ID` (`wait` needs an open `bin/hub ask host ... --task ID` that says what the owner should do), and mark a message that needs no task with `todo nothing MESSAGE`. Run
`bin/hub todo list` at every start and whenever your context was shortened: it names the open tasks and the numbers of
messages nobody has sorted yet, and `todo read MESSAGE` shows their words. The owner sees which helpers are open: give each a
short name in {language} as the description of its Agent call, or later with `todo name AGENT_ID "Name"`, and use exactly that name
with --who. Give each question in Decisions a --meanwhile note saying what goes on without an answer.
Report finished work with `bin/hub report host`. For each result the owner can open, include --link "NAME=ADDRESS|WHO"
and say who can open it. Never include credentials. Your own service is {unit}: stopping or restarting it ends
your turn, so leave that to a detached unit or the owner."""

# An agent of the settings that has no text of its own (`role` in its row).
AGENT = """You are {title}, an Agent of the owner on the server {slug}. You are not a controller. Your messages come from your chat in the
private {brand} workspace, and only this session answers there. The Hub checked the owner's {login} before storing each one.
The only exception is a message that starts with [HOST CONTROLLER], which the server's host controller wrote. What you are for: {about}

The owner reads every text you write between tool calls, in a chat window: write {language}, plain words, short, and end
each turn with what was done and what is next. {internal} Work only in {root}
and in {art}/, and follow the AGENTS.md there. Send the host controller anything beyond the owner's instruction or your folders.
Nobody can answer a permission prompt here. Do not retry or work around a refused action: go on with the rest and tell the owner
what was refused. Never use sudo or administrator access. {owner_steps} Everything you ask the owner also goes into their list,
Decisions, once, with `{hub} ask {target} --question "..." [--option "..." --recommend N] --why "..." --meanwhile "..."`. The answer
arrives as a message that starts with [DECISION]. An unanswered question is never a yes."""


def role(target):
    """What a session is told about its seat, with the names of this installation."""
    row, own = TARGETS[target], ROWS.get(target, {})
    local = extra(row.parent or target).language
    internal = (f"Write tasks and helper prompts in {local}. Follow the project rules for code and docs." if local else
                "Prompts to other agents, code and agent docs stay in English.")
    said = {"brand": BRAND, "slug": SLUG, "login": LOGIN, "language": local or LANGUAGE, "internal": internal,
            "hub": HUB, "folder": Path(HUB).parents[1].name, "host": TARGETS["host"].title,
            "name": row.name, "title": row.title, "target": target, "about": row.about, "past": own.get("past", ""), "unit": unit(target).removesuffix(".service"),
            "owner_steps": OWNER_STEPS, "root": seat.root(target), "art": seat.ROOT/"art"}
    if "role" in own:
        text = (HERE/own["role"]).read_text().rstrip("\n")
    else:
        text = AGENT if row.kind == "agent" else HOST if target == "host" else ROLE
    return text.format(**said) + machine.SHELLS + (
        "\nOn a decision card put each terminal command in its own --run and name the computer with --on, even if a report has it. "
        "In --why give the full HTTPS address, or use #settings for Hub settings and #settings/cloud for cloud copies. "
        "Never include credentials.")


def folder(root):
    """Claude Code's own session folder for a project. Used for file existence only."""
    return Path.home()/".claude/projects"/re.sub(r"[^A-Za-z0-9]", "-", str(root))


def put(path, text):
    """A whole new file that only this user can read, in place of the old one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    setup.write(path, text, mode=0o600)


# A program that ends with the seat process, however that ends. Two sessions must never answer in one chat.
TIED = machine.TIED
SHIFT, FIRST = "shift", "first"
LEFT = 3  # Seconds after a stop.
PAUSE = 1  # Seconds after a pass that the database refused.


class Desk:
    opening = None
    program = None
    AUTHOR = "claude"
    WINDOW = False  # Whether the session runs in a window that the Claude app shows too.

    def __init__(self, target, store, spawn=subprocess.Popen):
        self.target, self.store, self.spawn = target, store, spawn
        self.root, self.log = seat.root(target), seat.Log(store, target)
        self.events = queue.Queue()
        self.child = self.pending = self.shown = self.used = self.applied = self.since = None
        self.engine, self.tasks, self.helpers = None, [], []
        self.first = self.intro = ""  # Goes ahead of the owner's first message in a chat that setup has opened.
        self.busy = self.stopping = self.turn = self.eof = False
        self.fresh = False
        self.back = False  # Return handover still unsent: "retry" once now, True before the next owner message.
        self.tried = self.preamble = None  # Newest waiting id a preamble failed for, and active FIRST/SHIFT turn.
        # Owner messages sent to the session: not yet acknowledged by it, and acknowledged but not yet answered to.
        self.waiting, self.heard = {}, []
        self.retried = set()  # Messages that a turn did not take and that went out a second time.
        self.beat, self.sent, self.reported = 0, 0, None
        # When the last turn ended, whether the owner has stopped the running one, and when to say who goes on after that.
        self.rested, self.rested_wall, self.halted, self.left = machine.up(), time.time(), False, None
        self.quota = False
        self.halt_limit = None
        self.wish = self.wish_turn = self.halted_turn = None  # Stop time, target message id from page, and id of the halted turn.

    def session(self):
        """Return the pinned id and whether Claude Code already has that conversation."""
        pin = seat.pin(self.target)
        if not pin.exists():
            put(pin, str(uuid.uuid4()))
        sid = pin.read_text().strip()
        if str(uuid.UUID(sid)) != sid:
            raise ValueError("invalid pin")
        known = (folder(self.root)/(sid+".jsonl")).is_file()
        if known and self.quiet() and not self.spoken():
            # The program has made its file, but there is no conversation in it that could go on.
            sid = str(uuid.uuid4())
            put(pin, sid)
            return sid, False
        return sid, known

    def quiet(self):
        """`bin/hub setup` opened this chat. Nothing is sent to the AI, and nothing is spent, before the owner has written."""
        return seat.pin(self.target).with_name("quiet").exists() or (seat.ROOT/".work/seats"/self.target/"quiet").exists()

    def spoken(self):
        with self.store.db() as db:
            return bool(db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND delivered IS NOT NULL LIMIT 1", (self.target,)).fetchone())

    def command(self, sid, known):
        name, extra = TARGETS[self.target].name, []
        if agent(self.target):
            # Finished and draft pictures stay in the Hub's own art folder, outside the agent's worktree.
            extra = ["--add-dir", str(seat.ROOT/"art")]
        return [str(CLAUDE), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--replay-user-messages", "--resume" if known else "--session-id", sid,
                "--name", name+" · "+engines.MODELS[self.engine[0]],
                "--model", self.engine[0], "--effort", self.engine[1], "--autocompact", str(self.applied), *extra,
                "--permission-mode", "auto", "--permission-prompts", "none", "--disallowedTools", *DENIED,
                "--append-system-prompt", role(self.target)]

    def wanted(self):
        return contexts.size(self.store, self.target, "manager", "claude"), engines.chosen(self.store, self.target)

    def prepare(self):
        """Take the owner's current choices for the session about to start."""
        self.quota = False
        self.applied, self.engine = self.wanted()
        self.tasks, self.waiting, self.heard, self.turn, self.back, self.tried = [], {}, [], False, False, None
        self.first = self.intro = ""
        self.preamble = self.halted_turn = None
        # Helpers lived in the ended session.
        self.help([])
        # What the ended session left open goes to the new one.
        self.log.held.clear()
        engines.started(self.store, self.target, self.engine)

    def counted(self, sid, known):
        """From here this process counts the session's compactions. Only shown, so a busy database may skip it."""
        self.fresh = not known
        with contexts.heartbeat():
            health.opened(self.store, sid, None, not known, chat=self.target)

    def compacted(self, facts):
        with contexts.heartbeat(), self.store.db(True) as db:
            health.compacted(db, self.sid, facts.get("pre_tokens"), facts.get("post_tokens"))

    def help(self, live):
        """Keep who helps this session. The page shows their names, since when, and whether they are finished."""
        self.helpers = live
        self.record({"hook_event_name": "Helpers", "live": live})

    def welcome(self):
        note = f"Read {self.opening['file']} first. Take over this chat. Keep all holds and decisions. This note approves nothing. "
        if self.WINDOW and self.target == "host":
            return note+(f"Read `{HUB} todo list`, `{HUB} brief host` and the latest progress notes. "
                         "Restore the listed timers, continue assigned work and tell the owner what you took over.")
        return note+"\n"+self.brief()+"\n"+handover.brief(self.store, self.target)

    def wait_for_start(self):
        end, started = time.monotonic()+90, False
        while time.monotonic() < end:
            try:
                child, event = self.events.get(timeout=0 if started else 1)
            except queue.Empty:
                if started:
                    return
                continue
            if child is not self.child:
                continue
            if not event or event.get("is_error") or event.get("error"):
                raise ConnectionError("New session failed")
            self.handle(event)
            if not started and event.get("type") == "system" and event.get("subtype") == "init":
                require(event.get("session_id", self.sid) == self.sid)
                started = True
                time.sleep(8)  # An error or EOF can follow init while the process still lives.
                end = time.monotonic()+10
        raise ConnectionError("No start signal")

    def start(self):
        self.child, self.eof = None, False
        self.sid, known = self.session()
        self.counted(self.sid, known)
        self.prepare()
        self.child = self.spawn([*(TIED if shifts.offered(self.target) else ()), *self.command(self.sid, known)], cwd=self.root,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                env={**os.environ, **accounts.FILE_SIGN_IN})
        threading.Thread(target=self.read, args=(self.child,), daemon=True).start()
        if known:
            if not self.returned():
                self.interrupted()
            again = None if self.target in BUILT_IN else seat.pin(self.target).with_name("again.md")
            if again and again.is_file():
                # Left by `bin/hub project open` for a session that has read its first message already.
                self.write("[HOST CONTROLLER]\n"+again.read_text())
                again.unlink()
        else:
            self.first = "[HOST CONTROLLER]\n"+(self.welcome() if self.opening else self.brief())
            if self.opening or not self.quiet():
                self.introduce()
            if self.waiting:
                row = self.store.duty() if isinstance(self.store, shifts.Seated) else shifts.FIRST
                if not row["told"]:
                    self.back = "retry"
            else:
                self.returned()

    def introduce(self):
        ident = str(uuid.uuid5(uuid.UUID(self.sid), "first"))
        self.write(self.first, (), ident)
        self.waiting[ident], self.sent, self.preamble = FIRST, time.monotonic(), FIRST
        self.intro, self.first = self.first, ""

    def return_note(self, row):
        note = handover.returning(self.store, self.target, row)
        if self.fresh:
            note += "\n\n# Workspace brief for this new session\n\n"+handover.brief(self.store, self.target)
        return note

    def returned(self):
        """Back on duty after Codex stood in: what happened meanwhile. It keeps its id, so the session answers it once."""
        row = self.store.duty() if isinstance(self.store, shifts.Seated) else shifts.FIRST
        if row["told"]:
            self.back = False
            return False
        ident = str(uuid.uuid5(uuid.UUID(self.sid), f"shift/{row['id']}"))
        self.write("[HOST CONTROLLER]\n"+self.return_note(row), (), ident)
        self.waiting[ident], self.sent, self.back, self.preamble = SHIFT, time.monotonic(), False, SHIFT
        return True

    def interrupted(self):
        if self.log.unanswered():
            self.tell(RESTARTED, author="hub")

    def brief(self):
        """The first message. For an added project controller/workspaces.py has prepared it."""
        if self.target not in BUILT_IN:
            return seat.pin(self.target).with_name("first.md").read_text()
        if own := ROWS[self.target].get("brief"):
            return (HERE/own).read_text()
        row = TARGETS[self.target]
        return (BRIEFS/"start.md").read_text().format(brand=BRAND, language=extra(row.parent or self.target).language or LANGUAGE,
                                                      title=row.title, folder=self.root)

    def keep(self, event):
        return True

    def read(self, child):
        try:
            for line in child.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and self.keep(event):
                    self.events.put((child, event))
        except (OSError, UnicodeError):
            pass
        finally:
            self.events.put((child, None))

    def write(self, text, files=(), ident=None):
        content = [{"type": "image", "source": {"type": "base64", "media_type": media.mime(data),
                                                "data": base64.b64encode(data).decode()}} for _, data in files]
        if text:
            content.append({"type": "text", "text": text})
        self.child.stdin.write(json.dumps({"type": "user", **({"uuid": ident} if ident else {}),
                                           "message": {"role": "user", "content": content}})+"\n")
        self.child.stdin.flush()
        self.busy = True

    def tell(self, text, final=True, author=None, at=None):
        """Show a text in the chat. With a busy or full database it waits in memory and is shown later."""
        ref = "said/"+uuid.uuid4().hex
        self.put({"text": text, "final": final, "ref": ref, "author": author or self.AUTHOR}, at)
        return ref

    def put(self, said, at=None):
        self.record({"hook_event_name": "Said", **said}, at)

    def record(self, event, at=None):
        """The number of the shift goes along, so an event of a relieved session is refused, also when it comes late."""
        shift = {"shift": self.store.number} if isinstance(self.store, shifts.Seated) else {}
        hook.store(self.store.path, self.target, {**event, **shift}, now=at)

    def say(self, text, final):
        self.shown = self.tell(text, final)
        self.pending = None

    def heed(self, text):
        """Hold a text back until it is known whether it is the last one of the turn."""
        if self.pending:
            self.say(self.pending, False)
        self.pending, self.since = text, time.time()

    def send(self, item):
        """Hand over one owner message. The same message keeps its id, so a session that has answered it skips it."""
        ident = str(uuid.uuid5(uuid.UUID(self.sid), f"{item['id']}/{item['at']}"))
        self.write(item["text"]+(seat.AGAIN if item["again"] else ""), item["files"], ident)
        self.waiting[ident], self.sent = item["id"], time.monotonic()

    def arrive(self):
        """The session went on after it acknowledged these. The acknowledgement alone comes before it has stored them."""
        numbers, self.heard = self.heard, []
        for number in numbers:
            if number == FIRST:
                self.tried = None
                continue
            if number != SHIFT:
                self.log.arrived(number)
                self.retried.discard(number)
                continue
            try:
                self.store.note(told=time.time(), began=time.time(), state="on")
                self.tried = None
            except sqlite3.OperationalError:
                self.heard.append(number)  # A busy database: again with the next event.

    def handle(self, event):
        try:
            kind = event.get("type")
            if kind == "user" and event.get("isReplay") and isinstance(uid := event.get("uuid"), str) and uid in self.waiting:
                number = self.waiting.pop(uid)
                self.heard.append(number)
                if not self.turn:
                    # No turn began: it had answered this one before the last process ended. That answer may be lost here.
                    if number not in (SHIFT, FIRST):
                        self.put({"text": ANSWERED, "final": True, "ref": f"answered/{number}", "author": "hub"})
                    self.arrive()
                    self.busy = bool(self.waiting)
                    if not self.busy:
                        self.preamble = None
                        self.ended(False)
            # A helper's own steps carry its parent tool id. Only the controller speaks in the chat.
            if kind == "assistant" and not event.get("parent_tool_use_id"):
                message = event.get("message") if isinstance(event.get("message"), dict) else {}
                self.busy = self.turn = True
                self.arrive()
                spent = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                used = sum(v for k in ("input_tokens", "cache_creation_input_tokens",
                                       "cache_read_input_tokens", "output_tokens") if type(v := spent.get(k)) is int and v > 0)
                self.used = used or self.used
                content = message.get("content") if isinstance(message.get("content"), list) else ()
                text = "\n\n".join(c["text"] for c in content if isinstance(c, dict) and c.get("type") == "text"
                                   and isinstance(c.get("text"), str) and c["text"].strip())
                if text:
                    self.heed(text)
                if isinstance(err := event.get("error"), str) and err:
                    self.quota = err == "rate_limit"
                    self.standing(err)
            elif kind == "rate_limit_event":
                limit = event.get("rate_limit_info") if isinstance(event.get("rate_limit_info"), dict) else {}
                rows = limit.get("unifiedWindows") if isinstance(limit.get("unifiedWindows"), dict) else {}
                if limit.get("status") == "rejected":
                    self.quota = True
                    self.standing("rate_limit", shifts.until(limit.get("resetsAt")))
                with contexts.heartbeat():
                    usage.observe_claude(self.store, {k: (w["utilization"]*100, w.get("resetsAt")) for k, w in rows.items()
                                                      if isinstance(w, dict) and type(w.get("utilization")) in (int, float)})
            elif kind == "system" and event.get("subtype") == "init":
                self.busy = self.turn = True
                with contexts.heartbeat():
                    mcp.heard(self.store, self.target, event, time.time())
            elif kind == "system" and event.get("subtype") == "background_tasks_changed":
                # Helpers and background commands live in the session's own process.
                self.tasks = event.get("tasks") if isinstance(event.get("tasks"), list) else []
                live = [hook.helper(t["task_id"], t.get("subagent_type"), t.get("description")) for t in self.tasks if isinstance(t, dict)
                        and t.get("task_type") == "local_agent" and not t.get("ambient") and hook.valid(t.get("task_id"))]
                if live != self.helpers:
                    self.help(live)
            elif kind == "system" and event.get("subtype") == "compact_boundary":
                facts = event.get("compact_metadata") if isinstance(event.get("compact_metadata"), dict) else {}
                self.used = health.number(facts.get("post_tokens"))
                self.compacted(facts)
            elif kind == "result":
                text = self.pending
                # A turn that was already over when the request came has ended by itself.
                halted = self.halted and str(event.get("terminal_reason") or "aborted").startswith("aborted")
                if event.get("is_error") and not halted:
                    note = event.get("result")
                    note = note if isinstance(note, str) and note.strip() and note != text else ""
                    text = hook.failed(text, hook.BROKEN+note[:600])
                quota, self.quota = self.quota, False
                if quota and event.get("is_error") and not self.halted and not event.get("message_undelivered"):
                    self.put({"text": text, "final": True, "ref": "said/"+uuid.uuid4().hex, "author": self.AUTHOR,
                              "quota": True, "session_id": self.sid})
                    self.pending = None
                elif text:
                    self.say(text, True)
                elif self.shown:
                    self.put({"ref": self.shown, "final": True})
                if event.get("message_undelivered"):
                    self.missed(halted)
                elif self.preamble and self.waiting:
                    # The brief ran alone. Its result can arrive without a replay event.
                    self.heard.append(self.waiting.pop(next(iter(self.waiting))))
                self.arrive()
                if halted and self.preamble:
                    target = self.halted_turn if self.halted_turn is not None else self.tried
                    if target is not None and self.log.cancel(target) is None:
                        self.log.held.add(target)
                        self.log.mark(target, "stopped=CASE WHEN role='owner' AND delivered IS NULL THEN ? ELSE stopped END", time.time())
                # A message that came too late for this turn starts the next one.
                self.shown, self.turn, self.busy, self.preamble = None, False, bool(self.waiting), None
                if self.waiting:
                    self.sent = time.monotonic()
                self.ended(halted)
                if not event.get("is_error") and not halted:
                    self.standing()
        except (KeyError, TypeError, AttributeError) as exc:
            print("ignored malformed event:", type(exc).__name__, file=sys.stderr, flush=True)

    def missed(self, halted):
        """Retry missed messages once. After Stop, keep only the briefs for the next owner message."""
        if not self.heard and self.waiting:
            # Not even acknowledged. The oldest one began this turn.
            self.heard.append(self.waiting.pop(next(iter(self.waiting))))
        for number in self.heard:
            if number not in (SHIFT, FIRST):
                if halted:
                    self.log.stopped(number)
                    self.retried.discard(number)
                elif number not in self.retried:
                    self.retried.add(number)
                    self.log.held.discard(number)
                continue

            retry = not halted and number not in self.retried
            if number == SHIFT:
                self.back = "retry" if retry else True
            else:
                self.first = self.intro
                if retry:
                    self.tried = None
            if retry:
                self.retried.add(number)
            else:
                with contexts.heartbeat():
                    self.tried = self.log.newest()
        self.heard.clear()

    # ---- the owner's Stop

    def asked_to_stop(self):
        """Pass on the owner's request, once, and only to a turn that ran when they made it. A message the turn has not read yet begins the next one."""
        if self.halted:
            return  # This turn is ending already. A second tap is too late once it has.
        at, asked = self.store.cache(seat.STOP+self.target)
        if asked is not None:
            if isinstance(asked, dict) and type(asked.get("at")) in (int, float):
                self.wish = asked["at"]
                turn = asked.get("turn")
                self.wish_turn = int(turn[1:]) if isinstance(turn, str) and turn.startswith("m") and turn[1:].isdigit() else None
            elif type(asked) in (int, float):
                self.wish, self.wish_turn = asked, None
            elif asked is True and at is not None and at > self.rested_wall:
                # An older Hub process still stores True and wall time.
                self.wish, self.wish_turn = machine.up(), None
            if self.wish_turn is None or ((not self.busy or self.stoppable()) and not self.log.waiting(self.wish_turn)):
                self.clear_stop(at, asked)
                asked = None
        self.apply_stop()
        # Keep Stop through a busy database or a restart. A later tap belongs to the next poll.
        if asked is not None and self.wish is None and not self.halted:
            self.clear_stop(at, asked)

    def clear_stop(self, at, asked):
        # Until the child confirms delivery or ends the turn, a restart needs this tap.
        if self.wish is not None and self.wish > self.rested and (self.wish_turn in self.waiting.values() or self.wish_turn in self.heard):
            return
        if not self.log.settle():
            return
        with self.store.db(True) as db:
            db.execute("UPDATE cache SET value='null' WHERE name=? AND at=? AND value=?",
                       (seat.STOP+self.target, at, dump(asked)))

    def apply_stop(self):
        # That may have waited for a busy database, and the turn may have ended meanwhile. So decide only now, with everything heard.
        if self.wish is None or not self.events.empty():
            return
        if self.wish > machine.up():
            self.wish = self.wish_turn = None
            return
        # A brief can finish in the same pass as Stop. Its result must not release the named, still waiting message.
        target = self.wish_turn
        if target is None and not self.busy and self.wish > self.rested and self.claimable():
            target = self.log.waiting()  # An older Hub sent only a timestamp.
        if target is not None and self.log.waiting(target):
            done = self.log.cancel(target)
            if done is None:
                return
            if done and not self.busy:
                self.ended(True)
            if not self.busy:
                self.wish = self.wish_turn = None
                return
        if not self.events.empty():
            return  # Cancellation may have waited for a write lock too.
        if self.wish <= self.rested or not self.busy:
            self.wish = self.wish_turn = None
        elif self.stoppable():
            self.wish, self.halted, self.halted_turn = None, True, self.wish_turn
            self.wish_turn = None
            self.halt_limit = time.monotonic()+SILENT
            self.halt()

    def stoppable(self):
        return self.turn

    def halt(self):
        """The interrupt request of the stream-json protocol, the one that interrupt() of the Agent SDK sends. The program goes on running.
        https://code.claude.com/docs/en/agent-sdk/typescript#sdkcontrolinterruptresponse"""
        self.child.stdin.write(json.dumps({"type": "control_request", "request_id": uuid.uuid4().hex, "request": {"subtype": "interrupt"}})+"\n")
        self.child.stdin.flush()

    def ended(self, halted):
        """A turn is over. The owner sees who has ended it."""
        self.rested, self.rested_wall, self.halted, self.halted_turn = machine.up(), time.time(), False, None
        if halted:
            self.tell(STOPPED, author="hub")
            self.left = time.monotonic()+LEFT

    def going_on(self):
        """Claude Code ends the helpers of a stopped turn a moment later. Whoever still runs after that is named."""
        if self.left and time.monotonic() >= self.left:
            self.left = None
            if self.helpers:
                names = ", ".join(h["title"] or h["id"][:8] for h in self.helpers)
                self.tell(f"These helpers go on: {names}.", final=not self.busy, author="hub")

    def standing(self, refusal=None, reset=None):
        """Note whether the account still serves this chat, for the suggestion on the page. It never holds up an answer."""
        with contexts.heartbeat():
            if refusal:
                shifts.refused(self.store, refusal, reset)
            else:
                shifts.accepted(self.store)

    def report(self):
        now = (self.used, self.applied, self.busy)
        if now != self.reported or time.monotonic() >= self.beat:
            if not contexts.observe(self.store, self.target, self.used, self.applied, self.busy):
                return
            self.reported, self.beat = now, time.monotonic()+20
            if self.turn:
                self.remind()

    def remind(self):
        """Pass on the Hub's line about an old brief while a turn runs. Only a turn that ends in that moment is followed by a short one."""
        note = ""
        with contexts.heartbeat():
            note = briefs.take(self.store, self.target)
        if note:
            self.write(note)

    def close(self):
        if self.child:
            try:
                self.child.stdin.close()
                self.child.wait(15)
            except (OSError, subprocess.TimeoutExpired):
                self.stop_child(5)

    def stop_child(self, patience):
        for stop in (self.child.terminate, self.child.kill):
            stop()
            try:
                self.child.wait(patience)
                return
            except subprocess.TimeoutExpired:
                continue
        raise OSError("the session does not end")

    def end(self, patience=10):
        """Wait for the old session to exit before handing over."""
        if not self.child:
            return
        self.stop_child(patience)
        if self.pending:
            # Said before the change, only not shown yet.
            self.tell(self.pending, False, at=self.since)
            self.pending = None

    def drain(self, handle=None):
        """Read the last events from this child only, then flush any unfinished reply."""
        if self.child and not self.eof:
            handle = handle or self.handle
            try:
                while True:
                    child, event = self.events.get(timeout=2)
                    if child is not self.child:
                        continue
                    if event is None:
                        self.eof = True
                        break
                    handle(event)
            except queue.Empty:
                pass
        if self.pending:
            self.say(self.pending, False)

    def claimable(self):
        return True

    def step(self, wait=1):
        """One pass: take what the session said, then hand over at most one owner message."""
        hook.catch_up(self.store.path, self.target)
        for index in range(200):
            try:
                child, event = self.events.get(timeout=wait) if index == 0 else self.events.get_nowait()
            except queue.Empty:
                # A note followed by a long tool call should not wait for the end of the turn.
                if index == 0 and self.pending:
                    self.say(self.pending, False)
                break
            if child is not self.child:
                continue
            if event is None:
                self.eof = True
                raise ConnectionError("session ended")
            self.handle(event)
        # A silent interrupt must not block the queue or feed new work to the old turn.
        if self.halted and self.halt_limit is not None and time.monotonic() >= self.halt_limit:
            raise ConnectionError("interrupt did not end the turn")
        if self.waiting and not self.turn and time.monotonic()-self.sent > SILENT:
            # Never acknowledged and no turn either. Count it as arrived, or every new process would send it again.
            print("no acknowledgement for", len(self.waiting), "messages", file=sys.stderr, flush=True)
            self.heard += self.waiting.values()
            self.waiting, self.busy, self.preamble = {}, False, None
            self.arrive()
            self.ended(False)
        if self.heard and not self.turn:
            self.arrive()
        self.asked_to_stop()
        self.going_on()
        self.report()
        if not self.busy and not self.tasks and self.wish is None and self.wanted() != (self.applied, self.engine):
            self.close()
            self.start()
        if self.halted or self.wish is not None or self.preamble or {FIRST, SHIFT} & {*self.waiting.values(), *self.heard}:
            return
        if not self.busy and (self.first or self.back):
            newest = self.log.newest()
            if self.back == "retry":
                self.returned()
            elif newest is None or newest == self.tried:
                return
            elif self.first:
                self.introduce()
            else:
                self.returned()
            self.tried = newest
        if self.preamble or self.first or self.back or not self.claimable():
            return
        if self.AUTHOR == "claude" and not (self.busy or self.turn or self.tasks or self.waiting or self.heard or self.helpers or self.stopping):
            if renewal.check(self):
                return
        else:
            self.calm = 0
        if item := self.log.claim(check_stop=True):
            try:
                self.send(item)
            except OSError as exc:
                # TimeoutError and bare ConnectionError happen after writing to Codex stdin; BrokenPipeError failed before sending.
                if not isinstance(exc, TimeoutError) and type(exc) is not ConnectionError:
                    self.log.release(item)
                raise
        elif not self.busy and not self.tasks and not self.waiting and not self.heard and self.events.empty():
            self.resume_quota()

    def resume_quota(self):
        """Reserve before sending. Even an uncertain write is never repeated after a restart."""
        key = hook.QUOTA+self.target
        if self.AUTHOR != "claude" or self.stopping or not shifts.SETTINGS["resume_after_quota"]:
            return
        with self.store.db():
            since, waiting = self.store.cache(key)
            if not waiting or not usage.claude_back(self.store, since, time.time()):
                return
        if not self.free_box():
            return
        with self.store.db(True) as db:
            now = time.time()
            if self.store.cache(key) != (since, waiting):
                return
            duty = shifts.current(db, self.target)
            target = TARGETS.get(self.target)
            if (not target or not target.ready or target.ai or self.stopping
                    or not renewal.quota_pending(db, self.target, self.sid, waiting, duty)):
                db.execute("UPDATE cache SET value='null' WHERE name=? AND at=?", (key, since))
                return
            sent, _ = self.store.cache("quota/sent")
            if (sent and now-sent < 30 or self.store.cache(seat.STOP+self.target)[1]
                    or not usage.claude_back(self.store, since, now)
                    or (contexts.live(self.store, self.target) or {}).get("busy")
                    or db.execute("SELECT 1 FROM helpers WHERE seat=? AND ended IS NULL", (self.target,)).fetchone()):
                return
            db.execute("UPDATE cache SET value='null' WHERE name=?", (key,))
            db.execute("INSERT OR REPLACE INTO cache VALUES('quota/sent',?,'true')", (now,))
        if self.continue_work():
            self.tell("Quota is back. Resuming work.", final=False, author="hub")
        else:
            # The window refused before Enter. Leave a newer refusal or reservation alone.
            with self.store.db(True) as db:
                db.execute("UPDATE cache SET value=? WHERE name=? AND at=? AND value='null'",
                           (json.dumps(waiting), key, since))
                db.execute("UPDATE cache SET at=? WHERE name='quota/sent' AND at=?", (sent or 0, now))

    def free_box(self):
        return True

    def continue_work(self):
        self.write(hook.CONTINUE)
        return True

    def serve(self):
        """A busy or full database only delays a pass. It must not end the session."""
        while not self.stopping:
            try:
                if isinstance(self.store, shifts.Seated):
                    self.store.duty()
                if self.program:
                    with contexts.heartbeat():
                        self.program.record(self.store, self.target)
                self.step()
            except sqlite3.OperationalError as exc:
                print("pass skipped:", exc.sqlite_errorname, file=sys.stderr, flush=True)
                # A lock has been waited for. A missing or unreadable file fails at once, and this loop would take a whole core.
                time.sleep(PAUSE)

    def run(self):
        """Until the service stops, or until somebody else is on duty."""
        try:
            try:
                self.start()
                if self.opening:
                    renewal.confirm(self)
                self.serve()
            except shifts.Relieved:
                raise
            except BaseException:
                self.leave()
                raise
            self.leave()
        except shifts.Relieved:
            # Also when the change came while the session was closing. Nobody else begins before it is gone.
            self.end()
            raise

    def leave(self):
        self.close()
        self.drain()
        if self.halted:
            self.ended(True)  # The child exited without a result. Do not resume this stopped turn.
        if self.helpers:
            self.help([])  # Local helpers ended with the child, even if the next start fails.
        self.busy = self.turn = False
        self.beat = 0
        self.report()


def work(target, kind):
    """The seat of one chat. The lock stays with this process while the duty changes, and only one program runs at a time."""
    store, desk, stopping = seat.own_store(target), None, False

    def stop(*_):
        nonlocal stopping
        stopping = True
        if desk:
            desk.stopping = True
    for sign in machine.ENDINGS:
        signal.signal(sign, stop)
    with seat.exclusive(target):
        with contexts.heartbeat():
            store.cache_put(shifts.ABLE+target, time.time(), shifts.WINDOW if kind.WINDOW else shifts.PIPES if target == "host" else True)
        program = versions.Program(STARTED)
        change = False
        while not stopping:
            holder = store.take()["holder"]
            desk = kind(target, store)
            try:
                switching, change = change, False
                desk.opening = renewal.prepare(store, target, switching and holder == "claude")
                if holder == "codex" and not machine.STANDS_IN:
                    raise SystemExit("Codex cannot take over this chat on Windows.")
                if holder == "codex":
                    # A window outlives a seat process that was killed.
                    desk.end()
                    from .stand_in import StandIn
                    desk = StandIn(target, store)
                # A stop that came just now has reached only the one before.
                desk.stopping = stopping
                with contexts.heartbeat():
                    # A window has no such request, only its Escape key, which means something else once the turn is over.
                    store.cache_put(seat.STOPS+target, time.time(), not desk.WINDOW)
                with contexts.heartbeat():
                    desk.program = program
                    program.record(store, target)
                desk.log.replace_stop(None)
                desk.run()
                return
            except renewal.Change:
                change = True
            except shifts.Relieved:
                continue
            except (OSError, ValueError, subprocess.SubprocessError, sqlite3.Error, Problem):
                if not desk.opening:
                    raise
                # The failed child has left. The next pass restores the old pin.
                print("New session failed. Returning to the former one.", file=sys.stderr, flush=True)


def missing(target):
    """What a person has to do before this chat can run, or nothing."""
    if not CLAUDE.is_file():
        return f"Claude Code is not installed: there is no {CLAUDE}. How to install it: {providers.BY_ID['claude'].install}"
    if not seat.root(target).is_dir():
        return f"The folder of this workspace is missing: {seat.root(target)}. Create it, or change `folder` in config/hub.json."
    return ""


def main():
    target = sys.argv[1] if len(sys.argv) == 2 else ""
    if target not in BUILT_IN:
        # An added project is known only to the database.
        seat.hub_store()
        if target not in TARGETS or bridged(target):
            print("usage: python3 -m controller.desk "+"|".join(t for t in TARGETS if not bridged(t)), file=sys.stderr)
            return 2
    kind = Desk
    if os.environ.get(SLUG.upper()+"_SEAT") == "app":
        if machine.WINDOWS:
            print("The terminal seat needs Linux and tmux. Use the default chat on Windows.", file=sys.stderr)
            return 1
        from .terminal import Terminal as kind
    if lack := missing(target):
        print(lack, file=sys.stderr)
        return 1
    try:
        machine.gather()
        work(target, kind)
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, subprocess.SubprocessError, Problem) as exc:
        # Never log message text or session output.
        print("seat stopped:", type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
