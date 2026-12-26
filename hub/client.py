"""The installers a desktop program can offer, and the state of each chat for it.

The state holds no text of a conversation, only whether somebody works and when the last answer was finished.
The installer files belong into data/client. Only the names below are ever served.
"""
import json
import os
import re
import stat
import time

from .names import SLUG
from .store import Problem
from .targets import shown

SETUP = SLUG.upper()+"-Setup.exe"
APK = SLUG.upper()+".apk"
APK_INFO = "android.json"
FILES = {"/client/latest.yml": ("latest.yml", "text/yaml; charset=utf-8"),
         "/client/"+SETUP: (SETUP, "application/octet-stream"),
         "/client/"+APK: (APK, "application/vnd.android.package-archive")}


def folder(store):
    return store.path.parent/"client"


def download(store, path):
    """Open a fixed file in the installer folder. Never follow a link to another file."""
    name, mime = FILES[path]
    return regular(folder(store)/name), mime


def regular(path):
    file = open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK))
    if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
        file.close()
        raise FileNotFoundError
    return file


def windows(store):
    try:
        with regular(folder(store)/"latest.yml") as listing, regular(folder(store)/SETUP) as setup:
            text = listing.read().decode().replace("\r\n", "\n")
            size = os.fstat(setup.fileno()).st_size
    except (OSError, UnicodeDecodeError):
        return {}
    versions = re.findall(r"^version: (.*)$", text, re.M)
    sizes = re.findall(r"^ *size: *(.*)$", text, re.M)
    if (size and (not sizes or sizes == [str(size)]) and len(versions) == 1
            and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", versions[0])):
        return {"version": versions[0], "size": size}
    return {}


def installer(store):
    """Keep the Windows fields at the top level, even when only one app is on offer."""
    result = windows(store)
    try:
        with regular(folder(store)/APK_INFO) as metadata:
            info = json.load(metadata)
        apk = (folder(store)/APK).lstat()
    except (OSError, ValueError):
        return result
    if (isinstance(info, dict) and stat.S_ISREG(apk.st_mode) and apk.st_size and info.get("size") == apk.st_size
            and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", str(info.get("version")))):
        result["android"] = {"version": info["version"], "size": apk.st_size}
    return result


def status(store, now=None):
    from controller import bridge, seat, session
    rows = []
    for target in shown():
        if target.ai:
            try:
                info = bridge.Log(store, target.id).state()
            except Problem:
                continue
            state = info["state"] if info["link"] in ("idle", "busy") else info["link"]
        elif not (session.claude_holds() if target.id == "host" else seat.seated(target.id)):
            state = "unknown"  # Held by another program that this reading cannot see.
        else:
            state = seat.Log(store, target.id).state()["state"] if seat.alive(target.id) else "offline"
        with store.db() as db:
            last = db.execute("SELECT at FROM seat_messages WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1",
                              (target.id,)).fetchone()
        rows.append({"id": target.id, "title": target.title, "state": state, "answered": last["at"] if last else None})
    return {"at": now or time.time(), "targets": rows}
