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
    Without a store the settings alone count."""
    return choices(store)[part]


def choices(store):
    """Read both switches from the same saved choice, even if another tab changes it."""
    given = {key: SETTINGS[key] if SETTINGS[key] in options else "" for key, options in VALUES.items()}
    with store.db() if store else nullcontext() as db:
        row = db and db.execute("SELECT parts FROM plugin_choices WHERE plugin='language' ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return given
    parts = json.loads(row["parts"])
    return {key: (given[key] or VALUES[key][0]) if parts[key] else "" for key in VALUES}


def spoken(store):
    """In which language the AIs write to the owner. hub/names.py has it as LANGUAGE, from the start of a program."""
    return "English" if language(store, "shown") else SETTINGS["language"]


def view(store):
    """Every plugin with its parts, and what the owner should know before the switch: who reads the texts, which projects are kept out, what it cost."""
    from controller import chinese, deepseek
    used, titled = prompting.day(store), lambda ids: [TARGETS[i].title if i in TARGETS else i for i in ids]
    about = {"parts": {key: bool(value) for key, value in choices(store).items()}, "deepseek": deepseek.translation_kept(), "as_is": titled(SETTINGS["as_is"]),
             "claude_only": titled(i for i in SETTINGS["claude_only"] if i not in SETTINGS["as_is"]), "day": {k: used[k] if used else 0 for k in ("tokens", "dollars")},
             "limit": chinese.DAILY, "english": "English" in SETTINGS["language"]}
    if SETTINGS.get("translation_flash_only"):
        about.update(translationConnection="own", translationModel="deepseek-flash")
    return {"plugins": [{**row, **about} for row in PLUGINS]}


def group(store):
    """The Group switch is CLI only. Keep the page unchanged until enabled."""
    with store.db() as db:
        row = db.execute("SELECT parts FROM plugin_choices WHERE plugin='group' ORDER BY id DESC LIMIT 1").fetchone()
    return bool(row and json.loads(row[0]).get("read") is True)


def save(store, actor, body, *, cli=False):
    require(set(body) == {"id", "parts"} and (body["id"] in [row["id"] for row in PLUGINS] or cli and body["id"] == "group"), "Plugin missing. Settings unchanged. Refresh the plugin list.")
    require(isinstance(body["parts"], dict) and set(body["parts"]) == ({"read"} if body["id"] == "group" else set(VALUES)) and all(type(on) is bool for on in body["parts"].values()))
    with store.db(True) as db:
        db.execute("INSERT INTO plugin_choices(plugin,parts,at,actor) VALUES(?,?,?,?)", (body["id"], json.dumps(body["parts"]), time.time(), actor))
    return view(store)
