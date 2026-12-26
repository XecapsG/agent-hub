"""Short-lived connections and serialized read-modify-write transactions."""
import errno
import json
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from datetime import date

from . import machine
from .markdown import progress, render

STATUSES = ("Idea", "Planned", "In progress", "Done", "On hold")
PRIORITIES = ("Normal", "High", "Low")
FIELDS = {"title": "", "body": "", "status": "Idea", "project": "", "priority": "Normal", "target": "", "tags": []}
REQUEST_FIELDS = ("purpose", "benefit", "scope", "budget", "fallback", "owner_need")
REQUEST_STATES = ("Open", "Under review", "Closed")
SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_heads (
 provider TEXT NOT NULL, ref TEXT NOT NULL, project TEXT NOT NULL, total INTEGER NOT NULL,
 PRIMARY KEY(provider,ref));
CREATE TABLE IF NOT EXISTS usage_increments (
 at REAL NOT NULL, provider TEXT NOT NULL, project TEXT NOT NULL, amount INTEGER NOT NULL,
 PRIMARY KEY(at,provider,project));
CREATE TABLE IF NOT EXISTS usage_slots (
 provider TEXT NOT NULL, project TEXT NOT NULL, at INTEGER NOT NULL, model TEXT NOT NULL, fresh INTEGER NOT NULL,
 cached INTEGER, cache_write INTEGER, output INTEGER NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(provider,project,at,model));
