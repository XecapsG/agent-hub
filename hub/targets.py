"""Every chat the owner can open, in one table. The Hub, the session launcher and the page all read it.

A controller runs one workspace: a tab in the top bar, a task board, tools and staff. A new one comes with a new
project. An agent is one helper with a chat inside a controller's workspace and has none of these.

The built-in rows come from `workspaces` in config/hub.json and are read once, at the start. Fields of a row:

- id. title: without one the name of the Hub. session: the name of the Claude Code session, usually the title and controller.
- folder: from the home folder, "." is the Hub itself. more: other folders that belong to it.
- colour, and fill: the same colour, deeper, for bars and lines.
- When wanted: short (the title where room is scarce), pet (the character that stands for it), ledger (its name in the usage
  numbers), about, parent (makes the row an agent of that workspace), pictures (it publishes picture reviews, hub/pictures.py).
- links: pages of the project for the left list, [{"label": "3D model", "url": "https://…"}], at most six, with `zh` for a Chinese name.
  pictures: "kept" keeps the picture reviews and takes their row out of that list.
- glossary: words that mean something of their own in this project, told to the translator of the page (controller/chinese.py), such as
  "A table is always a chart here". Empty by default. glossary_mark: a name for these terms. With it older translations stay when the terms change.
- code: the module of the folder private/ with what only this one project needs, see hub/extras.py.
- window: how many tokens a Codex session of its controller holds, 400000 without.

Added projects live in the Hub's own database: controller/workspaces.py files and opens them. So do sessions that a project
runs itself and only connects here, see controller/bridge.py. They are agents. Every read checks each of these rows again,
and a row that fails is left out.
"""
from collections.abc import Mapping
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from importlib.util import find_spec
import json
from pathlib import Path
import re
import time

from . import machine
from .names import BRAND, SETTINGS
from .providers import PROVIDERS, page
from .store import Problem


@dataclass(frozen=True)
class Target:
    id: str
    kind: str  # controller or agent
    name: str  # of the Claude Code session
    title: str  # on the page
    folder: Path
    parent: str | None = None  # The workspace that shows an agent.
    about: str = ""
    colour: str = ""
    fill: str = ""  # A deeper step of that colour, for bars and lines.
    ready: bool = True  # False while a new workspace is being set up: it can start, but has no tab yet.
    ai: str = ""  # Only a session that its project connects itself: whose face it wears. No seat of ours runs it.
    short: str = ""  # The title where room is scarce.
    pet: str = ""  # The character that stands for it, until the owner chooses another.
    links: tuple = ()  # Pages of its own that open in a new tab from the left list.
    codex_scope: str = ""  # Added workspaces only. Never sent to an agent as a path.
    shelf: bool = True  # False: its picture reviews are kept, but no longer stand in the left list.

    @property
    def called(self):
        """Who speaks in the chat. The seat has this name, whichever AI holds it."""
        return self.title if self.kind == "agent" else f"{self.title} controller"


ROWS = {row["id"]: {"title": BRAND, **row} for row in SETTINGS["workspaces"]}


