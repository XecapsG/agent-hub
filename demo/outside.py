"""Everything in the Hub that would ask another program, a service or an account, and what it answers in the demo.

The background collectors are not in this list, because the demo never starts them: hub/dashboard.py runs them, stage.py
takes their place and writes what they would have stored. guard.py refuses whatever is forgotten here.
"""
from datetime import timezone
from pathlib import Path
import time

from controller import accounts, english, gateway, seat, session, setup, speech, temporary
from hub import asks, crew, files, mcp, repos, rules, signs, thumbnails, usage
from hub.store import Problem
from hub.targets import BUILT_IN
from . import words

PICTURES = Path(__file__).resolve().parent/"pictures"


def nothing(*args, **kwargs):
    """What a program says that is not there."""


def preview(data):
    """The small picture beside each large one. Any other picture is shown as it is."""
    for path in (*PICTURES.glob("*.jpg"), *PICTURES.glob("zh/*.jpg")):
        if path.read_bytes() == data:
            return (path.parent/"small"/(path.stem+".png")).read_bytes()
    if data.startswith(thumbnails.MAGIC):
        return data
    raise OSError("no preview")


def spoken(audio):
    raise Problem(409, "Demo lacks speech support. Nothing recorded. Type the message.")


def catalog(verify=False, store=None):
    return {"providers": [accounts.card(row, accounts.installed(row.id), ("Set up · API" if row.id == "deepseek" else "Signed in", accounts.READY), accounts.READY)
                          for row in accounts.PROVIDERS], "at": time.time(), "checked": verify, "start": [], "alone": False}


class NoConsultations(temporary.Consultations):
    """A short talk with a model outside of every project. It would need an account."""
    def available(self):
        return []

    def start(self, room, target):
        raise Problem(409, "Quick questions unavailable in demo. Nothing sent. Use the demo chat.")


def first():
    """What a new database is filled with: the rules of a new installation, in the language of the story."""
    if words.chinese():
        rules.DEFAULTS[:] = [tuple(words.WORDS.get(text, text) for text in rule) for rule in rules.DEFAULTS]


def named(ident):
    """Give a chat its session. The name stands for the id that Claude Code would give."""
    pin = seat.pin(ident)
    pin.parent.mkdir(parents=True, exist_ok=True)
    pin.write_text("demo-"+ident)


# The pages of files and of MCP servers. No folder is read for them.
FILES = {
    "README.md": "# Read me\n\nEvery file on this page is **invented**.\n\n- `src` holds the program\n- `docs` says how it works\n",
    "docs/plan.md": "# Plan\n\n- [x] First version\n- [ ] Phone version\n",
    "src/app.ts": "import {start} from './start';\n\n// One page, no accounts.\nstart(document.querySelector('main'));\n",
    "src/start.ts": "export function start(place: Element | null) {\n  if (!place) return;\n  place.textContent = 'Hello';\n}\n",
    "package.json": '{\n  "name": "demo",\n  "private": true\n}\n',
}


def file_names(row):
    return {"state": "open", "files": {files.mark(row["name"], path): path for path in FILES}, "more": 0, "hidden": 2}


def file_content(cfg, key, ident):
    row = files.project(cfg, key)
    path = file_names(row)["files"].get(ident)
    if not path:
        raise Problem(404, "File no longer listed. Nothing opened. Reload the file list.")
    drawn = path.endswith(".md")
    return {"path": path, "size": len(FILES[path]), "at": time.time()-3000, "cut": False, "covered": 0, "kind": "markdown" if drawn else "text",
            **({"html": files.render(FILES[path])} if drawn else {"text": FILES[path]})}


def servers(cfg):
    pixel = BUILT_IN["pixel"].folder.name
    return {p["key"]: [{"name": "blender", "kind": "stdio"}] if p["name"] == pixel else [] for p in files.projects(cfg)}


def replace(store):
    """Called once, before the server starts."""
    # The story uses UTC for invented quotas and needs no system zone files.
    usage.quota_zone = lambda: timezone.utc
    # Seats: their marks lie in the Hub's folder of this run, and stage.py answers for them.
    seat.ROOT = BUILT_IN["host"].folder
    seat.INBOX = seat.ROOT/".work/inbox"
    seat.PINS = {ident: seat.ROOT/".work/seats"/ident/"session" for ident in seat.PINS}
    for ident in seat.PINS:
        named(ident)
    seat.hub_store = lambda: store
    session.OPUS_SEAT = seat.PINS["host"]
    gateway.worker = lambda payload: iter([{"error": "Connection unavailable in demo. Not connected. Choose a demo chat.", "attempted": False}])
    gateway.OwnerHandler.consultations = NoConsultations()
    # Programs, services and accounts.
    signs.workers.run = nothing
    crew.workers.look = tuple  # Nobody, until the story names its people.
    thumbnails.encode = preview
    repos.present = lambda path: True
    files.SALT = b"demo"  # Each recording of the story has the same marks.
    files.names, files.content, mcp.look = file_names, file_content, servers
    speech.transcribe = spoken
    english.WAYS = lambda private: ()  # Nothing leaves the demo.
    accounts.catalog, accounts.probe = catalog, lambda key, binary: ("Signed in", accounts.READY)
    # Switching controllers checks for the same invented program as the account card.
    accounts.installed = lambda key: Path.home()/".local/bin"/accounts.BY_ID[key].programs[-1]
    setup.managed = lambda *_: False
    # An answer can be taken back for this many seconds. In the real Hub it is twenty.
    asks.HOLD = 6