CREATE TABLE IF NOT EXISTS claude_files (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, session TEXT NOT NULL, helper INTEGER NOT NULL,
 inode INTEGER NOT NULL, size INTEGER, done INTEGER NOT NULL, bad INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS claude_calls (
 ref INTEGER PRIMARY KEY, file INTEGER NOT NULL REFERENCES claude_files(id), at INTEGER NOT NULL, project TEXT NOT NULL,
 model TEXT NOT NULL, fresh INTEGER NOT NULL, cached INTEGER NOT NULL, cache_write INTEGER NOT NULL, hour_write INTEGER,
 output INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS general_rules (
 id INTEGER NOT NULL, version INTEGER NOT NULL, category TEXT NOT NULL, title TEXT NOT NULL,
 status TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL, note TEXT NOT NULL,
 updated REAL NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(id,version));
CREATE TABLE IF NOT EXISTS rule_profiles (
 id INTEGER NOT NULL, version INTEGER NOT NULL, profile TEXT NOT NULL,
 PRIMARY KEY(id,version), FOREIGN KEY(id,version) REFERENCES general_rules(id,version));
CREATE TABLE IF NOT EXISTS plans (
 id INTEGER PRIMARY KEY, idem TEXT NOT NULL UNIQUE, initial TEXT NOT NULL, fields TEXT NOT NULL,
 version INTEGER NOT NULL, archived INTEGER NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
 plan_id INTEGER NOT NULL REFERENCES plans(id), actor TEXT NOT NULL, at REAL NOT NULL,
 version INTEGER NOT NULL, before TEXT, after TEXT NOT NULL, PRIMARY KEY(plan_id,version));
CREATE TABLE IF NOT EXISTS requests (
 id INTEGER PRIMARY KEY, fields TEXT NOT NULL, status TEXT NOT NULL, actor TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cache (name TEXT PRIMARY KEY, at REAL NOT NULL, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sizes (
 project TEXT NOT NULL, day TEXT NOT NULL, at REAL NOT NULL, bytes INTEGER NOT NULL,
 folders TEXT NOT NULL, PRIMARY KEY(project,day));
CREATE INDEX IF NOT EXISTS size_by_time ON sizes(project,at);
CREATE TABLE IF NOT EXISTS cursors (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seat_messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL CHECK(role IN ('owner','agent')),
 text TEXT NOT NULL, at REAL NOT NULL, final INTEGER NOT NULL, delivered REAL);
CREATE TABLE IF NOT EXISTS seat_files (
 message INTEGER NOT NULL REFERENCES seat_messages(id), position INTEGER NOT NULL, data BLOB NOT NULL,
 PRIMARY KEY(message,position));
CREATE TABLE IF NOT EXISTS seat_engines (
 space TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, folder TEXT NOT NULL UNIQUE, fresh INTEGER NOT NULL, made INTEGER NOT NULL DEFAULT 0,
 purpose TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL, colour INTEGER NOT NULL, state TEXT NOT NULL,
 note TEXT NOT NULL DEFAULT '', at REAL NOT NULL, actor TEXT NOT NULL, opened REAL, changed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS uploads (
 id TEXT PRIMARY KEY, seat TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 at REAL NOT NULL, message INTEGER REFERENCES seat_messages(id), position INTEGER);
CREATE INDEX IF NOT EXISTS upload_messages ON uploads(message);
CREATE TABLE IF NOT EXISTS wallpapers (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, shape TEXT NOT NULL, ratio REAL NOT NULL, palette TEXT NOT NULL, size INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS seat_parts (
 message TEXT NOT NULL, position INTEGER NOT NULL, text TEXT NOT NULL, last INTEGER NOT NULL, at REAL NOT NULL,
 PRIMARY KEY(message,position));
CREATE TABLE IF NOT EXISTS context_sizes (
 space TEXT NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL, size INTEGER NOT NULL,
 at REAL NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(space,role,provider));
CREATE TABLE IF NOT EXISTS reports (
 id INTEGER PRIMARY KEY AUTOINCREMENT, space TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL,
 tasks TEXT NOT NULL, link TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, seen REAL);
CREATE TABLE IF NOT EXISTS report_pictures (
 report INTEGER NOT NULL REFERENCES reports(id), position INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
 sha256 TEXT NOT NULL, width INTEGER, height INTEGER, data BLOB NOT NULL, preview BLOB, PRIMARY KEY(report,position));
CREATE TABLE IF NOT EXISTS asks (
 id INTEGER PRIMARY KEY AUTOINCREMENT, seat TEXT NOT NULL, question TEXT NOT NULL, options TEXT NOT NULL, recommend INTEGER,
 why TEXT NOT NULL DEFAULT '', meanwhile TEXT NOT NULL DEFAULT '', waits TEXT NOT NULL DEFAULT '', costs TEXT NOT NULL DEFAULT '',
 public INTEGER NOT NULL DEFAULT 0, tasks TEXT NOT NULL, until REAL, at REAL NOT NULL, actor TEXT NOT NULL,
 board TEXT, cleared REAL, withdrawn REAL, choice INTEGER, words TEXT NOT NULL DEFAULT '', decided REAL, decider TEXT,
 message INTEGER REFERENCES seat_messages(id));
CREATE TABLE IF NOT EXISTS ask_pictures (
 ask INTEGER NOT NULL REFERENCES asks(id), position INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
 sha256 TEXT NOT NULL, width INTEGER, height INTEGER, data BLOB NOT NULL, preview BLOB, PRIMARY KEY(ask,position));
CREATE TABLE IF NOT EXISTS ask_later (entry TEXT PRIMARY KEY, seat TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ask_notes (
 id INTEGER PRIMARY KEY AUTOINCREMENT, entry TEXT NOT NULL, seat TEXT NOT NULL, owner INTEGER NOT NULL, about TEXT NOT NULL,
 text TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL, message INTEGER REFERENCES seat_messages(id));
CREATE TABLE IF NOT EXISTS briefs (
 id INTEGER PRIMARY KEY AUTOINCREMENT, space TEXT NOT NULL, goal TEXT NOT NULL, state TEXT NOT NULL, next TEXT NOT NULL,
 decided TEXT NOT NULL, holds TEXT NOT NULL, onward TEXT NOT NULL, at REAL NOT NULL, checked REAL NOT NULL, actor TEXT NOT NULL,
 digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS brief_reminders (space TEXT PRIMARY KEY, at REAL NOT NULL, text TEXT NOT NULL, sent REAL);
CREATE TABLE IF NOT EXISTS wait_reminders (space TEXT PRIMARY KEY, at REAL NOT NULL, text TEXT NOT NULL, sent REAL);
CREATE TABLE IF NOT EXISTS prompt_calls (at REAL NOT NULL, kind TEXT NOT NULL, ai TEXT NOT NULL, cached INTEGER NOT NULL, fresh INTEGER NOT NULL, written INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS prompt_calls_at ON prompt_calls(at);
CREATE TABLE IF NOT EXISTS shown (digest TEXT PRIMARY KEY, text TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shown_failed (digest TEXT PRIMARY KEY, asked TEXT NOT NULL, times INTEGER NOT NULL, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS mornings (day TEXT NOT NULL, space TEXT NOT NULL, lines TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(day,space));
CREATE TABLE IF NOT EXISTS morning_days (day TEXT PRIMARY KEY, asked REAL, report INTEGER REFERENCES reports(id));
CREATE TABLE IF NOT EXISTS owed (id INTEGER PRIMARY KEY AUTOINCREMENT, space TEXT NOT NULL, title TEXT NOT NULL, ask INTEGER, at REAL NOT NULL, closed REAL);
CREATE TABLE IF NOT EXISTS plugin_choices (id INTEGER PRIMARY KEY AUTOINCREMENT, plugin TEXT NOT NULL, parts TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_origins (
 space TEXT NOT NULL, task TEXT NOT NULL, message INTEGER REFERENCES seat_messages(id), at REAL NOT NULL,
 actor TEXT NOT NULL, PRIMARY KEY(space,task));
CREATE TABLE IF NOT EXISTS todos (
 id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, state TEXT NOT NULL, who TEXT NOT NULL, note TEXT NOT NULL,
 at REAL NOT NULL, started REAL, changed REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS todo_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT, todo INTEGER REFERENCES todos(id), message INTEGER REFERENCES seat_messages(id),
 state TEXT NOT NULL, who TEXT NOT NULL, note TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS todo_messages ON todo_log(message) WHERE message IS NOT NULL AND todo IS NOT NULL;
CREATE INDEX IF NOT EXISTS origin_messages ON task_origins(space,message,task) WHERE message IS NOT NULL;
CREATE TABLE IF NOT EXISTS helpers (
 seat TEXT NOT NULL, ident TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, started REAL NOT NULL, ended REAL,
 name TEXT NOT NULL DEFAULT '', PRIMARY KEY(seat,ident));
CREATE INDEX IF NOT EXISTS helpers_seat_ended ON helpers(seat,ended);
CREATE TABLE IF NOT EXISTS bridges (
 id TEXT PRIMARY KEY, parent TEXT NOT NULL, title TEXT NOT NULL, about TEXT NOT NULL, ai TEXT NOT NULL, state TEXT NOT NULL,
 sign REAL, opened REAL NOT NULL, closed REAL, changed REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS message_notes (
 message INTEGER PRIMARY KEY REFERENCES seat_messages(id), understood TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shifts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, seat TEXT NOT NULL, holder TEXT NOT NULL, state TEXT NOT NULL, why TEXT NOT NULL,
 at REAL NOT NULL, actor TEXT NOT NULL, began REAL, told REAL, tries INTEGER NOT NULL DEFAULT 0, thread TEXT, model TEXT,
 effort TEXT, brief TEXT);
CREATE INDEX IF NOT EXISTS shifts_seat ON shifts(seat,id);
CREATE TABLE IF NOT EXISTS session_health (
 ref TEXT PRIMARY KEY, space TEXT NOT NULL, chat TEXT, name TEXT NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL,
 model TEXT, task TEXT, started REAL, worked REAL, since REAL, busy REAL, changed REAL, ended REAL,
 compactions INTEGER, counted REAL);
CREATE INDEX IF NOT EXISTS session_health_live ON session_health(ended,changed);
CREATE INDEX IF NOT EXISTS session_health_chat ON session_health(chat) WHERE chat IS NOT NULL;
CREATE TABLE IF NOT EXISTS session_compactions (
 ref TEXT NOT NULL, at REAL NOT NULL, before INTEGER, after INTEGER, PRIMARY KEY(ref,at));
"""


class Problem(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def require(condition, message="Invalid input"):
    if not condition:
        raise Problem(400, message)


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def string(value, limit, required=False):
    require(isinstance(value, str) and len(value) <= limit and "\x00" not in value)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise Problem(400, "Invalid characters") from None
    require(not required or bool(value.strip()), "Please fill in what is required")
    return value


def validate(fields):
    require(not fields.keys() - FIELDS.keys())
    value = {**FIELDS, **fields}
    for k in ("title", "body", "project"):
        string(value[k], 100000 if k == "body" else 300, k == "title")
    require(value["status"] in STATUSES and value["priority"] in PRIORITIES)
    require(isinstance(value["tags"], list) and len(value["tags"]) <= 40)
    for tag in value["tags"]:
        string(tag, 80, True)
    if value["target"] != "":
        try:
            require(date.fromisoformat(value["target"]).isoformat() == value["target"])
        except (ValueError, TypeError):
            raise Problem(400, "The date is not valid") from None
    return value


def locked(exc, step):
    """Whether the wait for another writer ran out, so that nothing was stored. Logs only which step it was."""
    found = isinstance(exc, sqlite3.OperationalError) and (getattr(exc, "sqlite_errorcode", None) or 0) & 255 == sqlite3.SQLITE_BUSY
    if found:
        print("lock wait ran out:", step, file=sys.stderr, flush=True)
    return found


class Store:
    patience = 10  # Seconds to wait for another writer.
    threads = {}  # By file: what each thread has open there.
    open, opening = {}, threading.Lock()  # By device and inode: the file that stamp() reads. See there.

    def __init__(self, path):
        # The server and the chats (controller/seat.py) each have a Store of the same file, and one calls the other. The open read of a
        # thread belongs to the file, or an inner read waits as described in db() and everything stands still for `patience` seconds.
        self.path, self.reading = path, Store.threads.setdefault(os.path.abspath(path), threading.local())
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | machine.OURS, 0o600))
        except FileExistsError:
            # Never open an existing database here. Closing it again would drop every lock this process holds on
            # it, also those of a transaction in another thread, and other processes could write into that one.
            if machine.led_away(path):
                raise OSError(errno.ELOOP, "database path is a link") from None
            machine.owner_only(path)
        with self.db() as db:
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(seat_messages)")}
            # `handed` and `steered`: how far an owner message got into the session. See Log in controller/seat.py.
            # `said`: the owner's words before the page put them into English. Only the owner sees them, and `hub todo read`.
            # `author`: who wrote it, claude, codex or hub. An owner row of the hub is a note of its program to the controller. Empty in older rows, which are all from Claude.
            for name, kind in (("seat", "TEXT NOT NULL DEFAULT 'host'"), ("ref", "TEXT"), ("handed", "REAL"), ("handed_up", "REAL"), ("steered", "INTEGER"),
                               ("author", "TEXT"), ("said", "TEXT"), ("stopped", "REAL")):
                if name not in columns:
                    try:
                        db.execute(f"ALTER TABLE seat_messages ADD COLUMN {name} {kind}")
                    except sqlite3.OperationalError as exc:
                        # The service and the seats may start together after an update.
                        if "duplicate column" not in str(exc):
                            raise
            # Named addresses of a report, and commands of a question. An older version leaves the columns alone.
            for table, name in (("reports", "links"), ("asks", "runs")):
                if name not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    try:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT NOT NULL DEFAULT '[]'")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column" not in str(exc):
                            raise
            # The owner's words before the page put an answer or a question back into English, as `said` of seat_messages.
            for table in ("asks", "ask_notes"):
                if "said" not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    try:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN said TEXT NOT NULL DEFAULT ''")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column" not in str(exc):
                            raise
            # Every seat asks for its next message once a second.
            db.execute("CREATE INDEX IF NOT EXISTS seat_waiting ON seat_messages(seat,id) WHERE role='owner' AND delivered IS NULL")
            db.execute("CREATE INDEX IF NOT EXISTS seat_owner ON seat_messages(seat,id) WHERE role='owner' AND author IS NULL")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS seat_refs ON seat_messages(seat,ref) WHERE ref IS NOT NULL")
            db.execute("CREATE INDEX IF NOT EXISTS seat_history ON seat_messages(seat,id,role,final,at,stopped)")
            db.execute("CREATE INDEX IF NOT EXISTS seat_steered ON seat_messages(seat,delivered) WHERE role='owner' AND steered=1")
            db.execute("CREATE INDEX IF NOT EXISTS seat_origin ON seat_messages(seat,at,id) WHERE role='owner' AND author IS NULL")
            db.execute("CREATE INDEX IF NOT EXISTS seat_by_time ON seat_messages(role,at)")
            from .rules import seed
            seed(db)

    @contextmanager
    def db(self, write=False):
        # A read inside another block of this thread uses its connection. With one of its own it would wait behind a writer
        # that waits for the outer read to end, and all three would stand still until the patience runs out.
        outer = getattr(self.reading, "db", None)
        if outer and not write:
            yield outer
            return
        db = sqlite3.connect(self.path, timeout=self.patience)
        db.row_factory = sqlite3.Row
        inside = self.writing()
        try:
            with db:
                db.execute("PRAGMA foreign_keys=ON")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                self.reading.db, self.reading.write = db, inside or write
                yield db
        finally:
            self.reading.db, self.reading.write = outer, inside
            db.close()

    def stamp(self):
        """Changes with every write of any process, and costs next to nothing.

        The time of the file misses a second write within a few milliseconds, so SQLite's own count of the writes is read too, at byte 24.
        Opening the file does no harm, closing it would, see __init__. So each file is opened once and stays open as long as it exists."""
        if machine.WINDOWS:
            return machine.version(self.path)
        info = os.stat(self.path)
        file = Store.open.get((info.st_dev, info.st_ino))
        if file is None:
            with Store.opening:
                file = Store.open.get((info.st_dev, info.st_ino))
                if file is None:
                    # A deleted database has no other process that could still find it.
                    for key in [key for key, old in Store.open.items() if not os.fstat(old).st_nlink]:
                        os.close(Store.open.pop(key))
                    file = os.open(self.path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
                    info = os.fstat(file)  # Another file may have taken its place just now. One that is known already is never closed.
                    file = Store.open.setdefault((info.st_dev, info.st_ino), file)
        return info.st_ino, info.st_size, info.st_mtime_ns, os.pread(file, 4, 24)

    def writing(self):
        """Whether this thread is inside a transaction, so that it may see what no stamp tells."""
        return getattr(self.reading, "write", False)

    def backup(self, keep=7):
        """One complete copy a day beside the database, for a damaged file or a mistaken change."""
        folder = self.path.parent/"backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        copy = folder/f"hub-{date.today().isoformat()}.sqlite3"
        if not copy.exists():
            part = copy.with_suffix(".part")

            def clear():
                # A crash may have left a journal from an earlier copy with this name.
                for suffix in ("", "-journal", "-wal", "-shm"):
                    part.with_name(part.name+suffix).unlink(missing_ok=True)

            clear()
            os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            try:
                with closing(sqlite3.connect(part)) as target:
                    # Only the disposable file can skip sync. One pass avoids restarts on every seat heartbeat.
                    for setting in ("journal_mode=OFF", "synchronous=OFF", "locking_mode=EXCLUSIVE"):
                        target.execute("PRAGMA "+setting).fetchone()
                    with self.db() as db:
                        db.backup(target)
                    # Restoring a copy must never let a removed device in again. See hub/devices.py.
                    target.executescript("DROP TABLE IF EXISTS devices; DROP TABLE IF EXISTS device_code; DROP TABLE IF EXISTS device_home;")
                    if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise sqlite3.DatabaseError("backup is damaged")
                fd = os.open(part, os.O_RDWR | machine.OURS)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                part.rename(copy)
            finally:
                clear()
        for old in sorted(folder.glob("hub-????-??-??.sqlite3"))[:-keep]:
            old.unlink()
        return copy

    @staticmethod
    def plan(row):
        if not row:
            raise Problem(404, "There is no such plan")
        return {**json.loads(row["fields"]), **{k: row[k] for k in ("id", "version", "archived", "updated")}}

    def plans(self):
        with self.db() as db:
            return [self.plan(r) for r in db.execute("SELECT * FROM plans ORDER BY updated DESC,id DESC")]

    def detail(self, number):
        with self.db() as db:
            db.execute("BEGIN")
            item = self.plan(db.execute("SELECT * FROM plans WHERE id=?", (number,)).fetchone())
            rows = db.execute("SELECT * FROM audit WHERE plan_id=? ORDER BY version DESC", (number,))
            item["history"] = [{**dict(r), "before": json.loads(r["before"]), "after": json.loads(r["after"])} for r in rows]
        item["html"] = render(item["body"])
        item["checklist"] = progress(item["body"])
        return item

    def save(self, actor, fields, *, key=None, number=None, version=None, archive=None):
        now = time.time()
        with self.db(True) as db:
            before = None
            if number is None:
                string(key, 200, True)
                value = validate(fields)
                row = db.execute("SELECT * FROM plans WHERE idem=?", (key,)).fetchone()
                if row:
                    if row["initial"] != dump(value):
                        raise Problem(409, "This key was already used for something else")
                    return self.plan(row)
                number = db.execute("INSERT INTO plans VALUES(NULL,?,?,?,1,0,?)",
                                    (key, dump(value), dump(value), now)).lastrowid
            else:
                before = self.plan(db.execute("SELECT * FROM plans WHERE id=?", (number,)).fetchone())
                if type(version) is not int or version != before["version"]:
                    raise Problem(409, "It was changed somewhere else")
                require(archive is None or isinstance(archive, bool))
                value = validate({**{k: before[k] for k in FIELDS}, **fields})
                db.execute("UPDATE plans SET fields=?,version=version+1,archived=?,updated=? WHERE id=?",
                           (dump(value), before["archived"] if archive is None else archive, now, number))
            after = self.plan(db.execute("SELECT * FROM plans WHERE id=?", (number,)).fetchone())
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?)",
                       (number, actor, now, after["version"], dump(before), dump(after)))
            return after

    def requests(self):
        with self.db() as db:
            return [{**json.loads(r["fields"]), **{k: r[k] for k in ("id", "actor", "status", "updated")}}
                    for r in db.execute("SELECT * FROM requests ORDER BY updated DESC")]

    def request_add(self, actor, fields):
        require(fields.keys() == set(REQUEST_FIELDS))
        for value in fields.values():
            string(value, 3000, True)
        with self.db(True) as db:
            return db.execute("INSERT INTO requests VALUES(NULL,?,?,?,?)",
                              (dump(fields), REQUEST_STATES[0], actor, time.time())).lastrowid

    def request_status(self, number, status):
        require(status in REQUEST_STATES)
        with self.db(True) as db:
            if not db.execute("UPDATE requests SET status=?,updated=? WHERE id=?", (status,time.time(),number)).rowcount:
                raise Problem(404, "There is no such request")

    def cache(self, name):
        with self.db() as db:
            row = db.execute("SELECT at,value FROM cache WHERE name=?", (name,)).fetchone()
            return (row["at"], json.loads(row["value"])) if row else (None, None)

    def cached(self, name):
        """When this was stored and whether it holds anything, without loading it."""
        with self.db() as db:
            row = db.execute("SELECT at,value<>'null' FROM cache WHERE name=?", (name,)).fetchone()
            return (row[0], bool(row[1])) if row else (None, False)

    def cache_put(self, name, at, value):
        with self.db(True) as db:
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (name, at, dump(value)))

    def claim_index(self, name, value):
        """First observation wins, across clients and service restarts."""
        with self.db(True) as db:
            if isinstance(value, dict) and value.get("action") == "review":
                old = db.execute("SELECT value FROM cache WHERE name=?", (name,)).fetchone()
                if old:
                    return json.loads(old["value"])
                count = db.execute("""SELECT count(*) FROM cache WHERE name GLOB ?
                    AND json_extract(value,'$.action')='review' AND json_extract(value,'$.id')=?
                    AND json_extract(value,'$.pin')=?""",
                    ("coord/"+value["space"]+"/*",value["id"],value["pin"])).fetchone()[0]
                require(count < 2, "This version was already sent for review twice. Please check the project’s workbench")
            if not db.execute("INSERT OR IGNORE INTO cache VALUES(?,?,?)",
                              (name, time.time(), dump(value))).rowcount:
                return json.loads(db.execute("SELECT value FROM cache WHERE name=?", (name,)).fetchone()[0])

    def pin_versions(self, space, pairs):
        """Remember only the first fingerprint for each native revision and review."""
        if not pairs:
            return {}
        def known(db):
            return {r["name"]:json.loads(r["value"]) for r in db.execute(
                "SELECT name,value FROM cache WHERE name GLOB ?", ("frozen/"+space+"/*",))}
        # Every page poll comes here and nearly none brings a new pin. Do not take the write lock for those.
        with self.db() as db:
            fixed = known(db)
        if all(name in fixed for name,_ in pairs):
            return fixed
        with self.db(True) as db:
            db.executemany("INSERT OR IGNORE INTO cache VALUES(?,?,?)",
                           ((name,time.time(),dump(value)) for name,value in pairs))
            return known(db)

    def release_index(self, name):
        # Release only a failed transport reservation, never a sent or uncertain request.
        with self.db(True) as db:
            if name.startswith("receipt/"):
                db.execute("DELETE FROM cache WHERE name=?", (name,))
                return
            db.execute("DELETE FROM cache WHERE name=? AND name GLOB 'coord/*' AND json_extract(value,'$.delivery')='unknown'", (name,))

    def task_links(self, space):
        with self.db() as db:
            return [json.loads(r["value"]) for r in db.execute(
                "SELECT value FROM cache WHERE name GLOB ? ORDER BY at DESC", ("coord/"+space+"/*",))]

    def size_put(self, name, day, at, size, folders):
        with self.db(True) as db:
            db.execute("INSERT OR REPLACE INTO sizes VALUES(?,?,?,?,?)", (name, day, at, size, dump(folders)))

    def size_attempts(self):
        with self.db() as db:
            return {r["name"][3:]: {"attempt_at": r["at"], "state": json.loads(r["value"])}
                    for r in db.execute("SELECT * FROM cache WHERE name LIKE 'du/%'")}

    def sizes(self):
        with self.db() as db:
            rows = db.execute("""SELECT s.*, (SELECT p.bytes FROM sizes p WHERE p.project=s.project
                AND p.at<=s.at-604800 ORDER BY p.at DESC LIMIT 1) AS base,
                (SELECT max(p.at) FROM sizes p WHERE p.project=s.project AND p.at<=s.at-604800) AS base_at
                FROM sizes s WHERE day=(SELECT max(day) FROM sizes WHERE project=s.project)""")
            return {r["project"]: {"at": r["at"], "bytes": r["bytes"], "folders": json.loads(r["folders"]),
                                   "base_at": r["base_at"], "growth": None if r["base"] is None else r["bytes"]-r["base"]}
                    for r in rows}
