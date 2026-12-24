"""Parts of the Hub that are off until the owner switches them on, on the page or with `bin/hub plugin`.

A plugin is code of this repository and an entry below. Nothing is loaded or downloaded. What the owner chose is kept in the table `plugin_choices`: the
last row counts, and the older ones say who changed what and when. Without a row the lines of config/hub.json count.
"""
from contextlib import nullcontext
import json
import time

from . import prompting
from .names import SETTINGS
from .store import require
from .targets import TARGETS

PLUGINS = ({"id": "language", "name": "Chinese and English", "about": "You speak and read Chinese while the AIs work in English."},)
# The two parts of `language` under their names in the settings, with what may stand there. The first is what the switch stands for.
VALUES = {"prompts": ("en", "as-said"), "shown": ("zh",)}


def language(store, part):
    """Is this part on? "" when not, or else its value: how the owner's Chinese goes out (`prompts`), and in which language the page shows what the AIs wrote (`shown`).
    The only place that is asked for it. Without a store the settings alone count."""
    given = SETTINGS[part] if SETTINGS[part] in VALUES[part] else ""
    with store.db() if store else nullcontext() as db:
        row = db and db.execute("SELECT parts FROM plugin_choices WHERE plugin='language' ORDER BY id DESC LIMIT 1").fetchone()
    return given if not row else (given or VALUES[part][0]) if json.loads(row["parts"])[part] else ""


def spoken(store):
    """In which language the AIs write to the owner. hub/names.py has it as LANGUAGE, from the start of a program."""
    return "English" if language(store, "shown") else SETTINGS["language"]


def view(store):
    """Every plugin with its parts, and what the owner should know before the switch: who reads the texts, which projects are kept out, what it cost."""
    from controller import chinese, deepseek
    used, titled = prompting.view(store), lambda ids: [TARGETS[i].title if i in TARGETS else i for i in ids]
    about = {"parts": {part: bool(language(store, part)) for part in VALUES}, "deepseek": deepseek.kept(), "as_is": titled(SETTINGS["as_is"]),
             "claude_only": titled(i for i in SETTINGS["claude_only"] if i not in SETTINGS["as_is"]), "day": {k: used["day"][k] if used else 0 for k in ("tokens", "dollars")},
             "limit": chinese.DAILY, "english": "English" in SETTINGS["language"]}
    return {"plugins": [{**row, **about} for row in PLUGINS]}


def save(store, actor, body):
    require(set(body) == {"id", "parts"} and body["id"] in [row["id"] for row in PLUGINS], "There is no such plugin.")
    require(isinstance(body["parts"], dict) and set(body["parts"]) == set(VALUES) and all(type(on) is bool for on in body["parts"].values()))
    with store.db(True) as db:
        db.execute("INSERT INTO plugin_choices(plugin,parts,at,actor) VALUES(?,?,?,?)", (body["id"], json.dumps(body["parts"]), time.time(), actor))
    return view(store)
