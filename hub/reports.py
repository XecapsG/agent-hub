"""Milestone reports: a controller tells the owner about one finished big task or important version.

`bin/hub report` writes a report once. Its pictures are copied into the Hub's own database with their
checksum and a small preview, so a report keeps showing what it showed. The page reads reports and
marks them as read, and a browser never names a file.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import time

from . import alignment, thumbnails
from .collaboration import root_for
from .deliveries import fingerprint
from .store import Problem, dump, require, string
from .targets import BUILT_IN, EXAMPLE, shown as chats, workspace, workspaces
from .ultra import HOST as PAGES

# Tables with the same picture columns, and the column that names the owner row.
TABLES = {"report_pictures": "report", "ask_pictures": "ask"}
TITLE, SUMMARY, PICTURES, TOTAL, PAGE = 60, 600, 8, 24*1024*1024, 30
ROUTE = re.compile(r"(?:(chat|task|tool|pictures)/([a-z0-9-]{1,24})|(?:%s))(?:/[A-Za-z0-9_.-]{1,64}){0,2}" % "|".join(PAGES))


HOST = BUILT_IN["host"].folder.name  # The folder of the Hub itself.


def roots(cfg, space):
    """The folders of all open projects, the report's own project first."""
    found = []
    for name in (space, *(s for s in workspaces() if s != space)):
        try:
            found.append(root_for(cfg, name) if name != "host" else Path(cfg["project_root"])/HOST)
        except Problem:
            continue
    return found


def picture(folders, name):
    """Read one picture from a project folder. Hidden, secret-looking, linked and foreign files are refused."""
    from controller import media
    places = folders if Path(name).is_absolute() else folders[:1]
    found = next(((root, path) for root in places if (path := media.relative(name, root))), None)
    if not found or found[1].suffix.lower() not in media.RASTER:
        raise Problem(400, f"This picture cannot be used: {Path(name).name}. Only PNG, JPEG and WebP files from the project’s open folders are taken, "
                           "such as docs, out, art, artifacts, reports and screenshots. Hidden files and names that look like a key are refused.")
    try:
        kind, data = media.local_file(*found)
    except (OSError, ValueError):
        raise Problem(400, f"This picture cannot be opened: {Path(name).name}. It has to exist, be no link and no larger than 8 MB, and its content "
                           "has to match its extension.") from None
    return {"name": found[1].name, "mime": kind, "data": data, "sha256": sha256(data).hexdigest()}


def load(cfg, space, names):
    """Read the pictures of one report, question or answer."""
    require(len(names) <= PICTURES, f"At most {PICTURES} pictures.")
    folders = roots(cfg, space)
    files = [picture(folders, name) for name in names]
    require(sum(len(f["data"]) for f in files) <= TOTAL, "The pictures may not exceed 24 MB in all.")
    return files


def gather(cfg, space, names):
    """The same with their small previews."""
    files = load(cfg, space, names)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(shrink, files))
    return files


def keep(db, table, number, files):
    require(table in TABLES)
    db.executemany(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?,?)",
                   [(number, i, *(f[k] for k in ("name", "mime", "sha256", "width", "height", "data", "preview")))
                    for i, f in enumerate(files)])


def shown(db, table, number):
    require(table in TABLES)
    rows = db.execute(f"SELECT name,width,height FROM {table} WHERE {TABLES[table]}=? ORDER BY position", (number,))
    return [dict(row) for row in rows]


def shrink(item):
    try:
        item["preview"] = thumbnails.encode(item["data"])
    except (OSError, ValueError, thumbnails.subprocess.SubprocessError):
        # The page shows the original instead.
        item["preview"] = None
    known = next((d for d in (item["preview"], item["data"]) if d and d.startswith(thumbnails.MAGIC)), None)
    item["width"], item["height"] = struct.unpack(">II", known[16:24]) if known else (None, None)


