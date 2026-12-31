"""`bin/hub setup`: from a fresh copy to the first chat. Run it as often as you like: each step looks first and does only what is missing.

It downloads and installs nothing, needs no administrator, and asks before each change, with the text that it would write. What is missing it
names in one line with the official page. Signing in to an AI is done by the provider's own program in this terminal, and nothing here
sees what is typed or printed there. Only the DeepSeek key is typed here, see controller/deepseek.py. No step sends a message to an AI:
a new chat waits for the first word of its owner.

hub/names.py reads the settings once at its import. So this file imports nothing of the Hub that needs them before they are written.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

from hub import config, machine, providers
from hub.command import Parser
from hub.config import ROOT, either
from hub.providers import HIDDEN

SETTINGS = ROOT/"config/hub.json"
UNITS = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")/"systemd/user"
PORT = 8190
LANGUAGES = {"1": ("en", "English"), "2": ("zh", "Simplified Chinese")}
TEMPLATES = ROOT/"config/units"


class Stop(Exception):
    """Nothing more can be done now. The text says what the person can do."""


def say(text=""):
    print(text.replace("bin/hub ", machine.HUB+" "), flush=True)


def shown(text):
    """What is about to be written."""
    say("\n".join("     | "+line for line in text.rstrip("\n").splitlines()))


def head(number, title):
    say(f"\n{number}  "+title)


def ask(question, default="", fits=None):
    """One line. Enter takes the default. `fits` returns the value, or raises ValueError with a sentence."""
    question = question.replace("bin/hub ", machine.HUB+" ")
    while True:
        try:
            given = input(f"   {question}"+(f" [{default}]" if default else "")+": ").strip() or default
        except UnicodeDecodeError:
            say("   "+"These characters cannot be read. Please type it again.")
            continue
        try:
            return fits(given) if fits else given
        except ValueError as exc:
            say("   "+str(exc))


def yes(question, default=True):
    def fits(given):
        if given.lower() in ("y", "yes"):
            return True
        if given.lower() in ("n", "no"):
            return False
        raise ValueError("Choice not recognized or saved. Type y or n.")
    return ask(question+" (y/n)", "y" if default else "n", fits)


def translated(text):
    """A sentence of the server in the language of this terminal. A copy that is English throughout has no such table."""
    return config.english(text) if config.tongue() == "en" else text


# ---- 1. this computer

SYSTEMD = Path("/run/systemd/system")
_MANAGED = None  # (monotonic time, result)


def managed(fresh=False):
    """Whether user services work here."""
    if not machine.SYSTEMD:
        return True
    global _MANAGED
    now = time.monotonic()
    if not fresh and _MANAGED is not None and now - _MANAGED[0] < 60:
        return _MANAGED[1]
    if not SYSTEMD.is_dir():
        ok = False
    else:
        try:
            ok = subprocess.run(["systemctl", "--user", "show-environment"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=3, env=os.environ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
    _MANAGED = (now, ok)
    return ok


def lingers():
    return Path("/var/lib/systemd/linger", getpass.getuser()).exists()


def windows(release, booted, folder):
    """What to look at in WSL, the Linux inside of Windows. `booted`: systemd runs there. Its kernel names Microsoft."""
    if "microsoft" not in release.lower():
        return []
    return [(booted, "systemd in WSL", "how to turn it on: "+"https://learn.microsoft.com/windows/wsl/systemd"),
            (not re.match(r"/mnt/[a-z](/|$)", str(folder)), "the folder is in the Linux part of WSL",
             "it is on a Windows drive, which is slow. Clone it again into your Linux home folder: "
             +"https://learn.microsoft.com/windows/wsl/filesystems")]


def scrub():
    found = [name for name in HIDDEN if name in os.environ]
    for name in found:
        # Also for the programs that are asked or started from here.
        del os.environ[name]
    if found:
        names = ", ".join(found)
        say("   "+f"This terminal sets {names}. The services do not see it, so the checks below leave it out.")


def linux():
    if system := machine.unsupported():
        raise Stop(f"Setup could not start on {system}. Use Linux or WSL 2 on Windows.")


def computer():
    head(1, "This computer")
    linux()
    if machine.administrator():
        raise Stop("Administrator account detected. Setup did not start. Run setup as your usual user." if machine.SYSTEMD else
                   "This terminal was opened as administrator. Setup did not start. Open PowerShell in the usual way and run it again.")
    services = managed()
    rows = [(True, "Python "+sys.version.split()[0], ""),
            (bool(shutil.which("git")), "git", "the AIs keep their steps with it, and updates of the Hub need it: "+"https://git-scm.com/downloads/"+("linux" if machine.SYSTEMD else "win"))]
    if machine.SYSTEMD:
        rows.append((services, "systemd user services",
             "without them you keep the page and the chats running in terminals yourself."))
    else:
        rows.append((ROOT.is_relative_to(Path.home()), "the Hub lies in your own user folder",
                     "other accounts of this computer may be able to read the chats. Better clone it into your user folder."))
    if services and machine.SYSTEMD:
        rows.append((lingers(), "keeps running after you log out", "if you want that, run: "+"loginctl enable-linger"))
    rows += windows(platform.release(), Path("/run/systemd/system").is_dir(), ROOT)
    for ok, name, hint in rows:
        say(("   ✓ " if ok else "   – ")+name+("" if ok else ": no. "+hint))
    scrub()
    return services


# ---- 2. the settings

def given():
    try:
        data = json.loads(SETTINGS.read_text())
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except ValueError:
        pass
    raise Stop("config/hub.json is not valid JSON. It was not changed. Please repair it first.")


def write(path, text, mode=None, *, exclusive=False):
    """The whole new file or nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = path.stat().st_mode & 0o777 if not exclusive and path.exists() else 0o644
    fd, draft = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            out.flush()
            os.chmod(draft, mode)
            os.fsync(out.fileno())
        if exclusive:
            machine.place(draft, path)
            Path(draft).unlink(missing_ok=True)
        else:
            machine.replace(draft, path)
        machine.sync_folder(path.parent)
    except BaseException:
        Path(draft).unlink(missing_ok=True)
        raise


