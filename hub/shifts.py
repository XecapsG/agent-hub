"""Who is on duty in a chat: Claude as usual, or Codex standing in because the owner asked for it.

Every change of duty is one row with a new number. A seat process takes the number when it begins, and each of its writes
checks it in the same transaction (Seated). So a process that was relieved can write nothing any more, however late it
notices. Only the owner changes the duty. The Hub may suggest it, and gives the seat back to Claude when Codex does not start.
controller/stand_in.py says what the one on duty may do.
"""
from contextlib import contextmanager
import time

from . import machine
from .closed import closed
from .names import SETTINGS
from .store import Problem, Store, require
from .targets import BUILT_IN, TARGETS, whose
from .usage import cached, exhausted, lasts, remaining

NAMES = {"claude": "Claude", "codex": "Codex"}
# Nobody has changed the duty in this chat yet.
FIRST = {"id": 0, "holder": "claude", "state": "on", "why": "", "at": None, "actor": "", "began": None, "told": 1, "tries": 0,
         "thread": None, "model": None, "effort": None, "brief": None}
# Projects whose chats only Claude may read, from `claude_only` in the settings. The files are closed to Codex by hub/closed.py, but the
# chat and the brief go to it as they are, and both may quote what is private.
KEPT = frozenset(SETTINGS["claude_only"])
LOW, SOON = 10, 3600  # Suggest below this share of quota, unless it comes back within the hour.
# What Claude Code reports when an account is refused, and what that means for the owner.
REFUSALS = {"rate_limit": "quota", "billing_error": "quota", "authentication_failed": "login", "oauth_org_not_allowed": "login",
            "account_on_hold": "login"}
REFUSED = "claude/refused"
ABLE = "shift/able/"  # Then the id of a seat whose process knows how to change the duty.
# What the process of the host seat notes there. Its older programs noted True, before they could end their window for Codex.
WINDOW, PIPES = "window", "pipes"
REMEMBER = 6*3600


class Relieved(Exception):
    """Somebody else is on duty now. Nothing was written."""


def kept(target):
    """Claude-only rules apply to every name of this folder, including closed projects."""
    folder = target.folder.name
    return target.id in KEPT or folder in KEPT or bool(KEPT and not whose(folder).isdisjoint(KEPT))


def offered(seat):
    """Only listed projects that allow Codex can change duty."""
    target = TARGETS.get(seat) if isinstance(seat, str) else None
    return bool(machine.STANDS_IN and target and target.kind != "agent" and not kept(target) and closed(seat) is not None)


def able(store, seat):
    """A seat that has run without a pause since before this was built would not notice a tap, and would obey it much later."""
    noted = store.cache(ABLE+seat)[1]
    return offered(seat) and (noted in (WINDOW, PIPES) or noted is True and seat != "host")


def current(db, seat):
    row = db.execute("SELECT * FROM shifts WHERE seat=? ORDER BY id DESC LIMIT 1", (seat,)).fetchone()
    return dict(row) if row else {**FIRST, "seat": seat}


class Seated(Store):
    """The database as the process of one seat sees it. Every write first checks that this process is still on duty."""
    number = None

    def __init__(self, path, seat):
        self.seat = seat
        super().__init__(path)
        self.take()

    def take(self):
        """Begin as whoever is on duty now."""
        with self.db() as db:
            row = current(db, self.seat)
        self.number = row["id"]
        return row

    def duty(self):
        with self.db() as db:
            row = current(db, self.seat)
        if row["id"] != self.number:
            raise Relieved
        return row

    @contextmanager
    def db(self, write=False):
        with super().db(write) as db:
            if write and self.number is not None and current(db, self.seat)["id"] != self.number:
                raise Relieved
            yield db

    def note(self, **fields):
        """Keep something about the running shift. Before the first change there is no row and nothing to keep."""
        with self.db(True) as db:
            db.execute(f"UPDATE shifts SET {','.join(k+'=?' for k in fields)} WHERE id=?", (*fields.values(), self.number))


def begin(db, seat, holder, why, actor, now=None, brief=None):
    """The next shift. From this commit on the former holder can write nothing."""
    return db.execute("INSERT INTO shifts(seat,holder,state,why,at,actor,brief) VALUES(?,?,'asked',?,?,?,?)",
                      (seat, holder, why, now or time.time(), actor, brief)).lastrowid


