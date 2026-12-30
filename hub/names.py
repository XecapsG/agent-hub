"""What this installation is called, where it is reached and how people sign in, all from config/hub.json.

- brand: the name on the page and in what the AIs are told.
- slug: the same in small letters. Folders, units, the board folder of an added project and what a browser keeps are named with it.
  Changing it later loses the way to what is stored under the old one.
- address: the page as its owner opens it, such as https://box.example.ts.net:8443. Requests for another name are refused.
- language: in which the AIs write to the owner, such as English. The language of the page is chosen on the page.
- page: "en" or "zh" for a browser that has not chosen a language. A change counts once in every browser.
- prompts: "en" when what the owner says or types in Chinese goes out as an English prompt, "as-said" when that is only offered. controller/english.py
- terms: for that, how words of this place are called in English, such as "word = meaning, word = meaning".
- morning: {"at": "08:00", "zone": "America/Los_Angeles"} for a report at that time every day, see hub/morning.py. Without it there is none.
  Without a zone, and on Windows, it is the clock of the computer.
- sign_in: who checks the login, see WAYS in hub/config.py. load_config() there refuses a missing or unknown one.
- shown: "zh" when a page in Chinese shows what the AIs wrote in Chinese. Then they write English, whatever `language` says. controller/chinese.py
  The owner's switch on the page wins over `prompts` and `shown`, see hub/plugins.py.
"""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from . import config, machine
from .config import ROOT, WAYS, installed

SETTINGS = installed()
BRAND, SLUG = SETTINGS["brand"], SETTINGS["slug"]


def fits(ok, what):
    if not ok:
        raise ValueError("config/hub.json: "+what)


fits(isinstance(BRAND, str) and BRAND.strip() == BRAND != "" and BRAND.isprintable() and not set(BRAND) & set("<>&\"'`\\{}%"),
     "`brand` is one short name without markup")
fits(isinstance(SLUG, str) and re.fullmatch(r"[a-z][a-z0-9]{0,15}", SLUG), "`slug` has small letters and digits only, at most 16")
fits(isinstance(SETTINGS["language"], str) and re.fullmatch(r"[^\W\d_]+( [^\W\d_]+){0,3}", SETTINGS["language"]), "`language` is the name of a language, such as English")
fits(isinstance(SETTINGS["no_keys"], list) and all(
    isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"] and isinstance(row.get("sizes"), list) and all(
        isinstance(pair, list) and len(pair) == 2 and type(pair[0]) is int and type(pair[1]) in (int, type(None)) for pair in row["sizes"])
    for row in SETTINGS["no_keys"]), '`no_keys` has rows such as {"name": "*_token", "sizes": [[100, 120]]}')


def translated():
    """Whether the page puts what the AIs write into Chinese, at the start of this program. hub/plugins.py answers it later, but it needs a Store and these names."""
    try:
        with closing(sqlite3.connect((config.FOLDER.parent/"data/hub.sqlite3").resolve().as_uri()+"?mode=ro", uri=True)) as db:
            row = db.execute("SELECT parts FROM plugin_choices WHERE plugin='language' ORDER BY id DESC LIMIT 1").fetchone()
    except sqlite3.Error:  # No database yet, or one from before this table.
        row = None
    return json.loads(row[0])["shown"] if row else SETTINGS["shown"] == "zh"


LANGUAGE = "English" if SETTINGS["language"] == "English" or translated() else SETTINGS["language"]


def room(size, language=None):
    """A limit counted in Chinese characters. The same said in letters needs more of them."""
    return size if "Chinese" in (language or LANGUAGE) else size*8//5


WAY = SETTINGS["sign_in"]
LOGIN = WAYS.get(str(WAY), "login")
ORIGIN = SETTINGS["address"]
# Only `tailscale` needs https here. controller/door.py lets `device` use http://127.0.0.1:8190 and refuses other plain addresses with a sentence.
fits(isinstance(ORIGIN, str) and re.fullmatch(r"(https%s://[a-z0-9.-]+(:[0-9]{1,5})?)?" % ("" if WAY == "tailscale" else "?"), ORIGIN),
     "`address` looks like https://box.example.ts.net:8443")
HOST = urlsplit(ORIGIN).netloc  # With the port, as a browser sends it. Empty: no page can write.
HOSTNAME = urlsplit(ORIGIN).hostname or ""

RUN = Path.home()/".local/run"/(SLUG+"-hub")  # Sockets and locks.
HEAVY = RUN.with_name(SLUG+"-hub-heavy")  # The queue of bin/heavy.
SEAT = SLUG+"-seat"  # The user service of a chat is SEAT@<id>.service, its window lies on the tmux socket SEAT-<id>.


LOGS = ROOT/".work/services"  # Where controller/services.py keeps what the page and the chats print. systemd has the journal.


def unit(ident):
    return f"{SEAT}@{ident}.service"


def starts(ident):
    """The command that starts a chat, for somebody at the computer."""
    return f"systemctl --user enable --now {unit(ident).removesuffix('.service')}" if machine.SYSTEMD else machine.HUB+" setup"


def reason(service):
    """Where somebody finds out why a service has ended: a command or a file."""
    return "systemctl --user status "+service if machine.SYSTEMD else str(LOGS/(service.removesuffix(".service")+".log"))
