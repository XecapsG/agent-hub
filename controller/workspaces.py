"""A new project gets its own workspace: a tab, a board and an Opus controller.

The page only files a request here and tells the host controller about it in its chat. The host controller then runs
`bin/hub project open <id>`, which does the work in small steps that are safe to repeat, and `close` to undo it. The
Hub's web process never calls open or close: it creates no folder and starts no service.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
import uuid

from hub import collaboration, engines, machine, names, shifts, system
from hub.store import Problem, require, string
from hub.targets import BUILT_IN, COLOURS, HOST_LEDGER, HUB, IDENT, RESERVED, TARGETS, folder_name, title_name
from hub.usage import NAMES
from . import desk, seat

BRIEFS = Path(__file__).resolve().parent/"briefs"
NEW_FOLDER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,23}")
WINDOWS = re.compile(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", re.I)  # Windows cannot have such a folder. Refused everywhere, because a project may move there.
# Folders that already belong to one of the built-in workspaces, whatever they are called.
THEIRS = (HOST_LEDGER, *(NAMES[t.folder.name] for t in BUILT_IN.values() if t.kind == "controller" and t.id != "host"))
FAILED = "This turn did not finish."
AGAIN = """The owner's workspace for this project was opened again on {date} and this session goes on from where it stopped.
Read `{board}` for the current state. What the owner wants from the project, in the words of the latest request:

{words}

Tell the owner in one short sentence in {language} that you are back, then wait.
"""


def folders(store, cfg):
    """The project folders the Hub already lists, without those that have a workspace."""
    with store.db() as db:
        busy = {r["folder"] for r in db.execute("SELECT folder FROM projects WHERE state IN ('submitted','opening','open')")}
    return [p["name"] for p in system.discover(cfg) if not p["hidden"] and p["name"] not in busy and allowed(p["name"])]


def allowed(name):
    return not refused(name)


def refused(name):
    """Why a folder cannot become a project, or nothing."""
    if NAMES.get(name) in THEIRS or name in {t.folder.name for t in BUILT_IN.values() if t.kind == "controller"}:
        return "This folder already has a workspace. Please take another name."
    if not folder_name(name) or system.sensitive(name) or "backup" in name.lower():
        return "This name is kept for backups and private folders. Please choose another."
    return ""


def at(cfg, folder):
    """A project folder as the owner reads it. `home` is missing only in made-up settings, where the projects lie in it."""
    path, home = Path(cfg["project_root"])/folder, Path(cfg.get("home") or cfg["project_root"])
    return "~/"+path.relative_to(home).as_posix() if path.is_relative_to(home) else str(path)


def progress(store):
    """Requests and open projects for the page. The owner's own words and the folder stay out of it."""
    with store.db() as db:
        rows = db.execute("SELECT id,title,state,note,changed AS at FROM projects WHERE state!='closed' ORDER BY changed DESC").fetchall()
    return [dict(row) for row in rows]


def form(store, cfg):
    model, effort = engines.DEFAULT
    return {"folders": folders(store, cfg), "models": engines.MODELS, "efforts": engines.EFFORTS,
            "model": model, "effort": effort, "items": progress(store)}


def ident_for(folder, taken):
    base = re.sub(r"[^a-z0-9]+", "-", folder.lower()).strip("-")[:24].strip("-") or "project"
    for number in range(1, 100):
        tail = "" if number == 1 else f"-{number}"
        ident = base[:24-len(tail)].strip("-")+tail
        if ident not in taken and ident not in RESERVED:
            return ident
    raise Problem(409, "Please try another folder name.")


def check_new_folder(folder):
    if device := WINDOWS.fullmatch(folder):
        raise Problem(400, f"Windows keeps the name “{device[1]}” for itself, so no folder can have it. Please add a word, such as {device[1]}-project.")
    require(not folder.endswith("."), "The name of a folder cannot end in a dot. Please leave out the last dot.")
    require(NEW_FOLDER.fullmatch(folder), "A new folder starts with a letter and has only letters, digits, - and _, at most 24.")
    require(allowed(folder), refused(folder))


