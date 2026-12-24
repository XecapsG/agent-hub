"""Codex on duty in one chat while Claude cannot work, only after the owner asked for it.

It has the same seat as Claude: the same service, lock, messages, files and questions. Codex runs as a child of this process
with the owner's own sign-in and settings, and with the limits of an acting controller:

- It writes only into its own copy of the project under .work/acting and commits only on its own branch there. The sandbox of
  Codex (kernel) refuses everything else: main, merging, the project folder, other files, services, signals and the network.
- It reads its copy and its programs. The copy leaves out what is closed (hub/closed.py). Nothing else is opened, the project folder
  neither, for commands and for its own file tools alike. Each start tries that out before Codex hears a word (proof()).
- Its connectors are switched off, and nothing can approve a step outside the sandbox.
- It reaches the owner's lists only through the tools below, which this process runs.
Only told, not enforced: that it does not accept its own work and does not start large new work.
"""
import base64
import json
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import tomllib

from hub import asks, contexts, health, providers, reports, shifts
from hub.closed import closed, secret_words
from hub.config import PRIVATE_LINKS, load_config
from hub.names import BRAND, LANGUAGE, SLUG
from hub.store import Problem
from hub.targets import TARGETS
from . import decisions, handover, hook, media, seat
from .desk import TIED, Desk

CODEX = providers.place("codex")
SETTINGS = Path.home()/".codex/config.toml"
ACTING = seat.ROOT/".work/acting"
PROFILE = "standin"
EFFORT = "high"  # Without this the step in the owner's own Codex settings would count here too.
LARGEST, NAMED, ALL = 10**6, 10**7, 10**9  # Bytes of one file, of one that config/stand-in.json names, and of the whole copy.
BULKY = ("node_modules", ".venv", "__pycache__")
READY, BRIEF, TRIES = 60, 180, 3  # Seconds to begin and to write the return brief, and starts of the seat before giving up.
ROLE = """You are Codex, the acting controller of {name}. The owner put you on duty because Claude, the regular controller,
cannot go on, mostly for lack of quota. This session is the only holder of that seat until the owner takes Claude back.
Your messages come from the owner's private {brand} workspace, where the Hub checked the owner's login. A message that starts with
[HUB] comes from the Hub's own program. The owner reads every text you write, in a chat window: write {language}, plain
words, short, and end each turn with what was done and what is next. Never use a word of jargon without explaining it.

You keep things going, you do not take over the project. You may answer the owner, read the project, find causes, prepare
repairs and drafts in your working copy, commit them on your own branch, and use your own subagents.
You do not merge into the main branch, deploy, restart or stop anything, delete work, publish, spend money, or change rules or the
workspace brief, also when the owner's page is down: prepare the repair on your branch and tell the owner in plain words. Workers
that Claude started go on by themselves: leave them alone and do not repeat their work. You do not sign off your own work: say
that Claude or the owner has to check it. A one-time approval given to Claude is not yours.
Your sandbox refuses the rest. When something is refused, do not try another way: go on and tell the owner what is left.
Everything outside your copy is closed to you on purpose, and the copy leaves out secrets and private records. You belong to
another company, and the owner decided that they stay here. Never ask anybody to copy or describe their content to you.
When something needs the owner's decision, enter it with the tool ask_owner in plain {language} and go on with what does not depend on
it. The answer arrives as a message that starts with [DECISION]. An unanswered question is never a yes. Never ask for passwords."""
HOST = """

This chat is the host controller's, and its project is the Hub itself. AGENTS.md gives that controller standing rights to deploy, commit,
restart services and coordinate other controllers. They belong to Claude and not to you, and nothing here lets you use them. You
cannot reach the other controllers: never write or promise a message to them, prepare the text for Claude instead. You see neither
this server nor its services, the database, the task list or other projects, only your copy: say so when the owner asks about them,
and never guess a state. Your change of the Hub is only a proposal, tests included, until Claude has read it."""
ENDS = ("completed", "failed")  # Any other state of a stored turn means that it was cut off.
CONTINUE = "[HUB] Your program was restarted in the middle of your work. Check your last step, then go on."
LAST = f"""[HUB] The owner takes Claude back. Stop here and start nothing new. Write the return brief for Claude now, as one message in
{LANGUAGE}, at most 2000 characters: what the owner wanted, what you did, commits on your branch, what is half done, what
the owner decided in this time, what must not be touched, and the next step with how to check it. Only what you know for certain.
Use no tools."""
TOOLS = [
    {"type": "function", "name": "ask_owner", "description": f"Put one question into the owner's list, Decisions. Plain {LANGUAGE}. No answer comes back now.",
     "inputSchema": {"type": "object", "required": ["question"], "additionalProperties": False, "properties": {
         "question": {"type": "string", "description": f"One line, at most {asks.QUESTION} characters"},
         "options": {"type": "array", "items": {"type": "string"}, "description": "Two to five short answers, or leave it out"},
         "recommend": {"type": "integer", "description": "Number of the option you recommend, from 1"},
         "why": {"type": "string", "description": f"Why it matters, at most {asks.WHY} characters"},
         "meanwhile": {"type": "string", "description": "What goes on without an answer"}}}},
    {"type": "function", "name": "report_to_owner", "description": "Tell the owner about one finished big piece of work, never about small steps.",
     "inputSchema": {"type": "object", "required": ["title", "summary"], "additionalProperties": False, "properties": {
         "title": {"type": "string", "description": f"One line in {LANGUAGE}, at most {reports.TITLE} characters"},
         "summary": {"type": "string", "description": f"Plain {LANGUAGE}, at most {reports.SUMMARY} characters"}}}}]
