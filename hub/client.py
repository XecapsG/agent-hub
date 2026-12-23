"""What a desktop program can ask the Hub for: how every chat is doing, and its own installer.

The state holds no text of a conversation, only whether somebody works and when the last answer was finished.
The installer files belong into data/client. Only the names below are ever served.
"""
import re
import time

from .names import SLUG
from .targets import shown

SETUP = SLUG.upper()+"-Setup.exe"
FILES = {"/client/latest.yml": ("latest.yml", "text/yaml; charset=utf-8"),
         "/client/"+SETUP: (SETUP, "application/octet-stream")}


def folder(store):
    return store.path.parent/"client"


def installer(store):
    """The version and the size in bytes of the installer on offer. Empty while there is none."""
    try:
        version = re.search(r"^version: (\d{1,4}(?:\.\d{1,4}){2})$", (folder(store)/"latest.yml").read_text(), re.M)
        size = (folder(store)/SETUP).stat().st_size
    except (OSError, UnicodeDecodeError):
        return {}
    return {"version": version[1], "size": size} if version and size else {}


def status(store, now=None):
    from controller import seat, session
    rows = []
    for target in shown():
        log = seat.Log(store, target.id)
        if not (session.OPUS_SEAT.exists() if target.id == "host" else seat.seated(target.id)):
            state = "unknown"  # Held by another program that this reading cannot see.
        else:
            state = log.state()["state"] if seat.alive(target.id) else "offline"
        with store.db() as db:
            last = db.execute("SELECT at FROM seat_messages WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1",
                              (target.id,)).fetchone()
        rows.append({"id": target.id, "title": target.title, "state": state, "answered": last["at"] if last else None})
    return {"at": now or time.time(), "targets": rows}