def printed(data):
    return json.dumps(data, ensure_ascii=False, indent=2)+"\n"


def known_language(text):
    if text in LANGUAGES:
        return LANGUAGES[text]
    if re.fullmatch(r"[^\W\d_]{2,}( [^\W\d_]+){0,3}", text):
        # The page speaks two languages, the AIs any.
        return ("zh" if text.lower().endswith("chinese") else "en"), text
    raise ValueError("Language not recognized or saved. Type 1, 2 or the name of a language.")


def a_name(text):
    if text and len(text) <= 80 and text.isprintable():
        return text
    raise ValueError("Invalid name. Nothing saved. Write your name on one line, up to 80 characters.")


def a_folder(text):
    if len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]:
        text = text[1:-1]
    try:
        path = Path(text).expanduser()
    except RuntimeError:
        raise ValueError("Unknown home folder. Nothing saved. Use a full path.") from None
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Invalid folder. Nothing saved. Enter the full path of an existing folder, such as ~/projects.")
    path = path.resolve()
    if path.is_relative_to(ROOT):
        raise ValueError("Hub folder selected. Nothing saved. Choose the folder that holds your projects.")
    if not os.access(path, os.W_OK):
        raise ValueError("Folder is read-only. Nothing saved. Choose a writable folder.")
    return str(path)


def an_address(text):
    local = config.listen(text.rstrip("/"), ["me"])
    if text.startswith("https:") and not machine.SOCKETS:
        raise config.no_port()
    if local and not machine.free(port := int(local.split(":")[1])):
        raise ValueError(f"Port {port} is unavailable. Nothing saved. Choose another port.")
    return text.rstrip("/")


def checked_settings():
    data = given()
    if data.get("address") and (data.get("sign_in") or "device") == "device":
        config.listen(str(data["address"]), data.get("owners") or ["me"])
    return data