def built_in(row):
    if not re.fullmatch(r"#[0-9a-f]{6}|", row.get("colour", "")):
        raise ValueError("config/hub.json: "+row["id"]+" needs a colour like #ffb27a")
    code = row.get("code", "")
    if code and not (re.fullmatch("[a-z_]+", code) and find_spec("private") and find_spec("private."+code)):
        raise ValueError(f"config/hub.json: {row['id']} needs missing private/{code}.py")
    if not isinstance(row["folder"], str) or not row["folder"] or Path(row["folder"]).is_absolute() or ".." in Path(row["folder"]).parts:
        raise ValueError(f"config/hub.json: the folder of {row['id']} is written from your home folder")
    if not all(isinstance(row.get(key, ""), str) for key in ("glossary", "glossary_mark")) or len(row.get("glossary", "")) > 1000 or not re.fullmatch("[a-z0-9]*", row.get("glossary_mark", "")):
        raise ValueError("config/hub.json: the glossary of "+row["id"]+" is one text of at most 1000 characters, its mark small letters and digits")
    links = row.get("links", [])
    if (not isinstance(links, list) or len(links) > 6 or not all(isinstance(l, dict) and set(l) <= {"label", "zh", "url"}
            and all(isinstance(l.get(k, ""), str) and len(l.get(k, "")) <= 40 for k in ("label", "zh")) and l.get("label")
            and re.fullmatch(r"https?://[^\s\"'<>]{1,300}", str(l.get("url", ""))) for l in links)):
        raise ValueError("config/hub.json: a link of "+row["id"]+" needs a label of 1 to 40 characters and a web address")
    folder = Path(__file__).resolve().parent.parent if row["folder"] == "." else Path.home()/row["folder"]
    return Target(row["id"], "agent" if row.get("parent") else "controller", row.get("session", f"{row['title']} controller"),
                  row["title"], folder, row.get("parent"), row.get("about", ""), row.get("colour", ""), row.get("fill", ""),
                  short=row.get("short", ""), pet=row.get("pet", ""), links=tuple(links), shelf=row.get("pictures") != "kept")


BUILT_IN = {ident: built_in(row) for ident, row in ROWS.items()}


# The workspaces that bring code of their own.
CODED = tuple(ident for ident, row in ROWS.items() if row.get("code"))


def told(path):
    """A path of the Hub as the AIs and the owner read it."""
    return "~/"+path.relative_to(Path.home()).as_posix() if path.is_relative_to(Path.home()) else path.as_posix()


HUB = told(BUILT_IN["host"].folder/"bin/hub")
# For help texts: a workspace that exists here.
EXAMPLE = [t.id for t in BUILT_IN.values() if t.kind == "controller"][-1]


COLOURS = ("#8cc8ff", "#ffd86b", "#ff9db8", "#7fe0e6", "#c7e07a", "#ff9b8a", "#a9b8ff", "#e3c4a0")
# Checked together on the dark page: neighbours in a bar stay apart for every kind of sight. The tints above do not. The
# last three have no step yet that passes and are grey.
FILLS = ("#3491f1", "#b69c00", "#b24b68", "#0498a3", "#686b06") + ("#8b90a6",)*3
# More folders under the owner's home that belong to a workspace.
MORE = {name: ident for ident, row in ROWS.items() for name in row.get("more", ())}
# What a folder is called in the usage numbers.
HOST_LEDGER = ROWS["host"].get("ledger", BUILT_IN["host"].title)
LEDGER = {**{name: row.get("ledger", row["title"]) for row in ROWS.values() if row["id"] != "host" and not row.get("parent")
             for name in (Path(row["folder"]).name, *row.get("more", ()))}, **SETTINGS["ledger"]}
AIS = {row.maker: row.called for row in PROVIDERS}
ABOUT = 120
STATES = ("submitted", "opening", "open", "failed", "closed")
IDENT = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,22}[a-z0-9])?")
# Words the page or an address already uses in the place of a workspace id.
RESERVED = frozenset(BUILT_IN) | frozenset(
    "all api asks chat task tool consult pictures briefing reports alignment tasks collaboration reviews review plan requests server "
    "projects storage usage contexts accounts rules report production team teams agents holds technology ops policy checks parts "
    "desk legacy board cost overview history operations studio studio-rules inbox index "
    "tools files mcp others before messages events brief export health sessions controller img app ultra targets constructor seat hub".split())


def plain_name(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip() and value.isprintable())


def title_name(value):
    """The page shows it in many places, so it holds no markup."""
    return plain_name(value, 16) and not set(value) & set("<>&\"'`\\{}")


def folder_name(value):
    """One visible folder directly under the owner's home."""
    return (plain_name(value, 80) and not (machine.WINDOWS and machine.reserved(value)) and not value.startswith((".", "-")) and not set(value) & set("/\\"))


def usable(row):
    return (isinstance(row["id"], str) and IDENT.fullmatch(row["id"]) and row["id"] not in RESERVED and
            title_name(row["title"]) and folder_name(row["folder"]) and row["state"] in STATES and
            type(row["colour"]) is int and 0 <= row["colour"] < len(COLOURS))