def leads(link):
    """Whether this address names a page of the workbench. Agents have a chat and nothing else."""
    match = ROUTE.fullmatch(link)
    return bool(match) and (not match[1] or match[2] in ([t.id for t in chats()] if match[1] == "chat" else workspaces()))


def add(store, cfg, actor, space, title, summary, pictures=(), tasks=(), link=""):
    workspace(space)
    title, summary = string(title, 1000, True).strip(), string(summary, 10000, True).strip()
    require(len(title) <= TITLE and title.isprintable(), f"The title is one line of at most {TITLE} characters.")
    require(len(summary) <= SUMMARY and all(c.isprintable() or c == "\n" for c in summary), f"The summary may have at most {SUMMARY} characters.")
    require(not link or leads(link), f"--link is a place in the workbench, such as task/{EXAMPLE}/T12 or pictures/{EXAMPLE}/head-1.")
    named = alignment.named(store, cfg, space, tasks)
    files = gather(cfg, space, pictures)
    digest = fingerprint([space, title, summary, [t["id"] for t in named], link, [f["sha256"] for f in files]])
    with store.db(True) as db:
        repeated(db, digest)
        number = db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES(?,?,?,?,?,?,?,?)",
                            (space, title, summary, dump(named), link, time.time(), actor, digest)).lastrowid
        keep(db, "report_pictures", number, files)
    return {"id": number, "pictures": len(files)}


def repeated(db, digest):
    old = db.execute("SELECT id FROM reports WHERE digest=?", (digest,)).fetchone()
    if old:
        raise Problem(409, f"This report was already sent as number {old['id']}. It was not sent again.")


def unread(store):
    with store.db() as db:
        rows = db.execute("SELECT space,count(*) FROM reports WHERE seen IS NULL GROUP BY space").fetchall()
    counts = {space: 0 for space in workspaces()}
    counts.update({row[0]: row[1] for row in rows})
    return counts


def listing(store, space=None, before=None):
    with store.db() as db:
        rows = db.execute("SELECT * FROM reports WHERE (? IS NULL OR space=?) AND id<? ORDER BY id DESC LIMIT ?",
                          (space, space, before or 1 << 62, PAGE+1)).fetchall()
        items = []
        for row in rows[:PAGE]:
            items.append({**{k: row[k] for k in ("id", "space", "title", "summary", "link", "at")},
                          "fresh": row["seen"] is None, "tasks": json.loads(row["tasks"]),
                          "pictures": shown(db, "report_pictures", row["id"])})
    return {"items": items, "next": items[-1]["id"] if len(rows) > PAGE else None, "unread": unread(store)}


def seen(store, number):
    with store.db(True) as db:
        if not db.execute("UPDATE reports SET seen=coalesce(seen,?) WHERE id=?", (time.time(), number)).rowcount:
            raise Problem(404, "There is no such report.")
    return {"unread": unread(store)}


def image(store, table, number, position, small):
    require(table in TABLES)
    with store.db() as db:
        row = db.execute("SELECT mime,"+("coalesce(preview,data) AS data,preview IS NOT NULL AS small" if small else "data,0 AS small") +
                         f" FROM {table} WHERE {TABLES[table]}=? AND position=?", (number, position)).fetchone()
    if not row:
        raise Problem(404, "There is no such picture.")
    return "image/png" if row["small"] else row["mime"], row["data"]


def route(store, cfg, method, path, body):
    match = re.fullmatch(r"/api/reports(?:/([a-z0-9-]{1,24}))?(?:/before/([1-9][0-9]{0,17}))?", path)
    if match and method == "GET":
        return listing(store, match[1] and workspace(match[1]), int(match[2] or 0))
    match = re.fullmatch(r"/api/reports/([1-9][0-9]{0,17})", path)
    if match and method == "POST":
        require(body == {"seen": True})
        return seen(store, int(match[1]))
    raise Problem(404, "There is nothing at this address")
