"""Apply the locks that the owner opened to Codex's sandbox, and try what works there: python3 -B -m controller.tryout PROJECT

The check starts no model and no turn. It runs the same short commands without any limits and, for Codex, in its real sandbox with the
locks as they are now. So a cross says whether a lock causes it. Results go into the Hub's cache, for the page (hub/locks.py).
"""
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
import glob
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

from hub import locks, shifts
from hub.names import ORIGIN
from hub.targets import TARGETS
from . import keylist, windows
from hub.words import many

PATIENCE = 60  # Seconds for the search for keys in a place that the owner opened. Without an end it stays closed.
# One line for each thing: its name and yes, no or none. All at once, so that a dead network does not add up. The arguments are the
# repositories inside the project. Without one of its own Codex's sandbox shows an empty .git there, so its HEAD counts.
SCRIPT = r"""
try() { name=$1; shift; if timeout 10 "$@" >/dev/null 2>&1; then echo "$name yes"; else echo "$name no"; fi; }
try write bash -c 'test -w . && { [ ! -f .git/HEAD ] || (: >>.git/HEAD); }' &
repo=; for name in . "$@"; do if [ -z "$repo" ] && { [ -f "$name/.git/HEAD" ] || [ -f "$name/.git" ]; }; then repo=$name; fi; done
if [ -n "$repo" ]; then try git git -C "$repo" hash-object -w --stdin & else echo "git none"; fi
try network bash -c 'exec 3<>/dev/tcp/github.com/443' &
if command -v systemd-run >/dev/null; then try service systemd-run --user --wait --pipe --collect -q true & else echo "service none"; fi
wait
echo done
"""
HELPERS = ("codex", "claude", "neon")
FRESH = 900  # So long after a change of controller a cross is told in the chat.


# ---- used by controller/stand_in.py at each start

def open_up(store, target, number, place):
    """Note in the place what the owner opened for this duty, and look for keys in what lies outside the project."""
    wished = locks.wished(store, target, number)
    place["open"] = locks.opened(store, target, number) if wished else wished
    place["more"], place["held"], late = [], [], sorted(wished-place["open"])
    for lock in sorted(place["open"]):
        for way in locks.ways(target, (lock,)):
            held = inside(lock, way, target)
            if held is None:
                late.append(lock)
            else:
                place["more"].append(way)
                place["held"] += held
    # What was ordered since the last start of this duty. The seat tells Codex once, see begin().
    former, orders = store.cache(locks.SEAT+target)[1] or {}, locks.ordered(store, target, number)
    known = former.get("shift") == number
    place["tell"] = {lock: message for lock, message in orders.items() if known and (lock not in former["open"] or lock in former.get("tell", ()))}
    store.cache_put(locks.SEAT+target, time.time(), {"shift": number, "open": sorted(wished), "late": late, "tell": sorted(place["tell"])})
    return wished


def weigh(store, target, place):
    """Note how much of the room for limits this project takes. The page and `bin/hub health` warn before a start is refused."""
    if store and "size" in place:
        store.cache_put(locks.SIZE+target, time.time(), place["size"])


def inside(lock, way, place_of="host"):
    """What stays shut in a place outside the project: its keys, and what that project closes itself. None: not found out in time, so it stays closed."""
    found = queue.Queue()

    def look():
        try:
            if way.is_file():
                return found.put([])
            if lock.startswith("once:") and locks.matching(place_of, str(way)) == "keys":
                return found.put([])  # A folder of sign-ins that was named as one.
            other = locks.home_of(place_of, way) if lock.startswith("once:") else None
            folder = other.folder.resolve() if other else way
            names, paths = windows.own_list(folder) or ((), ())
            rows = [*windows.keys(way, way/".codex-own", names), *paths]
            if other:  # What that project closes itself stays shut in a folder of it, too.
                rows += [path for row in locks.groups(other.id).values() for name in row["paths"] if not name.startswith("/") for path in folder.glob(name)]
                rows = [path for path in rows if Path(path) != way and Path(path).is_relative_to(way)]
            if lock.startswith("project:"):
                for row in locks.groups(lock[8:]).values():
                    rows += [path for name in row["paths"] if not name.startswith("/") for path in way.glob(name)]
            found.put(rows)
        except (OSError, ValueError, subprocess.SubprocessError):
            found.put(None)
    threading.Thread(target=look, daemon=True).start()
    try:
        return found.get(timeout=PATIENCE)
    except queue.Empty:
        return None


def lent(target, role, place):
    return locks.lent(target, role, place.get("open"), place.get("more", ()))


