"""Whether a session at work still shows a sign of life. Only numbers of /proc are read: who started whom, when, and the time on the processor.

A sign is anything the session tells (an event, new words on its screen) or that its commands do. A model that thinks long shows one too: the
program is busy with what arrives. A program that waits for a dead line, or hangs, does next to nothing."""
import os
from pathlib import Path
import time

PROC = Path("/proc")
TICK = os.sysconf("SC_CLK_TCK")
EVERY = 10  # Seconds between two looks.
QUIET, COMMAND = 120, 600  # Seconds without any sign: at once, and while a command of this turn is there that does nothing visible.
WORKS, RUNS = .1, .05  # Processor seconds in one look that count as a sign, of the program itself and of its commands. One at rest needs .02.


def table(proc=PROC):
    """Every process: its parent, its beginning in seconds since the start of the computer, and its processor seconds."""
    rows = {}
    for folder in proc.iterdir():
        if folder.name.isdigit():
            try:
                field = (folder/"stat").read_text(errors="replace").rpartition(")")[2].split()
                rows[int(folder.name)] = int(field[1]), int(field[19])/TICK, (int(field[11])+int(field[12]))/TICK
            except (OSError, ValueError, IndexError):
                continue  # It has just ended.
    return rows


def below(rows, roots):
    """The processes that these have started, and theirs in turn."""
    children = {}
    for number, (parent, _, _) in rows.items():
        children.setdefault(parent, []).append(number)
    found, more = set(), list(roots)
    while more:
        for number in children.get(more.pop(), ()):
            if number not in found and number not in roots:
                found.add(number)
                more.append(number)
    return found


class Life:
    """One turn of a session after the other. `silent()` answers since when nothing has moved, in wall time, or None."""
    def __init__(self, proc=PROC, quiet=QUIET):
        self.proc, self.limit = proc, quiet
        self.begin()

    def begin(self):
        """A turn begins, or none runs."""
        self.sign()
        self.up, self.spent, self.next = time.clock_gettime(time.CLOCK_BOOTTIME), None, 0

    def sign(self):
        self.at, self.mark = time.time(), time.monotonic()

    def due(self):
        return time.monotonic() >= self.next

    def silent(self, roots, own=True, waits=False):
        """One look. `own`: the program's own work counts too. A window draws a moving line all the time. `waits`: a tool has not answered yet."""
        now = time.monotonic()
        self.next = now+EVERY
        rows = table(self.proc)
        roots = {number for number in roots if number in rows}
        # Only what this turn has started. A job that runs since before, for days perhaps, says nothing about the session.
        commands = {number for number in below(rows, roots) if rows[number][1] >= self.up}
        spent = {number: rows[number][2] for number in roots | commands}
        if self.spent is not None:
            grown = {number: used-self.spent.get(number, 0) for number, used in spent.items()}
            if (own and sum(grown[n] for n in roots) >= WORKS) or sum(grown[n] for n in commands) >= RUNS:
                self.sign()
        self.spent = spent
        # A command may wait for something for a while.
        return self.at if now-self.mark >= (COMMAND if commands or waits else self.limit) else None
