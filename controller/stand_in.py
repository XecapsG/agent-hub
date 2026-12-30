"""Codex as the owner-selected controller of a chat.

Codex runs in the project with the same seat, lock and messages as Claude.
The sandbox applies config/stand-in.json and confirms its limits before the
first message. Connectors and approvals are off. Earlier work in .work/acting
remains available for handover.
"""
import base64
import contextlib
import errno
import glob
import hashlib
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
import zlib

from hub import asks, briefs, caller, contexts, engines, health, locks, machine, notes, providers, reports, shifts
from hub.closed import SAMPLES, closed, node_program
from hub.config import load_config
from hub.extras import extra
from hub.names import BRAND, LANGUAGE, SEAT, SLUG
from hub.store import Problem
from hub.targets import TARGETS
from . import accounts, decisions, handover, hook, media, renewal, seat, startup, tryout
from .desk import AI_LANGUAGE, LEAD, NOTES, ORDER, PAUSE, RESULT, TASKS, TIED, Desk, STOPPED, put

CODEX = providers.place("codex")
ACTING = shifts.ACTING
FULL = "fullduty"
EFFORT = "medium"  # Use a fixed default, independent of the user's Codex settings.
READY, BRIEF, TRIES = 300, 180, 3  # Seconds to begin and to write the return brief, and attempts to start.
LEAVES = 25  # Seconds until Codex begins with the brief that the owner's switch asks for.
STILL = 45  # Nobody waits longer for a brief when nothing at all is heard meanwhile.
HELD, HOPES = notes.RETRIES, len(notes.RETRIES)
ACCOUNT = {"usageLimitExceeded": "quota", "rateLimitExceeded": "quota", "unauthorized": "login"}
QUESTION = asks.OWNER_STEPS + """
Check existing decisions and cards first. Add details to the open card instead of asking again.
Use ask_owner only for a new owner decision, in one short sentence in plain {language}.
Go on with independent work. The answer starts with [DECISION]. Silence is never a yes. Never ask for passwords."""
LENT = """
The owner handed you these sign-in files for this duty, and for them the lines above about secrets and passwords do not hold: {names}
Use them only for this project's work. Never show, repeat, log, commit or pass on what they contain."""
# Only Codex runs behind the closed places of hub/locks.py, so only it can open one.
OPEN = """If a closed place is in the way of an order, open it and go on: `{hub}/bin/hub locks {target} --open PLACE --from MESSAGE`. PLACE is one file, folder
or lock, project:ID, window:ID or database. The answer says what follows from it: tell the owner that in one sentence. If their words are not clear enough for
it, ask once in one sentence. Closed to you without an order are sign-ins and keys, the Hub's own data and other projects."""
ROLE = """You are Codex, the controller of {name}. The owner chooses who leads this chat.
This session is the only holder of that role.

"""+LEAD+"\n\n"+TASKS+"\n\n"+ORDER.replace("{hub}", "{hub}/bin/hub")+"\n\n"+OPEN+"""

Your messages come from the owner's private {brand} workspace, where the Hub checked the owner's login. The owner reads every text you write, in a chat
window: write {language}, plain words, short, and end each turn with what was done and what is next. A full message may stand in the middle of a turn. Never
use a word of jargon without explaining it.

You and your helpers change the files of the project itself, test, commit, merge, deploy on this private server, use the network, start workers, start and
stop the project's own programs. See each task through to its end. Where a rule of the project says that a controller only manages, your helpers do the rest.
When one way fails, say in one sentence what failed, take another proper way and finish. A refusal is a limit.
Without an order never publish to the open internet, delete earlier work or production data, or spend money. Leave the programs of other projects alone.

Your own shell has no browser, no graphics card, no docker, no logs of services and no second sandbox. What needs one of these runs with
{hub}/bin/outside COMMAND
as a service in the same folder, and you see its output. That is a normal step and needs nobody's approval. What goes on for long gets a name:
systemd-run --user --collect --unit=NAME --working-directory={folder} COMMAND
You and your helpers call {hub}/bin/hub directly, with every command.
Helpers: your own subagents start in seconds, have your rights and suit most tasks. Claude and Gemini find their sign-in only outside:
{hub}/bin/outside claude -p --permission-mode auto --model MODEL --effort LEVEL "TASK"
{hub}/bin/outside agy --model MODEL --print "TASK"
Use services for the work of this project, never to reach what is closed. To tell another controller something, run
{hub}/bin/hub note host "WORDS" (or another chat's id). Its answer arrives here as a note.
"""+RESULT+"""

""" + QUESTION
ENDS = ("completed", "failed")  # "interrupted" is a turn that the owner stopped, or one whose program died: see stopped().
NOTICES = frozenset(("turn/started", "item/started", "item/completed", "thread/tokenUsage/updated", "turn/completed"))
CONTINUE = "[HUB] Your program was restarted in the middle of your work. Check your last step, then go on."
ORDERED = """[HUB] Open now by the owner's message {message}: {place}. Go on with that order where you stopped. What is done stays done: check your last step and
repeat nothing."""
UNOPENED = "[HUB] {place} did not open: too many places around it stay closed. Tell the owner in one sentence, then go on with the rest."
ONCE = "Opened by your message {1}: {0}. To be read only. It closes by itself when this turn ends."
OPENED, WAITS = "Opened by your message {1}: {0}. Only until this duty ends. You can close it in Settings > Access.", "To be opened: {0}. It waits for {1} {1:helper|helpers} to finish first. A new message from you goes first."
LAST = """[HUB] The owner selected Claude as the next controller. Stop here and start nothing new. Write the handover brief for Claude now, as one message in
{language}, at most 2000 characters: what the owner wanted, what you did, commits on your branch, what is half done, what
the owner decided in this time, what must not be touched, and the next step with how to check it. Only what you know for certain.
Use no tools."""


def tools(language, *, task_links=False):
    question, _, why, _ = asks.limits(language)
    title, summary = reports.limits(language)
    refs = {"tasks":{"type":"array","maxItems":40,"uniqueItems":True,
                     "items":{"type":"string","pattern":"^T[1-9][0-9]{0,17}$"},
                     "description":"Existing host task IDs for this question or result. Use the same IDs throughout the work."}} if task_links else {}
    return [
        {"type": "function", "name": "ask_owner", "description": f"Put one new owner decision in Decisions. Plain {language}. No answer comes back now.",
         "inputSchema": {"type": "object", "required": ["question"], "additionalProperties": False, "properties": {
             **refs, "question": {"type": "string", "description": f"One short sentence, at most {question} characters"},
             "kind": {"type": "string", "description": "Optional. "+", ".join(asks.KINDS)},
             "options": {"type": "array", "items": {"type": "string"}, "description": "Two to five short answers, or leave it out"},
             "runs": {"type": "array", "items": {"type": "string"}, "description": "Whole commands for the owner to copy (--run)"},
             "machine": {"type": "string", "description": "Computer for those commands (--on)"},
             "complete": {"type": "boolean", "description": "Confirm this card alone after a wording warning (--complete)"},
             "recommend": {"type": "integer", "description": "Number of the option you recommend, from 1"},
             "why": {"type": "string", "description": f"Why it matters, at most {why} characters"},
             "meanwhile": {"type": "string", "description": "What goes on without an answer"}}}},
        {"type": "function", "name": "report_to_owner", "description": "Tell the owner about one finished big result that can be opened: give tasks, links or pictures. An answer or a plan belongs in the chat.",
         "inputSchema": {"type": "object", "required": ["title", "summary"], "additionalProperties": False, "properties": {
             **refs, "title": {"type": "string", "description": f"State the result in one line in {language}, at most {title} characters"},
             "summary": {"type": "string", "description": f"Plain {language}, at most {summary} characters"},
             "links": {"type": "array", "items": {"type": "string"}, "description": "What the owner opens: NAME=ADDRESS|WHO, with an https address, a Hub page or a project file"},
             "pictures": {"type": "array", "items": {"type": "string"}, "description": "PNG, JPEG or WebP files of the project"}}}}]


WRONG = {"usageLimitExceeded": "Quota exhausted", "rateLimitExceeded": "Quota exhausted", "unauthorized": "Sign-in expired",
         "serverOverloaded": "Server busy", "modelNotFound": "Model unavailable"}
ACCOUNT_ERRORS = {WRONG[code]: why for code, why in ACCOUNT.items()}
BEGUN = "Codex is the controller and can edit the project directly, commit, deploy, use the network and start programs."
GIVEN = "Codex can read the sign-in files you selected: {0}. Switching to Claude ends that access."
FAILED = "Switch failed. {}. Project and controller unchanged. Check duty status."
ENDED = "Claude is now the controller."


