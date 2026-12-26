"""Milestone reports: a controller tells the owner about one finished big task or important version.

`bin/hub report` writes a report once. Its pictures are copied into the Hub's own database with their
checksum and a small preview, so a report keeps showing what it showed. The page reads reports and
marks them as read, and a browser never names a file. Its links have a name each: an address, a page of the
workbench, or a file of a project, which is read when the owner opens it, by the rules for files in a chat.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import time
from urllib.parse import quote, unquote, urlsplit

from . import alignment, extras, thumbnails
from .collaboration import root_for
from .deliveries import fingerprint
from .names import room
from .store import Problem, dump, require, string
from .targets import BUILT_IN, EXAMPLE, shown as chats, workspace, workspaces
from .ultra import HOST as PAGES

# Tables with the same picture columns, and the column that names the owner row.
TABLES = {"report_pictures": "report", "ask_pictures": "ask"}


def limits(language):
    return room(60, language), room(600, language)


TITLE, SUMMARY = limits(None)
PICTURES, TOTAL, PAGE = 8, 24*1024*1024, 30
LINKS, NAME, WHO, ADDRESS = 5, 60, room(20), 1000
# What gives access must not lie in a report: a named key or token, or a long mixed string that looks like one.
KEYED = re.compile(r"(?i)(?:^|[?&#;/._-])(?:[a-z0-9_.-]*(?:key|token|secret|passw(?:or)?d|passphrase|credential|signature)(?:s|_?id)?"
                   r"|(?:[a-z0-9]+[_.-])?(?:sig|auth|pwd|pass|jwt))\s*[=:]")
MIXED = re.compile(r"(?=[A-Za-z0-9_+/-]*[a-z])(?=[A-Za-z0-9_+/-]*[A-Z])(?=[A-Za-z0-9_+/-]*[0-9])[A-Za-z0-9_+/-]{20,}|(?=[a-z]*[0-9])[a-z0-9]{24,}|[A-Za-z]{32,}")
HINT = "No link was given. Is there an address the owner can open? Add it: bin/hub report --add {} --link \"NAME=ADDRESS|who can open it\""
ROUTE = re.compile(r"(?:(chat|task|tool|pictures)/([a-z0-9-]{1,24})|(?:%s))(?:/[A-Za-z0-9_.-]{1,64}){0,2}" % "|".join(PAGES))


HOST = BUILT_IN["host"].folder.name  # The folder of the Hub itself.


def roots(cfg, space):
    """The folders of all open projects, the report's own project first (None when it has none)."""
    found = []
    for name in (space, *(s for s in workspaces() if s != space)):
        try:
            found.append(home(cfg, name))
        except Problem:
            if name == space:
                found.append(None)
    return found


def home(cfg, space):
    if space != "host":
        return root_for(cfg, space)
    # As in root_for(): with settings from the file the table knows the place, also when the projects lie in another folder.
    return BUILT_IN["host"].folder if cfg.get("home") else Path(cfg["project_root"])/HOST


def picture(folders, name):
    """Read one picture from a project folder. Hidden, secret-looking, linked and foreign files are refused."""
    from controller import media
    places = [root for root in (folders if Path(name).is_absolute() else folders[:1]) if root]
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


# A duplicate this large costs at least one extra 4 KiB page.
PAGE_BYTES = 4096


def share_previews(store):
    """Check a small batch of old pictures per pass. A restart may repeat any step."""
    for table in TABLES:
        key = "shared-preview/"+table
        last = store.cache(key)[1] or 0
        with store.db() as db:
            rows = db.execute(f"SELECT rowid,length(data),length(preview) FROM {table} "
                              "WHERE rowid>? ORDER BY rowid LIMIT 32", (last,)).fetchall()
        if not rows:
            continue
        # At most one picture per five-minute pass, with the cursor in the same commit.
        with store.db(True) as db:
            for number, size, small in rows:
                if small == size and size >= PAGE_BYTES:
                    db.execute(f"UPDATE {table} SET preview=NULL WHERE rowid=? AND mime='image/png' AND preview=data", (number,))
                    break
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, time.time(), dump(number)))
        return


def keep(db, table, number, files):
    require(table in TABLES)
    db.executemany(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?,?)",
                   [(number, i, *(f[k] for k in ("name", "mime", "sha256", "width", "height", "data", "preview")))
                    for i, f in enumerate(files)])