def settings():
    head(2, "Settings (config/hub.json)")
    data = checked_settings()
    before = dict(data)
    if data.get("page") in ("en", "zh"):
        config.spoken = data["page"]
    if not data.get("language"):
        say("   "+"1  English\n   2  Simplified Chinese\n   The AIs can write another one: type its name, such as German.")
        page, data["language"] = ask("Language of the page and of the AIs", "2" if config.tongue() == "zh" else "1", known_language)
        data.setdefault("page", page)
        config.spoken = data["page"]
        if data["page"] == "zh" and not {"prompts", "shown"} & set(data):
            say("   "+"The plugin “Chinese and English”: you speak and read Chinese while the AIs work in English. The same text usually takes fewer tokens in English. "
                             "The texts go to DeepSeek or Claude to be translated. DeepSeek does it if you give its key, which the next step asks for, or else Claude, which counts in its quota. You can switch it at any time in Settings on the page.")
            if yes("Switch it on?", False):
                data.update(prompts="en", shown="zh", language="English")
    if not data.get("owners"):
        data["owners"] = [ask("Your name", machine.user(), a_name)]
    if "project_root" not in data:
        home = Path.home()
        usual = next((home/name for name in ("projects", "Projects", "code", "src", "dev", "git") if (home/name).is_dir()), home)
        data["project_root"] = ask("The folder that holds your projects, one folder each", str(usual), a_folder)
    if not data.get("sign_in"):
        data["sign_in"] = "device"
    if not data.get("address"):
        port = next((port for port in range(PORT, PORT+50) if machine.free(port)), PORT)
        say("   "+("The page opens on this computer only. For other computers see docs/security.md, or type its https address now." if machine.SOCKETS else
                   "The page opens on this computer only."))
        data["address"] = ask("Address of the page", f"http://127.0.0.1:{port}", an_address)
    elif data["sign_in"] == "device" and data["address"].startswith("https:") and not machine.SOCKETS:
        raise Stop(str(config.no_port()))  # Somebody has written it by hand. The page would end again and again.
    if data == before:
        say("   ✓ "+"complete, nothing changed")
        return
    say("   "+"This goes into config/hub.json:")
    shown(printed({key: value for key, value in data.items() if before.get(key) != value}))
    if not yes("Write it?"):
        raise Stop("Settings missing. Nothing was written. Run bin/hub setup again.")
    write(SETTINGS, printed(data))
    say("   ✓ "+"wrote config/hub.json")


# ---- 3. the AIs

def role(row):
    controller = "can be a controller"
    return {providers.CONTROLLER: controller, providers.STAND_IN: controller,
            providers.HELPER: "helper only"}[row.role]


def words(stand):
    return {"missing": "not installed", "out": "not signed in", "ready": "ready",
            "unknown": "cannot tell whether it is signed in"}[stand]


def stands(row):
    """(how it stands, program) of one provider, asked in the way of the page."""
    from . import accounts
    program = providers.find(row)
    if not program and row.id != "deepseek":
        return accounts.MISSING, None
    return accounts.phase(accounts.probe(row.id, program)), program


def service_path():
    """The PATH that the user services run with, from config/units/seat@.service."""
    match = re.search(r'(?m)^Environment="PATH=([^"]+)"$', (TEMPLATES/"seat@.service").read_text())
    return match[1].replace("%h", str(Path.home()))


def service_issue(row, stand, program, services):
    """Why a program that works here will not work in the user services, or nothing."""
    if not machine.SYSTEMD or not services or not program or row.id == "deepseek":
        return ""
    if program.parent not in providers.folders(row):
        return "Service cannot find the program. Not connected. Please link it into ~/.local/bin."
    if row.status and stand != "unknown":
        from . import accounts
        if accounts.phase(accounts.probe(row.id, program, path=service_path())) != stand:
            return "Service could not run the program. Not connected. If it needs node, link node into ~/.local/bin."
    return ""


def tell(row, stand):
    say(f"   {'✓' if stand == 'ready' else '–'} {row.called} · {role(row)} · {words(stand)}")


def sign_in(row, program):
    """The provider's own program with this terminal. Nothing of what it shows or reads passes through here."""
    from . import accounts
    line = accounts.command(row, program)
    if not yes(f"Sign in to {row.called} now? This runs {line}", row.role == providers.CONTROLLER):
        say("     "+"You can run it later: "+line)
        if machine.SYSTEMD and program.parent == Path.home()/".local/bin" and shutil.which(program.name) != str(program):
            full = line.replace(program.name+" ", "~/.local/bin/"+program.name+" ", 1)
            say("     "+"To use the copy checked here, run: "+full)
        return
    say()
    try:
        subprocess.run([str(program), *row.login.split()], env={**os.environ, **accounts.FILE_SIGN_IN})
    except KeyboardInterrupt:
        pass
    except OSError:
        say("   "+"Sign-in did not start. Account unchanged. Check the installation.")
    say()


def deepseek_key(*, translate=False):
    from . import deepseek
    destination = deepseek.translation_path() if translate else deepseek.KEY
    if translate:
        say("This key is for translation only. Other DeepSeek settings stay unchanged.")
    say("     "+f"Make a key at https://platform.deepseek.com/. It is not shown while you type. DeepSeek is asked once for the balance, which is free. Then the key is kept in {destination}, which only you can read.")
    for _ in range(3):
        key = getpass.getpass("     "+"Key (Enter skips): ").strip()
        if not key:
            return
        if not deepseek.SHAPE.fullmatch(key):
            say("     "+"Invalid key format. Nothing saved. Check the key.")
            continue
        try:
            amount, currency, *others = deepseek.ask(key)
        except deepseek.Refused:
            say("     "+"DeepSeek did not accept this key. It was not kept. Check the key.")
            continue
        except (OSError, ValueError):
            if translate:
                say("DeepSeek did not answer. Nothing saved. Retry bin/hub setup translate later.")
            else:
                say("     "+"DeepSeek did not answer, so the key was not kept. Run bin/hub setup deepseek later.")
            return
        if translate:
            deepseek.put(destination, key)
            say("Saved the key for translation. Shared settings unchanged.")
            return True
        deepseek.keep(key)
        deepseek.note(amount, currency, *others)
        say("   ✓ "+f"kept, balance {amount:.2f} {currency}")
        return