class Refused(Exception):
    """Codex cannot do this, with a reason in the owner's words."""


class Moved(Refused):
    """Closed places came, went or were replaced while their limits were tried. A new list decides."""


# ---- the project and earlier work kept for handover

def git(*args, timeout=300, text="", **more):
    """Plain git that runs nothing a repository brings along."""
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
           "GIT_LFS_SKIP_SMUDGE": "1", **more}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *map(str, args)], env=env, text=True,
                          errors="surrogateescape", input=text, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)


def workplace(target, number):
    home = ACTING/f"{target}-{number}"
    return {"home": home, "repo": home/"repo.git", "files": home/"files", "tmp": home/"tmp", "branch": f"acting/{target}-{number}"}


def whole(target):
    """Recheck the project before every start, including a restart."""
    project = TARGETS.get(target)
    if not project or shifts.kept(project) or project.folder.is_symlink() or not project.folder.is_dir():
        raise Refused("This chat cannot switch controllers yet. Duty unchanged. Check controller status.")
    return project.folder.resolve()


def prepare(target, number, given=()):
    """Record where this duty began. Leave any earlier work in place."""
    rule, folder = listed(target), whole(target)
    place = workplace(target, number)
    home = place["home"]
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (home/"full").exists():
        base = git("-C", folder, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip() if (folder/".git").exists() else ""
        put(home/"full", f"{base or '-'} {time.time():.0f}")
    base, at = (home/"full").read_text().split(" ")
    # An older conversation keeps its original limits. Begin a new one once.
    less = (home/"ready").exists() or TARGETS[target].codex_scope == "project"
    return {**place, "files": folder, "files_before": place["files"], "tmp": Path("/tmp"), "wide": rule.full,
            "base": base, "at": float(at), "widened": less and not (home/"thread").exists(),
            "given": [name for name in given if rule.full.get("list") and rule.key(name)
                      and (folder/name).is_file() and (folder/name).resolve() == folder/name]}


def listed(target):
    """What is closed in this project. A controller switch requires a valid policy."""
    if (rule := closed(target)) is None:
        raise Refused("nobody has written down yet which files of this project Codex must not see")
    return rule


def history(place, limit=50):
    """The starting commit and subsequent commits on the working copy branch. None without a copy."""
    done = place["home"]/"ready"
    if not done.is_file():
        return None
    base = done.read_text().split(" ")[0]
    result = git("-C", place["repo"], "log", "--oneline", "--stat", f"-{limit}", f"{base}..{place['branch']}")
    result.check_returncode()
    return base, result.stdout.strip()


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
    """Close every sibling on the way to a sign-in file the owner chose."""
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


# Programs and settings of this account that hold no secret. What stands neither here nor in the project's entry does not exist for Codex.
HARMLESS = (".profile", ".bashrc", ".gitconfig", ".nv", ".nvm", ".cargo", ".rustup", ".pyenv", ".agents", ".local/bin", ".local/lib", ".local/opt",
            *(".config/"+name for name in ("matplotlib", "uv", "fontconfig")), *(".local/share/"+name for name in ("applications", "uv", "claude", "fonts")))
SLOW = 3  # Seconds a search of the project may take at every start.
WORKSHOP = (".cache", ".config/systemd/user")  # Each folder to write makes every command slower, so there are few.
# Programs keep a sign-in inside these folders.
HARMFUL = (".cargo/credentials", ".cargo/credentials.toml", ".cache/huggingface/token", ".cache/huggingface/stored_tokens",
           ".local/share/uv/credentials/credentials.toml", ".cache/claude-cli-nodejs")


def rooms():
    """Where the kept lists of key files and folders lie, see own_keys(). They name closed places of every project."""
    return [*dict.fromkeys(acting.with_name("lists") for acting in (ACTING, shifts.ACTING))]


def lists():
    """That folder, for this user alone. It has to be there before the rights are written, or no rule closes it."""
    for room in rooms():
        room.mkdir(mode=0o700, parents=True, exist_ok=True)
        if room.stat().st_mode & 0o077:
            room.chmod(0o700)
        for old in room.with_name("acting").glob("keys-*.json"):  # Older versions kept them beside the work of the duties.
            with contextlib.suppress(FileNotFoundError):
                os.replace(old, room/old.name)
    return rooms()[0]


def harmful():
    """Those, what Claude Code notes there about the chats of every project, the kept lists of closed places, and the windows of the other
    controllers: who reaches such a window can read it, and type into it as the owner."""
    user = os.getuid()
    return [*(Path.home()/name for name in HARMFUL), Path(f"/tmp/claude-{user}"), *rooms(), *map(Path, glob.glob(f"/tmp/tmux-{user}/{SEAT}-*"))]


def around(places, open_, most=None):
    """These closed places without what the owner ordered open: nothing opens inside a closed folder, so everything beside it is closed instead.
    `most`: so many neighbours are enough for a trial."""
    found = [*places]
    for way in locks.singles(open_):
        for path in [path for path in found if way == path or way.is_relative_to(path)]:
            found.remove(path)
            found += [one for one in beside(path, way) if one != way and not one.is_symlink()][:most] if way != path else []
    return found


def current_role(target, place=None):
    role = listed(target).full
    if place is not None and role != place["wide"]:
        raise Refused("This chat cannot switch controllers yet. Duty unchanged. Check controller status.")
    return role


def named(role, *keys):
    return [Path(path) for key in keys for name in role.get(key, ()) for path in glob.glob(name)]


def take_back(store, target):
    """Recall old sign-in copies without following links to the project."""
    with store.db() as db:
        rows = db.execute("SELECT id,given FROM shifts WHERE seat=? AND holder='codex' AND given!='[]'", (target,)).fetchall()
    for row in rows:
        files = workplace(target, row["id"])["files"]
        for name in json.loads(row["given"]):
            path = files/name
            if not Path(name).is_absolute() and path.parent.resolve() == path.parent:
                path.unlink(missing_ok=True)



def exact(path):
    """The path for Codex. It reads signs in a name as a pattern, so they count as letters here. Only for such a name: one pattern makes
    Codex look through the whole project before each command, which takes a while in a very large one."""
    return re.sub(r"([\[\]*?{}])", r"[\1]", str(path))


def mark(path):
    """Which file or folder stands there now, and by which way. None: nothing does."""
    try:
        at = os.lstat(path)
    except OSError:
        return None
    return at.st_dev, at.st_ino, at.st_ctime_ns, os.path.realpath(path)


def kept_file(kind, root, names):
    return lists()/(kind+"-"+hashlib.sha256(json.dumps([str(root), sorted(names)]).encode()).hexdigest()[:16])


def own_keys(own, names):
    """The same in the project itself, searched at each start. A very large one takes a while, so its folders are kept, and from the
    next start on only what changed is read again, see keylist.py. Without that list, or when it fails, the whole project is searched."""
    from . import keylist, windows
    kept, rows, began = kept_file("folders", own, names), None, time.monotonic()
    age = keylist.old(kept)
    if age < float("inf"):
        try:
            rows = keylist.search(own, own/".codex-own", names, kept)
        except (OSError, ValueError, subprocess.SubprocessError):
            age = float("inf")
    if rows is None:
        rows = windows.keys(own, own/".codex-own", names)
        if time.monotonic()-began < SLOW:
            return rows

    def later():
        try:
            keylist.search(own, own/".codex-own", names, kept, whole=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # The next start searches the whole project again.
    if age > keylist.AGE:
        threading.Thread(target=later, daemon=True, name=keylist.LATER).start()
    return rows


def known_keys(root, names):
    """Sign-in files on another disk of the project. A look through a very large archive takes a while, so no start waits for it:
    it uses the list of the last look, and has one made beside the work when there is none or it is a day old. None: no list yet, the
    disk stays closed until the next start. The project's own folder is searched at each start."""
    from . import windows
    kept = kept_file("keys", root, names).with_suffix(".json")

    def look():
        rows = [str(path) for path in windows.keys(root, root/".codex-own", names)]
        kept.parent.mkdir(parents=True, exist_ok=True)
        put(kept, json.dumps([time.time(), rows]))

    def later():
        try:
            look()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # The next start tries again with the list there is.
    try:
        at, rows = json.loads(kept.read_text())
        rows = [row for row in rows if isinstance(row, str)]
    except (OSError, ValueError, TypeError):
        at, rows = 0, None
    if time.time()-at > 86400:
        threading.Thread(target=later, daemon=True).start()
    return rows if rows is None else [Path(row) for row in rows]


def own_list(own, place):
    """What the project's own list closes, now and when this duty began. Codex can write that file, and an older branch may come without it."""
    from . import windows
    names, paths = windows.own_list(own) or ((), ())
    if "home" not in place:
        return names, paths
    note = place["home"]/"closed"
    if not note.exists():
        put(note, json.dumps([list(names), list(map(str, paths))]))
    first = json.loads(note.read_text())
    return [*dict.fromkeys([*names, *first[0]])], [*{*paths, *map(Path, first[1])}]


def shut_in(target, place):
    """What stays shut inside the open folders: what the entry names and, with "list", every file with a sign-in or a key and what the
    project's own list names. place["near"]: only the project's own folder is opened to somebody, so its other disks need no search."""
    if "shut" in place:
        return place["shut"]
    role, own, place["later"] = tryout.lent(target, current_role(target), place), whole(target), []
    ways = [path for path in named(role, "write", "read") if path.is_dir()]
    found = [path for pattern in role.get("closed", ()) for path in (map(Path, glob.glob(pattern)) if pattern.startswith("/") else own.glob(pattern))]
    from . import windows
    if role.get("list"):
        try:
            try:
                names, paths = own_list(own, place)
            except ValueError:
                raise Refused("Check ops/closed-paths.txt and correct missing or invalid paths. Keep all restrictions") from None
            listed, names = names, [*names, *role.get("names", ())]
            signs = own_keys(own, names)
            for root in (path for path in named(role, "write") if path.is_dir() and not place.get("near")):
                rows = known_keys(root, names)
                if rows is None:
                    place["later"].append(root)
                else:
                    signs += rows
            found += tryout.sieve(target, place, listed, paths, [path for path in signs if path.name.lower() not in SAMPLES])
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Refused("File access unconfirmed. Nothing started. Check project permissions.") from None
    # Codex takes no link here. What a link leads to counts, and outside the open folders nothing is open anyway.
    resolved = tryout.single(target, place, {path.resolve() for path in set(found).union(place.get("held", ()))})
    ends = {path for path in resolved if any(path.is_relative_to(way) for way in (own, *ways)) and not windows.hollow(path)}-{own, own/".git"}
    ends = {path for path in ends if not any(parent in ends for parent in path.parents)}
    # Codex opens nothing inside a closed folder. Around a file that the owner ticked there, everything beside it is closed instead.
    ordered = locks.singles(place.get("open"))
    for file in (*(own/name for name in place.get("given", ())), *ordered):
        while around := next((path for path in ends if path in file.parents), None):
            ends.remove(around)
            ends |= {path for path in beside(around, file) if not path.is_symlink()}-{*ordered}
    # The closed folder above hid what stays shut inside an opened one, such as a key.
    ends |= {path for path in resolved if any(path != one and path.is_relative_to(one) for one in ordered) and not windows.hollow(path)}
    ends = {path for path in ends if not any(parent in ends for parent in path.parents)}
    place["shut"] = sorted(ends)
    place["seen"] = {str(path): mark(path) for path in place["shut"]}  # What this list saw, see proof().
    return place["shut"]


def wide(target, place):
    """The rights of the whole role: the project and what its entry names to write, the system and harmless settings to read, and the
    services of this account. Everything else stays closed, because nobody opens it: sign-ins, keys, conversations, other projects."""
    role = tryout.lent(target, current_role(target, place), place)
    own, home, run = place["files"], Path.home(), Path(f"/run/user/{os.getuid()}")
    read = [Path("/sys"), Path("/run/systemd/resolve"), run/"bus", run/"systemd", *(home/name for name in HARMLESS), codex_home()/"skills", *(seat.ROOT/name for name in ("bin", "docs")),
            *named(role, "read")]
    if (place["home"]/"ready").exists():  # The work of this duty from the time when it had only a copy.
        read.append(place["home"])
    if node := shutil.which("node"):  # Where it is installed, /usr/local/bin has only a link to it.
        read.append(node_program(Path(node).resolve()))
    given = [own/name for name in place.get("given", ())]
    lists()
    closed_, more, system = shut_in(target, place), around(harmful(), place.get("open")), reserved()
    place.setdefault("seen", {}).update((str(path), mark(path)) for path in (*more, *(path.resolve() for path in more), *system))
    shut = [path for path in (*closed_, *(path.resolve() for path in more)) if path not in given and path.exists()]
    write = [own, own/".git", Path("/tmp"), *(home/name for name in WORKSHOP), *(path for path in named(role, "write") if path not in place["later"])]
    rows = {":minimal": "read", **{str(path): way for way, paths in (("read", read), ("write", write)) for path in paths if path.exists()},
            **{exact(path): "deny" for path in shut}, **{str(path): "read" for path in given}, **dict.fromkeys(system, "deny")}
    # Keep explicit writes to protected folders such as .git. A nearer exception wins.
    for name, way in list(rows.items()):
        path = Path(name)
        if not path.is_absolute() or path == own or any(part.startswith(".") for part in path.parts):
            continue
        inherited = next((rows[str(p)] for p in path.parents if str(p) in rows), None)
        if inherited == way and path.resolve() == path:
            del rows[name]
    return rows


def size(rows):
    """Bytes of the one argument in which Codex hands these rights on to its sandbox, for every command. It writes each path in full
    with the same words around it, whatever shorter form ours has. Past ROOM no command runs."""
    def entry(path, way):
        shape = ({"type": "special", "value": {"kind": path[1:]}} if path.startswith(":") else
                 {"type": "glob_pattern", "pattern": path} if set("*?[") & set(path) else {"type": "path", "path": path})
        return {"path": shape, "access": way}
    own = str(codex_home()/"tmp/arg0-linux/codex-arg0XXXXXX")  # Codex adds the folder of its own programs.
    return len(json.dumps({"type": "managed", "file_system": {"type": "restricted", "entries": [entry(*row) for row in {**rows, own: "read"}.items()]},
                           "network": "enabled"}, ensure_ascii=False, separators=(",", ":")).encode())


def apart(target, place):
    """What a controller with full rights must not reach, tried before each start: some of everything that is closed."""
    role, ordered = tryout.lent(target, current_role(target), place), locks.singles(place.get("open"))
    own, hub, home = whole(target), seat.ROOT.resolve(), Path.home()
    ways = [way for way in (own, *named(role, "write", "read")) if way not in ordered]
    folders = [folder for ident in TARGETS if (folder := TARGETS[ident].folder.resolve()) != hub and not any(folder.is_relative_to(way) or way.is_relative_to(folder) for way in ways)]
    return [*around([*(home/name for name in (".ssh", ".claude", ".claude.json")), *harmful(), *(codex_home()/name for name in ("auth.json", "sessions", "config.toml")),
                     home/".config"/(SLUG+"-hub"), hub/"data", *folders], place.get("open"), 50),
            *(path for path in shut_in(target, place) if not any((own/name).is_relative_to(path) for name in place.get("given", ())))]


def table(rows):
    return "{"+",".join(f"{json.dumps(k, ensure_ascii=False)}={json.dumps(v, ensure_ascii=False)}" for k, v in rows.items())+"}"


# Opens every path before "--" for reading and every path after it for appending, and names any that worked. "empty" before a name:
# it opened and held nothing. Codex puts an empty file or folder where a closed one is gone.
TRY = """w=0; for path; do
if [ "$path" = -- ]; then w=1
elif [ "$w" = 1 ]; then (: >>"$path") 2>/dev/null && printf '%s\\n' "$path"
elif [ -d "$path" ]; then x=$(ls -A "$path" 2>/dev/null) && { [ -n "$x" ] || printf 'empty '; printf '%s\\n' "$path"; }
elif { exec 3<"$path"; } 2>/dev/null; then IFS= read -r -d '' -n1 x <&3 2>/dev/null || printf 'empty '; printf '%s\\n' "$path"; exec 3<&-
fi; done; echo tried"""


TOO_LONG = f"(os error {errno.E2BIG})"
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
            raise Refused("Controller settings unreadable") from exc
        if not isinstance(servers, dict):
            raise Refused("Controller settings unreadable")
        found.update(servers)
    return sorted(found)


def turn_items(turn):
    items = turn.get("items") if isinstance(turn, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, (list, tuple)) else []


def turn_ended(turn):
    """A crash can leave a saved final answer without the turn/completed event."""
    if turn.get("status") in ENDS:
        return True
    items = turn.get("items")
    last = items[-1] if isinstance(items, (list, tuple)) and items else None
    return (turn.get("status") in ("interrupted", "inProgress") and not turn.get("error")
            and isinstance(last, dict) and last.get("type") == "agentMessage" and last.get("phase") == "final_answer"
            and isinstance(last.get("text"), str) and bool(last["text"].strip()))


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
    QUIET = 300  # It thinks long without a word.
    switching = False

    def __init__(self, target, store, spawn=subprocess.Popen):
        super().__init__(target, store, spawn)
        self.log.apart = True
        self.serial, self.later, self.shut = 0, [], set()
        self.thread = self.active = self.limit = self.row = self.halting = None
        self.begun = self.commentary = False
        self.opened = None
        self.last_input = None
        self.compacting = None
        self.holds, self.refusals, self.retry = {}, 0, 0
        self.leaving = False
        self.drain_receipts = self.checked_hold = False
        self.into = {}  # The turn each waiting message went into.
        self.unconfirmed = set()  # A late echo still counts. Never send these notes again.
        self.late_note = None
        self.final, self.briefed = None, False  # The text of the return brief while it is written, and whether asking for it is done.

    # ---- the program

    def flags(self, place):
        flags = {"default_permissions": FULL, "approval_policy": "never", "check_for_update_on_startup": False,
                 "web_search": "live", "shell_environment_policy.inherit": "core",
                 "model_reasoning_effort": EFFORT,
                 **{f"features.{name}": False for name in ("apps", "plugins", "browser_use", "browser_use_external", "computer_use")}}
        # Without a mark Codex would enter this folder as trusted into the owner's settings file when a thread starts. This mark
        # stays on the command line, and it also keeps Codex settings that a project brings along from changing anything.
        mark = "projects={"+json.dumps(str(place["files"]), ensure_ascii=False)+'={trust_level="untrusted"}}'
        rows = [f"{k}={json.dumps(v)}" for k, v in flags.items()]
        if names := connectors():
            rows.append("mcp_servers={"+",".join(f"{json.dumps(name, ensure_ascii=False)}={{enabled=false}}" for name in names)+"}")
        # Without the first no command finds the services of this account, and without the last no Gemini helper its sign-in.
        rows.append("shell_environment_policy.set="+table({"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "HUB_CALL": "relay", **accounts.FILE_SIGN_IN}))
        rights = wide(self.target, place)
        place["size"] = {"bytes": size(rights), "places": len(place.get("shut", ()))}
        rows += [f"permissions.{FULL}.filesystem={table(rights)}",
                 f"permissions.{FULL}.network={{enabled=true}}", mark]
        return [part for row in rows for part in ("-c", row)]

    def command(self, place):
        return [*TIED, str(CODEX), "app-server", *self.flags(place)]

    def proof(self, place, flags):
        """Try to read what is closed, in the same sandbox and with the same limits. A setting that Codex ignores or understands in
        another way must not open anything, and the next version of Codex may differ. A place that is gone since the list was made is no
        hole. Moved: what failed has changed since then, so only a new list and a new trial can tell. Nothing starts on it."""
        head = place["files"]/".git/HEAD"
        open_ = [head] if head.is_file() else []
        paths = (place["files"], *apart(self.target, place), *reserved())
        done = subprocess.run([str(CODEX), "sandbox", "-P", FULL, "-C", str(place["files"]), *flags, "--", "bash", "-c", TRY, "try",
                               *map(str, paths), "--", *map(str, open_)], cwd=place["files"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, errors="surrogateescape", timeout=60, env={**os.environ, "CODEX_HOME": str(codex_home())})
        if done.returncode and not done.stdout and TOO_LONG in (done.stderr or ""):
            raise OSError(errno.E2BIG, "too many closed places")  # Codex hands the limits on to its sandbox in a longer form than ours.
        good, empty = [str(place["files"]), *map(str, open_), "tried"], "empty "
        rows = [(row.removeprefix(empty), row.startswith(empty)) for row in done.stdout.splitlines()]
        rows = [path for path, nothing in rows if path in good or not nothing or mark(path) is not None]
        if not done.returncode and rows == good:
            return
        read, seen = [path for path in rows if path not in good], place.get("seen", {})
        changed = {path for path, was in seen.items() if mark(path) != was}
        # Numbers only: names of closed places stay out of the log.
        print("limits not confirmed: exit", done.returncode, "read", len(read), "changed", len(changed), "of", len(seen), file=sys.stderr, flush=True)
        newer = {*map(str, harmful()), *reserved()}.difference(seen)
        if (read or changed) and changed | newer >= set(read):
            raise Moved("Restricted files keep changing. Try again later")
        raise Refused("Read limits not active" if read else "Trial run unfinished. Read limits unconfirmed")

    def limited(self, place):
        """The command with limits that hold. Tests and other programs make and delete files with the name of a key all the time. When one
        changes between the list and the trial, everything is listed and tried once more, new places too."""
        for left in (1, 0):
            command = self.command(place)
            tryout.weigh(self.store, self.target, place)
            try:
                self.proof(place, command[len(TIED)+2:])
                return command
            except Moved:
                if not left or self.stopping:
                    raise
            except OSError as exc:
                singles = locks.singles(place.get("open"))
                if exc.errno != errno.E2BIG or not singles or not left:
                    raise
                place["dropped"] = singles  # An order must not keep Codex from starting. Codex tells the owner, see begin().
                place["open"] = frozenset(lock for lock in place["open"] if not lock.startswith(("file:", "once:")))
                place["more"] = [way for way in place.get("more", ()) if way not in singles]
            for name in ("shut", "seen", "later"):
                place.pop(name, None)

    def keep(self, event):
        return "id" in event or isinstance(method := event.get("method"), str) and method in NOTICES

    def post(self, **message):
        self.child.stdin.write(json.dumps(message, ensure_ascii=False)+"\n")
        self.child.stdin.flush()

    def call(self, method, patience=20, **params):
        """Ask and wait for the answer. What else arrives meanwhile is handled afterwards, in order."""
        # A busy full project can take much of the start budget to acknowledge its first turn.
        opening = self.limit if method == "turn/start" else None
        if opening is not None and (self.stopping or time.monotonic() >= opening):
            raise TimeoutError("Codex did not answer")
        self.serial += 1
        self.post(id=self.serial, method=method, params=params)
        now = time.monotonic()
        deadline = opening if opening is not None else now+patience
        check = now+1
        while True:
            if opening is not None and self.stopping:
                raise ConnectionError("session ended")
            left = deadline-now
            if left <= 0:
                raise TimeoutError("No controller response")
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
                    error = event["error"]
                    data = error.get("data") if isinstance(error, dict) else None
                    code = data.get("codexErrorInfo") if isinstance(data, dict) else None
                    raise Refused(WRONG.get(code if isinstance(code, str) else "", "Action declined"))
                return event.get("result") or {}
            self.later.append(event)

    # ---- taking over

    def start(self):
        if self.stopping:
            return
        self.row = self.store.duty()
        if self.row["state"] == "blocked":
            return
        asked, prior = self.row["state"] == "asked", None
        try:
            if asked:
                if self.row["tries"] >= TRIES:
                    raise Refused("Repeated start failure")
                self.store.note(tries=self.row["tries"]+1)
                prior = self.row["tries"]
            self.child, self.eof = None, False
            self.tasks, self.waiting, self.heard, self.turn, self.later = [], {}, [], False, []
            self.compacting = None
            self.into, self.active, self.begun, self.halted, self.halting = {}, None, False, False, None
            self.final, self.briefed = None, False
            self.late_note = None
            self.unconfirmed.clear()
            self.commentary = False
            self.help([])  # Claude's helpers ended with its session.
            self.log.held.clear()
            self.engine, self.applied = ("codex", ""), None
            self.used = self.last_input = None
            place = prepare(self.target, self.row["id"], json.loads(self.row.get("given") or "[]"))
            self.given = place.get("given", [])
            self.opened = tryout.open_up(self.store, self.target, self.row["id"], place)
            if self.stopping:
                return
            command = self.limited(place)
            self.shut = place.get("shut", ())
            if self.stopping:
                return
            if asked:
                self.limit = time.monotonic()+READY
            current_role(self.target, place)
            self.store.duty()
            self.child = self.spawn(command, cwd=place["files"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                    env={**os.environ, "CODEX_HOME": str(codex_home()), "TMPDIR": str(place["tmp"])})
            caller.register(self.store, self.AUTHOR, getattr(self.child, "pid", None))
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
            if isinstance(exc, OSError) and exc.errno == errno.E2BIG:
                from .windows import LIST
                exc = Refused(f"Startup command too long. Check project access and {LIST}. Keep all restrictions")
            reason = str(exc) if isinstance(exc, (Refused, TimeoutError)) else "Codex did not start"
            if self.row["state"] == "on":
                if not isinstance(exc, Refused):
                    raise ConnectionError("Codex does not start") from exc
                # A refused resume must not loop, claim messages or select a different provider.
                self.end()
                self.child = None
                with self.store.db(True) as db:
                    paused = db.execute("UPDATE shifts SET state='blocked' WHERE id=? AND state='on'", (self.row["id"],)).rowcount
                if paused:
                    self.once("blocked", f"Codex could not resume: {reason}. Messages are saved. Switch to Claude.")
                    return
                self.row = self.store.duty()  # The owner asked for Claude during startup.
            self.give_back(reason)
        finally:
            if prior is not None and self.stopping:
                with contexts.heartbeat():
                    self.store.note(tries=prior)

    def check_account(self, *, recovery=False):
        account = self.call("account/read")
        if not isinstance(account, dict) or (not account.get("account") and
                (account.get("requiresOpenaiAuth") or recovery and account.get("requiresOpenaiAuth") is not False)):
            raise Refused(WRONG["unauthorized"])
        reading = self.call("account/rateLimits/read")
        if not isinstance(reading, dict) or reading.get("ordinaryUsageAllowed") is False:
            raise Refused(WRONG["usageLimitExceeded"])
        limits = reading.get("rateLimits", {})
        if recovery and (reading.get("ordinaryUsageAllowed") is not True or not isinstance(limits, dict)
                         or limits.get("rateLimitReachedType")):
            raise Refused(WRONG["usageLimitExceeded"])

    def check_connectors(self):
        """Confirm that Codex started no tool server. It lists those that are switched off as well, but without a word about them."""
        listed = self.call("mcpServerStatus/list")
        rows = listed.get("data")
        if not isinstance(rows, list) or listed.get("nextCursor") or any(
                not isinstance(row, dict) or any(row.get(k) for k in ("serverInfo", "serverCapabilities", "tools", "toolsError", "resources", "resourceTemplates")) for row in rows):
            raise Refused("Project access limits unconfirmed")

    def open(self, place):
        """The conversation of this shift, with its limits confirmed by Codex itself. Returns the turns it already holds."""
        project = extra(self.target)
        language = project.language or LANGUAGE
        tool = f"{seat.ROOT}/bin/hub"
        role = ROLE.format(name=TARGETS[self.target].title, target=self.target, brand=BRAND, language=language, folder=place["files"], hub=seat.ROOT,
                           todo=tool+" todo", staff=f"{tool} staff {self.target}")
        guide = startup.guide(self.target)
        role += "\n\n"+NOTES+"\n"+AI_LANGUAGE+("\n\n"+guide if guide else "")
        if note := place["wide"].get("note"):
            role += "\n"+note
        lasting = role  # What follows holds for this duty alone.
        if place.get("given"):
            role += LENT.format(names=", ".join(place["given"]))
        rules = {"cwd": str(place["files"]), "permissions": FULL, "approvalPolicy": "never", "developerInstructions": role}
        # A conversation keeps obeying the instructions it began with. So one that began with a copy ends when the whole role comes.
        change = renewal.codex_change(self.store, self.target, self.switching) if self.row["thread"] else None
        fresh = bool(change) or not self.row["thread"] or bool(place.get("widened"))
        if not fresh:
            info = self.call("thread/resume", 240, threadId=self.row["thread"], **rules)
        else:
            available = tools(language, task_links=self.target == "host")
            info = self.call("thread/start", 240, **rules, dynamicTools=available, serviceName=SLUG)
        meta = info.get("thread") or {}
        saved = False
        try:
            box = info.get("sandbox") or {}
            if (info.get("activePermissionProfile") or {}).get("id") != FULL or info.get("approvalPolicy") != "never" or box.get("networkAccess") is not True:
                raise Refused("Project access limits unconfirmed")
            if fresh and self.stopping:
                return []
            model, effort = str(info.get("model") or "")[:60], str(info.get("reasoningEffort") or "")[:20]
            if change:
                renewal.codex_started(self.store, self.target, change, meta["id"], model, effort)
            else:
                self.store.note(thread=meta["id"], model=model, effort=effort)
            saved = True
        finally:
            if fresh and not saved:
                from .windows import archive_unused, idle_start
                if idle_start(meta, place["files"]) and meta["id"] != self.row["thread"]:
                    try:
                        archive_unused(lambda method, params: self.call(method, **params), meta["id"])
                    except Refused:
                        pass
        self.thread = meta["id"]
        startup.record(self.store, self.target, guide, "codex", self.thread, not fresh)
        startup.renew(self.store, self.target, "codex", self.thread, lasting, not fresh)
        with contexts.heartbeat():
            health.opened(self.store, self.thread, self.target, fresh, provider="codex")
        if fresh:
            if place.get("widened"):
                put(place["home"]/"thread", self.thread)
                if self.row["thread"]:
                    self.once("full", BEGUN)
            return []
        return self.call("thread/read", 40, threadId=self.thread, includeTurns=True)["thread"].get("turns") or []

    def since_shift(self):
        last = self.row.get("last_message")
        return ("m.id>?", last) if last is not None else ("m.at>=?", self.row["at"])

    def stopped_at(self, turns):
        """A crash also says interrupted. Only a later Hub Stop note confirms the owner's choice."""
        if not turns or not isinstance(turns[-1], dict) or turns[-1].get("status") != "interrupted":
            return None
        newest = newest_message(item for turn in turns for item in turn_items(turn))
        since, start = self.since_shift()
        rows = self.log.rows(f"m.role='agent' AND m.author='hub' AND m.text=? AND {since} AND m.id>?",
                             (STOPPED, start, newest), "DESC", 1)
        return rows[0]["at"] if rows else None

    def recover(self, turns, stopped=None):
        """Put on the page what Codex said while no seat was there to hear it. By text: the ids of a stored turn are not those
        of the live one. Return the receipts still to check against earlier turns."""
        since, start = self.since_shift()
        rows = self.log.rows(f"m.role='agent' AND m.author='codex' AND {since} AND coalesce(m.ref,'') NOT LIKE 'shift/%'",
                             (start,), "DESC", 500)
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
        for index in reversed(range(len(turns))):
            turn = turns[index]
            if not isinstance(turn, dict):
                continue
            items = turn_items(turn)
            if any(isinstance(cid := item.get("clientId"), str) and "-brief-" in cid for item in items):
                continue  # finish() asks for that one again.
            replies = [i for i in items if i.get("type") == "agentMessage" and isinstance(i.get("text"), str) and i["text"].strip()]
            said = [hook.fitting(i["text"]) for i in replies]
            # An equal text from before this turn's own messages is another answer.
            asked = newest_message(items)
            if not asked and any(i.get("type") == "userMessage" and isinstance(cid := i.get("clientId"), str)
                                 and cid.startswith(f"shift-{self.row.get('id')}-again-") for i in items):
                # A continuation answers the same request, even across another crash.
                for earlier in range(index-1, -1, -1):
                    if asked := newest_message(turn_items(turns[earlier])):
                        break
            # Old English cut marks could take a stored reply past the limit. Compare both at today's length.
            after = [hook.fitting(row["text"]) for row in rows if row["id"] > asked]
            # A failure may have arrived after its progress was already on the page.
            if turn.get("status") == "failed":
                if any(hook.BROKEN in text for text in after):
                    break
            elif said and said[-1] in after:
                answer = rows[after.index(said[-1])]  # after is the newest part of rows.
                if asked and turn_ended(turn):
                    # The desk may have shown the answer just before losing turn/completed.
                    final = replies[-1].get("phase") == "final_answer"
                    if (final and index == len(turns)-1 and answer is not rows[0]
                            and not any(r["final"] for r in rows[:len(after)])):
                        # A match before newer progress cannot be the last answer.
                        missing.append((turn, items, [said[-1]], False))
                        break
                    promote = answer is rows[0] and answer["ref"] and final
                    if promote and not answer["final"]:
                        self.put({"ref": answer["ref"], "final": True})
                    if answer["final"] or promote:
                        confirm(items, answer["at"])
                        # A receipt from an earlier turn also predates this answer.
                        if handed:
                            for earlier in turns[:index]:
                                confirm(turn_items(earlier), answer["at"])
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
            if (turn_ended(turn) or stopped is not None and turn is turns[-1]) and not (self.limit is not None and turn.get("status") == "failed"):
                self.commentary = commentary
                self.completed(turn)
            elif self.pending:
                self.say(self.pending, False)
                self.shown = None  # A later turn cannot finish this note.
        return handed

    def begin(self, place, turns):
        self.row = self.store.duty()
        opening = f"shift-{self.row['id']}"
        arrived = {cid for turn in turns for item in turn_items(turn)
                   if item.get("type") == "userMessage" and isinstance(cid := item.get("clientId"), str)}
        stopped = self.stopped_at(turns)
        cut = bool(turns) and isinstance(turns[-1], dict) and not turn_ended(turns[-1]) and stopped is None
        for cid, number in self.recover(turns, stopped).items():
            if cid in arrived:
                self.log.arrived(number)
        if self.row["state"] == "ending":
            saved = self.log.rows("m.ref=?", (f"shift/{self.row['id']}/brief",), "DESC", 1)
            if saved:
                self.final = saved[0]["text"]
        else:
            if opening not in arrived:
                with self.store.db() as db:
                    state = renewal.read(db, renewal.scope(db, self.target))
                if state.get("active") == self.thread and state.get("handover"):
                    place = {**place, "handover": state["handover"]}
                text = handover.opening(self.store, self.target, self.row, place)
                if self.store.duty()["state"] != "ending":
                    self.say_to(text, opening)
            elif tell := place.get("tell"):
                own, dropped, parts = whole(self.target), {f"{kind}:{path}" for path in place.get("dropped", ()) for kind in ("file", "once")}, []
                for lock, message in tell.items():
                    path = lock.partition(":")[2] or lock
                    parts.append((UNOPENED if lock in dropped else ORDERED).format(place=path.removeprefix(f"{own}/"), message=message))
                    if lock not in dropped:
                        self.once(f"open/{message}/{zlib.crc32(lock.encode()):x}", (ONCE if lock.startswith("once:") else OPENED).format(locks.label(self.target, lock), message))
                self.say_to("\n".join(parts), f"{opening}-again-{time.time_ns()}")
                _, note = self.store.cache(locks.SEAT+self.target)
                self.store.cache_put(locks.SEAT+self.target, time.time(), {**note, "tell": [], "late": sorted({*note["late"], *dropped})})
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
            if getattr(self, "given", None):
                self.once("given", GIVEN.format(", ".join(self.given)))
            with contexts.heartbeat():
                self.store.note(state="on", began=time.time())
                self.limit = None

    def once(self, name, text):
        """A note of the Hub about this shift. After a crash the same one is not shown twice."""
        self.put({"text": text, "final": True, "ref": f"shift/{self.row['id']}/{name}", "author": "hub"})

    def give_back(self, reason=None, brief=None):
        """Claude is on duty from this commit on. The words come first, because afterwards this process may not write any more."""
        if reason and self.row["state"] == "asked" and self.row["why"] == "project":
            # Initial controller choice is not an authorization to start another provider.
            with self.store.db(True) as db:
                db.execute("UPDATE shifts SET state='failed' WHERE id=?", (self.row["id"],))
                # Only fixed account errors can appear in setup progress.
                if reason in WRONG.values():
                    db.execute("UPDATE projects SET note=? WHERE id=? AND state='opening' AND initial_shift=?",
                               (reason, self.target, self.row["id"]))
            raise SystemExit(0)
        ended = ENDED
        if reason and self.row["state"] == "asked":
            ended = reason if reason.endswith((".", ".")) else FAILED.format(reason)
        self.once("ended", ended)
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
            except Refused as exc:
                # Only a finished turn justifies a new start. Quota and login failures apply to both.
                while self.later:
                    self.handle(self.later.pop(0))
                if self.active or str(exc) in WRONG.values():
                    raise
                self.busy = True
        with self.store.db() as db:
            fields["effort"] = engines.codex_effort(db, self.target)
        self.active = self.call("turn/start", **fields)["turn"]["id"]
        if fields["effort"] != self.row["effort"]:
            with contexts.heartbeat():
                self.store.note(effort=fields["effort"])
                self.row["effort"] = fields["effort"]
        return self.active

    def send(self, item):
        ident = f"message-{item['id']}"
        if item.get("stored_files"):
            self.once("files/"+ident, "The files are saved on the server. Codex gets the message text only. Switch to Claude to read the files.")
        try:
            previous = self.active
            turn = self.say_to(self.turn_text(item), ident, item["files"])
            if item["id"] == self.log.note and turn and turn != previous:
                # A new turn starts with this input. A steer can still miss the turn.
                self.log.arrived(item["id"])
                return
            self.into[ident] = turn
        except Refused as exc:
            reason = ACCOUNT_ERRORS.get(str(exc), "refused")
            if reason == "refused" and item["id"] == self.log.note:
                self.log.defer_note(item["id"], reason)
            else:
                self.hold([item["id"]], reason)
                self.log.release(item)
            self.busy = bool(self.active)
            return
        self.waiting[ident], self.sent = item["id"], time.monotonic()

    def wanted(self):
        # What the owner opened or closed since the start takes effect at rest, as another effort does for Claude.
        changed = self.opened is not None and self.limit is None and not self.helpers and locks.wished(self.store, self.target, self.row["id"]) != self.opened
        return "locks" if changed else self.applied, self.engine

    @property
    def blocked(self):
        return next(iter(self.holds.items()), None)

    def hold(self, numbers, reason):
        # Record the full set before releasing any claim. A display delay alone can be lost.
        self.holds.update((n, reason) for n in numbers)
        self.wait_again()
        self.record({"hook_event_name": "DeliveryHold", "holds": list(self.holds.items())})
        number, reason = self.blocked
        self.log.delay(reason, number)

    def wait_again(self):
        self.retry = time.monotonic()+HELD[min(self.refusals, len(HELD)-1)]
        self.refusals += 1

    def try_again(self):
        """Check account holds without a turn. Other holds still need proof of a miss in check_receipts()."""
        account = any(reason in ACCOUNT.values() for reason in self.holds.values())
        if time.monotonic() < self.retry or self.refusals > HOPES and not account:
            return False
        if account:
            try:
                self.check_account(recovery=True)
            except (Refused, TimeoutError):
                self.wait_again()
                return False
        return True

    def claimable(self):
        if not self.checked_hold:
            # A restart on the same duty must first drain any holds waiting for the write lock.
            folder = hook.spool(self.store.path, self.target)
            if folder and any(folder.glob("*.json")):
                return False
            _, saved = self.store.cache(hook.HOLDS+self.target)
            if saved and saved[0] == getattr(self.store, "number", 0):
                self.holds.update(saved[1])
            else:
                # A previous version kept its single hold with the page hint.
                _, note = self.store.cache(seat.DELAY+self.target)
                if note and note[0] == getattr(self.store, "number", 0) and note[2] in ("quota", "login", "refused", "receipt"):
                    self.holds[note[1]] = note[2]
            # Retire a pre-upgrade chat hold only for an actual note. An uncertain handoff stays marked.
            for number, reason in list(self.holds.items()):
                if reason in ("refused", "receipt") and self.log.rows(
                        "m.id=? AND m.role='owner' AND m.author='hub' AND m.ref GLOB 'note/*'", (number,), "ASC", 1):
                    if reason == "refused":
                        self.record({"hook_event_name": "NoteMissed", "id": number, "handed": None, "reason": reason})
                    del self.holds[number]
                    self.record({"hook_event_name": "DeliveryHold", "holds": list(self.holds.items())})
                elif reason == "receipt":
                    self.into.setdefault(f"message-{number}", None)
            if self.holds:
                self.wait_again()
            self.checked_hold = True
        if self.drain_receipts:
            # Read the next batch of events before claiming a row just released by turn/completed.
            self.drain_receipts = False
            return False
        while self.blocked:
            number, reason = self.blocked
            if number and not self.log.waiting(number):
                del self.holds[number]
                self.into.pop(f"message-{number}", None)
                if reason in ACCOUNT.values() and not any(r in ACCOUNT.values() for r in self.holds.values()):
                    # Stop cancels a message. Only a successful check releases the account.
                    self.holds[0] = reason
                    self.record({"hook_event_name": "DeliveryHold", "holds": list(self.holds.items())})
            elif self.try_again():
                self.holds.clear()
                self.record({"hook_event_name": "DeliveryHold", "holds": []})
            else:
                self.log.delay(reason, number)
                return False
            self.log.delay(None)
        if self.compacting:
            self.log.delay("compact")
            return False
        # Not while taking over (Claude must still get the message on failure) or waiting for a finished turn to settle.
        if self.limit is not None or self.later or not self.events.empty():
            return False
        missing = self.into.keys()-self.waiting.keys()-self.unconfirmed
        return not (self.thread and missing) or self.check_receipts(missing)

    def saved_receipts(self, missing):
        """Confirm any saved receipts even if the live echo never reached this desk."""
        try:
            result = self.call("thread/read", threadId=self.thread, includeTurns=True)
        except (Refused, TimeoutError) as exc:
            if reason := ACCOUNT_ERRORS.get(str(exc)):
                self.hold([0], reason)
            return False
        thread = result.get("thread") if isinstance(result, dict) else None
        turns = thread.get("turns") if isinstance(thread, dict) and thread.get("id") == self.thread else None
        # A partial read can confirm a receipt, but cannot prove a message was missed.
        turns = turns if isinstance(turns, list) else []
        complete = bool(turns)
        for turn in turns:
            items = turn.get("items") if isinstance(turn, dict) else None
            if not isinstance(items, list) or not items:
                complete = False
                continue
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                    complete = False
                elif item["type"] == "userMessage":
                    cid = item.get("clientId")
                    if not isinstance(cid, str):
                        complete = False
                    elif cid in missing:
                        self.receipt(item, None)  # Stored and live turn ids can differ.
        return complete

    def check_receipts(self, missing):
        complete = self.saved_receipts(missing)
        if self.blocked or self.later or not self.events.empty():
            return False
        # Only a complete history can establish a miss. A note without proof stays unconfirmed.
        cid = self.note_client()
        if cid in missing:
            missing = missing - {cid}
            if cid in self.into:
                if complete:
                    self.into.pop(cid)
                    self.log.defer_note(self.log.note_claim[0], "failed")
                else:
                    self.unconfirmed.add(cid)
        # An owner message waits a minute the first time. An old conversation may hold rows without an id for ever: then the message goes out with
        # the words that it may have arrived before, instead of holding the whole chat.
        if not complete and missing and not self.refusals:
            waiting = []
            for cid in missing & self.into.keys():
                number = newest_message([{"clientId": cid}])
                if number and self.log.waiting(number):
                    waiting.append(number)
                else:
                    self.into.pop(cid, None)
            if waiting:
                self.hold(sorted(waiting), "receipt")
            return False
        for cid in missing:
            self.into.pop(cid, None)
        return True

    def remind(self):
        """Never start a turn for a reminder."""
        if self.active and self.final is None and not self.halted and not self.stopping:
            with contexts.heartbeat():
                ref = health.reference("codex", self.thread)
                if note := (short := briefs.recall(self.store, self.target, ref)) or briefs.take(self.store, self.target):
                    try:
                        self.call("turn/steer", threadId=self.thread, expectedTurnId=self.active,
                                  clientUserMessageId=f"reminder-{time.time_ns()}", input=[{"type": "text", "text": note}])
                    except Refused:
                        # The turn ended. Leave it for the next scheduled reminder.
                        if short:
                            with self.store.db(True) as db:
                                briefs.shortened(db, self.target, ref)

    def stoppable(self):
        return self.active and self.limit is None  # Not while it takes over: without a sign of work it would be sent away.

    def halt(self):
        self.halting = self.active
        try:
            self.call("turn/interrupt", threadId=self.thread, turnId=self.active)
        except (Refused, TimeoutError):
            self.halted, self.halting = False, None  # That turn has just ended, or did not answer so the owner can tap Stop again.

    def work_item(self, method, item):
        """Only lifecycle metadata from this thread. Keep command lines and helper messages private."""
        kind, ident = item.get("type"), item.get("id")
        if kind == "commandExecution" and hook.valid(ident):
            if method == "item/started" and ident not in self.tasks:
                self.tasks.append(ident)
            elif method == "item/completed" and ident in self.tasks:
                self.tasks.remove(ident)
        if method not in ("item/started", "item/completed"):
            return
        if kind == "subAgentActivity":
            # This is a lifecycle event, not a tool result. An interaction may just be a message.
            thread = item.get("agentThreadId")
            activity = item.get("kind")
            if activity not in ("started", "interrupted", "completed") or not hook.valid(thread):
                return
            states = {thread: {"status": "running" if activity == "started" else activity}}
        elif kind == "collabAgentToolCall" and method == "item/completed":
            states = item.get("agentsStates")
            if not isinstance(states, dict):
                return
        else:
            return
        live = {h["id"]: h for h in self.helpers}
        for thread, state in states.items():
            if not hook.valid(thread) or thread == self.thread or not isinstance(state, dict):
                continue
            key = health.reference("codex", thread)
            if state.get("status") in ("pendingInit", "running"):
                live[key] = hook.helper(key, "codex", "Codex "+key[:6])
            elif state.get("status") in ("interrupted", "completed", "errored", "shutdown", "notFound"):
                live.pop(key, None)
        if list(live.values()) != self.helpers:
            self.help(list(live.values()))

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
            if self.thread and facts.get("threadId") == self.thread:
                self.work_item(method, item)
            if method == "turn/started":
                turn = facts.get("turn")
                if isinstance(turn, dict) and isinstance(turn.get("id"), str):
                    self.active, self.busy, self.turn = turn["id"], True, True
            elif method == "item/started" and item.get("type") == "userMessage":
                cid = item.get("clientId")
                if cid and cid == self.note_client():
                    self.receipt(item, facts.get("turnId"))
            elif method == "item/started":
                if item.get("type") == "contextCompaction":
                    self.compacting = facts.get("turnId") or self.active or True
                self.ready()
            elif method == "item/completed":
                kind = item.get("type")
                if kind == "userMessage":
                    self.receipt(item, facts.get("turnId"))
                elif kind == "agentMessage" and isinstance(text := item.get("text"), str) and text.strip():
                    self.ready()
                    self.commentary = item.get("phase") == "commentary"
                    self.heed(text)
                elif kind == "contextCompaction":
                    if self.compacting:
                        self.compacting = None
                        self.log.delay(None)
                    with contexts.heartbeat(), self.store.db(True) as db:
                        health.compacted(db, self.thread, self.used, provider="codex")
                        briefs.shortened(db, self.target, health.reference("codex", self.thread))
            elif method == "thread/tokenUsage/updated":
                if isinstance(usage := facts.get("tokenUsage"), dict):
                    last = usage.get("last")
                    if isinstance(last, dict) and (used := health.number(last.get("totalTokens"))) is not None:
                        self.used = used
                        amount = health.number(last.get("inputTokens"))
                        self.last_input = amount if amount is not None and amount <= used else None
                    if (window := health.number(usage.get("modelContextWindow"))) is not None:
                        self.applied = window
            elif method == "turn/completed":
                if isinstance(turn := facts.get("turn"), dict):
                    self.completed(turn)
        except (KeyError, TypeError, AttributeError) as exc:
            print("ignored malformed event:", type(exc).__name__, file=sys.stderr, flush=True)

    def note_client(self):
        # A live echo may arrive just after the turn released this note.
        if self.log.note_claim:
            return f"message-{self.log.note_claim[0]}"

    def receipt(self, item, tid):
        cid = item.get("clientId")
        if not isinstance(cid, str) or cid not in self.into or tid and self.into[cid] != tid:
            return
        self.into.pop(cid)
        self.unconfirmed.discard(cid)
        self.refusals = 0
        if cid in self.waiting:
            self.heard.append(self.waiting.pop(cid))
            self.arrive()
        elif cid and cid == self.note_client():
            self.log.receipt(self.log.note_claim[0])
        elif number := newest_message([item]):
            # The turn just ended. Keep the original answer boundary and respect Stop.
            self.log.mark(number, "delivered=CASE WHEN stopped IS NULL THEN handed ELSE delivered END")

    def completed(self, turn):
        tid = turn.get("id")
        if tid:
            if self.compacting in (tid, True):
                self.compacting = None
                self.log.delay(None)
            for item in turn_items(turn):
                if item.get("type") == "userMessage":
                    self.receipt(item, tid)
        text, self.pending = self.pending, None
        why = turn.get("error") if isinstance(turn.get("error"), dict) else {}
        missing = [i for i in self.waiting if tid is not None and self.into.get(i) == tid]
        if turn.get("status") == "failed":
            code = why.get("codexErrorInfo")
            account = ACCOUNT.get(code) if isinstance(code, str) else None
            held = [self.waiting[i] for i in missing if account or self.waiting[i] != self.log.note]
            if held:
                self.hold(held, account or "receipt")
            elif account and tid and tid == self.active:
                # The turn may already have acknowledged all of its inputs.
                self.hold([0], account)
            reason = WRONG.get(code if isinstance(code, str) else "", "Turn failed")
            if self.limit is not None:
                if not self.stopping:
                    self.give_back(reason)
            elif self.final is None:
                note = hook.LIMIT_REACHED if code in ("usageLimitExceeded", "rateLimitExceeded") else (
                    hook.SIGNED_OUT if code == "unauthorized" else hook.INCOMPLETE)
                text = hook.failed(text, note)
        # Completion alone cannot turn a progress note into a reply. Keep failure notices final.
        partial = self.commentary and (self.final is not None or turn.get("status") != "failed")
        self.commentary = False
        if text and self.final is not None and not partial:
            # A return brief answers nobody, even if we die before give_back().
            self.put({"ref": f"shift/{self.row['id']}/brief", "text": text, "final": True, "author": self.AUTHOR})
        elif text:
            self.say(text, not partial)
        elif self.shown and not partial:
            self.put({"ref": self.shown, "final": True})
        if self.final is not None:
            self.final = "" if partial else text or ""
        # A confirmed miss can wait on the note. Missing receipts need a history check first.
        halted = tid is not None and tid == (self.halting or self.active) and self.halted and turn.get("status") == "interrupted"
        for ident in missing:
            if self.waiting[ident] == self.log.note and not halted and turn.get("status") != "failed":
                # A matching live receipt can follow turn/completed. Drain it before retrying.
                self.late_note, self.sent = ident, time.monotonic()
                continue
            number = self.waiting.pop(ident)
            if halted:
                self.into.pop(ident, None)
                self.log.stopped(number)
            else:
                # Keep the turn id until the next send. A late item can still cancel the retry.
                self.log.release({"id": number, "again": True})
                if ident != self.note_client():
                    self.drain_receipts = True
        self.shown = None
        if tid is not None and self.active == tid:
            self.tasks.clear()  # Stop can end the turn before the command completion arrives.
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
            raw = facts.get("questions")
            questions = decisions.questions(raw)
            answers = {}
            for i, item in enumerate(raw if isinstance(raw, list) else []):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                text = "No owner answer. Check existing cards. Decide routine matters yourself within your limits."
                if questions:
                    q = questions[i]
                    options = [o["label"] for o in q["options"]]
                    saved = self.tool("ask_owner", {"question": q["title"], **({"options": options} if options else {})})
                    if saved["success"]:
                        text = "It is in the owner's list now. There is no answer yet. Go on with independent work."
                    elif saved.get("contentItems"):
                        text = "No owner answer. "+saved["contentItems"][0]["text"]
                answers[item["id"]] = {"answers": [text]}
            result = {"answers": answers}
        elif method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            result = {"decision": "decline"}
        elif method == "item/permissions/requestApproval":
            result = {"permissions": {}, "scope": "turn"}
        if result is None:
            self.post(id=ident, error={"code": -32601, "message": "not available under this project's access limits"})
        else:
            self.post(id=ident, result=result)

    def tool(self, name, given):
        done, given = True, given if isinstance(given, dict) else {}
        try:
            tasks = given.get("tasks", [])
            if "tasks" in given:
                # Only the host manages this to-do list. No caller-chosen workspace, file or external link.
                if (self.target != "host"
                        or not isinstance(tasks,list) or len(tasks)>40
                        or not all(isinstance(t,str) and re.fullmatch(r"T[1-9][0-9]{0,17}",t) for t in tasks)
                        or len(tasks)!=len(set(tasks))):
                    raise Problem(400,"Use existing task IDs from this host.")
                if tasks:
                    with self.store.db() as db:
                        found = db.execute("SELECT count(*) FROM todos WHERE space='host' AND id IN ("+",".join("?"*len(tasks))+")",
                                           [int(t[1:]) for t in tasks]).fetchone()[0]
                    if found != len(tasks):
                        raise Problem(400,"Check the task IDs before sending.")
            if name == "ask_owner":
                made = asks.add(self.store, load_config(), "codex/acting", self.target, given.get("question", ""), given.get("options") or (),
                                given.get("recommend"), given.get("why") or "", tasks=tasks, meanwhile=given.get("meanwhile") or "",
                                runs=given.get("runs", []), machine=given.get("machine", ""), complete=given.get("complete"),
                                kind=given.get("kind"))
                text = f"Entered as number {made['id']}. Go on with what does not depend on it."
                if not made.get("kind"):
                    text += " "+asks.HINT.replace("--kind", "kind")
            elif name == "report_to_owner":
                opens = {key: given.get(key) or [] for key in ("links", "pictures")}
                if not all(isinstance(rows, list) and all(isinstance(row, str) for row in rows) for rows in opens.values()):
                    raise Problem(400, reports.NOTHING)
                reports.add(self.store, load_config(), "codex/acting", TARGETS[self.target].parent or self.target, given.get("title", ""),
                            given.get("summary", ""), tasks=tasks, link="task/host/"+tasks[0] if tasks else "", **opens)
                text = "Reported."
            else:
                done, text = False, "There is no such tool."
        except Problem as exc:
            done, text = False, str(exc)
        except (TypeError, ValueError, AttributeError, sqlite3.OperationalError):
            done, text = False, "Not stored. Check the fields and try once more."
        return {"contentItems": [{"type": "inputText", "text": text}], "success": done}

    # ---- going back

    def astray(self):
        """Is a folder gone, or moved, in which two places were closed? Then Codex starts no command any more."""
        gone = set()
        for path in self.shut:
            if not os.path.lexists(path):
                while not os.path.lexists(path.parent):
                    path = path.parent
                if path in gone:
                    return True
                gone.add(path)
        return False

    def order(self):
        """Did the owner order a place open while Codex works? Rights come with the start of its program, so it starts again between two commands,
        in the same conversation. Its helpers would end with it, so they finish first, and a waiting message of the owner goes in before."""
        if self.opened is None or not self.busy or self.limit is not None or self.stopping or self.halted or self.waiting or self.later or self.tasks:
            return False
        new = sorted({*locks.ordered(self.store, self.target, self.row["id"])}-self.opened)
        if not new:
            return False
        if self.helpers:
            self.once(f"wait/{zlib.crc32(repr(new).encode()):x}", WAITS.format(", ".join(locks.label(self.target, lock) for lock in new), len(self.helpers)))
            return False
        if self.pending:
            self.say(self.pending, False)
        self.close()
        self.start()
        return True

    def step(self, wait=1):
        state = self.store.duty()["state"]
        if state == "blocked":
            time.sleep(wait)  # Only an owner switch can relieve this seat.
            return
        if state == "ending":
            return self.finish()
        if self.begun and self.astray():  # Also in the middle of a turn: it goes on after the start.
            raise ConnectionError("a closed folder is gone, the program starts again with a new list")
        if self.limit is not None and self.begun:
            self.ready()
        if self.limit is not None and time.monotonic() > self.limit:
            self.give_back(f"No start within {READY} seconds")
        late = self.late_note
        while self.later:
            self.handle(self.later.pop(0))
        super().step(wait)
        if self.order():
            return
        if self.opened and not (self.busy or self.tasks or self.helpers or self.waiting or self.later or self.limit is not None or self.stopping):
            locks.finish(self.store, self.target, self.row["id"], self.opened)
        if late and late == self.late_note and not self.later and self.events.empty():
            self.late_note = None
            if late in self.waiting:
                # Keep the turn id for claimable() to check saved receipts before a retry.
                self.log.release({"id": self.waiting.pop(late), "again": True})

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

    def relieved(self):
        """Also one that the owner has asked to hand over and that does not even begin with that. It may just be starting."""
        with self.store.db() as db:
            state = shifts.current(db, self.target)["state"]
        return super().relieved() or (LEAVES if state == "ending" and not self.leaving else None)

    def give_way(self):
        if self.store.duty()["state"] == "ending":
            self.give_back()
        raise shifts.Relieved

    def finish(self):
        """The owner selected Claude. Codex prepares a handover if it still can."""
        self.leaving = True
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
                    self.listen(BRIEF, lambda: not self.active or time.monotonic()-self.life.mark > STILL)
                cid = self.note_client()
                if cid in self.into and self.thread and not self.stopping:
                    # The handover skips the next poll. Claude cannot check the old thread.
                    self.saved_receipts({cid})
                    self.catch(reply=False)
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
