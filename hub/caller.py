"""Whose chat a command is for. A live controller is proven by its process tree, also through the relay of bin/hub. Any other call, such as one
through systemd-run, belongs to the project in whose folder it was made. That is the right address and no proof: such a call has all rights of
this account anyway."""
import json
import os
from pathlib import Path
import socket
import struct
import time

from . import machine, shifts
from .store import require
from .targets import TARGETS, at

KEY = "controller-run/"
OFF = "off"
BOOT = Path("/proc/sys/kernel/random/boot_id")


def process(pid):
    """Parent and start tick only. A process name can contain spaces and right parentheses."""
    fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
    if fields[0] in (b"Z", b"X"):
        raise ProcessLookupError
    return int(fields[1]), int(fields[19])


def register(store, holder, pid):
    """The seat writes this once per launch, under the same duty check as its other writes."""
    if not isinstance(store, shifts.Seated):
        return
    target = TARGETS.get(store.seat)
    if not target or target.kind != "controller":
        return
    desk = os.getpid()
    try:
        if type(pid) is not int or pid <= 1:
            raise ProcessLookupError
        run = [store.number, holder, BOOT.read_text(), desk, process(desk)[1], pid, process(pid)[1]]
    except (OSError, IndexError, ValueError):
        run = None  # Child already gone, or process metadata unavailable.
    store.cache_put(KEY+store.seat, time.time(), run)


def peer():
    """--pipe carries an unnamed socket pair from bin/hub. Linux supplies the creator's PID."""
    if not machine.SOCKETS:
        return None
    with socket.fromfd(0, socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        if stream.getsockname() or stream.getpeername():
            return None
        pid, uid, _ = struct.unpack("iII", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return pid if uid == os.getuid() else None


def told(db):
    """Windows has no list of processes to read as /proc is. There the seat names its chat and its duty to its session, see controller/desk.py.
    That is an address and no proof, as every call of this account: whoever leads no more is still told so."""
    number, _, seat = os.environ.get("HUB_CHAT", "").partition(".")
    target = TARGETS.get(seat)
    if not target or not target.ready or target.kind != "controller":
        return "unknown" if os.environ.get("HUB_CALL") else None
    duty = shifts.current(db, seat)
    return seat if (str(duty["id"]), duty["state"]) == (number, "on") else OFF


def chat(db):
    """The chat that the process tree proves. None for a manual CLI, unknown where the proof fails, OFF for a session that is relieved."""
    if machine.WINDOWS:
        return told(db)
    mode = os.environ.get("HUB_CALL")
    if mode not in (None, "local", "peer"):
        return "unknown"
    try:
        pid = peer() if mode == "peer" else os.getpid()
        runs = {}
        for key, value in db.execute("SELECT name,value FROM cache WHERE name GLOB 'controller-run/*' AND value!='null'"):
            shift, holder, boot, desk, started, child, born = json.loads(value)
            runs[child, born] = (key[len(KEY):], shift, holder, boot, desk, started)
        while runs and pid and pid > 1:
            parent, tick = process(pid)
            if (pid, tick) in runs:
                seat, shift, holder, boot, desk, started = runs[pid, tick]
                target = TARGETS.get(seat)
                duty = shifts.current(db, seat)
                if (boot == BOOT.read_text() and process(desk)[1] == started
                        and target and target.ready and target.kind == "controller"
                        and duty["id"] == shift and duty["holder"] == holder and duty["state"] == "on"):
                    return seat
                return OFF
            pid = parent
    except (OSError, IndexError, TypeError, ValueError, struct.error):
        return "unknown"
    return "unknown" if mode else None


def near(found):
    """The project in whose folder an unproven call was made. In the Hub's own folder only a manual call belongs to its controller."""
    try:
        place = at(os.environ.get("HUB_FROM") or os.getcwd())
    except (OSError, RuntimeError):
        return None
    return None if found == OFF or found and place == "host" else place


def whose(db, said=None, example="todo --chat CHAT", look=False):
    """(chat, proven) for a command. `said`: the chat that the command names. A proven controller has only its own one. The host may also `look`
    at another, which changes nothing: its duty is to see how the projects stand. No chat: a manual call outside the projects."""
    found = chat(db)
    require(found != OFF, "This session is no longer the controller here. Nothing was done. Leave it to the present one.")
    if found and found != "unknown":
        if look and found == "host" and said not in (None, found):
            return said, False
        require(said in (None, found), "Use your own chat.")
        return found, True
    here = near(found)
    place = said or (here if here != "host" else None)
    require(place or not found, f"Cannot tell which chat calls. Name it: bin/hub {example}, or call from the folder of its project.")
    return place, False


def sender(db):
    """For a note. A name, never an authority."""
    found = chat(db)
    return found if found and found not in ("unknown", OFF) else near(found) or "unknown"
