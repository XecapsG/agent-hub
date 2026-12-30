"""The gallery: the pictures that come with the Hub, and the owner's own ones. Every reader of the list asks walls().

The page makes an own picture ready (hub/static/backgrounds.js) and sends two WebP files, so nothing else of the original gets here.
They lie beside the database. Deleting one takes it out of the choice of its owner, as with every picture, and keeps the files."""
import base64
import json
import os
from pathlib import Path
import secrets
import time

from . import machine
from .colours import palette
from .files import directory, opened
from .store import Problem, require

INDEX = Path(__file__).parent/"static/img/bg/index.json"
MOST, ROOM = 200, 2**30
BODY = 12*2**20  # One request: both files and the small copy for the colours, as text.
LEAST, LONG, SMALL = 800, 2560, 480  # The long side: what is too small for a wallpaper, and what the page makes of the rest.
RAW = 60*60*3


def own(store):
    """The oldest first, so that a new one moves no other in the order of the daily change."""
    with store.db() as db:
        rows = db.execute("SELECT * FROM wallpapers ORDER BY at,id").fetchall()
    return [entry(row) for row in rows]


def entry(row):
    return {"id": row["id"], "title": row["title"], "who": [], "own": True, "palette": json.loads(row["palette"]),
            row["shape"]: {"v": 1, "x": 50, "y": 50, "ratio": row["ratio"]}}


def walls(store):
    index = json.loads(INDEX.read_text())
    return {**index, "pictures": index["pictures"]+own(store), "add": True}


def file(store, name):
    """The file of an own picture, for a name such as own-0123456789ab-l-small. None when the list does not have it."""
    ident, _, rest = name.removeprefix("own-").partition("-")
    shape = rest.removesuffix("-small")
    with store.db() as db:
        known = db.execute("SELECT 1 FROM wallpapers WHERE id=? AND shape=?", ("own-"+ident, shape)).fetchone()
    if known:
        try:
            with opened(folder(store), Path(name+".webp"), BODY) as picture:
                data = picture.read(BODY+1)
                return data if len(data) <= BODY else None
        except (OSError, ValueError):
            return None


def folder(store):
    return store.path.parent/"wallpapers"


def named(title):
    """One line of at most 30 characters that is also a good name for a file."""
    require(isinstance(title, str), "Invalid input. Nothing submitted. Check the form entries.")
    kept = "".join(c if c.isprintable() and c not in '\\/:*?"<>|' else " " for c in title[:200])
    return " ".join(kept.split())[:30].strip() or "My wallpaper"


def webp(value, least, most):
    """The bytes of one file and its size, which its own first bytes tell."""
    from controller import media
    require(isinstance(value, str), "Invalid input. Nothing submitted. Check the form entries.")
    data = base64.b64decode(value, validate=True)
    size = media.size(data) if media.mime(data) == "image/webp" else None
    require(size and min(size) >= 16 and least <= max(size) <= most, "Picture format or size unsupported. Nothing added. Choose another picture.")
    return data, size


def add(store, body):
    require(isinstance(body, dict) and set(body) == {"title", "large", "small", "raw"} and isinstance(body["raw"], str), "Invalid input. Nothing submitted. Check the form entries.")
    title, raw = named(body["title"]), base64.b64decode(body["raw"], validate=True)
    large, (width, height) = webp(body["large"], LEAST, LONG)
    small, (narrow, low) = webp(body["small"], 1, SMALL)
    require(len(raw) == RAW and abs(narrow/low*height/width-1) < .05, "Invalid input. Nothing submitted. Check the form entries.")
    row = {"id": "own-"+secrets.token_hex(6), "title": title, "shape": "l" if width >= height else "p", "ratio": round(width/height, 3),
           "palette": json.dumps(palette(raw)), "size": len(large)+len(small), "at": time.time()}
    place, made = folder(store), []
    place.mkdir(mode=0o700, exist_ok=True)
    with directory(place) as root:
        inserted = False
        try:
            for end, data in (("", large), ("-small", small)):
                path = f"{row['id']}-{row['shape']}{end}.webp"
                if machine.WINDOWS:
                    path = place/path
                with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | machine.OURS, 0o600, dir_fd=root), "wb") as out:
                    made.append(path)
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            if not machine.WINDOWS:
                os.fsync(root)
                with directory(store.path.parent) as parent:
                    os.fsync(parent)
            # Nobody asks for the files before the list names them.
            with store.db(True) as db:
                count, used = db.execute("SELECT count(*),coalesce(sum(size),0) FROM wallpapers").fetchone()
                if count >= MOST or used+row["size"] > ROOM:
                    raise Problem(413, f"Wallpaper limit reached ({MOST} pictures or 1 GB). Nothing added. Check the gallery.")
                db.execute("INSERT INTO wallpapers VALUES(:id,:title,:shape,:ratio,:palette,:size,:at)", row)
                inserted = True
        except BaseException:
            # An interruption can arrive after SQLite committed. Keep any listed files.
            if inserted:
                with store.db() as db:
                    if db.execute("SELECT 1 FROM wallpapers WHERE id=?", (row["id"],)).fetchone():
                        raise
            for path in made:
                try:
                    os.unlink(path, dir_fd=root)
                except FileNotFoundError:
                    pass
            raise
    return {"picture": entry(row)}