def sieve(target, place, names, paths, rows):
    """What stays shut of the project's own list and of the keys. Once the owner opened that list, a name counts only as far as it is a key too.
    Once the owner opened what only looks like a key, the list still counts."""
    open_ = place.get("open") or ()
    own, same = locks.own_open(target, open_), "alike" in open_
    if not own and not same:
        return [*paths, *rows]

    def shut(path):
        if not own and any(fnmatchcase(path.name.lower(), name.lower()) for name in names):
            return True
        return locks.keylike(target, path) and not (same and locks.sort(target, path.resolve()) == "alike")  # A link counts as what it leads to.
    return [*(() if own else paths), *filter(shut, rows)]


def single(target, place, found):
    """Take the single places that the owner ordered open out of what is shut. In such a folder its keys stay shut, unless it was closed as one."""
    for path in locks.singles(place.get("open")):
        found.discard(path)
        if path.is_dir() and not locks.keylike(target, path):
            try:
                sealed, _ = windows.own_list(TARGETS[target].folder.resolve()) or ((), ())
                rows = {Path(key) for key in windows.keys(path, path/".codex-own", sealed)}
                exam = locks.matching(target, str(path)) in locks.SEALED  # Then the names of exams inside are what was ordered.
                found |= {row for row in rows if not exam or locks.keylike(target, row)}
            except (OSError, ValueError, subprocess.SubprocessError):
                found.add(path)  # Not searched, so it stays closed.
    return found


# ---- the check

def answers(text):
    return {name: {"yes": True, "no": False}.get(word) for name, _, word in (line.partition(" ") for line in text.splitlines()) if word}


def script(target):
    return ["bash", "-c", SCRIPT, "try", *(rule.repos if (rule := locks.closed(target)) else ())]


def plain(target):
    """The same commands without any limits, as Claude has them."""
    done = subprocess.run(script(target), cwd=TARGETS[target].folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=locks.LIMIT)
    return answers(done.stdout)


