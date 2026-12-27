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
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import tomllib

from hub import asks, contexts, health, providers, reports, shifts
from hub.closed import closed, node_program, secret_words
from hub.config import PRIVATE_LINKS, load_config
from hub.extras import extra
from hub.names import BRAND, LANGUAGE, SLUG
from hub.store import Problem
from hub.targets import TARGETS
from . import decisions, handover, hook, media, seat
from .desk import PAUSE, TIED, Desk, STOPPED, put

CODEX = providers.place("codex")
ACTING = seat.ROOT/".work/acting"
PROFILE = "standin"
EFFORT = "medium"  # The owner's default for Astra since 2026-12-26. Without this the step in the owner's own Codex settings would count here too.
LARGEST, NAMED, ALL = 10**6, 10**7, 10**9  # Bytes of one file, of one that config/stand-in.json names, and of the whole copy.
BULKY = ("node_modules", ".venv", "__pycache__")
READY, BRIEF, TRIES = 60, 180, 3  # Seconds to begin and to write the return brief, and starts of the seat before giving up.
ROLE = """You are Codex, the acting controller of {name}. The owner put you on duty because Claude, the regular controller,
cannot go on, mostly for lack of quota. This session is the only holder of that role until the owner takes Claude back.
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
ENDS = ("completed", "failed")  # "interrupted" is a turn that the owner stopped, or one whose program died: see stopped().
NOTICES = frozenset(("turn/started", "item/started", "item/completed", "thread/tokenUsage/updated", "turn/completed"))
CONTINUE = "[HUB] Your program was restarted in the middle of your work. Check your last step, then go on."
LAST = """[HUB] The owner takes Claude back. Stop here and start nothing new. Write the return brief for Claude now, as one message in
{language}, at most 2000 characters: what the owner wanted, what you did, commits on your branch, what is half done, what
the owner decided in this time, what must not be touched, and the next step with how to check it. Only what you know for certain.
Use no tools."""


def tools(language):
    question, _, why, _ = asks.limits(language)
    title, summary = reports.limits(language)
    return [
        {"type": "function", "name": "ask_owner", "description": f"Put one question into the owner's list, Decisions. Plain {language}. No answer comes back now.",
         "inputSchema": {"type": "object", "required": ["question"], "additionalProperties": False, "properties": {
             "question": {"type": "string", "description": f"One line, at most {question} characters"},
             "options": {"type": "array", "items": {"type": "string"}, "description": "Two to five short answers, or leave it out"},
             "runs": {"type": "array", "items": {"type": "string"}, "description": "Whole commands for the owner to copy (--run)"},
             "machine": {"type": "string", "description": "Computer for those commands (--on)"},
             "complete": {"type": "boolean", "description": "Confirm this card alone after a wording warning (--complete)"},
             "recommend": {"type": "integer", "description": "Number of the option you recommend, from 1"},
             "why": {"type": "string", "description": f"Why it matters, at most {why} characters"},
             "meanwhile": {"type": "string", "description": "What goes on without an answer"}}}},
        {"type": "function", "name": "report_to_owner", "description": "Tell the owner about one finished big piece of work, never about small steps.",
         "inputSchema": {"type": "object", "required": ["title", "summary"], "additionalProperties": False, "properties": {
             "title": {"type": "string", "description": f"One line in {language}, at most {title} characters"},
             "summary": {"type": "string", "description": f"Plain {language}, at most {summary} characters"}}}}]


WRONG = {"usageLimitExceeded": "Codex has used up its quota too", "rateLimitExceeded": "Codex has used up its quota too", "unauthorized": "Codex sign-in expired",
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
    # A seat can restart with a copy made before the project became Claude-only.
    if not (project := TARGETS.get(target)) or shifts.kept(project):
        raise Refused("Codex cannot stand in for this chat yet.")
    rule = listed(target)
    place = workplace(target, number)
    home, folder, repo, done = place["home"], project.folder, place["repo"], place["home"]/"ready"
    if not done.exists():
        def identity():
            try:
                info = folder.lstat()
                if stat.S_ISDIR(info.st_mode):
                    return info.st_dev, info.st_ino
            except OSError:
                pass
            raise Refused("no copy of the project could be made for Codex")

        original = identity()
        if home.exists():
            shutil.rmtree(home)  # Cut off half way. Nobody has worked in it yet.
        home.mkdir(mode=0o700, parents=True)
        place["tmp"].mkdir()
        # Without the owner's Git settings: their filters would run programs on the files.
        ours = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_INDEX_FILE": str(home/"index"),
                "GIT_DIR": str(repo), "GIT_WORK_TREE": str(folder)}

        def step(*args, **more):
            if identity() != original:
                raise Refused("no copy of the project could be made for Codex")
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
        if identity() != original:
            raise Refused("no copy of the project could be made for Codex")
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
        if words and not clean_commit(repo, held, words):
            # A file that changed while it was copied.
            raise Refused("the copy for Codex still has files it must not see")
        (home/"index").unlink(missing_ok=True)
        added = git("-C", repo, "worktree", "add", "-q", "-b", place["branch"], place["files"], commit,
                    GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        if added.returncode:
            raise Refused("no copy of the project could be made for Codex")
        for path in ("refs/heads/acting", "logs/refs/heads/acting"):
            (repo/path).mkdir(parents=True, exist_ok=True)
        (place["tmp"]/"larger-files.txt").write_text("".join(name+"\n" for name in large), errors="surrogateescape")
        put(done, f"{commit} {source or '-'} {time.time():.0f} {sum(rule.added(name) for _, name in held)}")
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


SHORT = re.compile(rb"[a-z0-9_]{1,3}")


def folded(data):
    return data.decode("utf-8", "surrogateescape").lower().encode("utf-8", "surrogateescape")


def matches(data, words):
    low = folded(data)
    # Short ASCII word tokens match only whole words, so names like "me" or "bob" do not exclude ordinary prose.
    return any(word in low and (not SHORT.fullmatch(word) or re.search(rb"(?<![a-z0-9_])"+re.escape(word)+rb"(?![a-z0-9_])", low)) for word in words)


def clean_commit(repo, held, words):
    """Re-check every committed blob with the same UTF-8-folded matcher in case a file changed during copying."""
    shas = sorted({facts.split()[2] for facts, _ in held})
    if not shas:
        return True
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
           "GIT_LFS_SKIP_SMUDGE": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    proc = subprocess.Popen(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(repo), "cat-file", "--batch"],
                            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def feed():
        try:
            proc.stdin.write(("\n".join(shas)+"\n").encode())
        except OSError:
            pass
        finally:
            proc.stdin.close()
    writer = threading.Thread(target=feed, daemon=True)
    try:
        writer.start()
    except RuntimeError:
        proc.stdin.close()  # No writer to send EOF to git cat-file.
        proc.stdout.close()
        proc.wait()
        raise
    found, seen = False, 0
    try:
        for _ in shas:
            head = proc.stdout.readline().split()
            if len(head) != 3 or head[1] != b"blob" or not head[2].isdigit():
                return False
            size = int(head[2])
            data = proc.stdout.read(size)
            if len(data) != size or proc.stdout.read(1) != b"\n":
                return False
            seen += 1
            if matches(data, words):
                found = True
                break
    finally:
        proc.stdout.close()
        if (found or seen < len(shas)) and proc.poll() is None:
            proc.terminate()
        proc.wait()
        writer.join()
    return not found and seen == len(shas) and proc.returncode == 0


def holds(path, words):
    try:
        text = os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes()
    except FileNotFoundError:
        return False  # Gone since the look before. Git leaves it out too.
    return matches(text, words)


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


def fixed(place):
    """Worktree pointers that git only reads. Writing them could aim git at another config or hooks folder."""
    return (place["files"]/".git", place["repo"]/"worktrees/files/commondir", place["repo"]/"worktrees/files/gitdir")


def intact(place):
    """Whether the working copy's git pointers still aim at this shift's own read-only repository."""
    dot, meta = place["files"]/".git", place["repo"]/"worktrees/files"
    want = ((dot, f"gitdir: {place['repo'].resolve()/'worktrees/files'}\n"),
            (meta/"commondir", "../..\n"), (meta/"gitdir", f"{place['files'].resolve()/'.git'}\n"))
    clean = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}

    def fail(exc):
        raise exc
    try:
        if place["files"].is_symlink() or not place["files"].is_dir() or meta.is_symlink() or not meta.is_dir():
            return False
        for path, expected in want:
            facts = path.lstat()
            if not stat.S_ISREG(facts.st_mode) or facts.st_size > 4096 or path.read_text() != expected:
                return False
        if any(os.path.lexists(meta/name) for name in ("config", "config.worktree", "hooks")):
            return False
        root = place["files"].resolve()
        for folder, inner, names in os.walk(str(root), onerror=fail):
            if folder != str(root) and (".git" in inner or ".git" in names):
                return False
            for name in (*inner, *names):
                entry = Path(folder, name)
                if entry.is_symlink() and not entry.resolve().is_relative_to(root):
                    return False
        if os.path.lexists(meta/"index"):
            if not stat.S_ISREG((meta/"index").lstat().st_mode):
                return False
            staged = git("ls-files", "--stage", "-z", GIT_DIR=str(place["repo"]), GIT_WORK_TREE=str(root),
                         GIT_INDEX_FILE=str(meta/"index"), **clean)
            if staged.returncode or any(row.startswith("160000 ") for row in staged.stdout.split("\0") if row):
                return False
        for args, env in ((("-C", place["repo"], "ls-tree", "-r", "-z", place["branch"]), clean),
                          (("ls-tree", "-r", "-z", "HEAD"), {"GIT_DIR": str(meta), **clean})):
            tree = git(*args, **env)
            if tree.returncode or any(row.startswith("160000 ") for row in tree.stdout.split("\0") if row):
                return False
        return True
    except (OSError, RuntimeError, UnicodeDecodeError, subprocess.SubprocessError):
        return False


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
        programs.append(node_program(node))
    return {":minimal": "read", **{str(p): "read" for p in (*programs, place["repo"])},
            **{path: "write" for path in (str(place["files"]), *writable(place))},
            **{str(p): "read" for p in fixed(place)}, **{path: "deny" for path in reserved()}}


def table(rows):
    return "{"+",".join(f"{json.dumps(k, ensure_ascii=False)}={json.dumps(v, ensure_ascii=False)}" for k, v in rows.items())+"}"


# Reads the first byte of every path before "--" and opens every path after "--" for appending; names any that succeeded.
TRY = """w=0; for path; do case "$path" in --) w=1; continue;; esac; if [ "$w" = 0 ]; then if [ -d "$path" ]; then ls -A "$path"; else head -c1 "$path"; fi; else (: >>"$path"); fi >/dev/null 2>&1 && printf '%s\\n' "$path"; done; echo tried"""


SYSTEM_SETTINGS = (Path("/etc/codex/config.toml"), Path("/etc/codex/managed_config.toml"))


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()


def settings():
    return codex_home()/"config.toml"


def connectors(path=None):
    """Names of the owner's tool servers. They would run outside the sandbox. Nothing else of the settings is used."""
    paths = (path,) if path is not None else (settings(), *SYSTEM_SETTINGS)
    found = set()
    for item in paths:
        try:
            with open(item, "rb") as file:
                servers = tomllib.load(file).get("mcp_servers", {})
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError) as exc:
            raise Refused("the Codex settings could not be read") from exc
        if not isinstance(servers, dict):
            raise Refused("the Codex settings could not be read")
        found.update(servers)
    return sorted(found)


