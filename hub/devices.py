"""The devices that may open the Hub when config/hub.json says `sign_in: device`, and the one code that lets a new one in.

A device is a browser that keeps a random key of 256 bits in a cookie. Here lies only the hash of the key. Nothing about the
computer itself is measured. A code is made in the terminal of the server or on a device that is signed in. It works once and for ten
minutes, and a new one replaces it. The first eight letters are its name, the other four its secret, and five wrong secrets, whoever sent
them, end the code. That stops somebody who has read a part of it from trying the rest. Somebody who knows nothing would have to
hit one name among 2^40 to end a code, and one code among 2^60 to come in. So nobody has to wait after wrong tries: a server answers about
2^20 of them in ten minutes. What remains is that they cost it work, and that whoever saw the first eight letters can end this one code.
controller/door.py brings all this to the browser. docs/security.md says what it protects against and what not.
"""
from contextlib import contextmanager
import hashlib
import hmac
import secrets
import time

from .store import Problem, require

LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Without I, L, O and U, which are read as something else.
READ_AS = str.maketrans("OIL", "011", " -")
LIFE, TRIES, NAME = 600, 5, 8  # Seconds that a code lives, wrong secrets that end it, and letters of its name.
GONE = "Device signed out or removed. Request blocked. Sign in again."
# Not part of hub/store.py: a server with another way to sign in never has these tables.
TABLES = """
CREATE TABLE IF NOT EXISTS devices (
 id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL, made REAL NOT NULL, used REAL NOT NULL);
CREATE TABLE IF NOT EXISTS device_code (
 one INTEGER PRIMARY KEY CHECK(one=1), name TEXT NOT NULL, secret TEXT NOT NULL, made REAL NOT NULL, up REAL NOT NULL, wrong INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS device_home (one INTEGER PRIMARY KEY CHECK(one=1), name TEXT NOT NULL);
"""
SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("CrOS", "Chromebook"), ("Mac OS X", "Mac"), ("Linux", "Linux"))
BROWSERS = (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"), ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


def prepare(store):
    """Makes the tables. Gives a random name of this installation, for the cookie: two servers may be called the same and be reached at
    the same address, one after the other, through a tunnel."""
    with store.db() as db:
        db.executescript(TABLES)
        found = db.execute("SELECT name FROM device_home").fetchone()
    if not found:
        with store.db(True) as db:
            db.execute("INSERT OR IGNORE INTO device_home VALUES(1,?)", (secrets.token_hex(4),))
            found = db.execute("SELECT name FROM device_home").fetchone()
    return found["name"]


@contextmanager
def writing(store, by):
    """A change that a device asks for. Whether the device is still there is looked up in the same step, so whoever is being removed cannot
    leave anything behind. `by`: its id, or None for the terminal."""
    with store.db(True) as db:
        if by is not None and not db.execute("SELECT 1 FROM devices WHERE id=?", (by,)).fetchone():
            raise Problem(401, GONE)
        yield db


def digest(text):
    """Enough for random keys. It would be too fast for a password that a person thought of."""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def up():
    """Seconds since the computer started, the same for every process. Nobody can set this clock."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def fresh(code):
    # The usual clock is asked as well, for a code from before a restart of the computer.
    return bool(code) and 0 <= up()-code["up"] < LIFE and time.time()-code["made"] < LIFE


def make_code(store, by=None):
    return issue(store, by)[0]


def issue(store, by):
    letters = "".join(secrets.choice(LETTERS) for _ in range(12))
    with writing(store, by) as db:
        made = time.time()
        db.execute("INSERT OR REPLACE INTO device_code VALUES(1,?,?,?,?,0)", (letters[:NAME], digest(letters), made, up()))
    return "-".join((letters[:4], letters[4:8], letters[8:])), made


def waiting(store):
    """Whether a code waits to be used."""
    return pending_since(store) is not None


def pending_since(store):
    with store.db() as db:
        code = db.execute("SELECT * FROM device_code").fetchone()
        return code["made"] if fresh(code) else None


def redeem(store, code, agent, old=()):
    """The key of a new device for a right code, else None. `old`: keys that this browser had, which end with it."""
    letters = code.upper().translate(READ_AS)
    ask = "SELECT * FROM device_code WHERE name=?", (letters[:NAME],)
    with store.db() as db:
        if not fresh(db.execute(*ask).fetchone()):
            return None  # Without a write, so that nobody can keep the database busy with guesses.
    with store.db(True) as db:
        found = db.execute(*ask).fetchone()
        if not fresh(found):
            return None
        if not hmac.compare_digest(found["secret"], digest(letters)):
            db.execute("UPDATE device_code SET wrong=wrong+1")
            db.execute("DELETE FROM device_code WHERE wrong>=?", (TRIES,))
            return None
        db.execute("DELETE FROM device_code")
        db.executemany("DELETE FROM devices WHERE key=?", [(digest(key),) for key in old])
        key, now = secrets.token_urlsafe(32), time.time()
        db.execute("INSERT INTO devices(key,name,made,used) VALUES(?,?,?,?)", (digest(key), describe(agent), now, now))
        return key


def describe(agent):
    """Browser and system in plain words, from what the browser says about itself."""
    parts = [next((word for mark, word in table if mark in agent), None) for table in (BROWSERS, SYSTEMS)]
    return " · ".join(filter(None, parts)) or "Unnamed browser"


def find(store, mark):
    with store.db() as db:
        return db.execute("SELECT * FROM devices WHERE key=?", (mark,)).fetchone()


def marks(store):
    with store.db() as db:
        return {row["key"] for row in db.execute("SELECT key FROM devices")}


def listing(store, here=None):
    with store.db() as db:
        rows = db.execute("SELECT id,name,made,used FROM devices ORDER BY used DESC,id DESC").fetchall()
    return [{**dict(row), "here": row["id"] == here} for row in rows]


def used(store, times):
    with store.db(True) as db:
        db.executemany("UPDATE devices SET used=? WHERE id=?", [(at, number) for number, at in times.items()])


def numbered(number):
    require(type(number) is int and 0 < number < 2**63)  # What the database can hold.
    return number


def rename(store, number, name, by=None):
    numbered(number)
    require(isinstance(name, str) and 0 < len(name.strip()) <= 40 and name.isprintable(), "Name not saved. Enter 1 to 40 characters.")
    with writing(store, by) as db:
        db.execute("UPDATE devices SET name=? WHERE id=?", (name.strip(), number))


def remove(store, number=None, by=None):
    """One device, or all of them. A code that waits ends as well, because whoever is thrown out may have made it."""
    if number is not None:
        numbered(number)
    with writing(store, by) as db:
        if number is None:
            db.execute("DELETE FROM devices")
        elif not db.execute("DELETE FROM devices WHERE id=?", (number,)).rowcount:
            return  # Another tab removed it already. A later link belongs to a new sign-in.
        db.execute("DELETE FROM device_code")
