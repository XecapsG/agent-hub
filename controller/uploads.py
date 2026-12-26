"""Files the owner attaches in a controller chat.

The page streams one file at a time into data/uploads beside the Hub database. The controller gets
the path with the message and reads the file itself. Names are cleaned, nothing is executed or
unpacked, and a browser can never choose a path.
"""
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import time
import unicodedata

from hub import machine
from hub.files import opened
from hub.store import Problem, require
from . import media

MIB = 1024*1024
LIMIT = 500*MIB
QUOTA = 20*1024*MIB
COUNT = 10
UNSENT = 7*86400
HEAD = "Attachments (saved on the server, read them there):\n"
HEADS = (HEAD,)
# Windows opens a device instead of a file of this name, whatever ending it has, and reads a colon as a hidden part of another file.
DEVICE = re.compile(r"(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(COM|LPT)[0-9\u00b9\u00b2\u00b3]) *(\.|$)", re.IGNORECASE)


def clean(name):
    """One plain path component that keeps the extension."""
    name = unicodedata.normalize("NFC", name)
    name = "".join(c if c.isprintable() and c not in '/\\:*?"<>|' else "_" for c in name).strip(" .")
    stem, dot, suffix = name.rpartition(".")
    if not dot or not re.fullmatch(r"\w{1,12}", suffix):
        stem, suffix = name, ""
    while len(stem.encode()) > 160:
        stem = stem[:-1]
    stem = stem.strip(" .") or "file"
    if DEVICE.match(stem):
        stem = "_"+stem
    return stem+("."+suffix if suffix else "")


def folder(store):
    return store.path.parent/"uploads"


def path(store, row):
    return folder(store)/row["id"]/row["name"]


def readable(size):
    return f"{size/MIB:.1f} MB" if size >= MIB else f"{max(1, round(size/1024))} KB"


def prune(store):
    """Drop copies that were picked but never sent. The owner still has the original."""
    with store.db(True) as db:
        old = [row["id"] for row in db.execute("SELECT id FROM uploads WHERE message IS NULL AND at<?",
                                               (time.time()-UNSENT,))]
        db.executemany("DELETE FROM uploads WHERE id=? AND message IS NULL", [(i,) for i in old])
    for ident in old:
        shutil.rmtree(folder(store)/ident, ignore_errors=True)


def save(store, target, name, size, source):
    """Stream exactly size bytes to a new private file."""
    if size > LIMIT:
        raise Problem(413, "A file can be up to 500 MB.")
    require(size > 0, "The file is empty.")
    prune(store)
    with store.db() as db:
        used = db.execute("SELECT coalesce(sum(size),0) FROM uploads").fetchone()[0]
    if used+size > QUOTA:
        raise Problem(413, "Attachments on the server have reached 20 GB. Ask the controller to clean up before you upload more.")
    row = {"id": secrets.token_hex(8), "name": clean(name)}
    place = path(store, row)
    folder(store).mkdir(mode=0o700, exist_ok=True)
    place.parent.mkdir(mode=0o700)
    try:
        digest, left = hashlib.sha256(), size
        fd = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL | machine.OURS, 0o600)
        with os.fdopen(fd, "wb") as out:
            while left:
                block = source.read(min(left, MIB))
                if not block:
                    raise Problem(400, "The upload was interrupted. Please try again.")
                out.write(block)
                digest.update(block)
                left -= len(block)
        with store.db(True) as db:
            db.execute("INSERT INTO uploads(id,seat,name,size,sha256,at) VALUES(?,?,?,?,?,?)",
                       (row["id"], target, row["name"], size, digest.hexdigest(), time.time()))
    except BaseException:
        shutil.rmtree(place.parent, ignore_errors=True)
        raise
    return {**row, "size": size}


def pending(store, target, idents):
    """The picked files of one unsent message, in the owner's order."""
    require(isinstance(idents, list) and 1 <= len(idents) <= COUNT and len(set(map(str, idents))) == len(idents)
            and all(isinstance(i, str) and re.fullmatch(r"[0-9a-f]{16}", i) for i in idents))
    with store.db() as db:
        rows = {row["id"]: dict(row) for row in db.execute(
            f"SELECT * FROM uploads WHERE seat=? AND message IS NULL AND id IN ({','.join('?'*len(idents))})",
            (target, *idents))}
    if len(rows) != len(idents) or not all(path(store, row).is_file() for row in rows.values()):
        raise Problem(409, "An attachment has expired. Please remove it and add it again.")
    return [rows[i] for i in idents]


def note(store, rows):
    return "\n\n"+HEAD+"\n".join(f"{path(store, row)} · {readable(row['size'])}" for row in rows)


def of(db, message):
    return db.execute("SELECT * FROM uploads WHERE message=? ORDER BY position", (message,)).fetchall()


def shown(store, row):
    """This file as the page lists it. It never sees where the file lies."""
    info = {"name": row["name"], "size": row["size"], "upload": True}
    _, dot, ext = row["name"].rpartition(".")
    if not dot or "."+ext.lower() not in media.RASTER:
        return info
    try:
        with opened(folder(store), Path(row["id"])/row["name"]) as f:
            return media.measured({**info, "image": True}, f.read(media.HEAD))
    except FileNotFoundError:
        return {**info, "image": True, "gone": True}
    except (OSError, ValueError):
        return {**info, "image": True}


def content(store, row):
    """A bounded copy for the owner's own preview. Markup is only ever shown as text."""
    if row["size"] > media.MAX_FILE:
        raise Problem(413, "The file is on the server. It is over 8 MB, so it does not open on this page.")
    with opened(folder(store), Path(row["id"])/row["name"], media.MAX_FILE) as f:
        data = f.read(media.MAX_FILE+1)
    if len(data) > media.MAX_FILE:
        raise Problem(413, "The file is on the server. It is over 8 MB, so it does not open on this page.")
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise ValueError("upload changed")
    kind = media.mime(data)
    if not kind:
        kind = "application/octet-stream"
        if len(data) <= 2*MIB and b"\0" not in data:
            try:
                data.decode()
                kind = "text/plain"
            except UnicodeDecodeError:
                pass
    return kind, data