def connect(row, services=False, asked=False):
    """One provider as far as it goes now. Returns how it stands."""
    stand, program = stands(row)
    note = service_issue(row, stand, program, services)
    if note and program.parent in providers.folders(row):
        say(f"   – {row.called} · {role(row)} · "+"not in the PATH of the services")
        say("     "+note)
        return "outside"
    tell(row, stand)
    if row.id == "deepseek":
        from . import deepseek
        if (asked or stand != "ready" and (stand == "out" or not deepseek.kept())) and yes("Enter a DeepSeek key now?", asked):
            deepseek_key()
            stand, _ = stands(row)
    elif stand == "missing":
        say("     "+"Official page to install it: "+row.install)
    elif stand == "out":
        sign_in(row, program)
        stand, program = stands(row)
        note = service_issue(row, stand, program, services)
        if note and program.parent in providers.folders(row):
            say(f"   – {row.called} · {role(row)} · "+"not in the PATH of the services")
            say("     "+note)
            return "outside"
        tell(row, stand)
    elif stand == "unknown":
        from . import accounts
        say("     "+"To sign in, run: "+accounts.command(row, program))
    if machine.SYSTEMD and services and program and program.parent not in providers.folders(row):
        say("     "+"Service cannot find the program. Not connected. Please link it into ~/.local/bin.")
        if stand in ("ready", "unknown"):
            return "outside"
    return stand


def connections(only=None, services=False):
    head(3, "Your AI accounts")
    say("   "+"You sign in with each provider's own program. The Hub sees no password and no code. Each has its own terms and costs. Signing in to the page of the Hub is something else.")
    scrub()
    if services is None:
        services = managed()
    rows = [only] if only else sorted(providers.PROVIDERS, key=lambda row: row.role != providers.CONTROLLER)
    return {row.id: connect(row, services, bool(only)) for row in rows}


# ---- 4. the first project

def opened():
    from hub.store import Store
    from hub.targets import TARGETS
    cfg = config.load_config(ROOT)
    store = Store(ROOT/"data/hub.sqlite3")
    TARGETS.attach(store, Path(cfg["project_root"]))
    return store, cfg


def begun(store):
    with store.db() as db:
        return [dict(row) for row in db.execute("SELECT id,title,folder,state,model,effort FROM projects WHERE state!='closed' ORDER BY at")]


def controllers():
    from hub.targets import TARGETS
    return [t for t in TARGETS.values() if t.kind == "controller" and t.id != "host"]


def new_project(store, cfg):
    """Ask for one project and file it, as the form on the page does."""
    from hub import collaboration, engines
    from hub.store import Problem
    from . import workspaces
    there, (model, effort) = workspaces.folders(store, cfg), engines.DEFAULT
    if there:
        say("   "+"Folders that are there: "+", ".join(there[:12])+(" …" if len(there) > 12 else ""))
    while True:
        folder = ask("Folder of your first project (one that is there, or a new name)", "" if there else "first-project")
        if not folder:
            say("   "+"Type one of the names above, or a new name.")
            continue
        if folder not in there:
            try:
                workspaces.check_new_folder(folder)
            except Problem as exc:
                say("   "+translated(str(exc)))
                continue
        while True:
            title = ask("Its name on the page", re.sub(r"[\W_]+", " ", folder).strip().title()[:16].strip())
            try:
                workspaces.check_title(title)
                break
            except Problem as exc:
                say("   "+translated(str(exc)))
        purpose = ask("What is it for? One sentence (Enter: you say so in the first message)")
        base = workspaces.at(cfg, folder)
        say("   "+f"This {'uses' if folder in there else 'creates'} the folder {base} and puts {collaboration.BOARD} and a guide to it inside. Files that are there stay as they are. "
                         f"It uses {engines.MODELS[model]} · {effort}, which you can change in the settings of the chat.")
        if not yes("Do this?"):
            if yes("Choose another folder? Otherwise this step is skipped."):
                continue
            return
        try:
            workspaces.submit(store, cfg, "cli/setup", {
                "title": title, "folder": folder, "fresh": folder not in there, "model": model, "effort": effort,
                "purpose": purpose or "I will say so in my first message."}, asked=True)
        except Problem as exc:
            say("   "+translated(str(exc)))
            continue
        data = given()
        if folder not in data.get("ledger", {}):
            # Its name in the usage numbers.
            write(SETTINGS, printed({**data, "ledger": {**data.get("ledger", {}), folder: title}}))
        return