def shown(db, table, number):
    require(table in TABLES)
    # SQLite can read a blob length from the row header without fetching the picture.
    rows = db.execute(f"SELECT name,width,height,length(preview) IS NULL FROM {table} WHERE {TABLES[table]}=? ORDER BY position", (number,))
    return [dict(name=name, width=w, height=h, **({"original": True} if original else {}))
            for name, w, h, original in rows]


def shrink(item):
    try:
        item["preview"] = thumbnails.encode(item["data"])
    except (OSError, ValueError, thumbnails.subprocess.SubprocessError):
        # The page shows the original instead.
        item["preview"] = None
    if item["mime"] == "image/png" and len(item["data"]) >= PAGE_BYTES and item["preview"] == item["data"]:
        item["preview"] = None
    known = next((d for d in (item["preview"], item["data"]) if d and d.startswith(thumbnails.MAGIC)), None)
    item["width"], item["height"] = struct.unpack(">II", known[16:24]) if known else (None, None)


def leads(link):
    """Whether this address names a page of the workbench. Agents have a chat and nothing else."""
    if link in ("settings", "settings/cloud"):
        return True
    entry = re.fullmatch(r"briefing/(?:reports|decide)/([a-z0-9-]{1,24})/[1-9][0-9]{0,17}", link)
    if entry:
        return entry[1] in workspaces()
    match = ROUTE.fullmatch(link)
    return bool(match) and (not match[1] or match[2] in ([t.id for t in chats()] if match[1] == "chat" else workspaces()))


def safe(text):
    """Nothing in it that opens something by itself."""
    from .briefs import SECRET
    for _ in range(3):
        if SECRET.search(text) or any(KEYED.search(part) or MIXED.search(part) for part in re.split(r"[?#]", text)[1:]):
            return False
        text = unquote(text)
    return True


def web(address):
    """An address on the internet, or of a page on the owner's own computer."""
    try:
        url = urlsplit(address)
        url.port
    except ValueError:
        url = None
    require(url and url.hostname and "\\" not in address and address.isprintable() and " " not in address
            and (url.scheme == "https" or url.scheme == "http" and url.hostname == "127.0.0.1"), "An address has to begin with https://. Only 127.0.0.1 may use http://.")
    require("@" not in url.netloc and safe(address), "The address seems to hold a password, a private key or a token, so it was not saved. Give one without it.")


def document(cfg, space, name):
    """The workspace and the path of a file that the owner may open."""
    from controller import media
    for place in (space, *(s for s in workspaces() if s != space)) if Path(name).is_absolute() else (space,):
        try:
            root = home(cfg, place)
        except Problem:
            continue
        if path := media.relative(name, root):
            try:
                media.local_file(root, path)
            except (OSError, ValueError):
                break
            return place, str(path)
    raise Problem(400, f"This link cannot be opened: {Path(name).name}. Give a web address, a place in the workbench such as task/{EXAMPLE}/T12, or a "
                       "picture, md, txt or html file from an open folder of the project.")


def target(cfg, space, value):
    """One --link: NAME=ADDRESS, NAME=ADDRESS|WHO, or a page of the workbench alone."""
    value = string(value, 4000, True).strip()
    if leads(value):
        return {"name": "", "kind": "page", "to": value, "who": ""}
    name, named, rest = value.partition("=")
    require(named and "://" not in name, f"Write a link as NAME=ADDRESS. The address is a web address, a place in the workbench such as task/{EXAMPLE}/T12, "
                                         "or a file of the project.")
    address, _, who = rest.partition("|")
    name, address, who = name.strip(), address.strip(), who.strip()
    require(0 < len(name) <= NAME and len(who) <= WHO and (name+who).isprintable() and safe(name) and safe(who),
            f"The name of a link has at most {NAME} characters and the note on who can open it at most {WHO}, each on one line.")
    require(0 < len(address) <= ADDRESS, f"The address of a link has at most {ADDRESS} characters.")
    if leads(address):
        return {"name": name, "kind": "page", "to": address, "who": who}
    if re.match(r"(?i)[a-z][a-z0-9+.-]*:", address):
        web(address)
        return {"name": name, "kind": "web", "to": address, "who": who}
    place, path = document(cfg, space, address)
    return {"name": name, "kind": "file", "to": path, "space": place, "who": who}


def same(a, b):
    return all(a.get(k) == b.get(k) for k in ("kind", "to", "space"))


def together(old, new):
    """An address that is there already takes the new name. The others follow."""
    links = list(old)
    for link in new:
        for i, previous in enumerate(links):
            if same(link, previous):
                links[i] = link
                break
        else:
            links.append(link)
    require(len(links) <= LINKS, f"A report takes at most {LINKS} links.")
    return links