def check_title(title):
    require(title_name(title), "Write the name in one line, at most 16 characters, without quotation marks or symbols like < > &.")
    require(title.casefold() not in {t.title.casefold() for t in TARGETS.values()}, "There is already a workspace with this name. Please choose another.")


def submit(store, cfg, actor, body, asked=None):
    """Keep the owner's request and put one message about it into the host controller's queue. `asked`: they asked
    for it in the chat already, so no message is written in their name."""
    require(set(body)-{"said"} == {"title", "folder", "fresh", "purpose", "model", "effort"} and type(body["fresh"]) is bool)
    said = string(body.get("said", ""), 4000)  # The purpose before the page put it into English.
    title, purpose = string(body["title"], 200, True).strip(), string(body["purpose"], 4000, True).replace("\r\n", "\n").strip()
    folder, fresh = string(body["folder"], 200, True), body["fresh"]
    check_title(title)
    require(all(c.isprintable() or c in "\n\t" for c in purpose), "The description contains characters that cannot be saved.")
    require(isinstance(body["model"], str) and body["model"] in engines.MODELS and body["effort"] in engines.EFFORTS,
            "Please choose the model and reasoning effort again.")
    if fresh:
        check_new_folder(folder)
    now = time.time()
    with store.db(True) as db:
        # The form says that only Claude reads the purpose. A request from the chat was read there already.
        if not asked and shifts.current(db, "host")["holder"] == "codex":
            raise Problem(409, "Codex is standing in for the controller, and only Claude may read what the project is for. So nothing was submitted. "
                               "Your words are kept: submit them when Claude is back.")
        old = db.execute("SELECT * FROM projects WHERE folder=?", (folder,)).fetchone()
        if old and old["state"] in ("submitted", "opening", "open"):
            raise Problem(409, f"This folder was already submitted, as “{old['title']}”.")
        if fresh:
            existing = {p.name.casefold() for p in Path(cfg["project_root"]).iterdir()}
            require(folder.casefold() not in existing, "This folder already exists. Choose it from the list or take another name.")
        else:
            require(folder in {p["name"] for p in system.discover(cfg) if not p["hidden"]} and allowed(folder), "Please choose a folder from the list.")
        rows = db.execute("SELECT * FROM projects").fetchall()
        guests = {r["id"] for r in db.execute("SELECT id FROM bridges")}
        require(title.casefold() not in {r["title"].casefold() for r in rows if r["state"] != "closed" and r["folder"] != folder},
                "There is already a workspace with this name. Please choose another.")
        ident = old["id"] if old else ident_for(folder, {r["id"] for r in rows} | guests)
        used = [r["colour"] for r in rows if r["state"] != "closed" and r["folder"] != folder]
        # The colour used least, so eight projects all look different.
        colour = min(range(len(COLOURS)), key=lambda i: (used.count(i), i))
        db.execute("""INSERT INTO projects(id,title,folder,fresh,made,purpose,model,effort,colour,state,note,at,actor,changed)
                      VALUES(?,?,?,?,0,?,?,?,?,'submitted','',?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                      fresh=excluded.fresh,made=0,purpose=excluded.purpose,model=excluded.model,effort=excluded.effort,
                      colour=excluded.colour,state='submitted',note='',at=excluded.at,actor=excluded.actor,changed=excluded.changed""",
                   (ident, title, folder, int(fresh), purpose, body["model"], body["effort"], colour, now, actor, now))
        # A new request replaces an old choice once. Retries keep later edits even if the clock went back.
        if old and ident not in RESERVED:
            db.execute("UPDATE seat_engines SET model=?,effort=?,at=?,actor='project' WHERE space=?",
                       (body["model"], body["effort"], now, ident))
        if asked:
            return {"id": ident}
        db.execute("INSERT INTO seat_messages(seat,role,text,at,said,final) VALUES('host','owner',?,?,?,1)", (
            f"[NEW PROJECT] I submitted a new project on the page. Please check it and set up the workspace.\n\nName: {title}\nId: {ident}\n"
            f"Folder: {at(cfg, folder)} ({'new' if fresh else 'exists, leave its files alone'})\nModel: {engines.MODELS[body['model']]} · {body['effort']}\n"
            f"What it is for:\n{quoted(purpose)}\n\nIf all is well, run `{HUB} project open {ident}` and tell me the result.", now, said or None))
    return {"id": ident, "online": seat.alive("host"), "items": progress(store)}


