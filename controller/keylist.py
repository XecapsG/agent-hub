"""Where keys lie in a big project, from the last search. Nothing is taken on trust: every folder that was there is looked at again.

A folder's change time moves with each name that comes, goes or is replaced in it, and no program can set it back. So a folder with the same
one holds the same names as before. Only folders that changed are read again, and a new one is searched as a whole. The first search
of a very large project takes a while, later ones are fast.

It runs as a program of its own: it divides itself among several processes, which a seat with its threads must not do."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from fnmatch import translate
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

FORM = 1  # Of the file. Another one is made anew.
AGE = 86400  # After a day the whole project is searched again, beside the work.
RECENT = 5*10**9  # A folder that changed this shortly before the search may change again within one tick of the clock. It is read again.
PATIENCE = 300
LATER = "folders (later)"  # The thread that searches beside the work.
HELPERS = 8
LEVELS, PIECE, SEARCHES = 4, 4, 16  # As in windows.py: the first levels are read here, what lies below them is given out piece by piece.
known, base = [], b""  # What the processes share.


def search(root, folder, more, kept, whole=False):
    """For a seat: the same places as windows.keys(), with the list of the last time in the file `kept`."""
    from .windows import PUBLIC, hollow
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), str(root), str(folder), str(kept), *["whole"]*whole],
                          input=json.dumps(list(more)), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="surrogateescape", timeout=PATIENCE,
                          env={**os.environ, "LC_ALL": "C.UTF-8"})
    if done.returncode:
        raise ValueError("the search for keys did not finish")
    return [path for path in map(Path, done.stdout.split("\0")[:-1]) if path.name.lower() not in PUBLIC and not hollow(path)]


def old(path):
    """How old the last whole search is. Without one: older than any."""
    try:
        with open(path, "rb") as file:
            return time.time()-json.loads(file.readline())["whole"]
    except (OSError, ValueError, KeyError, TypeError):
        return float("inf")


class Search:
    def __init__(self, root, folder, more):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from controller.windows import KEY_NAMES, KEYS
        self.root, self.folder, self.began = os.fsencode(root), os.fsencode(folder), time.time_ns()
        self.names = [*KEYS, *more]
        self.any, self.file = (re.compile("|".join(translate(name.lower()) for name in names)).match for names in (self.names, KEY_NAMES))
        self.single = KEY_NAMES
        self.found, self.times = set(), {}  # Closed places, and the change time of each folder that was read.

    def note(self, path, changed):
        self.times[path] = 0 if changed > self.began-RECENT else changed

    def read(self, path):
        """One folder: note its keys, return the folders in it. The time comes first, so a later change shows the next time."""
        try:
            at = os.lstat(path)
            if not stat.S_ISDIR(at.st_mode):
                return []
            with os.scandir(path) as entries:
                entries = list(entries)
        except FileNotFoundError:
            return []
        self.note(path, at.st_ctime_ns)
        below = []
        for entry in entries:
            if entry.path == self.folder or entry.name == b"node_modules":
                continue
            inner, name = entry.is_dir(follow_symlinks=False), os.fsdecode(entry.name).lower()
            if self.any(name) or not inner and self.file(name):
                self.found.add(entry.path)
            elif inner:
                below.append(entry.path)
        return below

    def all(self, places):
        """Everything below these folders and themselves."""
        for _ in range(LEVELS):
            places = [inner for path in places for inner in self.read(path)]
        any_, single = ([part for name in names for part in ("-o", "-iname", name)][1:] for names in (self.names, self.single))

        def part(paths):
            done = subprocess.run(["find", *paths, "(", "-path", self.folder, "-o", "-name", "node_modules", ")", "-prune", "-o",
                                   "(", *any_, "-o", "!", "-type", "d", "(", *single, ")", ")", "-printf", r"k%p\0", "-prune", "-o",
                                   "-type", "d", "-printf", r"%C@ %p\0"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=PATIENCE, env={**os.environ, "LC_ALL": "C"})
            # As in windows.keys(): what went away meanwhile holds no key, a folder that nobody may look into could.
            if any(not line.endswith(b": No such file or directory") for line in done.stderr.splitlines()) or done.returncode not in (0, 1):
                raise ValueError("the search for keys did not finish")
            return done.stdout
        piece = min(32, max(PIECE, -(-len(places)//(4*SEARCHES))))
        with ThreadPoolExecutor(SEARCHES) as pool:
            for out in pool.map(part, [places[at:at+piece] for at in range(0, len(places), piece)]):
                for row in out.split(b"\0")[:-1]:
                    if row[:1] == b"k":
                        self.found.add(row[1:])
                    else:
                        at, _, path = row.partition(b" ")
                        whole, _, rest = at.partition(b".")
                        self.note(path, int(whole)*10**9+int(rest[:9].ljust(9, b"0")))


def same(span):
    """Which of these folders are no longer as they were. In a process of its own."""
    top, changed = os.open(base, os.O_RDONLY | os.O_DIRECTORY), []
    names, times = known
    for number in range(*span):
        try:
            if os.lstat(names[number] or b".", dir_fd=top).st_ctime_ns != times[number]:
                changed.append(number)
        except (FileNotFoundError, NotADirectoryError):
            changed.append(number)
    os.close(top)
    return changed


def load(path):
    with open(path, "rb") as file:
        head = json.loads(file.readline())
        times = array("q")
        times.frombytes(file.read(8*head["folders"]))
        names = file.read().split(b"\0")
    if head["form"] != FORM or len(names) != len(times) != 0:
        raise ValueError
    return head, times, names


def save(path, head, times, names):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    new = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(json.dumps(head).encode()+b"\n")
            file.write(times.tobytes())
            file.write(b"\0".join(names))
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def main(root, folder, kept, *whole):
    global known, base
    more, kept = json.load(sys.stdin), Path(kept)
    look, base = Search(root, folder, more), os.fsencode(root)
    cut = len(base)+1
    asked = hashlib.sha256(json.dumps([str(root), str(folder), look.names, list(look.single)]).encode()).hexdigest()  # The names themselves stay out.
    try:
        if whole:
            raise ValueError
        head, times, names = load(kept)
        if head["asked"] != asked:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        look.all([base])
        head, times, names = {"form": FORM, "asked": asked, "whole": look.began/1e9}, array("q"), []
        moved = False
    else:
        known = names, times
        step = max(1, -(-len(names)//(8*HELPERS)))
        import multiprocessing
        with multiprocessing.get_context("fork").Pool(HELPERS) as pool:
            changed = [number for part in pool.imap(same, [(at, min(at+step, len(names))) for at in range(0, len(names), step)]) for number in part]
        moved = bool(changed)
        if moved:
            there, again = set(names), {names[number] for number in changed}
            new = [inner for name in again for inner in look.read(base+b"/"+name if name else base) if inner[cut:] not in there]
            look.all(new)
            left = [number for number in range(len(names)) if names[number] not in again]
            times, names = array("q", [times[number] for number in left]), [names[number] for number in left]
            gone = again.__contains__
        else:
            gone = lambda name: False
        # A key in a folder that did not change is still there.
        look.found |= {path for path in map(os.fsencode, head["found"]) if not gone(os.path.dirname(path)[cut:])}
    if moved or not names:
        for path, at in look.times.items():
            names.append(path[cut:])
            times.append(at)
    head.update(folders=len(names), found=sorted(map(os.fsdecode, look.found)))
    if moved or look.times:
        save(kept, head, times, names)
    sys.stdout.buffer.write(b"".join(path+b"\0" for path in sorted(look.found)))


if __name__ == "__main__":
    main(*sys.argv[1:])