def linked(row):
    """All links of a report. Older ones have one page without a name."""
    links = json.loads(row["links"])
    page = {"name": "", "kind": "page", "to": row["link"], "who": ""}
    return links if not row["link"] or any(same(page, l) for l in links) else [page, *links]


def add_links(store, cfg, number, links):
    """More links on a report that is there. It stays read, and keeps its time and its place."""
    require(links, "Give --link.")
    with store.db() as db:
        row = db.execute("SELECT space FROM reports WHERE id=?", (number,)).fetchone()
    if not row:
        raise Problem(404, "There is no such report.")
    new = [target(cfg, row["space"], link) for link in links]
    with store.db(True) as db:
        found = together(linked(db.execute("SELECT link,links FROM reports WHERE id=?", (number,)).fetchone()), new)
        db.execute("UPDATE reports SET links=? WHERE id=?", (dump(found), number))
    return {"id": number, "links": len(found)}


def opened(store, cfg, number, position):
    """The file behind a link, as it is now."""
    from controller import media
    with store.db() as db:
        row = db.execute("SELECT link,links FROM reports WHERE id=?", (number,)).fetchone()
    links = linked(row) if row else []
    if position < len(links) and links[position]["kind"] == "file":
        try:
            root = home(cfg, links[position]["space"])
            # document() saved a decoded path. Keep literal percent signs and hashes.
            path = media.relative(quote(links[position]["to"]), root)
            if path:
                return media.local_file(root, path)
        except (Problem, OSError, ValueError):
            pass
    raise Problem(404, "This file can no longer be opened. It may have been moved.")


def add(store, cfg, actor, space, title, summary, pictures=(), tasks=(), link="", links=()):
    workspace(space)
    title, summary = string(title, 1000, True).strip(), string(summary, 10000, True).replace("\r\n", "\n").replace("\r", "\n").strip()
    heading, body = limits(extras.extra(space).language)
    require(len(title) <= heading and "\n" not in title and "\r" not in title, f"The title is one line of at most {heading} characters.")
    require(title.isprintable())
    require(len(summary) <= body, f"The summary may have at most {body} characters.")
    require(all(c.isprintable() or c in "\n\t" for c in summary))
    require(not link or leads(link), f"--link is a place in the workbench, such as task/{EXAMPLE}/T12 or pictures/{EXAMPLE}/head-1.")
    found = together([], [target(cfg, space, one) for one in links])
    # A version from before the named links shows the first page.
    link = link or next((one["to"] for one in found if one["kind"] == "page"), "")
    extra = [one for one in found if one["name"] or one["to"] != link]
    named = alignment.named(store, cfg, space, tasks)
    files = gather(cfg, space, pictures)
    digest = fingerprint([space, title, summary, [t["id"] for t in named], link, [f["sha256"] for f in files], *([extra] if extra else [])])
    with store.db(True) as db:
        repeated(db, digest)
        number = db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES(?,?,?,?,?,?,?,?,?)",
                            (space, title, summary, dump(named), link, dump(found), time.time(), actor, digest)).lastrowid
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
    from .morning import rows as told
    with store.db() as db:
        # Keep the list and badge on one snapshot even if another tab marks a report read.
        if not db.in_transaction:
            db.execute("BEGIN")
        where = "" if space is None else "AND space=:space"
        rows = db.execute(f"""SELECT *,(SELECT day FROM morning_days WHERE report=reports.id) AS day
                              FROM reports WHERE id<:before {where} ORDER BY id DESC LIMIT :size""",
                          {"space": space, "before": before or 1 << 62, "size": PAGE+1}).fetchall()
        items = []
        for row in rows[:PAGE]:
            items.append({**{k: row[k] for k in ("id", "space", "title", "summary", "link", "at")},
                          **({"morning": {"day": row["day"], "rows": told(row["summary"], db, row["at"])}} if row["day"] else {}), "links": linked(row), "fresh": row["seen"] is None, "tasks": json.loads(row["tasks"]),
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


def route(store, method, path, body):
    match = re.fullmatch(r"/api/reports(?:/([a-z0-9-]{1,24}))?(?:/before/([1-9][0-9]{0,17}))?", path)
    if match and method == "GET":
        return listing(store, match[1] and workspace(match[1]), int(match[2] or 0))
    match = re.fullmatch(r"/api/reports/([1-9][0-9]{0,17})", path)
    if match and method == "POST":
        require(body == {"seen": True})
        return seen(store, int(match[1]))
    raise Problem(404, "There is nothing at this address")