def furnished(target):
    """A workspace that was written into the settings by hand gets its folder and its task board. False: it cannot start."""
    from hub import collaboration
    from hub.extras import extra
    from . import workspaces
    board, fresh = target.folder/extra(target.id).board, not target.folder.is_dir()
    if not fresh and (board.exists() or board != target.folder/collaboration.BOARD):
        say(f"   ✓ {target.title} · {target.folder}")
        return True
    say("   – "+(f"The folder of {target.title} is missing: {target.folder}" if fresh else
                 f"{target.title} has no task board yet."))
    if not yes(f"Create {'it, with' if fresh else ''} {collaboration.BOARD} and a guide to it?"):
        return not fresh
    target.folder.mkdir(parents=True, exist_ok=True)
    workspaces.lay(target.folder, target.title)
    return True


# ---- 5. services

def quoted(text):
    return str(text).replace("%", "%%")


def entry():
    """The file that starts everything after the sign-in to Windows, in the place of the services below. Returns the name of the page's service."""
    from . import services
    path, text = services.entry()
    if not path.exists():
        say("   "+"The page and the chats run in the background. To start them after your sign-in to Windows, this file is needed:")
        say("   "+str(path))
        shown(text)
        if not yes("Write it?"):
            return None
        write(path, text)
        say("   ✓ "+"written")
    elif path.read_text() != text:
        raise Stop(f"{path} belongs to a Hub in another folder. It was not touched. To use both, give this one another `slug` in config/hub.json.")
    return services.PAGE+".service"


def candidate(slug):
    from ops import second_copy as copy
    if not (ROOT/".git").is_dir() or not shutil.which("ionice"):
        return None
    size = None
    for line in Path("/proc/self/mountinfo").read_text(errors="replace").splitlines():
        mount = Path(line.split()[4])
        if not re.fullmatch(r"/[\w./-]+", str(mount)) or mount.is_relative_to(ROOT):
            continue
        try:
            disk = mount/(slug+"-copy")
            if not (line.split(" - ")[1].startswith(("ext4 ", "xfs ", "ext3 "))
                    and os.access(mount, os.W_OK) and copy.private_parent(mount) and not os.path.lexists(disk)
                    and copy.mounted(ROOT, mount)):
                continue
            if size is None:
                size = sum(p.stat().st_size for name in (*copy.SOURCES, ".git/objects", "data/hub.sqlite3")
                           if (ROOT/name).exists() for p in
                           (copy.walk(ROOT/name) if (ROOT/name).is_dir() else [ROOT/name]))
            copy.room(mount, size)
            return disk
        except (OSError, copy.Stop):
            continue


def copy_text(text, **values):
    # Keep both languages in the public terminal too.
    if config.tongue() == "zh":
        text = json.loads(Path(__file__).with_name("copy.zh.json").read_text())[text]
    return text.format(**values)


def copy_setup():
    from hub.names import SLUG
    from ops import second_copy as copy
    from . import workspaces
    data = given()
    if "copy_folder" not in data and copy.configured(ROOT, data):
        return  # Private units are managed separately.
    offered = "copy_folder" not in data
    if offered:
        disk = candidate(SLUG)
        if not disk:
            return
        if not yes(copy_text("Copy records, files and keys daily to {disk} without encryption? Use only a trusted private disk. See README.", disk=disk), False):
            write(SETTINGS, printed(given() | {"copy_folder": False}))
            return
        data["copy_folder"] = str(disk)
    if not data["copy_folder"]:
        return
    if not all(isinstance(p, str) and re.fullmatch(r"/[\w./-]+", p) for p in (str(ROOT), data["copy_folder"])):
        raise Stop(copy_text("Invalid backup path. Nothing written. Use full paths without spaces or special characters."))
    disk = Path(data["copy_folder"])
    timer = SLUG+"-copy.timer"
    files = {}
    for kind in ("copy.service", "copy.timer"):
        path = UNITS/(SLUG+"-"+kind)
        text = (TEMPLATES/kind).read_text().replace("@ROOT@", str(ROOT)).replace("@DISK@", str(disk))
        if not os.path.lexists(path):
            files[path] = text
        elif path.is_symlink() or path.read_text() != text:
            raise Stop(copy_text("Service file conflict. Original kept. Check the backup service settings."))
    try:
        if (not disk.exists() and disk.resolve() == disk and not disk.is_relative_to(ROOT)
                and copy.mounted(ROOT, disk.parent) and copy.private_parent(disk.parent)):
            disk.mkdir(mode=0o700)
        copy.destination(ROOT, disk, copy.mounted)
    except (OSError, copy.Stop):
        say(copy_text("Skipped the copy. Check the second disk mount, space, permissions (700), hard links and folder sync. See README."))
        return
    if offered:
        write(SETTINGS, printed(given() | {"copy_folder": str(disk)}))
    for path, text in files.items():
        write(path, text, exclusive=True)
    if workspaces.systemctl("daemon-reload") or workspaces.systemctl("enable", "--now", timer):
        raise Stop(copy_text("Daily timer failed to start. Backup not scheduled. Check timer status."))
    say(copy_text("Daily copy in ")+str(disk))


