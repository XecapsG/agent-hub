"""Per-session Codex settings. A capacity receipt never grants work or duty."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase, translate
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

from hub import machine
from hub.closed import KEY_FILES, node_program
from hub.engines import ASTRA, codex_levels
from hub.targets import BUILT_IN, ROWS, told
from .targets import STUDIOS
from .transport import Refused, connect

TARGETS = {ident: ROWS[ident].get("window", 400000) for ident in ("host", *STUDIOS)}
ROLES = ("manager", "worker", "reviewer")
# From the catalog of the model. Never infer this from usage.
USABLE_PERCENT = 95
PROFILE = "closed-worker"
BUSY = 180  # A closed start can take 90 seconds before the first reply.
# Keys, sign-ins and settings of programs. In the project a closed worker sees none of them, whatever folder they lie in.
KEYS = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*", "auth.json", "token.txt", "credentials", "credentials.json", "secrets",
        "secrets.json", ".netrc", ".npmrc", ".pypirc", ".pgpass", ".git-credentials", "settings.local.json", ".aws", ".claude", ".codex", ".gemini", ".ssh", "login*.txt")
# More names of sign-in files, those that the owner sees in the window of a change. A folder may have such a name for another reason, and
# so may a program: cookies.py is code.
PUBLIC = ("cacert.pem", "ca-bundle.pem", "roots.pem")  # Certificates of the internet itself. A Python program without them reaches no address.
KEY_NAMES = (*(name for name in KEY_FILES if name not in KEYS and name != "cookies.*"), "cookies.txt", "cookies.json", "cookies.sqlite*", "cookies.db*")
# While a command runs, Codex keeps empty folders with these names at the top of every folder it may write, on the disk itself, and then
# takes them away. Whoever lists the project meanwhile finds them, also those of another chat or helper.
STAND_INS = (".git", ".agents", ".codex", ".aws")
LEVELS, PIECE, SEARCHES = 4, 4, 16  # How the search for them is shared out.
# What else a project closes, written by its controller, such as sealed test sets.
LIST = "ops/closed-paths.txt"
SIGNS = set("*?[]{}")  # In a path Codex would read them as a pattern.


class NotStarted(ValueError):
    """Nothing was opened, so the start may be corrected and tried again."""


def settings(project, role, size=None):
    if project not in TARGETS or role not in ROLES:
        raise ValueError("unknown project or role")
    size = size or (TARGETS[project] if role == "manager" else 272000)
    return {"model_context_window": size, "model_auto_compact_token_limit": size * 85 // 100}


def expected(project, role, size=None):
    return settings(project, role, size)["model_context_window"] * USABLE_PERCENT // 100


def resume_params(thread, project, role):
    # Use only after the caller verifies ownership. Never change the selected model.
    return {"threadId": thread, "excludeTurns": True, "config": settings(project, role)}


def verify_turn(client, thread, turn, project, role, timeout=90, size=None):
    """Require a new receipt and completion from the same turn, never a resume replay."""
    deadline = time.monotonic() + timeout
    reported = None
    while time.monotonic() < deadline:
        event = client.next_event(2)
        if not event:
            continue
        p = event.get("params") or {}
        if p.get("threadId") != thread:
            continue
        if event.get("method") == "thread/tokenUsage/updated" and p.get("turnId") == turn:
            window = (p.get("tokenUsage") or {}).get("modelContextWindow")
            if type(window) is not int or window <= 0:
                return {"status": "unverified"}
            if window != expected(project, role, size):
                return {"status": "mismatch", "reported": window}
            reported = window
        if event.get("method") == "turn/completed" and p["turn"]["id"] == turn:
            if p["turn"]["status"] == "completed" and reported:
                return {"status": "window-matches", "reported": reported}
            break
    return {"status": "unverified"}


def start_options(project, *, workspace_only=False):
    """Keep new assistants on the same local policy as their own manager.

    Never apply this through the website, a reconnect or a settings update.
    OS privileges, project authority and approvals remain separate.
    """
    if project not in TARGETS:
        return {}
    return {"sandbox": "danger-full-access" if project in STUDIOS and not workspace_only else "workspace-write",
            "approvalsReviewer": "auto_review",
            "approvalPolicy": "on-request"}


def own_list(root):
    """(names, paths) of the project's own list, or None without one. A line without a slash inside is a name in any folder and may
    hold * and ?. One with a slash is a path from the root, and it has to exist: after a move the old line would close nothing."""
    try:
        lines = (root/LIST).read_text().splitlines()
    except FileNotFoundError:
        return None
    names, paths = [], []
    for line in (line.strip() for line in lines):
        text = line.rstrip("/")
        if not text or text.startswith("#"):
            continue
        if "/" not in text:
            names.append(text)
            continue
        path = root/text.lstrip("/")
        if ".." in path.parts or SIGNS & set(text) or not path.exists():
            raise ValueError(f"{LIST} names a path that does not exist here or holds a pattern: {line}")
        paths.append(path)
    return names, paths


def own_folder(root, folder, names=(), paths=()):
    """The folder of one task: it exists, lies below the project's root and is reached without a link."""
    path = Path(os.path.abspath(folder))
    if path == root or not path.is_relative_to(root) or path.resolve() != path or not path.is_dir():
        raise ValueError("the folder must exist below the project's root, without links")
    if any(fnmatchcase(part.lower(), name.lower()) for part in path.relative_to(root).parts for name in (*KEYS, *names)) or any(path.is_relative_to(p) for p in paths):
        raise ValueError("this folder is closed")
    if SIGNS & set(str(path)):
        raise ValueError("Codex would read signs in this name as a pattern")
    return path