def connected(row):
    return (isinstance(row["id"], str) and IDENT.fullmatch(row["id"]) and row["id"] not in RESERVED and
            title_name(row["title"]) and row["ai"] in AIS and (row["about"] == "" or plain_name(row["about"], ABOUT)))


class Registry(Mapping):
    """The built-in table plus the projects and connected sessions of the attached database, read when asked."""
    def __init__(self):
        self.store, self.home = None, Path(SETTINGS["project_root"] or Path.home())
        self.last = None

    def attach(self, store, home=None):
        self.store, self.home = store, home or self.home

    @contextmanager
    def attached(self, store, home=None):
        before = self.store, self.home
        self.attach(store, home)
        try:
            yield self
        finally:
            self.store, self.home = before

    def added(self, *, wait=True):
        """One answer of the page asks for this table up to a hundred times. It is read again after any write, and after a second."""
        if self.store is None:
            return {}
        if self.store.writing():
            return self.read()
        now, mark = time.monotonic(), (self.store.path, self.home, self.store.stamp())
        last = self.last
        if not last or last[0] != mark or now-last[1] > 1:
            last = self.last = mark, now, self.read(wait=wait)
        return dict(last[2])

    def read(self, *, wait=True):
        store = self.store
        if not wait:
            # Optional lookups can skip a busy database. Other threads keep their usual timeout.
            store = copy(store)
            store.patience = 0
        with store.db() as db:
            rows = db.execute("SELECT * FROM projects WHERE state IN ('opening','open') ORDER BY opened,id").fetchall()
            guests = db.execute("SELECT * FROM bridges WHERE closed IS NULL ORDER BY opened,id").fetchall()
        taken = {t.folder for t in BUILT_IN.values()}
        found = {}
        for row in rows:
            folder = self.home/str(row["folder"])
            if not usable(row) or folder in taken or folder.is_symlink():
                continue
            taken.add(folder)
            scope = row["codex_scope"] if "codex_scope" in row.keys() else ""
            if scope == "project" and not (row["fresh"] == 1 and row["made"] == 1):
                scope = ""
            found[row["id"]] = Target(row["id"], "controller", f"{row['title']} controller", row["title"], folder,
                                      colour=COLOURS[row["colour"]], fill=FILLS[row["colour"]], ready=row["state"] == "open", codex_scope=scope)
        homes = {t.id: t for t in (*BUILT_IN.values(), *found.values()) if t.kind == "controller" and t.ready}
        for row in guests:
            if connected(row) and row["parent"] in homes and row["id"] not in found:
                found[row["id"]] = Target(row["id"], "agent", row["title"], row["title"], homes[row["parent"]].folder,
                                          row["parent"], row["about"], ai=row["ai"])
        return found

    def __getitem__(self, ident):
        return BUILT_IN[ident] if ident in BUILT_IN else self.added()[ident]

    def __contains__(self, ident):
        return isinstance(ident, str) and (ident in BUILT_IN or ident in self.added())

    def table(self):
        return {**BUILT_IN, **self.added()}

    def __iter__(self):
        return iter(self.table())

    def __len__(self):
        return len(self.table())

    def values(self):
        return self.table().values()

    def items(self):
        return self.table().items()


TARGETS = Registry()


def agent(ident):
    target = TARGETS.get(ident)
    return bool(target) and target.kind == "agent"


def bridged(ident):
    """A session that its project connects itself. It has no model setting, context size or restart here."""
    target = TARGETS.get(ident)
    return bool(target) and bool(target.ai)


def shown():
    """What the page lists."""
    return [t for t in TARGETS.values() if t.ready]


def workspaces():
    """The ids that have a tab and a task board, the built-in three first."""
    return tuple(t.id for t in shown() if t.kind == "controller")


def workspace(ident):
    """The id as given, when it names an open workspace. Commands and addresses pass it on unchecked."""
    if ident not in workspaces():
        raise Problem(404, "There is no such open workspace. Nothing loaded. Check the workspace list.")
    return ident


