"""Read files of other projects without changing them: JSON, and SQLite without creating or updating its WAL sidecars."""
import ctypes
import json
import os
import platform
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor

from . import machine

# Errors a reader may encounter on an incomplete project board.
BROKEN = (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError, OverflowError)


def read_json(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 8*1024*1024 or path.resolve() != path:
        raise ValueError("invalid rules source")
    return json.loads(path.read_text(encoding="utf-8"))


def file_state(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def restrict_sqlite_writes():
    # Landlock applies to this dedicated reader thread only. SQLite will open
    # an existing WAL index read-only when its read-write open is denied.
    if machine.WINDOWS or platform.machine() not in ("x86_64", "aarch64"):
        raise OSError("Unsupported Landlock syscall architecture")
    libc = ctypes.CDLL(None, use_errno=True)
    create_ruleset, restrict_self = 444, 446
    abi = libc.syscall(create_ruleset, None, 0, 1)
    if abi < 1:
        raise OSError("Read-only WAL access unavailable")
    # WRITE_FILE, REMOVE_FILE, MAKE_REG, and (since ABI 3) TRUNCATE.
    mask = (1 << 1) | (1 << 5) | (1 << 8)
    if abi >= 3:
        mask |= 1 << 14
    rules = ctypes.c_uint64(mask)
    fd = libc.syscall(create_ruleset, ctypes.byref(rules), ctypes.sizeof(rules), 0)
    if fd < 0:
        raise OSError("Cannot create read-only filesystem rules")
    try:
        if libc.prctl(38, 1, 0, 0, 0) or libc.syscall(restrict_self, fd, 0):
            raise OSError("Cannot confine SQLite reader")
    finally:
        os.close(fd)


def only(columns):
    """An authorizer for a file that also holds private text: SQLite refuses every column, table and function not named here."""
    def check(action, first, second, *_):
        fine = (action == sqlite3.SQLITE_SELECT or action == sqlite3.SQLITE_READ and second in columns.get(first, ()) or
                action == sqlite3.SQLITE_FUNCTION and second in ("count", "min", "max", "sum"))
        return sqlite3.SQLITE_OK if fine else sqlite3.SQLITE_DENY
    return check


def read_rows(path, sql, params=(), columns=None):
    """Rows of another program's file. With `columns`, a dict of names by table, the query can touch nothing else."""
    path = path.resolve()
    uri = path.as_uri()+"?mode=ro"
    wal = path.with_name(path.name+"-wal")
    journal = path.with_name(path.name+"-journal")

    def query(uri):
        db = sqlite3.connect(uri, uri=True, timeout=1)
        try:
            if columns is not None:
                db.set_authorizer(only(columns))
            return db.execute(sql, params).fetchall()
        finally:
            db.close()

    def active_read():
        restrict_sqlite_writes()
        return query(uri)

    # A quiescent file needs no shared memory or locks. Verify its identity
    # and journal state across the read to detect a concurrent writer.
    def state():
        return file_state(path), file_state(wal), file_state(journal)

    before = state()
    if before[0] is None:
        raise FileNotFoundError(path)
    if not any(sidecar and sidecar[1] for sidecar in before[1:]):
        try:
            result = query(uri+"&immutable=1")
            if state() == before:
                return result
        except sqlite3.Error as exc:
            code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
            if state() == before and code not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_IOERR):
                raise

    with ThreadPoolExecutor(max_workers=1) as reader:
        return reader.submit(active_read).result()
