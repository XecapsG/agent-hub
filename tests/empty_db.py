"""Separate test files from one empty database per test process."""
from functools import cache
from pathlib import Path
import tempfile

from hub.store import Store


@cache
def empty():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"empty.sqlite3"
        Store(path)
        return path.read_bytes()


def fresh(path):
    data = empty()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(data)
    return path


def fresh_store(path):
    return Store(fresh(path))