def add(store, cfg, actor, message, title, folder, model, effort):
    """The host controller files what the owner asked for in its chat. The purpose is that message, word for word."""
    with store.db() as db:
        row = db.execute("SELECT text FROM seat_messages WHERE id=? AND seat='host' AND role='owner'", (message,)).fetchone()
    require(row, f"The chat of {BUILT_IN['host'].title} has no message {message} from the owner.")
    return submit(store, cfg, actor, {"title": title, "folder": folder, "fresh": not (Path(cfg["project_root"])/folder).is_dir(),
                                      "purpose": row["text"], "model": model, "effort": effort}, asked=message)


def route(store, cfg, actor, body):
    """The page's only way in: read the form, or file a request."""
    if body == {"op": "form"}:
        return form(store, cfg)
    if body == {"op": "progress"}:
        return {"items": progress(store)}
    require(body.get("op") == "submit")
    return submit(store, cfg, actor, {k: v for k, v in body.items() if k != "op"})


# Everything below runs in the host controller's command only.

def systemctl(*args):
    if not machine.SYSTEMD:
        from . import services
        return services.systemctl(*args)
    return subprocess.run(["systemctl", "--user", *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=3 if args == ("show-environment",) else 120).returncode


def managed(run=None):
    """Whether user services work here."""
    try:
        return (run or systemctl)("show-environment") == 0
    except (OSError, subprocess.SubprocessError):
        return False


@contextmanager
def alone():
    """One command at a time. The kernel releases the lock with the process."""
    seat.LOCKS.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(seat.LOCKS/"projects.lock", os.O_RDWR | os.O_CREAT | machine.OURS, 0o600)
    try:
        try:
            machine.hold(fd)
        except BlockingIOError:
            raise Problem(409, "Another project command is still running. Try again when it has ended.") from None
        yield
    finally:
        os.close(fd)


def quoted(text):
    return "\n".join("> "+line for line in text.splitlines())


def find(store, ident):
    # The command stops and starts units by this name, so it must never reach a built-in one.
    require(IDENT.fullmatch(ident) and ident not in RESERVED, "This is not the id of a new project. See bin/hub project list.")
    with store.db() as db:
        row = db.execute("SELECT * FROM projects WHERE id=?", (ident,)).fetchone()
    if not row:
        raise Problem(404, "There is no new project with this id. See bin/hub project list.")
    return dict(row)


def begin(store, ident):
    """Claim the current request and its title together, before a second tab can submit."""
    with store.db(True) as db:
        row = find(store, ident)
        if row["state"] != "open":
            titles = {r["title"].casefold() for r in db.execute(
                "SELECT title FROM projects WHERE id!=? AND state!='closed'", (ident,))}
            titles.update(t.title.casefold() for t in TARGETS.values() if t.id != ident)
            require(row["title"].casefold() not in titles, "There is already a workspace with this name. Please choose another.")
            now = time.time()
            db.execute("UPDATE projects SET state='opening',note='',opened=?,changed=? WHERE id=?",
                       (row["opened"] or now, now, ident))
        return row


def mark(store, ident, **fields):
    fields["changed"] = time.time()
    with store.db(True) as db:
        db.execute(f"UPDATE projects SET {','.join(k+'=?' for k in fields)} WHERE id=?", (*fields.values(), ident))


def unit(ident):
    return names.unit(ident)


def place(cfg, row):
    """Check the stored request again. The database could have been edited, and the folder could have changed since."""
    require(title_name(row["title"]), "This name is not allowed. Nothing was changed.")
    require(row["model"] in engines.MODELS and row["effort"] in engines.EFFORTS, "This model or reasoning effort is gone. Please submit again.")
    require(allowed(row["folder"]) and row["folder"] not in cfg.get("exclude", ()) and
            not cfg.get("projects", {}).get(row["folder"], {}).get("hidden"), "This folder cannot be used for a new project.")
    home = Path(cfg["project_root"])
    path = home/row["folder"]
    require(path.parent == home and path not in {t.folder for t in BUILT_IN.values()}, "The folder has to be directly in the home folder and must not belong "
                                                                                       "to another project.")
    return path


def own_folder(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and machine.mine(info) and not (machine.WINDOWS and machine.led_away(path)), f"{path.name} is not a plain folder of your own (it may be a link). "
                                                                                                                    "Nothing was changed.")


def put(path, text):
    """Write a whole new file or nothing. An existing file always wins."""
    fd, draft = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(draft, 0o644)
        machine.place(draft, path)
        return True
    except FileExistsError:
        return False
    finally:
        Path(draft).unlink(missing_ok=True)


def starter(row, now):
    stamp = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return json.dumps({"tasks": [{"id": "PROJECT", "role": "management", "title": row["title"], "owner": "controller",
                                  "state": "active", "createdAt": stamp, "updatedAt": stamp, "summary": "The workspace is new and has no tasks yet",
                                  "next": "The controller reads the project, then agrees on the first step with you"}], "events": []}, ensure_ascii=False, indent=2)+"\n"


def lay(path, title):
    """The first task board of a project and the guide to it. What is there stays. Returns which of the two are new."""
    base = (path/collaboration.BOARD).parent
    if not os.path.lexists(base):
        base.mkdir(mode=0o755)
    own_folder(base)
    return (put(path/collaboration.BOARD, starter({"title": title}, time.time())),
            put(base/"BOARD.md", (BRIEFS/"board.md").read_text().replace("{brand}", names.BRAND).replace("{language}", names.LANGUAGE)))


def prepare(store, cfg, row, say):
    """Folder, board, session and settings. Each step looks first, so a second run finds nothing to do."""
    path = place(cfg, row)
    ident = row["id"]
    require(ident in TARGETS, "The entry is not valid. Nothing was changed. Please submit again on the page.")
    if not os.path.lexists(path):
        require(row["fresh"] and not row["made"], f"The folder {at(cfg, row['folder'])} is gone. Nothing was changed.")
        path.mkdir(mode=0o755)
        # Only a successful mkdir belongs to this request.
        mark(store, ident, made=1)
        say(f"Created the folder {at(cfg, row['folder'])}")
    else:
        require(not row["fresh"] or row["made"], f"Someone created {at(cfg, row['folder'])} after you submitted. It was not touched. Choose it as an "
                                                 "existing folder and submit again.")
        own_folder(path)
    base = (path/collaboration.BOARD).parent
    board, guide = lay(path, row["title"])
    if board:
        say(f"Added a first task board, {at(cfg, row['folder'])}/{collaboration.BOARD}")
    if guide:
        say(f"Added the guide to the task board, {at(cfg, row['folder'])}/{base.name}/BOARD.md")
    try:
        data = collaboration.board(store, cfg, ident)
        list(collaboration.cards(data, ident, time.time()))
    except (Problem, TypeError, AttributeError, KeyError):
        raise Problem(409, f"{at(cfg, row['folder'])}/{collaboration.BOARD} was there already, but its format is unreadable. It was not changed. Please check it first.") from None
    pin = seat.pin(ident)
    pin.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if pin.with_name("quiet").exists() and not seat.alive(ident) and known(ident, path):
        with store.db() as db:
            spoke = db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND (delivered IS NOT NULL OR role='agent') LIMIT 1", (ident,)).fetchone()
        if not spoke:
            # A quiet start may have left an empty session file with no conversation in it, see Desk.session().
            desk.put(pin, str(uuid.uuid4()))
    first = (BRIEFS/"project.md").read_text().format(
        title=row["title"], folder=path, date=datetime.fromtimestamp(row["at"], timezone.utc).date(),
        start=f"The folder is new and empty except for `{base.name}/`." if all(p == base for p in path.iterdir()) else
              "The folder existed before and holds earlier work. Read it first. Change or delete none of it until the owner has agreed.",
        words=quoted(row["purpose"]), brand=names.BRAND, language=names.LANGUAGE, board=collaboration.BOARD, about=f"{base.name}/BOARD.md")
    note = pin.with_name("first.md")
    if not known(ident, path) and (not note.exists() or note.read_text() != first):
        desk.put(note, first)
        say("Wrote the first message to the new controller")
    if not pin.exists():
        put(pin, str(uuid.uuid4()))
        machine.owner_only(pin)
        say("Registered a new session id")
    with store.db() as db:
        saved = db.execute("SELECT 1 FROM seat_engines WHERE space=?", (ident,)).fetchone()
    if not saved:
        engines.save(store, "project", ident, row["model"], row["effort"])
        say(f"Set the model to {engines.MODELS[row['model']]} · {row['effort']}")
    return path


def known(ident, path):
    """Whether Claude Code already has this conversation. Only the file's name is used."""
    pin = seat.pin(ident)
    return pin.is_file() and (desk.folder(path)/(pin.read_text().strip()+".jsonl")).is_file()


def last(store, ident):
    with store.db() as db:
        return db.execute("SELECT coalesce(max(id),0) FROM seat_messages WHERE seat=?", (ident,)).fetchone()[0]


def said(store, ident, after=0):
    """What the controller has said since then. A turn that broke off is a message too."""
    with store.db() as db:
        rows = db.execute("SELECT text FROM seat_messages WHERE seat=? AND role='agent' AND id>? ORDER BY id", (ident, after))
        # The launcher's own note about a restart is not an answer.
        return [r["text"] for r in rows if not r["text"].endswith(desk.RESTARTED)]


def start(ident, say, run):
    # A unit that failed before would otherwise refuse to start for a while.
    run("reset-failed", unit(ident))
    require(run("enable", "--now", unit(ident)) == 0,
            f"The service {unit(ident)} did not start. See why with systemctl --user status." if machine.SYSTEMD else
            f"The service {unit(ident)} did not start. The reason: {names.reason(unit(ident))}")
    say(f"Started and set to run when you sign in: {unit(ident)}")


def waits(ident):
    """From its next start this chat says nothing before the owner does, see Desk.quiet()."""
    note = seat.pin(ident).with_name("quiet")
    note.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    note.touch(mode=0o600)


def furnish(store, cfg, ident):
    """A new project without its service, for a computer where the owner starts the chats by hand."""
    with alone():
        row = begin(store, ident)
        if row["state"] != "open":
            try:
                prepare(store, cfg, row, lambda text: None)
                waits(ident)
            except (Problem, OSError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, Problem) else f"Something went wrong while setting it up: {type(exc).__name__}"
                mark(store, ident, state="failed", note=reason[:300])
                raise Problem(409, reason) from None
            mark(store, ident, state="open", note="")


def active(ident, run):
    try:
        return run("is-active", "--quiet", unit(ident)) == 0
    except (OSError, subprocess.SubprocessError):
        return False


def quietly(ident, say, run, patience=30, settle=1):
    """Start a chat that waits for the owner's first word."""
    if seat.alive(ident):
        return
    waits(ident)
    try:
        start(ident, say, run)
    except (Problem, OSError, subprocess.SubprocessError):
        stop(ident, run, service=True)
        raise
    deadline = time.monotonic()+patience
    while not seat.alive(ident):
        if time.monotonic() >= deadline:
            stop(ident, run, service=True)
            raise Problem(400, f"The service {unit(ident)} started but did not keep running. systemctl --user status shows why." if machine.SYSTEMD else
                            f"The service {unit(ident)} started but did not keep running. The reason: {names.reason(unit(ident))}")
        time.sleep(.2)
    if settle:
        time.sleep(settle)
    if not seat.alive(ident) or not active(ident, run):
        stop(ident, run, service=True)
        raise Problem(400, f"The service {unit(ident)} started but did not keep running. systemctl --user status shows why." if machine.SYSTEMD else
                            f"The service {unit(ident)} started but did not keep running. The reason: {names.reason(unit(ident))}")


def launch(store, row, path, say, run, patience, poll):
    ident = row["id"]
    if seat.alive(ident) and any(FAILED not in text for text in said(store, ident)):
        say("The controller is running and has answered before, so it was not restarted")
        return
    note = seat.pin(ident).with_name("quiet")
    if seat.alive(ident) and note.exists():
        say("The controller is running and waiting for your first message")
        return
    note.unlink(missing_ok=True)
    before = last(store, ident)
    if known(ident, path) and not seat.alive(ident):
        # The session has read its first message in an earlier run. Ask it for a sign of life.
        seat.pin(ident).with_name("again.md").write_text(
            AGAIN.format(language=names.LANGUAGE, date=datetime.now(timezone.utc).date(), words=quoted(row["purpose"]), board=collaboration.BOARD))
    if not managed(run):
        if not seat.alive(ident):
            say(f"No systemd user services here. Start the chat in a terminal: {seat.manual(ident)}")
        return
    start(ident, say, run)
    deadline = time.monotonic()+patience
    while True:
        texts = said(store, ident, before)
        if texts:
            require(FAILED not in texts[0], f"The controller started but did not finish its first turn: {texts[0].split(FAILED, 1)[-1].strip()[:200]}")
            say("The controller has answered")
            return
        require(time.monotonic() < deadline, "The controller started but never answered.")
        time.sleep(poll)


def open_project(store, cfg, ident, say=print, run=None, patience=300, poll=2, quiet=False):
    """`quiet`: the new controller waits for the owner's first message instead of answering now."""
    run = run or systemctl
    with alone():
        row = begin(store, ident)
        was, launched = row["state"], False
        try:
            path = prepare(store, cfg, row, say)
            if quiet:
                if not seat.alive(ident):
                    if managed(run):
                        # quietly rolls back its own start if the service goes down.
                        quietly(ident, say, run)
                    else:
                        waits(ident)
                        say(f"No systemd user services here. Start the chat in a terminal: {seat.manual(ident)}")
            else:
                launched = True
                launch(store, row, path, say, run, patience, poll)
        except (Problem, OSError, ValueError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, Problem) else f"Something went wrong while setting it up: {type(exc).__name__}"
            if was != "open":
                # A workspace that never became ready leaves no service behind. Files stay for the next try.
                if launched and managed(run) and stop(ident, run, service=True):
                    say(f"Stopped, and no longer starts with the computer: {unit(ident)}")
                mark(store, ident, state="failed", note=reason[:300])
            raise Problem(409, reason) from None
        if was != "open":
            mark(store, ident, state="open", note="")
            if seat.alive(ident):
                say(f"“{row['title']}” is ready: its tab and #chat/{ident} work now")
            else:
                say(f"“{row['title']}” is open. Start its chat with the command above.")
        else:
            say(f"“{row['title']}” was open already")


def stop(ident, run, patience=40, *, service=False):
    """Once a unit was found, a second failed probe must not count as stopping it."""
    if not service and not managed(run):
        return not seat.alive(ident)
    try:
        code = run("disable", "--now", unit(ident))
    except (OSError, subprocess.SubprocessError):
        code = 1
    deadline = time.monotonic()+patience
    while seat.alive(ident) and time.monotonic() < deadline:
        time.sleep(0.5)
    return code == 0 and not seat.alive(ident)


def close_project(store, ident, say=print, run=None):
    run = run or systemctl
    with alone():
        row = find(store, ident)
        if row["state"] == "closed" and not seat.alive(ident):
            say("It was closed already. Nothing was changed")
            return
        if row["state"] != "submitted":
            if managed(run):
                require(stop(ident, run, service=True), f"The service {unit(ident)} did not stop, so the workspace stays as it was." + (" See systemctl --user status for the reason." if machine.SYSTEMD else f" The reason: {names.reason(unit(ident))}"))
                say(f"Stopped, and no longer starts with the computer: {unit(ident)}")
            else:
                require(not seat.alive(ident), f"The chat of {row['title']} is still running. Stop its controller.desk process first, then run close again.")
        # A failed attempt can be resubmitted from the page while its service stops.
        with store.db(True) as db:
            changed = db.execute("UPDATE projects SET state='closed',note='',changed=? WHERE id=? AND state=?",
                                 (time.time(), ident, row["state"]))
            require(changed.rowcount, "The request changed while closing. The new request is still on the list.")
        say(f"“{row['title']}” is hidden from the page. The folder {row['folder']}, the task board and the chat are still there. Run open to go on with it")


def table(store):
    with store.db() as db:
        rows = db.execute("SELECT id,title,folder,state,note,model,effort FROM projects ORDER BY at").fetchall()
    return [{**dict(row), "running": seat.alive(row["id"])} for row in rows]