def copy_check(data):
    if not machine.SYSTEMD or not (ROOT/"ops/second_copy.py").is_file():
        return
    from ops.second_copy import configured
    if disk := configured(ROOT, data):
        from hub.health import copy_status
        status = copy_status(ROOT/"data/second-copy.json", time.time()) or {}
        good = status.get("good", 0)
        age = int(time.time()-good)//3600
        note = copy_text("last good copy {age} h ago", age=age) if good and age >= 0 else copy_text("no good copy yet")
        if status.get("error") or not isinstance(disk, str) or not Path(disk).is_dir():
            note += copy_text(". Check the disk and service. See README.")
        say(f"   {disk} · {note}")


def units():
    """The two user services from config/units. One that is there stays as it is. Returns the name of the page's, or None after a no."""
    if not machine.SYSTEMD:
        return entry()
    from hub.names import SEAT, SLUG
    from . import workspaces
    page, new = SLUG+"-hub.service", {}
    for template, name in (("hub.service", page), ("seat@.service", SEAT+"@.service")):
        path = UNITS/name
        # What stands above the first section is for somebody who copies it by hand.
        text = (TEMPLATES/template).read_text()
        text = text[text.index("[Unit]"):].replace("%h/agent-hub", quoted(ROOT)).replace("%h", quoted(Path.home()))
        if not path.exists():
            new[path] = text
        elif f"WorkingDirectory={quoted(ROOT)}\n" not in path.read_text().replace("%h", quoted(Path.home())):
            raise Stop("This service belongs to a Hub in another folder. It was not touched. Set another `slug` in config/hub.json.")
    if new:
        say("   "+"The page and the chats run in the background. That needs these service files:")
        for path, text in new.items():
            say("   "+str(path))
            shown(text)
        if not yes("Write them?"):
            return None
        for path, text in new.items():
            write(path, text, exclusive=True)
        if workspaces.systemctl("daemon-reload"):
            raise Stop("Service files written, but reload failed. Run systemctl --user daemon-reload. If it succeeds, run bin/hub setup again.")
        say("   ✓ "+"written")
    return page


def rules(store, chats, unfinished):
    """What somebody should know before an AI of theirs begins to work by itself."""
    from hub import engines
    from hub.targets import TARGETS
    say("   "+"The chat of the Hub itself sets up the projects that you ask for on the page later. Before your first message they only wait. From then on they use the quota of your Claude account:")
    for title, (model, effort) in [*((TARGETS[ident].title, engines.chosen(store, ident)) for ident in chats), *((row["title"], (row["model"], row["effort"])) for row in unfinished)]:
        say(f"     {title} · {engines.MODELS[model]} · {effort}")
    say("   "+"They run in the permission mode `auto` of Claude Code: they change files and run commands by themselves, Claude Code checks each step, and nobody asks you or approves for you. "
                     "What the check refuses is not done. "+
        ("Administrator commands (sudo, su, pkexec, doas) are refused outright." if machine.SYSTEMD else
         "Commands that ask for administrator rights (runas, sudo, Start-Process -Verb RunAs) are refused outright."))


def endpoint(page, address):
    """Where the page unit listens: its --tcp option if edited in, else the configured address."""
    if not machine.SYSTEMD:
        return address
    lines = []
    for path in [UNITS/page, *(sorted((UNITS/(page+".d")).glob("*.conf")) if (UNITS/(page+".d")).is_dir() else ())]:
        try:
            lines += re.findall(r"(?m)^ExecStart=(.+)$", path.read_text())
        except OSError:
            pass
    tcp = re.search(r"--tcp(?:=|\s+)['\"]?(127\.0\.0\.1:([0-9]+))['\"]?(?=\s|$)", lines[-1]) if lines else None
    return f"http://{tcp[1]}" if tcp and 0 < int(tcp[2]) <= 65535 else address