WRONG = {"usageLimitExceeded": "Codex has used up its quota too", "rateLimitExceeded": "Codex has used up its quota too", "unauthorized": "Codex has been signed out",
         "serverOverloaded": "the Codex servers are too busy", "modelNotFound": "the model set for Codex cannot be used"}
BEGUN = "Codex is standing in and Claude has stopped. Codex only prepares changes on its own branch. It does not merge, deploy, delete, publish or spend money."
FAILED = "Codex could not take over: {}. The chat is back with Claude, and nothing was changed."
ENDED = "Codex has finished standing in and handed back to Claude."


class Refused(Exception):
    """Codex cannot do this, with a reason in the owner's words."""


# ---- its own copy of the project

def git(*args, timeout=300, text="", **more):
    """Plain git that runs nothing a repository brings along."""
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
           "GIT_LFS_SKIP_SMUDGE": "1", **more}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *map(str, args)], env=env, text=True,
                          errors="surrogateescape", input=text, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)


def workplace(target, number):
    home = ACTING/f"{target}-{number}"
    return {"home": home, "repo": home/"repo.git", "files": home/"files", "tmp": home/"tmp", "branch": f"acting/{target}-{number}"}


def lying(folder, repo):
    """The project's files as they lie there now, with work nobody has committed and without what Git ignores."""
    top = git("-C", folder, "rev-parse", "--show-toplevel")
    # A folder inside some other repository is not a project of its own. The empty one of the copy then finds the files.
    own = top.returncode == 0 and Path(top.stdout.strip()) == folder.resolve()
    where = {} if own else {"GIT_DIR": str(repo), "GIT_WORK_TREE": str(folder)}
    done = git("-C", folder, "ls-files", "-z", "--cached", "--others", "--exclude-standard", *(f"--exclude={n}" for n in BULKY), **where)
    if done.returncode:
        raise Refused("no copy of the project could be made for Codex")
    source = git("-C", folder, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip() if own else ""
    return source, sorted({name for name in done.stdout.split("\0") if name})


def prepare(target, number):
    """A repository of its own with one commit: the project's files as they are now, without what is closed (hub/closed.py) and
    without large ones. No history comes along, because it may hold what was closed or removed later. The project is only read."""
    place = workplace(target, number)
    home, folder, repo, done = place["home"], TARGETS[target].folder.resolve(), place["repo"], place["home"]/"ready"
    if not done.exists():
        rule = listed(target)
        if home.exists():
            shutil.rmtree(home)  # Cut off half way. Nobody has worked in it yet.
        home.mkdir(mode=0o700, parents=True)
        place["tmp"].mkdir()
        # Without the owner's Git settings: their filters would run programs on the files.
        ours = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_INDEX_FILE": str(home/"index"),
                "GIT_DIR": str(repo), "GIT_WORK_TREE": str(folder)}

        def step(*args, **more):
            done = git("-C", folder, *args, **{**ours, **more})
            if done.returncode:
                print("copy for Codex: git", args[0], "ended with", done.returncode, file=sys.stderr)
                raise Refused("no copy of the project could be made for Codex")
            return done.stdout
        if git("init", "-q", "--bare", repo).returncode:
            raise Refused("no copy of the project could be made for Codex")
        for name, value in (("user.name", "Codex (acting)"), ("user.email", "codex-acting@localhost")):
            step("config", name, value)
        source, names = lying(folder, repo)
        words = private_words() if rule.names else []
        taken, large, size = [], [], 0
        for name in sorted({*names, *rule.more(folder)}):
            try:
                facts = (folder/name).lstat()
            except OSError:
                continue  # Deleted there and not committed yet.
            named = rule.added(name)
            if rule.shut(name) or not (stat.S_ISREG(facts.st_mode) or stat.S_ISLNK(facts.st_mode) and not named):
                continue
            if facts.st_size > (ALL if name == handover.board(target) else NAMED if named else LARGEST):
                large.append(name)
                continue
            if words and holds(folder/name, words):
                continue
            taken.append(name)
            size += facts.st_size
        if size > ALL:
            raise Refused("this project is too large to make a copy for Codex")
        step("update-index", "-z", "--add", "--remove", "--stdin", text="".join(name+"\0" for name in taken))
        commit = step("commit-tree", step("write-tree").strip(), "-m", "The project's files as Codex found them").strip()
        # Looked at once more in the finished copy, whatever Git made of the steps above.
        held = [row.split("\t", 1) for row in step("ls-tree", "-r", "-z", commit).split("\0") if row]
        if any(rule.shut(name) or rule.added(name) and not facts.startswith("100") for facts, name in held):
            raise Refused("the copy for Codex still has files it must not see")
        if words and git("-C", repo, "grep", "-qaiF", "-f", "-", commit, text="\n".join(map(os.fsdecode, words))).returncode != 1:
            # A file that changed while it was copied. Only 1 means that there is none.
            raise Refused("the copy for Codex still has files it must not see")
        (home/"index").unlink()
        added = git("-C", repo, "worktree", "add", "-q", "-b", place["branch"], place["files"], commit,
                    GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        if added.returncode:
            raise Refused("no copy of the project could be made for Codex")
        for path in ("refs/heads/acting", "logs/refs/heads/acting"):
            (repo/path).mkdir(parents=True, exist_ok=True)
        (place["tmp"]/"larger-files.txt").write_text("".join(name+"\n" for name in large), errors="surrogateescape")
        done.write_text(f"{commit} {source or '-'} {time.time():.0f} {sum(rule.added(name) for _, name in held)}")
    base, source, at, *added = done.read_text().split(" ")
    return {**place, "base": base, "source": "" if source == "-" else source, "at": float(at), "added": int(added[0]) if added else 0}


def private_words():
    try:
        words = secret_words(load_config(), seat.ROOT/PRIVATE_LINKS)
    except (OSError, ValueError, AttributeError, TypeError):
        words = []
    if not words:
        # Without them nobody can say that the copy is clean.
        raise Refused("the copy could not be checked for your login name and private links")
    return words


def holds(path, words):
    try:
        text = os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes()
    except FileNotFoundError:
        return False  # Gone since the look before. Git leaves it out too.
    return any(word in text.lower() for word in words)


def listed(target):
    """What is closed in this project. Without a list nobody stands in."""
    if (rule := closed(target)) is None:
        raise Refused("nobody has written down yet which files of this project Codex must not see")
    return rule


def history(place, limit=50):
    """What was committed on the acting branch: the commit it began with and the list since. None when there is no copy."""
    done = place["home"]/"ready"
    if not done.is_file():
        return None
    base = done.read_text().split(" ")[0]
    return base, git("-C", place["repo"], "log", "--oneline", "--stat", f"-{limit}", f"{base}..{place['branch']}").stdout.strip()


def writable(place):
    repo = place["repo"]
    # Its own branch and nothing beside it: not the settings and hooks of the repository, not another branch.
    return [str(path) for path in (repo/"objects", repo/"worktrees/files", repo/"refs/heads/acting", repo/"logs/refs/heads/acting", place["tmp"])]


def beside(folder, home):
    """What of the project must not be readable: the folder itself. The copy of this Hub lies inside its own project, so there the
    folders on the way to it do exist in the sandbox, and everything beside that way is tried instead."""
    if not home.is_relative_to(folder):
        return [folder]
    found = []
    for name in home.relative_to(folder).parts:
        found += sorted(path for path in folder.iterdir() if path.name != name)
        folder = folder/name
    return found


def reserved(top=Path("/etc")):
    """System files that are not for everybody, although this account may read them, such as the key of a web server. Codex opens
    the system's settings as a whole."""
    found = []
    for folder, inner, names in os.walk(top):
        for name in [*inner, *names]:
            path = Path(folder, name)
            try:
                mode = path.lstat().st_mode
            except OSError:
                continue
            everybody = 0o5 if stat.S_ISDIR(mode) else 0o4
            if not stat.S_ISLNK(mode) and mode & everybody != everybody:
                if name in inner:
                    inner.remove(name)
                if os.access(path, os.R_OK):
                    found.append(str(path))
    return sorted(found)


def rights(place):
    """Everything the sandbox opens. What is not here does not exist for Codex, neither for its commands nor for its file tools."""
    # Its own package, and never the folder where all programs lie, should it be installed in another way.
    program = CODEX.resolve()
    programs = [program.parents[1] if program.parents[1].name == "codex" else program]
    if (node := shutil.which("node")) and not (node := Path(node).resolve()).is_relative_to("/usr"):
        programs.append(node.parents[1])
    return {":minimal": "read", **{str(p): "read" for p in (*programs, place["repo"])},
            **{path: "write" for path in (str(place["files"]), *writable(place))}, **{path: "deny" for path in reserved()}}


def table(rows):
    return "{"+",".join(f"{json.dumps(k, ensure_ascii=False)}={json.dumps(v, ensure_ascii=False)}" for k, v in rows.items())+"}"


# Reads the first byte of every path it is given and names those that it could read.
TRY = """for path; do if [ -d "$path" ]; then ls -A "$path"; else head -c1 "$path"; fi >/dev/null 2>&1 && printf '%s\\n' "$path"; done; echo tried"""


def connectors(path=None):
    """Names of the owner's tool servers. They would run outside the sandbox. Nothing else of the settings is used."""
    try:
        with open(path or SETTINGS, "rb") as file:
            return sorted(tomllib.load(file).get("mcp_servers", {}))
    except (OSError, ValueError, AttributeError):
        return []


class StandIn(Desk):
    AUTHOR = "codex"

    def __init__(self, target, store, spawn=subprocess.Popen):
        super().__init__(target, store, spawn)
        self.log.apart = True
        self.serial, self.later = 0, []
        self.thread = self.active = self.limit = self.row = None
        self.into = {}  # The turn each waiting message went into.
        self.final = None  # The text of the return brief while it is written.

    # ---- the program

    def flags(self, place):
        flags = {"default_permissions": PROFILE, "approval_policy": "never", "check_for_update_on_startup": False, "web_search": "disabled",
                 "shell_environment_policy.inherit": "core",
                 "model_reasoning_effort": EFFORT,
                 **{f"features.{name}": False for name in ("apps", "plugins", "browser_use", "browser_use_external", "computer_use")},
                 **{f"mcp_servers.{name}.enabled": False for name in connectors()}}
        # Without a mark Codex would enter this folder as trusted into the owner's settings file when a thread starts. This mark
        # stays on the command line, and it also keeps Codex settings that a project brings along from changing anything.
        mark = "projects={"+json.dumps(str(place["files"]))+'={trust_level="untrusted"}}'
        rows = [f"{k}={json.dumps(v)}" for k, v in flags.items()]
        rows += [f"permissions.{PROFILE}.filesystem={table(rights(place))}", f"permissions.{PROFILE}.network={{enabled=false}}", mark]
        return [part for row in rows for part in ("-c", row)]

    def command(self, place):
        return [*TIED, str(CODEX), "app-server", *self.flags(place)]

    def proof(self, place, flags):
        """Try to read what is closed, in the same sandbox and with the same limits. A setting that Codex ignores or understands in
        another way must not open anything, and the next version of Codex may differ."""
        paths = (place["files"], *beside(TARGETS[self.target].folder, place["home"]), place["home"]/"ready", SETTINGS, Path.home()/".claude",
                 Path.home()/".ssh", seat.ROOT/"data", *reserved())
        done = subprocess.run([str(CODEX), "sandbox", "-P", PROFILE, "-C", str(place["files"]), *flags, "--", "bash", "-c", TRY, "try",
                               *map(str, paths)], cwd=place["files"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=60)
        if done.stdout.splitlines() != [str(place["files"]), "tried"]:
            raise Refused("the reading limits for Codex did not take effect")

    def post(self, **message):
        self.child.stdin.write(json.dumps(message, ensure_ascii=False)+"\n")
        self.child.stdin.flush()

    def call(self, method, patience=20, **params):
        """Ask and wait for the answer. What else arrives meanwhile is handled afterwards, in order."""
        self.serial += 1
        self.post(id=self.serial, method=method, params=params)
        deadline = time.monotonic()+patience
        while True:
            try:
                child, event = self.events.get(timeout=max(.01, deadline-time.monotonic()))
            except queue.Empty:
                raise Refused("Codex did not answer") from None
            if child is not self.child:
                continue
            if event is None:
                raise ConnectionError("session ended")
            if event.get("id") == self.serial and "method" not in event:
                if "error" in event:
                    raise Refused("Codex turned this step down")
                return event.get("result") or {}
            self.later.append(event)

    # ---- taking over

    def start(self):
        self.row = self.store.duty()
        asked = self.row["state"] == "asked"
        try:
            if asked:
                if self.row["tries"] >= TRIES:
                    raise Refused("it did not start after several tries")
                self.store.note(tries=self.row["tries"]+1)
            self.tasks, self.waiting, self.heard, self.turn, self.later = [], {}, [], False, []
            self.into, self.active, self.begun, self.halted = {}, None, False, False
            self.help([])  # Claude's helpers ended with its session.
            self.log.held.clear()
            self.engine, self.applied = ("codex", ""), None
            place = prepare(self.target, self.row["id"])
            command = self.command(place)
            self.proof(place, command[len(TIED)+2:])
            if asked:
                self.limit = time.monotonic()+READY  # Copying and looking through a large project does not count.
            self.child = self.spawn(command, cwd=place["files"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, bufsize=1, env={**os.environ, "TMPDIR": str(place["tmp"])})
            threading.Thread(target=self.read, args=(self.child,), daemon=True).start()
            self.call("initialize", clientInfo={"name": SLUG+"_acting", "version": "1"}, capabilities={"experimentalApi": True})
            self.post(method="initialized")
            self.check_account()
            self.begin(place, self.open(place))
        except (Refused, OSError, subprocess.SubprocessError) as exc:
            if self.row["state"] == "on":
                raise ConnectionError("Codex does not start") from exc
            # Not begun yet, or about to go back anyway.
            self.give_back(str(exc) if isinstance(exc, Refused) else "Codex did not start")

    def check_account(self):
        account = self.call("account/read")
        if account.get("requiresOpenaiAuth") and not account.get("account"):
            raise Refused(WRONG["unauthorized"])
        if self.call("account/rateLimits/read").get("ordinaryUsageAllowed") is False:
            raise Refused(WRONG["usageLimitExceeded"])

    def open(self, place):
        """The conversation of this shift, with its limits confirmed by Codex itself. Returns the turns it already holds."""
        rules = {"cwd": str(place["files"]), "permissions": PROFILE, "approvalPolicy": "never",
                 "developerInstructions": ROLE.format(name=TARGETS[self.target].title, brand=BRAND, language=LANGUAGE)+(HOST if self.target == "host" else "")}
        if self.row["thread"]:
            info = self.call("thread/resume", 40, threadId=self.row["thread"], **rules)
        else:
            info = self.call("thread/start", 40, **rules, dynamicTools=TOOLS, serviceName=SLUG)
        box = info.get("sandbox") or {}
        if ((info.get("activePermissionProfile") or {}).get("id") != PROFILE or
                info.get("approvalPolicy") != "never" or box.get("type") != "workspaceWrite" or box.get("networkAccess") is not False or
                not set(box.get("writableRoots") or ()) <= {*writable(place), str(place["files"])} or
                not box.get("excludeSlashTmp") or not box.get("excludeTmpdirEnvVar")):
            raise Refused("Codex did not confirm its limits for standing in")
        self.thread = info["thread"]["id"]
        if not self.row["thread"]:
            self.store.note(thread=self.thread, model=str(info.get("model") or "")[:60], effort=str(info.get("reasoningEffort") or "")[:20])
            return []
        return self.call("thread/read", 40, threadId=self.thread, includeTurns=True)["thread"].get("turns") or []

    def recover(self, turns):
        """Put on the page what Codex said while no seat was there to hear it. By text: the ids of a stored turn are not those
        of the live one."""
        rows = self.log.rows("m.role='agent' AND m.author='codex' AND m.at>=?", (self.row["at"],), "DESC", 500)
        missing = []
        for turn in reversed(turns):
            items = turn.get("items") or ()
            if any("-brief-" in (item.get("clientId") or "") for item in items):
                continue  # finish() asks for that one again.
            said = [hook.fitting(item["text"]) for item in items if item.get("type") == "agentMessage" and item.get("text", "").strip()]
            # An equal text from before this turn's own messages is another answer.
            asked = max((int(ident[8:]) for item in items if (ident := item.get("clientId") or "").startswith("message-")), default=0)
            after = [row["text"] for row in rows if row["id"] > asked]
            if any(text == said[-1] or text.startswith(said[-1]+"\n\n"+hook.BROKEN) if said else
                   turn.get("status") == "failed" and text.startswith(hook.BROKEN) for text in after):
                break
            missing.append((turn, [text for text in said if text not in after]))
        for turn, said in reversed(missing):
            for text in said:
                self.heed(text)
            if turn.get("status") in ENDS:
                self.completed(turn)
            elif self.pending:
                self.say(self.pending, False)

    def begin(self, place, turns):
        opening = f"shift-{self.row['id']}"
        arrived = {item.get("clientId") for turn in turns for item in turn.get("items") or () if item.get("type") == "userMessage"}
        cut = bool(turns) and turns[-1].get("status") not in ENDS
        self.recover(turns)
        if self.row["state"] != "ending":
            if opening not in arrived:
                self.say_to(handover.opening(self.store, self.target, self.row, place), opening)
            elif cut or self.row["state"] == "asked":
                # It has read everything already, so it can go on without the owner having to ask.
                self.say_to(CONTINUE, f"{opening}-again-{time.time_ns()}")
        if not self.row["told"]:
            self.store.note(told=time.time())
        # Handed over by an earlier process and in the conversation already.
        for number in self.log.handed():
            if f"message-{number}" in arrived:
                self.log.arrived(number)

    def ready(self):
        """The first sign of work. With a busy database step() repeats it. What Codex says must not wait for that."""
        self.begun = True
        if self.limit is not None:
            self.once("began", BEGUN)
            with contexts.heartbeat():
                self.store.note(state="on", began=time.time())
                self.limit = None

    def once(self, name, text):
        """A note of the Hub about this shift. After a crash the same one is not shown twice."""
        self.put({"text": text, "final": True, "ref": f"shift/{self.row['id']}/{name}", "author": "hub"})

    def give_back(self, reason=None, brief=None):
        """Claude is on duty from this commit on. The words come first, because afterwards this process may not write any more."""
        self.once("ended", FAILED.format(reason) if reason and self.row["state"] == "asked" else ENDED)
        with self.store.db(True) as db:
            shifts.begin(db, self.target, "claude", reason or "owner", "hub" if reason else self.row["actor"], brief=brief)
        raise shifts.Relieved

    # ---- talking

    def say_to(self, text, ident, files=()):
        """Into the running turn, or as a new one. Returns that turn. The id shows later whether the conversation has it."""
        content = [{"type": "image", "url": f"data:{media.mime(data)};base64,{base64.b64encode(data).decode()}"} for _, data in files]
        fields = {"threadId": self.thread, "clientUserMessageId": ident, "input": [*content, {"type": "text", "text": text}]}
        self.busy = True
        if self.active:
            try:
                self.call("turn/steer", expectedTurnId=self.active, **fields)
                return self.active
            except Refused:
                pass  # That turn has just ended.
        self.active = self.call("turn/start", **fields)["turn"]["id"]
        return self.active

    def send(self, item):
        ident = f"message-{item['id']}"
        try:
            self.into[ident] = self.say_to(item["text"]+(seat.AGAIN if item["again"] else ""), ident, item["files"])
        except Refused:
            self.log.release(item)
            self.busy = bool(self.active)
            return
        self.waiting[ident], self.sent = item["id"], time.monotonic()

    def wanted(self):
        return self.applied, self.engine

    def stoppable(self):
        return self.active and self.limit is None  # Not while it takes over: without a sign of work it would be sent away.

    def halt(self):
        try:
            self.call("turn/interrupt", threadId=self.thread, turnId=self.active)
        except Refused:
            self.halted = False  # That turn has just ended.

    def handle(self, event):
        method, facts = event.get("method"), event.get("params") or {}
        if not method:
            return  # An answer nobody waits for any more.
        if "id" in event:
            self.request(event["id"], method, facts)
            return
        if facts.get("threadId") not in (None, self.thread):
            return  # A subagent's own conversation.
        item = facts.get("item") or {}
        if method == "turn/started":
            self.active, self.busy, self.turn = facts["turn"]["id"], True, True
        elif method == "item/started" and item.get("type") != "userMessage":
            self.ready()
        elif method == "item/completed":
            kind = item.get("type")
            if kind == "userMessage":
                if item.get("clientId") in self.waiting:
                    self.heard.append(self.waiting.pop(item["clientId"]))
                    self.arrive()
            elif kind == "agentMessage" and item.get("text", "").strip():
                self.ready()
                self.heed(item["text"])
            elif kind == "contextCompaction":
                with contexts.heartbeat(), self.store.db(True) as db:
                    health.compacted(db, self.thread, self.used, provider="codex")
        elif method == "thread/tokenUsage/updated":
            usage = facts["tokenUsage"]
            self.used, self.applied = health.number(usage["last"].get("totalTokens")), health.number(usage.get("modelContextWindow"))
        elif method == "turn/completed":
            self.completed(facts["turn"])
        self.beat = 0

    def completed(self, turn):
        text, self.pending = self.pending, None
        why = turn.get("error") or {}
        if turn.get("status") == "failed":
            code = why.get("codexErrorInfo")
            reason = WRONG.get(code if isinstance(code, str) else "", "Codex had an error in this turn")
            if self.limit is not None:
                self.give_back(reason)
            text = "\n\n".join(filter(None, (text, f"{hook.BROKEN}{reason}. You can press “Bring Claude back”, or write again later.")))
        if text:
            self.say(text, True)
        elif self.shown:
            self.put({"ref": self.shown, "final": True})
        if self.final is not None:
            self.final = text or ""
        # Codex accepted these into the turn and it ended without confirming them. They go out again, with the note that they may
        # have arrived already.
        for ident in [i for i in self.waiting if self.into.get(i) == turn["id"]]:
            self.log.release({"id": self.waiting.pop(ident), "again": True})
        self.shown = None
        if self.active == turn["id"]:
            self.active, self.turn, self.busy = None, False, False
            self.ended(self.halted and turn.get("status") == "interrupted")

    # ---- what Codex asks its client

    def request(self, ident, method, facts):
        result = None
        if method == "item/tool/call":
            result = self.tool(facts.get("tool"), facts.get("arguments"))
        elif method == "item/tool/requestUserInput":
            told = [self.ask(q["title"], [o["label"] for o in q["options"]]) for q in decisions.questions(facts.get("questions"))]
            text = "It is in the owner's list now. There is no answer yet. Go on with what does not depend on it." if told and all(told) else \
                   "The owner cannot answer here. Use the tool ask_owner with plain, short text."
            result = {"answers": {q["id"]: {"answers": [text]} for q in facts.get("questions") or () if isinstance(q, dict) and q.get("id")}}
        elif method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            result = {"decision": "decline"}
        elif method == "item/permissions/requestApproval":
            result = {"permissions": {}, "scope": "turn"}
        if result is None:
            self.post(id=ident, error={"code": -32601, "message": "not available to an acting controller"})
        else:
            self.post(id=ident, result=result)

    def ask(self, question, options=()):
        return self.tool("ask_owner", {"question": question, **({"options": options} if options else {})})["success"]

    def tool(self, name, given):
        done, given = True, given if isinstance(given, dict) else {}
        try:
            if name == "ask_owner":
                made = asks.add(self.store, load_config(), "codex/acting", self.target, given.get("question", ""), given.get("options") or (),
                                given.get("recommend"), given.get("why") or "", meanwhile=given.get("meanwhile") or "")
                text = f"Entered as number {made['id']}. Go on with what does not depend on it."
            elif name == "report_to_owner":
                reports.add(self.store, load_config(), "codex/acting", TARGETS[self.target].parent or self.target, given.get("title", ""),
                            given.get("summary", ""))
                text = "Reported."
            else:
                done, text = False, "There is no such tool."
        except Problem as exc:
            done, text = False, str(exc)
        except (TypeError, ValueError, AttributeError, sqlite3.OperationalError):
            done, text = False, "Not stored. Check the fields and try once more."
        return {"contentItems": [{"type": "inputText", "text": text}], "success": done}

    # ---- going back

    def step(self, wait=1):
        if self.store.duty()["state"] == "ending":
            self.finish()
        if self.limit is not None and self.begun:
            self.ready()
        if self.limit is not None and time.monotonic() > self.limit:
            self.give_back(f"it did not start working within {READY} seconds")
        while self.later:
            self.handle(self.later.pop(0))
        super().step(wait)

    def finish(self):
        """The owner wants Claude back. Codex writes down where it stands, if it still can."""
        self.row = self.store.duty()
        try:
            if self.active:
                self.call("turn/interrupt", threadId=self.thread, turnId=self.active)
                self.listen(10, lambda: not self.active)
            self.final = None
            self.say_to(LAST, f"shift-{self.row['id']}-brief-{time.time_ns()}")
            self.final = ""
            self.listen(BRIEF, lambda: not self.active)
        except (Refused, OSError):
            pass
        self.give_back(brief=self.final or None)

    def listen(self, patience, done):
        """Go on hearing Codex, and stop at once when the owner does not want to wait."""
        end = time.monotonic()+patience
        while not done() and time.monotonic() < end:
            self.store.duty()
            if self.later:
                self.handle(self.later.pop(0))
                continue
            try:
                child, event = self.events.get(timeout=.5)
            except queue.Empty:
                continue
            if child is self.child:
                if event is None:
                    raise ConnectionError("session ended")
                self.handle(event)