def folders():
    """Which workspace the folders of the owner's home belong to, with its title. In the order of the tabs."""
    found = {t.folder.name: (t.id, t.title) for t in shown() if t.kind == "controller"}
    titles = dict(found.values())
    return {**found, **{name: (ident, titles[ident]) for name, ident in MORE.items() if ident in titles}}


def at(path):
    """The workspace that a folder on this computer belongs to: it lies in the folder of its controller, or in a Git worktree of that one."""
    from .shifts import ACTING
    path = Path(path).resolve()
    if path.is_relative_to(ACTING):
        return None  # A stand-in copy lies in the Hub and belongs to another project.
    known = {t.folder.resolve(): t.id for t in TARGETS.values() if t.kind == "controller"}
    known |= {BUILT_IN[ident].folder.resolve().parent/name: ident for name, ident in MORE.items()}
    inside = lambda path: known.get(next((place for place in (path, *path.parents) if place in known), None))
    for place in (path, *path.parents):
        if (place/".git").is_file():
            try:
                line = (place/".git").read_text(errors="replace")[:4096].strip()
            except OSError:
                break
            git = (place/line.removeprefix("gitdir: ")).resolve()
            if line.startswith("gitdir: ") and git.parent.name == "worktrees" and git.parent.parent.name == ".git" and (found := inside(git.parents[2])):
                return found
            break
        if (place/".git").exists():
            break
    return inside(path)


def folder_id(folder):
    return re.sub("[^a-z0-9]+", "-", folder.lower()).strip("-") if folder.isascii() else ""


def whose(folder):
    """Every id under which the settings may speak of a folder of the owner's home: its workspaces, also closed ones, and its own name."""
    found = {t.id for t in BUILT_IN.values() if t.kind == "controller" and t.folder.name == folder} | {MORE.get(folder)}
    if TARGETS.store is not None:
        with TARGETS.store.db() as db:
            found |= {row["id"] for row in db.execute("SELECT id FROM projects WHERE folder=?", (folder,))}
    return (found | {folder_id(folder)}) - {None, ""}


def private(folder, rules=None):
    """Only Claude may read this project, `claude_only` in the settings."""
    rules = SETTINGS["claude_only"] if rules is None else rules
    if not rules:
        return False
    if folder in rules or folder_id(folder) in rules:
        return True
    # A link left at a private project's old name also protects its new home.
    # This can only restrict access. It must never grant shared Git ownership.
    known = [(t.folder.name, t.id) for t in BUILT_IN.values() if t.kind == "controller"]
    known.extend(MORE.items())
    if TARGETS.store is not None:
        with TARGETS.store.db() as db:
            known.extend(db.execute("SELECT folder,id FROM projects"))
    names = set(rules) | {name for name, ident in known if ident in rules or folder_id(name) in rules}
    if folder in names:
        return True
    seen = set()
    for name in names:
        if not folder_name(name):
            continue
        path = TARGETS.home/name
        while path.is_relative_to(TARGETS.home) and path not in seen:
            if path.is_relative_to(TARGETS.home/folder):
                return True
            if path.parent != TARGETS.home:
                break
            seen.add(path)
            try:
                path = TARGETS.home/machine.link_target(path)
            except OSError:
                break
    return False


def script():
    """The part of the table the page needs, as a module. No folder leaves the server."""
    from .extras import extra, owner_pages
    saved = getattr(owner_pages(), "EXPORTS", ())  # The chats that the owner can save as a file.
    rows = [{"id": t.id, "kind": t.kind, "title": t.title, "name": t.called, "parent": t.parent, "about": t.about, "colour": t.colour,
             "fill": t.fill, "ai": t.ai, "short": t.short, "pet": t.pet,
             **({"links": t.links} if t.links else {}), **({} if t.shelf else {"shelf": False}),
             **({"page": extra(t.id).page} if t.id in CODED else {}), **({"exports": True} if t.id in saved else {})} for t in shown()]
    return "export const targets="+json.dumps(rows)+";\nexport const providers="+json.dumps(page(SETTINGS["usage"]["hide"]))+";\n"