def answers(address):
    """Whether the page is there, on its local port or its UNIX socket."""
    local = re.fullmatch(r"http://127\.0\.0\.1:([0-9]+)", address)
    if local:
        with socket.socket() as probe:
            probe.settimeout(1)
            return probe.connect_ex(("127.0.0.1", int(local[1]))) == 0
    if not machine.SOCKETS:
        return False
    from hub.names import RUN
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1)
        try:
            return probe.connect_ex(str(RUN/"hub.sock")) == 0
        except OSError:
            return False


def by_hand(store, cfg, chats, unfinished):
    from . import workspaces
    for row in unfinished:
        workspaces.furnish(store, cfg, row["id"])
    for ident in chats:
        workspaces.waits(ident)
    if chats or unfinished:
        rules(store, chats, unfinished)
    say("   "+"Open a terminal for each of these and keep it open:")
    if machine.WINDOWS:
        from . import seat
        if not answers(cfg["address"]):
            say("     "+machine.there(ROOT, Path.home(), machine.HUB+" serve"))
        for ident in chats+[row["id"] for row in unfinished]:
            say("     "+seat.manual(ident))
        return
    here = shlex.quote(str(ROOT))
    if not answers(cfg["address"]):
        say(f"     cd {here} && bin/hub serve")
    for ident in chats+[row["id"] for row in unfinished]:
        say(f"     cd {here} && /usr/bin/python3 -B -m controller.desk {ident}")


def begin(store, cfg, services, ready, outside=False):
    """Return whether to offer sign-in after starting or showing manual steps."""
    from hub.store import Problem
    from hub.names import reason
    from hub.targets import BUILT_IN, TARGETS
    from . import seat, workspaces
    head(4, "Your first project")
    if not ready:
        say("   – "+("Skipped for now: link Claude into ~/.local/bin so the services find it, then run bin/hub setup again." if outside else
                     "Skipped for now. This setup flow requires Claude. Install it and sign in, then run bin/hub setup again."))
    elif not controllers() and not begun(store):
        new_project(store, cfg)
    rows, chats, unfinished = begun(store), [], []
    if ready:
        try:
            for t in controllers():
                if t.id not in BUILT_IN:
                    say(f"   ✓ {t.title} · {t.folder}")
                if t.id not in BUILT_IN or furnished(t):
                    chats.append(t.id)
        except Problem as exc:
            raise Stop(translated(str(exc))) from None
        unfinished = [row for row in rows if row["state"] != "open"]
        chats = [ident for ident in ["host", *chats] if ident not in {row["id"] for row in unfinished} and not seat.alive(ident)]

    head(5, "Start")
    if not services:
        if chats or unfinished or not answers(cfg["address"]):
            try:
                by_hand(store, cfg, chats, unfinished)
            except Problem as exc:
                raise Stop(translated(str(exc))) from None
        else:
            say("   ✓ "+"everything is running")
        return True
    page = units()
    if not page:
        say("   – "+"Not written, so nothing was started.")
        return False
    if machine.SYSTEMD and (ROOT/"ops/second_copy.py").is_file():
        copy_setup()
    down = workspaces.systemctl("is-active", "--quiet", page) != 0
    enable_page = down or workspaces.systemctl("is-enabled", "--quiet", page) != 0
    names = ([page] if enable_page else [])+[workspaces.unit(ident) for ident in [*chats, *(row["id"] for row in unfinished)]]
    if not names:
        say("   ✓ "+"everything is running")
        return True
    if ready:
        rules(store, chats, unfinished)
    say("   "+("Start now and when you sign in (at boot if lingering is on): " if machine.SYSTEMD else
               "Start now and when you sign in to Windows: ")+", ".join(names))
    if not yes("Start?"):
        say("   – "+"Not started. Run bin/hub setup again when you want to.")
        return not down
    if down:
        where = endpoint(page, cfg["address"])
        local = re.fullmatch(r"http://127\.0\.0\.1:([0-9]+)", where)
        if local and not machine.free(int(local[1])):
            if where != cfg["address"]:
                raise Stop(f"Port {local[1]} is unavailable. Page not started. Check --tcp and the proxy settings.")
            raise Stop(f"Port {local[1]} is unavailable. Page not started. Choose another port in config/hub.json.")
        workspaces.systemctl("reset-failed", page)
    if enable_page:
        why = f"journalctl --user -u {page} -n 20" if machine.SYSTEMD else reason(page)
        if workspaces.systemctl("enable", "--now", page):
            raise Stop(f"{page} did not start. Settings kept. Check logs with "+why)
    if down:
        limit = time.monotonic()+20
        while not answers(where):
            if time.monotonic() > limit:
                raise Stop(f"{page} started but did not answer. Settings kept. Check logs with "+why)
            time.sleep(.3)
        say("   ✓ "+"the page is running")
    try:
        for ident in chats:
            workspaces.quietly(ident, lambda text: None, workspaces.systemctl)
            say("   ✓ "+f"the chat of {TARGETS[ident].title} is waiting for you")
        for row in unfinished:
            workspaces.open_project(store, cfg, row["id"], say=lambda text: None, quiet=True)
            say("   ✓ "+f"the chat of {row['title']} is waiting for you")
    except Problem as exc:
        raise Stop(translated(str(exc))) from None
    return True


