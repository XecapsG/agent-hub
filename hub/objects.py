"""Immutable pictures beside a Hub database. BLOB means old bytes, TEXT means a SHA-256 name."""
from contextlib import contextmanager
from hashlib import sha256
import os
import re
import stat
from uuid import uuid4

# Originals are at most 8 MiB. Allow the thumbnailer's full input limit too.
LIMIT = 16*1024*1024
FOLDER = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW


def private(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("Expected private picture storage")


@contextmanager
def directory(parent, create=False):
    base = os.open(parent, FOLDER)
    try:
        if create:
            try:
                os.mkdir("objects", 0o700, dir_fd=base)
            except FileExistsError:
                pass
            os.fsync(base)  # A previous process may have stopped just after mkdir.
        folder = os.open("objects", FOLDER, dir_fd=base)
        try:
            private(os.fstat(folder))
            yield folder
        finally:
            os.close(folder)
    finally:
        os.close(base)


def read(folder, key, head=None):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
        raise OSError("Bad picture reference")
    fd = os.open(key, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        private(info)
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise OSError("Bad picture file")
        if head is not None:  # Dimensions only. Never send these bytes.
            return source.read(head)
        data = source.read(info.st_size+1)
        if len(data) != info.st_size or sha256(data).hexdigest() != key:
            raise OSError("Picture checksum mismatch")
        return data


def get(parent, value, head=None):
    if isinstance(value, bytes):
        return value[:head]
    with directory(parent) as folder:
        return read(folder, value, head)


def put(parent, data):
    """Publish without replacement. Even on a retry, verify and sync before SQLite can commit."""
    key = sha256(data).hexdigest()
    if len(data) > LIMIT:
        raise OSError("Picture too large")
    with directory(parent, True) as folder:
        try:
            os.stat(key, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            part = "."+uuid4().hex
            fd = os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(fd)
                try:
                    os.link(part, key, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
                except FileExistsError:
                    pass
            finally:
                os.unlink(part, dir_fd=folder)
        read(folder, key)
        os.fsync(folder)
    return key


def unchanged(parent, verified):
    """The database stamp alone cannot vouch for the files it names."""
    from ops.second_copy import stamp
    if not verified:
        return True
    try:
        with directory(parent) as folder:
            return all(stamp(os.stat(key, dir_fd=folder, follow_symlinks=False)) == before
                       for key, before in verified.items())
    except FileNotFoundError:
        return False


def check(db, parent, *, source=None):
    """A new day pins one hard link per distinct picture, shared by all days."""
    from ops.second_copy import picture_keys, stamp
    keys = picture_keys(db)
    if not keys:
        return {}
    with directory(parent, source is not None) as folder:
        if source is None:
            verified = {}
            for key in keys:
                verified[key] = stamp(os.stat(key, dir_fd=folder, follow_symlinks=False))
                read(folder, key)
            return verified
        with directory(source) as live:
            for key in keys:
                before = os.stat(key, dir_fd=live, follow_symlinks=False)
                read(live, key)
                try:
                    os.link(key, key, src_dir_fd=live, dst_dir_fd=folder, follow_symlinks=False)
                except FileExistsError:
                    pass
                # A restored copy can have its own inode. Check that one too.
                if not os.path.samestat(before, os.stat(key, dir_fd=folder, follow_symlinks=False)):
                    read(folder, key)
            os.fsync(folder)
