"""Workers that are running although they leave nothing on their board: names of tmux windows and user services only.

Nothing here looks into a window, a process or a log. The names are read in the background at most every 15 seconds. A
request waits a moment for them and otherwise goes on with the last ones, or without any when they are too old.
"""
import math
import re
import threading
import time

from .extras import coded
from .system import command

KEEP, GRACE, WAIT, TIMEOUT = 15, 60, .3, 3  # Seconds: between reads, until names are too old, per request, per command.


def windows(run):
    """Window names by session, or None when tmux cannot be read. A window whose program ended does not count."""
    out = run(["tmux", "list-windows", "-a", "-F", "#{pane_dead} #{session_name} #{window_name}"], timeout=TIMEOUT)
    if out is None:
        return None
    found = {}
    for line in out.splitlines():
        # Neither a worker nor a known session has a space in its name.
        parts = line.split(" ")
        if len(parts) == 3 and parts[0] == "0":
            found.setdefault(parts[1], set()).add(parts[2])
    return found


def services(run, kinds):
    """Tickets named by running user services, or None when systemd cannot be read."""
    out = run(["systemctl", "--user", "show", "--no-pager", "-p", "Id,ActiveState", "--", *(prefix+"*.service" for prefix, _, _ in kinds)], timeout=TIMEOUT)
    if out is None:
        return None
    units = (dict(line.split("=", 1) for line in block.splitlines() if "=" in line) for block in out.split("\n\n"))
    names = [u.get("Id", "") for u in units if u.get("ActiveState") == "active"]
    return {match[1]+more for prefix, ticket, more in kinds for name in names
            if (match := re.fullmatch(f"{re.escape(prefix)}({ticket})\\.service", name))}


class Signs:
    def __init__(self, run=command):
        self.run, self.lock, self.job = run, threading.Lock(), None
        self.last = -math.inf, {}

    def read(self):
        at, found = time.clock_gettime(time.CLOCK_BOOTTIME), {}
        try:
            names = windows(self.run)
            if names is not None:
                found.update({space: {"window": names.get(session, set())} for space, extra in coded().items() if (session := extra.window)})
            for space, extra in coded().items():
                running = services(self.run, extra.services) if extra.services else None
                if running is not None:
                    found.setdefault(space, {})["service"] = running
        finally:
            self.last = at, found

    def current(self):
        """By workspace: {"window": names of workers, "service": ids of tickets}. What cannot be read is missing."""
        with self.lock:
            if time.clock_gettime(time.CLOCK_BOOTTIME)-self.last[0] >= KEEP and not (self.job and self.job.is_alive()):
                self.job = threading.Thread(target=self.read, daemon=True)
                self.job.start()
            job = self.job
        if job:
            job.join(WAIT)
        at, found = self.last
        return found if time.clock_gettime(time.CLOCK_BOOTTIME)-at < GRACE else {}


workers = Signs()