def entrance(store, cfg):
    """The way into the page, for somebody who has not come in yet."""
    say()
    if cfg["sign_in"] != "device":
        say("Open "+cfg.get("address", ""))
        return
    from hub import devices
    from . import door
    devices.prepare(store)
    here = len(devices.listing(store))
    if here:
        say(f"The page is at {cfg['address']}. Devices signed in: {here}. Another one: bin/hub login")
        return
    door.command(store, cfg, argparse.Namespace(remove=None, list=False))
    port = re.fullmatch(r"http://127\.0\.0\.1:([0-9]+)", cfg["address"])
    if port and os.environ.get("SSH_CONNECTION"):
        say("You came by SSH. First run this on your own computer: "+
            f"ssh -L {port[1]}:127.0.0.1:{port[1]} {getpass.getuser()}@{socket.gethostname()}")


def check():
    """What is there and what is missing. Asks nothing and changes nothing."""
    data = checked_settings()
    if data.get("page") in ("en", "zh"):
        config.spoken = data["page"]
    services = computer()
    copy_check(data)
    missing = [name for name in ("language", "owners", "sign_in", "address") if not data.get(name)]
    head(2, "Settings (config/hub.json)")
    say("   "+("– "+"missing: "+", ".join(missing) if missing else "✓ "+"complete"))
    head(3, "Your AI accounts")
    for row in providers.PROVIDERS:
        stand, program = stands(row)
        note = service_issue(row, stand, program, services)
        if note and stand == "ready":
            say(f"   – {row.called} · {role(row)} · "+"not in the PATH of the services")
        else:
            tell(row, stand)
        if note:
            say("     "+note)


def main(argv=None):
    parser = Parser(prog="hub setup", description="Set up the Hub step by step. Run it again at any time: it does only what is missing.")
    parser.add_argument("provider", nargs="?", choices=[row.id for row in providers.PROVIDERS]+["gemini", "translate"], help="Connect only this AI")
    parser.add_argument("--check", action="store_true", help="Check settings and ask installed AI programs for account status. "
                        "Starts no services. Check the Claude line before your first chat even if this command succeeds.")
    args = parser.parse_args(argv)
    try:
        linux()
        if args.check:
            check()
            return 0
        if not sys.stdin.isatty():
            raise Stop("Setup needs a terminal. Nothing started. Run bin/hub setup in one. To see only what is missing: bin/hub setup --check")
        if args.provider:
            if given().get("page") in ("en", "zh"):
                config.spoken = given()["page"]
            if args.provider == "translate":
                return 0 if deepseek_key(translate=True) else 1
            connections(providers.BY_ID.get(args.provider) or providers.BY_MAKER[args.provider], services=None)
            return 0
        services = computer()
        settings()
        found = connections(services=services)
        lead = [found[row.id] for row in providers.PROVIDERS if row.role == providers.CONTROLLER]
        ready = any(stand in ("ready", "unknown") for stand in lead)
        store, cfg = opened()
        if begin(store, cfg, services, ready, outside=not ready and "outside" in lead):
            entrance(store, cfg)
        return 0
    except (KeyboardInterrupt, EOFError):
        say("\n"+"Stopped. What is done stays. Run bin/hub setup again to go on.")
        return 130
    except subprocess.TimeoutExpired:
        say("Service timed out. Start unconfirmed. Check systemctl --user status.")
        return 1
    except (Stop, ValueError) as exc:
        message = str(exc)
        if len(message) >= 140 or not message.isprintable():
            message = "Setup incomplete. Progress unconfirmed. Run bin/hub setup --check."
        say("\n"+message)
        return 1
    except (OSError, sqlite3.Error):
        say("\n"+"Setup could not read or write files. Saving is unconfirmed. Check folder permissions.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
