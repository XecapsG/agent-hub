"""Everything in the Hub that would ask another program, a service or an account, and what it answers in the demo.

The background collectors are not in this list, because the demo never starts them: hub/dashboard.py runs them, stage.py
takes their place and writes what they would have stored. guard.py refuses whatever is forgotten here.
"""
from pathlib import Path
import time

from controller import accounts, english, gateway, seat, session, speech, temporary
from hub import asks, crew, rules, signs, thumbnails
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
    raise Problem(409, "The demo does not recognize speech. Please type instead.")


def catalog(verify=False, store=None):
    return {"providers": [accounts.card(row, Path.home()/".local/bin"/row.programs[-1], "Set up · API" if row.id == "deepseek" else "Signed in", accounts.READY)
                          for row in accounts.PROVIDERS], "at": time.time(), "checked": verify, "start": [], "alone": False}


class NoConsultations(temporary.Consultations):
    """A short talk with a model outside of every project. It would need an account."""
    def available(self):
        return []

    def start(self, room, target):
        raise Problem(409, "Quick consults are not part of the demo.")


def first():
    """What a new database is filled with: the rules of a new installation, in the language of the story."""
    if words.chinese():
        rules.DEFAULTS[:] = [tuple(words.WORDS.get(text, text) for text in rule) for rule in rules.DEFAULTS]


def named(ident):
    """Give a chat its session. The name stands for the id that Claude Code would give."""
    pin = seat.pin(ident)
    pin.parent.mkdir(parents=True, exist_ok=True)
    pin.write_text("demo-"+ident)


def replace(store):
    """Called once, before the server starts."""
    # Seats: their marks lie in the Hub's folder of this run, and stage.py answers for them.
    seat.ROOT = BUILT_IN["host"].folder
    seat.INBOX = seat.ROOT/".work/inbox"
    seat.PINS = {ident: seat.ROOT/".work/seats"/ident/"session" for ident in seat.PINS}
    for ident in seat.PINS:
        named(ident)
    seat.hub_store = lambda: store
    session.OPUS_SEAT = seat.PINS["host"]
    gateway.worker = lambda payload: iter([{"error": "The demo has no such connection.", "attempted": False}])
    gateway.OwnerHandler.consultations = NoConsultations()
    # Programs, services and accounts.
    signs.workers.run = nothing
    crew.workers.look = tuple  # Nobody, until the story names its people.
    thumbnails.encode = preview
    speech.transcribe = spoken
    english.WAYS = lambda private: ()  # Nothing leaves the demo.
    accounts.catalog, accounts.probe = catalog, lambda key, binary: "Signed in"
    # An answer can be taken back for this many seconds. In the real Hub it is twenty.
    asks.HOLD = 6
