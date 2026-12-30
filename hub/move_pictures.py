"""Offline host command. Check the Hub's pictures, or move old ones with --move."""
import argparse
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
import stat

from . import objects
from .store import CHAT_SPACE

DATABASE = Path(__file__).resolve().parents[1]/"data/hub.sqlite3"


def integrity(db):
    if db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.DatabaseError("Damaged database")


def run(path, *, move=False):
    from ops.second_copy import PICTURE_COLUMNS
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1 or path.resolve() != path.absolute():
        raise OSError("Expected one existing Hub database")
    count = size = 0
    with closing(sqlite3.connect(path.absolute().as_uri()+("?mode=rw" if move else "?mode=ro"), uri=True, timeout=0)) as db:
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise sqlite3.DatabaseError("Need a clean rollback journal")
        if move:
            # Files, rollback journal and space to repack. Keep the lock through VACUUM.
            if shutil.disk_usage(path.parent).free < 3*info.st_size + CHAT_SPACE:
                raise OSError("Not enough space to move pictures")
            db.execute("PRAGMA synchronous=EXTRA")
            db.execute("PRAGMA locking_mode=EXCLUSIVE")
        with db:
            db.execute("BEGIN EXCLUSIVE" if move else "BEGIN")
            integrity(db)
            objects.check(db, path.parent)
            for table, column, checksum in PICTURE_COLUMNS:
                # Freeze only metadata. Never walk a cursor across its own updates.
                rows = db.execute(f"SELECT rowid,length({column}) FROM {table} WHERE typeof({column})='blob'").fetchall()
                for number, length in rows:
                    if length > objects.LIMIT:
                        raise sqlite3.DatabaseError("Oversized picture")
                    data, expected = db.execute(f"SELECT {column},{checksum or 'NULL'} FROM {table} "
                                                "WHERE rowid=?", (number,)).fetchone()
                    if checksum and sha256(data).hexdigest() != expected:
                        raise sqlite3.DatabaseError("Bad original picture")
                    count += 1
                    size += length
                    if move:
                        key = objects.put(path.parent, data)
                        db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (key, number))
            if move:
                objects.check(db, path.parent)
        # SQLite copies free pages too. A stop after commit can leave just this step to do.
        if move and (count or db.execute("PRAGMA freelist_count").fetchone()[0]):
            db.execute("VACUUM")
            integrity(db)
    return count, size


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--move", action="store_true", help="Run only with all writers stopped and a verified backup")
    args = parser.parse_args()
    if not objects.APART:
        raise SystemExit("On Windows the database keeps the pictures itself. Nothing to move.")
    try:
        count, size = run(DATABASE, move=args.move)
    except (OSError, sqlite3.Error) as exc:
        raise SystemExit(f"Stopped ({type(exc).__name__}). Keep the database, its journal and all picture files. "
                         "Check locks, space, permissions and checksums.") from None
    print("Moved" if args.move else "Checked", count, "inline pictures and previews,", size, "bytes.")


if __name__ == "__main__":
    main()