def boxed(store, target):
    """In Codex's sandbox, with the limits of its next or running duty. Returns the answers and what is shut."""
    from . import stand_in
    with store.db() as db:
        row = shifts.current(db, target)
    leads = row["holder"] == "codex"
    acting = stand_in.ACTING
    with tempfile.TemporaryDirectory() as tmp:
        stand_in.ACTING = Path(tmp)  # Nothing of a duty is touched.
        try:
            place = stand_in.prepare(target, row["id"])
        finally:
            stand_in.ACTING = acting
        place["open"] = locks.opened(store, target, row["id"] if leads else row["id"]+1)
        place["more"] = []
        me = object.__new__(stand_in.StandIn)
        me.target = target
        flags = me.flags(place)
        weigh(store, target, place)
        done = subprocess.run([str(stand_in.CODEX), "sandbox", "-P", stand_in.FULL, "-C", str(place["files"]), *flags, "--", *script(target)], cwd=place["files"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace", timeout=locks.LIMIT,
                              env={**os.environ, "CODEX_HOME": str(stand_in.codex_home())})
    return answers(done.stdout), place["shut"]


def cause(target, shut):
    """The lock that lies over the project's folder or its Git, when the folder does not open."""
    own = TARGETS[target].folder.resolve()
    for path in shut:
        if own.is_relative_to(path) or path.is_relative_to(own/".git"):
            return locks.matching(target, str(path if path.is_relative_to(own) else own/".git"))
    return None


def helpers():
    """The programs of the helpers and whether they are signed in. They run as services, so the sandbox does not count."""
    from . import accounts

    def one(name):
        binary = accounts.installed(name)
        return {"id": "program/"+name, "ok": bool(binary) and accounts.probe(name, binary)[1] == accounts.READY, "go": "accounts", "found": bool(binary)}
    with ThreadPoolExecutor(len(HELPERS)) as pool:
        return list(pool.map(one, HELPERS))


def places(store, target):
    """How many helpers can still start, with the numbers of the other pages. Without a plan of the owner there is no limit."""
    from hub import overview
    from hub.config import load_config
    row = next((one for one in overview.summary(store, load_config(locks.ROOT))["spaces"] if one["space"] == target), {})
    people = row.get("people") or {}
    return [] if people.get("limit") is None else [{"id": "places", "ok": bool(people["free"]), "go": "tasks/"+target, "free": people["free"], "limit": people["limit"]}]


def counted(target, shut):
    """How many places each lock closes, and the names of keys. The names of sealed tests stay in here."""
    folder, found, taken = TARGETS[target].folder.resolve(), {}, set()
    groups = locks.groups(target)
    for name, row in groups.items():
        here = {path for pattern in row["paths"] for path in (glob.glob(pattern) if pattern.startswith("/") else map(str, folder.glob(pattern)))}
        if row.get("own"):
            names, paths = windows.own_list(folder) or ((), ())
            here |= {*map(str, paths), *(str(path) for path in shut if any(fnmatchcase(path.name.lower(), one.lower()) for one in names) and
                                         not any(fnmatchcase(path.name.lower(), one.lower()) for one in windows.KEYS))}
        found[name] = len(here)
        taken |= here if name != "keys" else set()
    keys = [path for path in shut if str(path) not in taken]
    counts, names = dict.fromkeys(("keys", "unclear", "alike"), 0), {"keys": [], "unclear": [], "alike": []}
    for path in keys:
        kind = locks.sort(target, path) if "alike" in groups else "keys"
        counts[kind] += 1
        name = str(path.relative_to(folder)) if path.is_relative_to(folder) else str(path)
        if len(names[kind]) < 40 and name.isprintable() and not locks.tells(target, name):
            names[kind].append(name)
    return {"counts": {**found, **{kind: count or None for kind, count in counts.items()}, "keys": counts["keys"]}, **names}


def check(store, target, *, plain=plain, boxed=boxed, helpers=helpers, places=places):
    """Both AIs in one go: the one that leads, and Codex if it could take over. Every step shows on the page."""
    note = store.cache(locks.TRY+target)[1] or {}
    began = note.get("began") or time.time()
    with store.db() as db:
        row = shifts.current(db, target)
    codex = shifts.offered(target)
    last = note.get("ais", {})

    def tell(step, **more):
        store.cache_put(locks.TRY+target, time.time(), {"began": began, "done": None, "step": step, "ais": last, "shift": row["id"], "open": note.get("open", []), **more})

    def safe(call, *args):
        try:
            return call(*args)
        except Exception as exc:  # Whatever it is, the page gets a cross in place of silence. The log names the kind only.
            print("check:", getattr(call, "__name__", "step"), type(exc).__name__, file=sys.stderr, flush=True)
            return None
    tell("free")
    with ThreadPoolExecutor(3) as pool:
        box = pool.submit(safe, boxed, store, target) if codex else None
        free, programs, room = pool.submit(safe, plain, target), pool.submit(safe, helpers), pool.submit(safe, places, store, target)
        free, programs, room = free.result() or {}, programs.result(), room.result()
        common = [*(programs or [{"id": "program", "ok": False, "go": "accounts"}]), *([{"id": "places", "ok": False, "go": "tasks/"+target}] if room is None else room)]
        ais = {}
        base = ("write", "git", "network", "service")
        if row["holder"] == "claude":
            ais["claude"] = {"rows": [*({"id": name, "ok": free.get(name, False)} for name in base), *common]}
        if box:
            tell("box", ais={**last, **ais})
            inner, shut = box.result() or ({}, None)
            rows = []
            for name in base:
                ok = inner.get(name, False)
                rows.append({"id": name, "ok": ok, **({"lock": cause(target, shut or ()) if name in ("write", "git") else None,
                                                       "also": free.get(name) is False} if ok is False else {})})
            ais["codex"] = {"rows": [*rows, *common]}
            if shut is not None:
                store.cache_put(locks.PLACES+target, time.time(), counted(target, shut))
    done = {"began": began, "done": time.time(), "step": None, "ais": ais, "shift": row["id"], "open": note.get("open", [])}
    store.cache_put(locks.TRY+target, time.time(), done)
    say(store, target, row, done)
    return done


def say(store, target, row, done):
    """After a change of controller one line in the chat when something is missing. The same line never comes twice."""
    from . import hook
    missing = len(locks.crosses(done, row["holder"]))
    with store.db() as db:
        if not missing or not row["id"] or shifts.current(db, target)["id"] != row["id"] or time.time()-(row["began"] or row["at"]) > FRESH:
            return
    name, link = shifts.NAMES[row["holder"]], f"{ORIGIN}/ultra#settings/locks/{target}"
    text = f"{name} still cannot do {missing} {many(missing, 'thing', 'things')} here. [See which, and how to open them]({link})"
    hook.store(store.path, target, {"hook_event_name": "Said", "text": text, "final": True, "ref": f"shift/{row['id']}/locks", "author": "hub"})


def main():
    from .seat import hub_store
    store, target = hub_store(), sys.argv[1] if len(sys.argv) == 2 else ""
    if target not in locks.chats():
        print("usage: python3 -B -m controller.tryout PROJECT", file=sys.stderr)
        return 2
    check(store, target)
    # The result is out. Stay until the project's folders are kept, so that the next change of controller finds them.
    for thread in threading.enumerate():
        if thread.name == keylist.LATER:
            thread.join(keylist.PATIENCE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