def ask(store, actor, seat, holder, seen, *, skip_brief=None):
    """The owner's tap. `seen` is the number the page showed, so a second tap or an old page changes nothing."""
    require(isinstance(seat, str) and seat in TARGETS and isinstance(holder, str) and holder in NAMES and type(seen) is int)
    if holder == "codex":
        require(offered(seat), "Codex cannot stand in for this chat yet.")
        require(able(store, seat), "This controller has not been restarted with the new version yet and would not notice a change of shift. Please "
                                   f"tell {BUILT_IN['host'].called}.")
    with store.db(True) as db:
        row = current(db, seat)
        # Both return buttons see the same shift number. Only the one shown during the brief may skip it.
        changed = holder == "claude" and skip_brief is not None and skip_brief != (row["state"] == "ending")
        if row["id"] != seen or changed:
            raise Problem(409, "The shift has just changed. See who is on duty now, then decide.")
        if holder == row["holder"]:
            raise Problem(409, f"{NAMES[holder]} is already on duty.")
        if holder == "claude" and row["state"] == "on":
            # Codex writes down where it stands and then hands over. A second tap does not wait for that.
            db.execute("UPDATE shifts SET state='ending' WHERE id=?", (row["id"],))
        else:
            begin(db, seat, holder, "owner", actor)
    return view(store, seat)


# ---- what the page shows

def until(reset):
    return reset if type(reset) in (int, float) and 0 < reset <= 10**12 else None


def refused(store, why, reset=None, now=None):
    """Claude was turned away, whatever the figures say. One account serves every chat, so one note is enough."""
    if why in REFUSALS:
        store.cache_put(REFUSED, now or time.time(), {"why": REFUSALS[why], "reset": until(reset)})


def accepted(store):
    """Claude finished a turn, so an earlier refusal is over."""
    if store.cached(REFUSED)[1]:
        store.cache_put(REFUSED, time.time(), None)


def limits(store, provider, now=None):
    """The latest reading of an account. Claude's sessions write theirs straight to usage/claude with its true time."""
    with store.db() as db:
        return cached(db, now=now)["limits"].get(provider)


def suggestion(store, now=None):
    """Why the owner may want Codex to stand in, or None. It is only ever shown."""
    now = now or time.time()
    at, note = store.cache(REFUSED)
    if isinstance(note, dict) and note.get("why") and -30 <= now-at < REMEMBER:
        reset = until(note.get("reset"))
        if not (reset and reset <= now):
            return {"kind": note["why"], "reset": reset, "at": at}
    account = limits(store, "claude", now)
    if not account or account.get("unavailable") or account["at"] > now+30:
        return None
    low = [w for w in account["windows"] if lasts("claude", account, w) > now and 100-w["used"] < LOW and not (w.get("reset") and w["reset"]-now < SOON)]
    if not low:
        return None
    window = max(low, key=lambda w: w["used"])
    return {"kind": "low", "left": remaining(window["used"]), "window": window["label"], "reset": window.get("reset"), "at": window.get("observedAt", account["at"])}


def view(store, seat, now=None):
    """Who is on duty, for every page all the time."""
    with store.db() as db:
        row = current(db, seat)
    here = able(store, seat)
    return {"number": row["id"], "holder": row["holder"], "name": NAMES[row["holder"]], "state": row["state"], "why": row["why"],
            "since": row["began"] or row["at"], "offered": here or row["holder"] == "codex",
            "suggest": suggestion(store, now) if here and row["holder"] == "claude" else None}


def mark(store, seat):
    with store.db() as db:
        row = current(db, seat)
    return row["id"], row["state"]


def quota(store, provider, now):
    """The tightest window of an account: what is left, when it renews, and how old the reading is."""
    account = limits(store, provider, now)
    if not account or not account["windows"]:
        return None
    active = [w for w in account["windows"] if not w.get("reset") or w["reset"] > now]
    current = [w for w in active if lasts(provider, account, w) > now or exhausted(w, account, now)]
    window = max(current or active or account["windows"], key=lambda w: w["used"])
    until = lasts(provider, account, window)
    return {"left": remaining(window["used"]), "window": window["label"], "reset": window.get("reset"), "at": window.get("observedAt", account["at"]),
            "old": until <= now, "until": until}


def form(store, seat, alive, signed_in, now=None):
    """What the owner sees before the tap."""
    now = now or time.time()
    from . import briefs  # It reads this module.
    text = briefs.latest(store, seat)
    with store.db() as db:
        stops = [row["title"] or "unnamed helper" for row in db.execute(
            "SELECT title FROM helpers WHERE seat=? AND ended IS NULL ORDER BY rowid LIMIT 20", (seat,))]
    return {**view(store, seat, now), "at": now, "stops": stops, "window": store.cache(ABLE+seat)[1] == WINDOW, "online": alive,
            "brief": text and text["checked"], "codex": quota(store, "codex", now), "claude": quota(store, "claude", now), "signedIn": signed_in}