def hollow(path):
    """One of these folders of Codex, or a place where one was. It holds nothing to close, and a rule for it would stop every command as
    soon as the folder is gone: Codex then wants a file and a folder in the same place."""
    if path.name not in STAND_INS:
        return False
    try:
        with os.scandir(path) as entries:
            return next(entries, None) is None
    except FileNotFoundError:
        return True
    except OSError:
        return False  # A file, or a folder that nobody may look into.


def keys(root, folder, more=()):
    """Where keys lie in the project, by name. A look at a big project takes half a minute, so many searches share it: the first levels
    are read here by the same rules, and what lies below them is given out piece by piece."""
    if machine.WINDOWS:
        # Windows find searches text. Walk the plan's tree without entering links or junctions.
        ends = time.monotonic()+300
        pending, closed = [root], []
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if time.monotonic() >= ends:
                        raise ValueError("the search for keys did not finish")
                    path = Path(entry.path)
                    if path == folder or entry.name == "node_modules":
                        continue
                    if any(fnmatchcase(entry.name.lower(), pattern.lower()) for pattern in (*KEYS, *more)):
                        closed.append(path)
                    elif entry.is_dir(follow_symlinks=False) and not machine.led_away(path):
                        pending.append(path)
        return closed
    wanted, files = (re.compile("|".join(translate(name.lower()) for name in names)) for names in ((*KEYS, *more), KEY_NAMES))
    names, single = ([part for name in names for part in ("-o", "-iname", name)][1:] for names in ((*KEYS, *more), KEY_NAMES))
    found, level = [], [str(root)]
    for _ in range(LEVELS):
        below = []
        for place in level:
            try:
                with os.scandir(place) as entries:
                    entries = list(entries)
            except FileNotFoundError:
                continue
            except OSError:
                raise ValueError("the search for keys did not finish") from None
            for entry in entries:
                if entry.path == str(folder) or entry.name == "node_modules":
                    continue
                folder_ = entry.is_dir(follow_symlinks=False)
                if wanted.match(entry.name.lower()) or not folder_ and files.match(entry.name.lower()):
                    found.append(entry.path)
                elif folder_:
                    below.append(entry.path)
        level = below

    failed = threading.Event()

    def search(places):
        if failed.is_set():
            return ()  # The failing search raises below. No need to start more commands.
        try:
            part = subprocess.run(["find", *places, "-mindepth", "1", "(", "-path", str(folder), "-o", "-name", "node_modules", ")", "-prune", "-o", "(", *names, "-o", "!", "-type", "d", "(", *single, ")", ")", "-print0", "-prune"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300, env={**os.environ, "LC_ALL": "C"})
            # A folder that nobody could look into may hold one. A file that went away during the search does not.
            if any(not line.endswith(b": No such file or directory") for line in part.stderr.splitlines()) or part.returncode not in (0, 1):
                raise ValueError("the search for keys did not finish")
            return [os.fsdecode(path) for path in part.stdout.split(b"\0") if path]
        except (OSError, ValueError, subprocess.SubprocessError):
            failed.set()
            raise

    # Keep several batches per worker for uneven trees. Bound each command even on a wide level.
    batches = 4*SEARCHES
    piece = min(32, max(PIECE, (len(level)+batches-1)//batches))
    with ThreadPoolExecutor(SEARCHES) as pool:
        for paths in pool.map(search, (level[at:at+piece] for at in range(0, len(level), piece))):
            found.extend(paths)
    return [path for path in map(Path, found) if path.name.lower() not in PUBLIC and not hollow(path)]


def shut(root, folder, found):
    """The places to close. A link closes what it leads to as well. A name with signs of a pattern closes the folder around it."""
    places = set()
    for path in found:
        for place in {path, path.resolve()}:
            while SIGNS & set(str(place.relative_to(root)) if place.is_relative_to(root) else ""):
                place = place.parent
            if folder.is_relative_to(place):
                raise ValueError(f"the folder of the task lies in a closed place, see {path.relative_to(root)}")
            if place.is_relative_to(root):
                places.add(str(place))
    # Resolve every link first. Even a key under a closed folder can point outside it.
    return sorted(name for name in places if not any(str(parent) in places for parent in Path(name).parents))


def closed_options(project, folder):
    """A start for a worker that reads the project without its keys, writes only into its own folder and sees nothing else of this
    computer. Codex's plain `workspace-write` limits writing and network, never reading. A profile only counts without `sandbox`,
    so give the same options, and no sandbox, again when the session is resumed."""
    root = root_of(project)
    names, paths = own_list(root) or ((), ())
    folder = own_folder(root, folder, names, paths)
    from .stand_in import rooms  # The Hub's lists of closed places name those of every project.
    closed = shut(root, folder, [*keys(root, folder, names), *paths, *(room for room in rooms() if room.exists() and room.is_relative_to(root))])
    home = Path.home()
    programs = [home/".codex/packages", home/".local/lib/node_modules/@openai", home/".local/bin"]
    if (node := shutil.which("node")) and not (node := Path(node).resolve()).is_relative_to("/usr"):
        programs.append(node_program(node))
    rows = {":minimal": "read", **{str(path): "read" for path in (*programs, root) if path.exists()}, str(folder): "write", **dict.fromkeys(closed, "deny")}
    return {"permissions": PROFILE, "approvalPolicy": "never",
            "config": {"default_permissions": PROFILE, "permissions": {PROFILE: {"filesystem": rows, "network": {"enabled": False}}}, **no_tools()}}


def no_tools():
    """Tool servers, plugins and browsers run outside the box, and a web search carries words out of it."""
    from .stand_in import Refused, connectors
    try:
        servers = connectors()
    except Refused as error:
        raise ValueError(str(error)) from error
    return {"web_search": "disabled", "shell_environment_policy": {"inherit": "core"},
            "features": dict.fromkeys(("apps", "plugins", "browser_use", "browser_use_external", "computer_use"), False),
            **({"mcp_servers": {name: {"enabled": False} for name in servers}} if servers else {})}


def check_closed(info, folder):
    """Codex itself has to confirm the limits of a closed worker."""
    box = info.get("sandbox") or {}
    if not info.get("approvalPolicy") or not box.get("type"):
        return "unknown"
    # Older chats may still ask Codex's own reviewer for more; a new one cannot ask for anything.
    asks = info["approvalPolicy"] == "on-request" and info.get("approvalsReviewer") == "auto_review"
    confirmed = ((info.get("activePermissionProfile") or {}).get("id") == PROFILE and (info["approvalPolicy"] == "never" or asks) and box["type"] == "workspaceWrite" and box.get("networkAccess") is False and
                 set(box.get("writableRoots") or ()) == {str(folder)} and box.get("excludeSlashTmp") is True and box.get("excludeTmpdirEnvVar") is True)
    return "matched" if confirmed else "mismatch"


def check_policy(project, info, *, workspace_only=False):
    """Report drift, never apply an override to a running session."""
    policy = info.get("approvalPolicy")
    reviewer = info.get("approvalsReviewer")
    sandbox = info.get("sandbox") or info.get("sandboxPolicy") or {}
    if not policy or not reviewer or not isinstance(sandbox, dict) or not sandbox.get("type"):
        return "unknown"
    mode = start_options(project, workspace_only=workspace_only).get("sandbox")
    expected_mode = {"workspace-write": "workspaceWrite", "danger-full-access": "dangerFullAccess"}.get(mode)
    if policy != "on-request" or reviewer != "auto_review" or sandbox["type"] != expected_mode:
        return "mismatch"
    return "matched"


def root_of(project):
    return Path(__file__).resolve().parents[1] if project == "host" else STUDIOS[project][0]


def own_root(project):
    root = root_of(project)
    if Path.cwd() != root:
        raise NotStarted(f"run this command from {root}")
    return root


def idle_start(meta, root):
    if not isinstance(meta, dict) or not isinstance(meta.get("status"), dict):
        return False
    key = meta.get("id")
    return (isinstance(key, str) and bool(key) and meta.get("turns", []) == [] and meta.get("cwd") == str(root)
            and not meta.get("parentThreadId") and not meta.get("ephemeral") and not meta.get("archived")
            and meta["status"].get("type") == "idle")


def archive_unused(call, key, turn=None):
    """A second tab may already have used the chat. Check only turn ids and states."""
    try:
        page = call("thread/turns/list", {"threadId": key, "itemsView": "notLoaded", "limit": 2, "sortDirection": "desc"})
        rows = page["data"]
        if page.get("nextCursor") or not isinstance(rows, list):
            return
        if (rows or turn) and not (turn and len(rows) == 1 and rows[0]["id"] == turn and
                         rows[0]["status"] in ("completed", "failed", "interrupted")):
            return
        call("thread/archive", {"threadId": key})
    except (OSError, ValueError, KeyError, TypeError):
        pass  # Keep the original failure, including an interruption.


def standby(client, project, role, *, workspace_only=False, folder=None, size=None, options=None, effort=None):
    """Explicit local startup. No assignment, existing session change or pointer switch. options: from closed_options, if the caller has them already.
    effort: of the helper place this start takes. Codex has to confirm it."""
    root = own_root(project)
    if workspace_only and (project not in (*STUDIOS, "host") or role not in ("worker", "reviewer")):
        raise NotStarted("workspace restriction is for workers and reviewers of a project")
    if workspace_only != bool(folder):
        raise NotStarted("a restricted worker needs a folder of its own, and only it has one")
    options = (options or closed_options(project, folder)) if folder else start_options(project)
    level = {"model_reasoning_effort": effort} if effort else {}
    text = ("Stay within the approved task and project. No sudo or administrator access. "
            "Explain privileged steps for the owner to perform personally. "
            "Never retry a pending or denied action, bypass a decision or grant approval for anyone. "
            "Preserve holds, original files, budgets and independent sign-offs. No release is authorized. "
            "Window verification only. Stay in standby. No tools, writes, messages, "
            "dispatch, takeover or production work. Reply only with READY and stop.")
    client.capture, client.patience = True, BUSY if folder else 60
    for left in (3, 2, 1, 0):
        try:
            info = client.call("thread/start", {"cwd": str(root), "model": ASTRA, **options,
                                "config": {**settings(project, role, size), **level, **options.get("config", {})}})
            break
        except Refused as error:
            # Tests that run elsewhere make and delete folders with a `.env` all the time. When one goes in the very moment in which
            # Codex closes it off, Codex refuses the whole start, and no chat was made. The list is different then: make it anew.
            again = closed_options(project, folder) if folder and left else options
            if again == options:
                places = len((options.get("config") or {}).get("permissions", {}).get(PROFILE, {}).get("filesystem", ()))
                raise NotStarted("Codex refused the start"+(f". {places} closed places may be too many, 182 worked and 2258 did not: close whole folders" if places > 500 else "")) from error
            options = again
    client.patience = 60  # Keep the usual limit for naming, sending and later work.
    meta = info["thread"]
    if not idle_start(meta, root):
        raise ValueError("unverified standby")
    key = meta["id"]
    turn, verified = None, False
    try:
        if info.get("model") != ASTRA:
            raise ValueError("unverified standby")
        if (check_closed(info, Path(os.path.abspath(folder))) if folder else check_policy(project, info)) != "matched":
            return {"threadId": key, "status": "unverified",
                    "notice": "The permissions of the new chat were not confirmed. Check its status before starting another."}
        if folder:
            # The page shows a worker by this name, see SEAT and TICKET in hub/crew.py. Without it only "Codex" stands there.
            ticket = re.sub(r"[^A-Za-z0-9_-]", "-", Path(folder).name)[:47]
            ticket = ticket[0].upper()+ticket[1:] if ticket[0].isalpha() else "T"+ticket
            try:
                client.call("thread/name/set", {"threadId": key, "name": f"{BUILT_IN[project].title} · codex:{role} · {ticket}"})
            except (OSError, ValueError):
                pass
        if effort and info.get("reasoningEffort") not in (None, effort):
            return {"threadId": key, "status": "unverified", "effort": info["reasoningEffort"],
                    "notice": f"Codex started this chat with another effort than {effort}. No work was given."}
        turn = client.call("turn/start", {"threadId": key, **({"effort": effort} if effort else {}), "input": [{"type": "text", "text": text}]})["turn"]["id"]
        result = {"threadId": key, **verify_turn(client, key, turn, project, role, timeout=BUSY if folder else 90, size=size)}
        result.update(sandbox=info["sandbox"]["type"], approvalsReviewer=info["approvalsReviewer"],
                      approvalPolicy=info["approvalPolicy"], **({"effort": used} if (used := info.get("reasoningEffort") or effort) else {}), **({"permissions": PROFILE, "folder": str(folder), "resume": options} if folder else {}))
        verified = result["status"] == "window-matches"
        return result
    finally:
        if folder and not verified:
            archive_unused(client.call, key, turn)


def window_store():
    from hub.store import Store
    return Store(Path(__file__).resolve().parents[1]/"data/hub.sqlite3")


def saved(project, role, *, starting=False, staff_job=None, effort=None):
    """The size the owner set for new Codex sessions, or None for the default above. With the effort for a helper that starts."""
    from hub import contexts
    store = window_store()
    if starting and role != "manager":
        from hub.extras import owner_pages
        if pages := owner_pages():
            effort = pages.staffing().check_window(store,project,staff_job,effort=effort)
    return contexts.chosen(store, project, role, "codex"), effort


def main():
    parser = argparse.ArgumentParser(description="The window of one Astra session. By default it only prints the plan and starts nothing.")
    parser.add_argument("project", choices=TARGETS)
    parser.add_argument("role", choices=ROLES)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--flags", action="store_true", help="Print the values for codex -c, one in each line")
    mode.add_argument("--standby", action="store_true", help="Open one standby chat for an approved role. This uses quota.")
    parser.add_argument("--workspace-only", action="store_true",
                        help="A closed worker or reviewer: it reads the project without its keys, writes only into --folder and sees nothing else of this computer.")
    parser.add_argument("--folder", help="The folder of this one task, below the project's root. It must exist. Needed with --workspace-only")
    parser.add_argument("--staff-job", help=argparse.SUPPRESS)
    parser.add_argument("--effort", choices=codex_levels(ASTRA), help="With --standby of a helper")
    args = parser.parse_args()
    if args.workspace_only and (args.flags or args.project not in (*STUDIOS, "host") or args.role == "manager"):
        parser.error("--workspace-only is for workers and reviewers of a project with rules of its own")
    if args.workspace_only != bool(args.folder):
        parser.error("--workspace-only needs --folder, the task's own folder below the project's root, and --folder needs --workspace-only")
    if args.staff_job and (not args.standby or args.role == "manager"):
        parser.error("--staff-job only applies to helper standby starts")
    if args.effort and (not args.standby or args.role == "manager"):
        parser.error("--effort only applies to helper standby starts")
    from hub.store import Problem
    try:
        size, effort = saved(args.project, args.role, starting=args.standby, staff_job=args.staff_job, effort=args.effort)
    except Problem as exc:
        parser.error(str(exc))
    config = settings(args.project, args.role, size)
    if args.flags:
        for key, value in config.items():
            print(f"{key}={value}")
        return 0
    result = {"model": ASTRA, "config": config, "expected": expected(args.project, args.role, size),
              "status": "plan"}
    if args.workspace_only:
        try:
            if args.standby:
                own_root(args.project)  # Before the search, which takes half a minute.
            result["options"] = closed_options(args.project, args.folder)
            listed = own_list(root_of(args.project))
            result["closed"] = {"places": list(result["options"]["config"]["permissions"][PROFILE]["filesystem"].values()).count("deny"),
                                "list": listed and len(listed[0])+len(listed[1])}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            parser.error(str(error))
    if args.standby:
        try:
            with connect(experimental=True) as client:
                result.update(standby(client, args.project, args.role, workspace_only=args.workspace_only, folder=args.folder, size=size, options=result.get("options"), effort=effort))
        except NotStarted as error:
            result.update(status="not-started", notice=f"Nothing was started, no quota was used: {error}")
            if args.staff_job:
                from hub import caller
                from hub.extras import owner_pages
                if pages := owner_pages():
                    store = window_store()
                    store.check_write = lambda db: caller.whose(db, args.project)
                    try:
                        pages.staffing().job(store,args.project,"fail","codex",args.staff_job)
                    except Problem:
                        result["notice"] += " Check the reserved place. Release unconfirmed."
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            result.update(status="unverified", notice="The check did not finish. Look at the existing sessions first and do not start another one.")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in ("plan", "window-matches") else 2


if __name__ == "__main__":
    raise SystemExit(main())
