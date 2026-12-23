"""What the owner chose for backgrounds and avatars. Kept here so every browser shows the same."""
import json
from pathlib import Path
import re
import threading
import time

from .store import require
from .targets import IDENT

MODELS = {"claude", "codex", "gemini", "grok", "deepseek"}
INDEX = Path(__file__).parent/"static/img/bg/index.json"
SEATS = 500  # Agents that keep their own face.
FACE = re.compile("("+"|".join(sorted(MODELS))+")_[0-9]{1,2}")
PICTURE = re.compile(r"[a-z0-9-]{1,30}")
lock = threading.Lock()


def number(value, top):
    return type(value) is int and 0 <= value <= top


def place(key):
    """A conversation or a page of a workspace that may have a picture of its own."""
    kind, _, rest = key.partition("/")
    space, slash, tool = rest.partition("/")
    return bool(IDENT.fullmatch(space)) and (kind in ("chat", "pictures") and not slash or kind == "tool" and bool(re.fullmatch("[a-z]{1,20}", tool)))


# Each part is a table that a change updates entry by entry. None takes an entry out.
PARTS = {
    # The picture per workspace, with the day it was picked.
    "picks": lambda key, v: bool(IDENT.fullmatch(key)) and isinstance(v, dict) and set(v) == {"id", "day"} and number(v["day"], 99999)
    and isinstance(v["id"], str) and bool(PICTURE.fullmatch(v["id"])),
    # The picture of a single conversation or page. An earlier version does not know this part and leaves it alone.
    "rooms": lambda key, v: place(key) and isinstance(v, str) and bool(PICTURE.fullmatch(v)),
    # Pictures the owner does not like. Their files stay, and a mark outlives its picture, so a later delivery does not bring it back.
    "gone": lambda key, v: bool(PICTURE.fullmatch(key)) and v is True,
    # Faces switched off, with the mark of the drawing. A new drawing under the same name is on again.
    "off": lambda key, v: bool(FACE.fullmatch(key)) and isinstance(v, str) and bool(re.fullmatch(r"[0-9a-f]{8}", v)),
    # The face of the host's controller per model. "leads" has those chosen for the other controllers and for agents with a
    # conversation, as first/claude. "seats" has what was given out by chance, also to controllers, as lead/first/claude.
    "lead": lambda key, v: key in MODELS and number(v, 99),
    "leads": lambda key, v: bool(IDENT.fullmatch(key.partition("/")[0])) and key.partition("/")[2] in MODELS and number(v, 99),
    "seats": lambda key, v: 0 < len(key) <= 120 and key.isprintable() and number(v, 99)}


def check(change):
    require(change and set(change) <= {"shine", "open", "daily", "motion", *PARTS})
    require(all(number(change[name], 100) for name in ("shine", "open") if name in change))
    require(all(isinstance(change[name], bool) for name in ("daily", "motion") if name in change))
    for part, valid in PARTS.items():
        table = change.get(part, {})
        require(isinstance(table, dict) and len(table) <= SEATS)
        require(all(value is None or valid(key, value) for key, value in table.items()))


def gallery():
    return {p["id"]: p["title"] for p in json.loads(INDEX.read_text())["pictures"]}


def deleted(store, owners):
    """What the owners took out of the gallery, for the agent that draws new pictures."""
    ids = {key for owner in owners for key in (store.cache("look/"+owner)[1] or {}).get("gone", {})}
    names = gallery() if ids else {}
    return [{"id": key, "title": names.get(key, "")} for key in sorted(ids)]


def route(store, actor, method, body):
    """Only what was sent is stored, so a browser sees whether this owner has chosen a background yet."""
    name = "look/"+actor
    if method == "GET":
        return {"choice": store.cache(name)[1] or {}}
    require(method == "POST")
    check(body)
    with lock:
        choice = store.cache(name)[1] or {}
        if "gone" in body:
            ids, gone = set(gallery()), set(choice.get("gone", {}))
            require(set(body["gone"]) <= ids | gone, "There is no such wallpaper.")
            more = {key for key, value in body["gone"].items() if value}
            require(not more or ids-(gone-set(body["gone"]) | more), "This is the last one, so it cannot be deleted.")
        for part, value in body.items():
            if part in PARTS:
                value = {k: v for k, v in {**choice.get(part, {}), **value}.items() if v is not None}
            choice[part] = value
        require(all(len(choice.get(part, {})) <= SEATS for part in ("rooms", "leads")))
        seats, new = choice.get("seats", {}), body.get("seats", {})
        for key in [k for k in seats if k not in new][:max(0, len(seats)-SEATS)]:
            del seats[key]
        store.cache_put(name, time.time(), choice)
    return {"choice": choice}