def turn_items(turn):
    items = turn.get("items") if isinstance(turn, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, (list, tuple)) else []


def newest_message(items):
    """Only a Hub message number that fits a SQLite row id can mark a receipt."""
    newest = 0
    for item in items:
        ident = item.get("clientId")
        if not isinstance(ident, str) or not ident.startswith("message-"):
            continue
        digits = ident[8:]
        if len(digits) <= 19 and digits.isdecimal():
            number = int(digits)
            if newest < number < 2**63:
                newest = number
    return newest


class StandIn(Desk):
    AUTHOR = "codex"

    def __init__(self, target, store, spawn=subprocess.Popen):
        super().__init__(target, store, spawn)
        self.log.apart = True
        self.serial, self.later = 0, []
        self.thread = self.active = self.limit = self.row = self.halting = None
        self.commentary = False
        self.into = {}  # The turn each waiting message went into.
        self.final, self.briefed = None, False  # The text of the return brief while it is written, and whether asking for it is done.

    # ---- the program

    def flags(self, place):
        flags = {"default_permissions": PROFILE, "approval_policy": "never", "check_for_update_on_startup": False, "web_search": "disabled",
                 "shell_environment_policy.inherit": "core",
                 "model_reasoning_effort": EFFORT,
                 **{f"features.{name}": False for name in ("apps", "plugins", "browser_use", "browser_use_external", "computer_use")}}
        # Without a mark Codex would enter this folder as trusted into the owner's settings file when a thread starts. This mark
        # stays on the command line, and it also keeps Codex settings that a project brings along from changing anything.
        mark = "projects={"+json.dumps(str(place["files"]))+'={trust_level="untrusted"}}'
        rows = [f"{k}={json.dumps(v)}" for k, v in flags.items()]
        if names := connectors():
            rows.append("mcp_servers={"+",".join(f"{json.dumps(name, ensure_ascii=False)}={{enabled=false}}" for name in names)+"}")
        rows += [f"permissions.{PROFILE}.filesystem={table(rights(place))}", f"permissions.{PROFILE}.network={{enabled=false}}", mark]
        return [part for row in rows for part in ("-c", row)]

    def command(self, place):
        return [*TIED, str(CODEX), "app-server", *self.flags(place)]

    def proof(self, place, flags):
        """Try to read what is closed, in the same sandbox and with the same limits. A setting that Codex ignores or understands in
        another way must not open anything, and the next version of Codex may differ."""
        home = codex_home()
        paths = (place["files"], *beside(TARGETS[self.target].folder, place["home"]), place["home"]/"ready", home/"config.toml",
                 Path.home()/".claude", Path.home()/".ssh", seat.ROOT/"data", *reserved())
        done = subprocess.run([str(CODEX), "sandbox", "-P", PROFILE, "-C", str(place["files"]), *flags, "--", "bash", "-c", TRY, "try",
                               *map(str, paths), "--", *map(str, fixed(place))], cwd=place["files"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=60, env={**os.environ, "CODEX_HOME": str(home)})
        if done.returncode or done.stdout.splitlines() != [str(place["files"]), "tried"]:
            raise Refused("the reading limits for Codex did not take effect")

    def keep(self, event):
        return "id" in event or isinstance(method := event.get("method"), str) and method in NOTICES

    def post(self, **message):
        self.child.stdin.write(json.dumps(message, ensure_ascii=False)+"\n")
        self.child.stdin.flush()

    def call(self, method, patience=20, **params):
        """Ask and wait for the answer. What else arrives meanwhile is handled afterwards, in order."""
        self.serial += 1
        self.post(id=self.serial, method=method, params=params)
        now = time.monotonic()
        deadline, check = now+patience, now+1
        while True:
            left = deadline-now
            if left <= 0:
                raise TimeoutError("Codex did not answer")
            try:
                child, event = self.events.get(timeout=min(left, 1))
                empty = False
            except queue.Empty:
                empty = True
            now = time.monotonic()
            if now >= check:
                if isinstance(self.store, shifts.Seated):
                    with contexts.heartbeat():
                        self.store.duty()
                check = now+1
            if empty or child is not self.child:
                continue
            if event is None:
                self.eof = True
                raise ConnectionError("session ended")
            if event.get("id") == self.serial and "method" not in event:
                if "error" in event:
                    raise Refused("Codex turned this step down")
                return event.get("result") or {}
            self.later.append(event)

    # ---- taking over

    def start(self):
        if self.stopping:
            return
        self.row = self.store.duty()
        asked, counted = self.row["state"] == "asked", False
        try:
            if asked:
                if self.row["tries"] >= TRIES:
                    raise Refused("it did not start after several tries")
                self.store.note(tries=self.row["tries"]+1)
                counted = True
            self.child, self.eof = None, False
            self.tasks, self.waiting, self.heard, self.turn, self.later = [], {}, [], False, []
            self.into, self.active, self.begun, self.halted, self.halting = {}, None, False, False, None
            self.final, self.briefed = None, False
            self.commentary = False
            self.help([])  # Claude's helpers ended with its session.
            self.log.held.clear()
            self.engine, self.applied = ("codex", ""), None
            place = prepare(self.target, self.row["id"])
            if self.stopping:
                return
            command = self.command(place)
            self.proof(place, command[len(TIED)+2:])
            if self.stopping:
                return
            if asked:
                self.limit = time.monotonic()+READY  # Copying and looking through a large project does not count.
            self.child = self.spawn(command, cwd=place["files"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                    env={**os.environ, "CODEX_HOME": str(codex_home()), "TMPDIR": str(place["tmp"])})
            threading.Thread(target=self.read, args=(self.child,), daemon=True).start()
            self.call("initialize", clientInfo={"name": SLUG+"_acting", "version": "1"}, capabilities={"experimentalApi": True})
            self.post(method="initialized")
            self.check_account()
            self.check_connectors()
            turns = self.open(place)
            if self.stopping:
                return
            self.begin(place, turns)
        except (Refused, OSError, subprocess.SubprocessError) as exc:
            if self.stopping:
                return
            if self.row["state"] == "on":
                raise ConnectionError("Codex does not start") from exc
            # Not begun yet, or about to go back anyway.
            self.give_back(str(exc) if isinstance(exc, (Refused, TimeoutError)) else "Codex did not start")
        finally:
            if counted and self.stopping:
                with contexts.heartbeat():
                    self.store.note(tries=self.row["tries"])

    def check_account(self):
        account = self.call("account/read")
        if account.get("requiresOpenaiAuth") and not account.get("account"):
            raise Refused(WRONG["unauthorized"])
        if self.call("account/rateLimits/read").get("ordinaryUsageAllowed") is False:
            raise Refused(WRONG["usageLimitExceeded"])

    def check_connectors(self):
        """Confirm that Codex started no tool server. It lists those that are switched off as well, but without a word about them."""
        listed = self.call("mcpServerStatus/list")
        rows = listed.get("data")
        if not isinstance(rows, list) or listed.get("nextCursor") or any(
                not isinstance(row, dict) or any(row.get(k) for k in ("serverInfo", "serverCapabilities", "tools", "toolsError", "resources", "resourceTemplates")) for row in rows):
            raise Refused("Codex did not confirm its limits for standing in")

    def open(self, place):
        """The conversation of this shift, with its limits confirmed by Codex itself. Returns the turns it already holds."""
        language = extra(self.target).language or LANGUAGE
        rules = {"cwd": str(place["files"]), "permissions": PROFILE, "approvalPolicy": "never",
                 "developerInstructions": ROLE.format(name=TARGETS[self.target].title, brand=BRAND, language=language)+(HOST if self.target == "host" else "")}
        if self.row["thread"]:
            info = self.call("thread/resume", 40, threadId=self.row["thread"], **rules)
        else:
            info = self.call("thread/start", 40, **rules, dynamicTools=tools(language), serviceName=SLUG)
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

    def stopped_at(self, turns):
        """A crash also says interrupted. Only a later Hub Stop note confirms the owner's choice."""
        if not turns or not isinstance(turns[-1], dict) or turns[-1].get("status") != "interrupted":
            return None
        newest = newest_message(item for turn in turns for item in turn_items(turn))
        rows = self.log.rows("m.role='agent' AND m.author='hub' AND m.text=? AND m.at>=? AND m.id>?",
                             (STOPPED, self.row["at"], newest), "DESC", 1)
        return rows[0]["at"] if rows else None

    def recover(self, turns, stopped=None):
        """Put on the page what Codex said while no seat was there to hear it. By text: the ids of a stored turn are not those
        of the live one. Return the receipts still to check against earlier turns."""
        rows = self.log.rows("m.role='agent' AND m.author='codex' AND m.at>=? AND coalesce(m.ref,'') NOT LIKE 'shift/%'",
                             (self.row["at"],), "DESC", 500)
        handed = {f"message-{n}": n for n in self.log.handed()}

        def confirm(items, at):
            # A late receipt must not reopen work closed by this answer or Stop.
            for item in items:
                cid = item.get("clientId")
                if item.get("type") == "userMessage" and isinstance(cid, str) and cid in handed:
                    self.log.mark(handed.pop(cid), "delivered=?", at)

        if stopped is not None:
            confirm(turn_items(turns[-1]), stopped)
        missing = []
        for turn in reversed(turns):
            if not isinstance(turn, dict):
                continue
            items = turn_items(turn)
            if any(isinstance(cid := item.get("clientId"), str) and "-brief-" in cid for item in items):
                continue  # finish() asks for that one again.
            replies = [i for i in items if i.get("type") == "agentMessage" and isinstance(i.get("text"), str) and i["text"].strip()]
            said = [hook.fitting(i["text"]) for i in replies]
            # An equal text from before this turn's own messages is another answer.
            asked = newest_message(items)
            # Old English cut marks could take a stored reply past the limit. Compare both at today's length.
            after = [hook.fitting(row["text"]) for row in rows if row["id"] > asked]
            # A failure may have arrived after its progress was already on the page.
            if turn.get("status") == "failed":
                if any(hook.BROKEN in text for text in after):
                    break
            elif said and said[-1] in after:
                answer = rows[after.index(said[-1])]  # after is the newest part of rows.
                if asked and turn.get("status") == "completed":
                    # The desk may have shown the answer just before losing turn/completed.
                    promote = answer is rows[0] and answer["ref"] and replies[-1].get("phase") == "final_answer"
                    if promote and not answer["final"]:
                        self.put({"ref": answer["ref"], "final": True})
                    if answer["final"] or promote:
                        confirm(items, answer["at"])
                break
            commentary = bool(replies and replies[-1].get("phase") == "commentary")
            missing.append((turn, items, [text for text in said if text not in after], commentary))
        # Replay each receipt just before its own answer. A later turn can still be open.
        for turn, items, said, commentary in reversed(missing):
            for item in items:
                if item.get("type") == "userMessage" and isinstance(cid := item.get("clientId"), str) and cid in handed:
                    self.log.arrived(handed.pop(cid))
            for text in said:
                self.heed(text)
            if (turn.get("status") in ENDS or stopped is not None and turn is turns[-1]) and not (self.limit is not None and turn.get("status") == "failed"):
                self.commentary = commentary
                self.completed(turn)
            elif self.pending:
                self.say(self.pending, False)
                self.shown = None  # A later turn cannot finish this note.
        return handed

    def begin(self, place, turns):
        opening = f"shift-{self.row['id']}"
        arrived = {cid for turn in turns for item in turn_items(turn)
                   if item.get("type") == "userMessage" and isinstance(cid := item.get("clientId"), str)}
        stopped = self.stopped_at(turns)
        cut = bool(turns) and isinstance(turns[-1], dict) and turns[-1].get("status") not in ENDS and stopped is None
        for cid, number in self.recover(turns, stopped).items():
            if cid in arrived:
                self.log.arrived(number)
        if self.row["state"] == "ending":
            saved = self.log.rows("m.ref=?", (f"shift/{self.row['id']}/brief",), "DESC", 1)
            if saved:
                self.final = saved[0]["text"]
        else:
            if opening not in arrived:
                self.say_to(handover.opening(self.store, self.target, self.row, place), opening)
            elif cut or self.row["state"] == "asked":
                # It has read everything already, so it can go on without the owner having to ask.
                self.say_to(CONTINUE, f"{opening}-again-{time.time_ns()}")
        if not self.row["told"]:
            self.store.note(told=time.time())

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
        old, self.busy = None, True
        if self.active:
            try:
                self.call("turn/steer", expectedTurnId=self.active, **fields)
                return self.active
            except Refused:
                while self.later:
                    self.handle(self.later.pop(0))
                old, self.busy = self.active, True  # That turn has just ended.
        self.active = self.call("turn/start", **fields)["turn"]["id"]
        if old and old != self.active:
            self.rested, self.rested_wall = time.clock_gettime(time.CLOCK_BOOTTIME), time.time()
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

    def claimable(self):
        # Not while taking over (Claude must still get the message on failure) or waiting for a finished turn to settle.
        return self.limit is None and not self.later and self.events.empty()

    def remind(self):
        """Never here. Codex cannot edit the brief or run hub commands, and its stdin speaks JSON-RPC."""

    def stoppable(self):
        return self.active and self.limit is None  # Not while it takes over: without a sign of work it would be sent away.

    def halt(self):
        self.halting = self.active
        try:
            self.call("turn/interrupt", threadId=self.thread, turnId=self.active)
        except (Refused, TimeoutError):
            self.halted, self.halting = False, None  # That turn has just ended, or did not answer so the owner can tap Stop again.

    def handle(self, event):
        try:
            method, facts = event.get("method"), event.get("params")
            facts = facts if isinstance(facts, dict) else {}
            if not isinstance(method, str) or not method:
                return  # An answer nobody waits for any more.
            if "id" in event:
                self.request(event["id"], method, facts)
                return
            if facts.get("threadId") not in (None, self.thread):
                return  # A subagent's own conversation.
            item = facts.get("item") if isinstance(facts.get("item"), dict) else {}
            if method == "turn/started":
                turn = facts.get("turn")
                if isinstance(turn, dict) and isinstance(turn.get("id"), str):
                    self.active, self.busy, self.turn = turn["id"], True, True
            elif method == "item/started" and item.get("type") != "userMessage":
                self.ready()
            elif method == "item/completed":
                kind = item.get("type")
                if kind == "userMessage":
                    if isinstance(cid := item.get("clientId"), str) and cid in self.waiting:
                        self.into.pop(cid, None)
                        self.heard.append(self.waiting.pop(cid))
                        self.arrive()
                elif kind == "agentMessage" and isinstance(text := item.get("text"), str) and text.strip():
                    self.ready()
                    self.commentary = item.get("phase") == "commentary"
                    self.heed(text)
                elif kind == "contextCompaction":
                    with contexts.heartbeat(), self.store.db(True) as db:
                        health.compacted(db, self.thread, self.used, provider="codex")
            elif method == "thread/tokenUsage/updated":
                if isinstance(usage := facts.get("tokenUsage"), dict):
                    last = usage.get("last")
                    if isinstance(last, dict) and (used := health.number(last.get("totalTokens"))) is not None:
                        self.used = used
                    if (window := health.number(usage.get("modelContextWindow"))) is not None:
                        self.applied = window
            elif method == "turn/completed":
                if isinstance(turn := facts.get("turn"), dict):
                    self.completed(turn)
        except (KeyError, TypeError, AttributeError) as exc:
            print("ignored malformed event:", type(exc).__name__, file=sys.stderr, flush=True)

    def completed(self, turn):
        text, self.pending = self.pending, None
        why = turn.get("error") if isinstance(turn.get("error"), dict) else {}
        if turn.get("status") == "failed":
            code = why.get("codexErrorInfo")
            reason = WRONG.get(code if isinstance(code, str) else "", "Codex had an error in this turn")
            if self.limit is not None:
                if not self.stopping:
                    self.give_back(reason)
            elif self.final is None:
                text = hook.failed(text, f"{hook.BROKEN}{reason}. You can press “Bring Claude back”, or write again later.")
        # A handover can interrupt a tool call after its progress note has already reached the page.
        partial = self.commentary and turn.get("status") == "interrupted"
        self.commentary = False
        if text and self.final is not None:
            # A return brief answers nobody, even if we die before give_back().
            self.put({"ref": f"shift/{self.row['id']}/brief", "text": text, "final": True, "author": self.AUTHOR})
        elif text:
            self.say(text, not partial)
        elif self.shown and not partial:
            self.put({"ref": self.shown, "final": True})
        if self.final is not None:
            self.final = text or ""
        # Codex accepted these into the turn and it ended without confirming them. They go out again, with the note that they may
        # have arrived already, unless the owner stopped this turn.
        tid = turn.get("id")
        halted = tid is not None and tid == (self.halting or self.active) and self.halted and turn.get("status") == "interrupted"
        for ident in [i for i in self.waiting if tid is not None and self.into.get(i) == tid]:
            number = self.waiting.pop(ident)
            self.into.pop(ident, None)
            if halted:
                self.log.stopped(number)
            else:
                self.log.release({"id": number, "again": True})
        self.shown = None
        if tid is not None and self.active == tid:
            self.active, self.turn, self.busy, self.halting = None, False, False, None
            self.ended(halted)
        elif tid is not None and self.halting == tid:
            self.halting = None
            self.ended(halted)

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
                                given.get("recommend"), given.get("why") or "", meanwhile=given.get("meanwhile") or "",
                                runs=given.get("runs", []), machine=given.get("machine", ""), complete=given.get("complete"))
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
            return self.finish()
        if self.limit is not None and self.begun:
            self.ready()
        if self.limit is not None and time.monotonic() > self.limit:
            self.give_back(f"it did not start working within {READY} seconds")
        while self.later:
            self.handle(self.later.pop(0))
        super().step(wait)

    def drain(self):
        """Never answer requests on closed stdin."""
        def keep_notice(event):
            if "id" not in event:
                self.handle(event)

        while self.later:
            keep_notice(self.later.pop(0))
        super().drain(keep_notice)

    def catch(self, reply=True):
        """Handle everything already heard from Codex."""
        while self.later:
            event = self.later.pop(0)
            if reply or "id" not in event:
                self.handle(event)
        while True:
            try:
                child, event = self.events.get_nowait()
            except queue.Empty:
                return
            if child is self.child:
                if event is None:
                    self.eof = True
                    if reply:
                        raise ConnectionError("session ended")
                    return
                if reply or "id" not in event:
                    self.handle(event)

    def finish(self):
        """The owner wants Claude back. Codex writes down where it stands, if it still can."""
        self.row = self.store.duty()
        if not self.briefed:
            try:
                if self.final is None:
                    self.catch()
                    if self.active and not self.stopping:
                        try:
                            self.call("turn/interrupt", threadId=self.thread, turnId=self.active)
                        except Refused:
                            pass  # That turn may have just ended; its completion is waiting in self.later.
                        self.listen(10, lambda: not self.active)
                    if self.stopping:
                        return
                    if not self.active:
                        self.say_to(LAST.format(language=extra(self.target).language or LANGUAGE), f"shift-{self.row['id']}-brief-{time.time_ns()}")
                        self.final = ""
                if self.final is not None:
                    self.listen(BRIEF, lambda: not self.active)
            except (Refused, OSError):
                self.catch(reply=False)
                if self.pending and self.final is None:
                    self.say(self.pending, False)
            if not self.stopping:
                self.briefed = True
        if not self.stopping:
            if not self.log.settle():
                time.sleep(PAUSE)  # Keep receipts until the database takes them.
                return
            self.give_back(brief=self.final or None)

    def listen(self, patience, done):
        """Go on hearing Codex, and stop at once when the owner does not want to wait."""
        now = time.monotonic()
        end, check = now+patience, now+1
        while not self.stopping and not done():
            if self.later:
                self.handle(self.later.pop(0))
                continue
            if now >= check:
                with contexts.heartbeat():
                    self.store.duty()
                now = time.monotonic()
                check = now+1
            if self.stopping or now >= end:
                break
            try:
                child, event = self.events.get(timeout=min(.5, end-now))
            except queue.Empty:
                now = time.monotonic()
                continue
            now = time.monotonic()
            if child is self.child:
                if event is None:
                    self.eof = True
                    raise ConnectionError("session ended")
                self.handle(event)
        if not self.stopping and not done():
            self.catch()
