"""Who is on duty in a chat: Claude as usual, or Codex standing in because the owner asked for it.

Every change of duty is one row with a new number. A seat process takes the number when it begins, and each of its writes
checks it in the same transaction (Seated). So a process that was relieved can write nothing any more, however late it
notices. Only the owner changes the duty. The Hub may suggest it, and gives the seat back to Claude when Codex does not start.
controller/stand_in.py says what the one on duty may do.
"""
from contextlib import contextmanager
import json
import time

from . import machine
from .closed import Closed, catalog, closed
from .config import ROOT
from .names import SETTINGS
from .store import Problem, Store, require
from .targets import BUILT_IN, TARGETS, private, shown

ACTING = ROOT/".work/acting"
NAMES = {"claude": "Claude", "codex": "Codex"}
# Nobody has changed the duty in this chat yet.
FIRST = {"id": 0, "holder": "claude", "state": "on", "why": "", "at": None, "actor": "", "began": None, "told": 1, "tries": 0,
         "thread": None, "model": None, "effort": None, "brief": None}
# Projects whose chats only Claude may read, from `claude_only` in the settings. The files are closed to Codex by hub/closed.py, but the
# chat and the brief go to it as they are, and both may quote what is private. The owner can allow Codex for one of them: `codex_too`.
def only_claude(settings):
    return frozenset(settings["claude_only"])-frozenset(settings["codex_too"])


KEPT = only_claude(SETTINGS)
LOW, SOON = 10, 3600  # Suggest below this share of quota, unless it comes back within the hour.
# What Claude Code reports when an account is refused, and what that means for the owner.
REFUSALS = {"rate_limit": "quota", "billing_error": "quota", "authentication_failed": "login", "oauth_org_not_allowed": "login",
            "account_on_hold": "login"}
REFUSED = "claude/refused"
FILED = "seat/picture-files/"  # The same moment as ABLE below, from a seat whose process can read a picture kept as a file.
ABLE = "shift/able/"  # Then the id of a seat whose process knows how to change the duty.
# What the process of the host seat notes there. Its older programs noted True, before they could end their window for Codex.
WINDOW, PIPES = "window", "pipes"
REMEMBER = 6*3600
ASK_AGAIN = 600  # A refusal without a known end: one message asks the account again after this long.
# Then the id of a seat: the controller on duty there does not answer. Unlike a refusal of the account this belongs to one chat.
GONE = "claude/gone/"
# missing: there is no program. login: its service refuses the account, and it still tries again. down: its service answers with errors.
# silent: a turn is open and nothing moves. ended: the program stops by itself, again and again. Each with the seconds after which the
# seat's last word about it no longer counts.
AWAY = {"missing": 90, "login": 1800, "down": 1800, "silent": 90, "ended": 90}


class Relieved(Exception):
    """Somebody else is on duty now. Nothing was written."""


def kept(target):
    """Claude-only rules apply to every name of this folder, including closed projects."""
    folder = target.folder.name
    return target.id in KEPT or private(folder, KEPT)


def offered(seat):
    """Only listed projects that allow Codex can change duty."""
    target = TARGETS.get(seat) if isinstance(seat, str) else None
    return bool(machine.STANDS_IN and target and target.kind != "agent" and not kept(target) and closed(seat) is not None)


def can_enable(seat):
    """The first explicit switch can opt an older added project into the default full role."""
    project = TARGETS.get(seat)
    if (not machine.STANDS_IN or not project or seat in BUILT_IN or project.kind != "controller" or not project.ready
            or project.codex_scope or kept(project)):
        return False
    entries = catalog()
    return entries is not None and seat not in entries


def able(store, seat):
    """A seat that has run without a pause since before this was built would not notice a tap, and would obey it much later."""
    noted = store.cache(ABLE+seat)[1]
    return (offered(seat) or can_enable(seat)) and (noted in (WINDOW, PIPES) or noted is True and seat != "host")


def filed(db, seat):
    """A chat that never rests runs its former program for hours after a release. That one reads pictures only out of the database."""
    noted = dict(map(tuple, db.execute("SELECT name,at FROM cache WHERE name IN (?,?)", (ABLE+seat, FILED+seat))))
    return ABLE+seat not in noted or noted.get(FILED+seat) == noted[ABLE+seat]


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
            if "thread" in fields and fields["thread"] != current(db,self.seat)["thread"]:
                stop_receipts(db,self.seat)
            db.execute(f"UPDATE shifts SET {','.join(k+'=?' for k in fields)} WHERE id=?", (*fields.values(), self.number))


def stop_receipts(db, seat):
    """Keep prior duty reminders visible without handing them to a later turn."""
    db.execute("""UPDATE seat_messages SET stopped=? WHERE seat=? AND role='owner' AND author='hub'
                  AND (ref GLOB 'note/worker-batch/*/*' OR ref GLOB 'note/going*' OR ref GLOB 'note/tasks/*' OR ref GLOB 'note/role/*') AND delivered IS NULL AND stopped IS NULL""", (time.time(),seat))


def begin(db, seat, holder, why, actor, now=None, brief=None, given=()):
    """The next shift. From this commit on the former holder can write nothing."""
    stop_receipts(db,seat)
    # Message ids survive reboot. The boot clock also orders hooks waiting for this lock.
    up = machine.up() if now is None else None
    return db.execute("INSERT INTO shifts(seat,holder,state,why,at,actor,brief,given,started_up,last_message) "
                      "VALUES(?,?,'asked',?,?,?,?,?,?,(SELECT coalesce(max(id),0) FROM seat_messages))",
                      (seat, holder, why, now or time.time(), actor, brief, json.dumps(list(given), ensure_ascii=False), up)).lastrowid


def sign_ins(seat):
    """Files with a sign-in or a key that Codex does not get unless the owner ticks them."""
    rule = closed(seat) if offered(seat) else Closed(full={"list": True}) if can_enable(seat) else None
    if rule is None or not rule.full.get("list"):
        return []
    return rule.sign_ins(TARGETS[seat].folder)


def ask(store, actor, seat, holder, seen, *, skip_brief=None, keys=(), signed_out=False, absent=False):
    """The owner's tap. `seen` is the number the page showed, so a second tap or an old page changes nothing. `keys` are the sign-in
    files that the owner ticked for this one duty of Codex. `absent`: the program of the chosen one is not on this computer."""
    require(isinstance(seat, str) and seat in TARGETS and isinstance(holder, str) and holder in NAMES and type(seen) is int)
    if holder == "codex":
        require(offered(seat) or can_enable(seat), "This chat cannot switch controllers yet. Duty unchanged. Check controller status.")
        require(isinstance(keys, (list, tuple)) and all(isinstance(k, str) for k in keys) and len(set(keys)) == len(keys))
        require(not keys or set(keys) <= set(sign_ins(seat)), "Sign-in files changed. No switch made. Reopen the switch window.")
        require(able(store, seat), "Controller out of date. No switch made. Contact the host controller.")
    with store.db(True) as db:
        row = current(db, seat)
        # Both return buttons see the same shift number. Only the one shown during the brief may skip it.
        changed = holder == "claude" and skip_brief is not None and skip_brief != (row["state"] == "ending")
        if row["id"] != seen or changed:
            raise Problem(409, "Duty just changed. No further switch made. Check who is on duty.")
        if holder == row["holder"]:
            raise Problem(409, "Selected controller already on duty. No switch made. Check the shift status.")
        # Nobody would be there. This also holds for a chat that is offline.
        require(not absent or row["state"] == "asked", f"The program of {NAMES[holder]} is not on this server. Nothing switched. Add it first. The "
                                                       "current controller stays in charge.")
        # Only guard a new switch. Never block cancellation or the immediate return.
        if row["state"] == "on" and (holder == "codex" or able(store, seat)):
            require(not signed_out, f"Sign in to {NAMES[holder]} before switching. The current controller stays in charge.")
            now = time.time()
            from .usage import exhausted
            account = limits(store, holder, now)
            # A missed poll does not cancel a known reset. exhausted handles undated readings.
            if account and account["at"] <= now+30:
                require(not any(exhausted(w, account, now) for w in account["windows"]),
                        f"{NAMES[holder]} is out of quota. Wait for a reset before switching. The current controller stays in charge.")
        if holder == "codex":
            if can_enable(seat):
                db.execute("UPDATE projects SET codex_scope='full' WHERE id=? AND state='open' AND codex_scope=''", (seat,))
            require(offered(seat), "This chat cannot switch controllers yet. Duty unchanged. Check controller status.")
        if holder == "claude" and row["state"] == "on":
            # Codex writes down where it stands and then hands over. A second tap does not wait for that.
            stop_receipts(db,seat)
            db.execute("UPDATE shifts SET state='ending' WHERE id=?", (row["id"],))
        else:
            begin(db, seat, holder, "owner", actor, given=keys if holder == "codex" else ())
    return view(store, seat)


# ---- what the page shows

def until(reset):
    return reset if type(reset) in (int, float) and 0 < reset <= 10**12 else None


def refused(store, why, reset=None, now=None):
    """Claude was turned away, whatever the figures say. One account serves every chat, so one note is enough."""
    if why in REFUSALS:
        store.cache_put(REFUSED, now or time.time(), {"why": REFUSALS[why], "reset": until(reset)})


def over(store, at, reset, now):
    """Whether a quota stop of Claude from `at` may be tried again although nobody measured it. Readings come only from a session at work. When
    every chat waits, there are none, and the owner's messages would wait for ever."""
    from .usage import exhausted
    if not (end := until(reset)):
        account = limits(store, "claude", now) or {"windows": ()}
        end = max((w["reset"] for w in account["windows"] if w.get("reset") and exhausted(w, account, now)), default=None)
    return now >= min(end, at+REMEMBER) if end else now-at >= ASK_AGAIN


def accepted(store):
    """Claude finished a turn, so an earlier refusal is over."""
    if store.cached(REFUSED)[1]:
        store.cache_put(REFUSED, time.time(), None)


def gone(store, seat, why, since=None, by="claude", now=None):
    """Its own process notes that the controller of this chat does not answer, and since when. The first time stays while the reason does."""
    now = now or time.time()
    if (note := away(store, seat, now, by)) and note["why"] == why:
        since = min(note["since"], since or now)
    store.cache_put(GONE+seat, now, {"why": why, "since": since or now, "by": by})


def back(store, seat):
    """The controller of this chat has answered."""
    if store.cached(GONE+seat)[1]:
        store.cache_put(GONE+seat, time.time(), None)


def away(store, seat, now=None, by="claude"):
    """Why this controller does not answer in this chat, as its process saw it last, or None."""
    now = now or time.time()
    at, note = store.cache(GONE+seat)
    return note if note and note["by"] == by and -30 <= now-at < AWAY[note["why"]] else None


def absent(note, now):
    """What the owner is told about it. A program that has stopped once is there again after a few seconds."""
    if note and not (note["why"] == "ended" and now-note["since"] < 60):
        return {"kind": note["why"], "since": note["since"]}
    return None


def limits(store, provider, now=None):
    """The latest reading of an account. Claude's sessions write theirs straight to usage/claude with its true time."""
    from .usage import cached
    with store.db() as db:
        return cached(db, now=now)["limits"].get(provider)


def suggestion(store, now=None, seat=None):
    """Why the owner may want Codex to stand in, or None. It is only ever shown. With `seat` also what only that chat has seen."""
    from .usage import lasts, remaining
    now = now or time.time()
    lost = absent(away(store, seat, now), now) if seat else None
    if lost and lost["kind"] == "missing":
        return lost  # Nothing the account says matters without the program.
    at, note = store.cache(REFUSED)
    if isinstance(note, dict) and note.get("why") and -30 <= now-at < REMEMBER:
        reset = until(note.get("reset"))
        if not (reset and reset <= now):
            return {"kind": note["why"], "reset": reset, "at": at}
    if lost:
        return lost
    account = limits(store, "claude", now)
    if not account or account.get("unavailable") or account["at"] > now+30:
        return None
    low = [w for w in account["windows"] if lasts("claude", account, w) > now and 100-w["used"] < LOW and not (w.get("reset") and w["reset"]-now < SOON)]
    if not low:
        return None
    window = max(low, key=lambda w: w["used"])
    return {"kind": "low", "left": remaining(window["used"]), "window": window["label"], "reset": window.get("reset"), "at": window.get("observedAt", account["at"])}


def full(seat, row):
    # A running thread keeps its role even when the entry for the next shift changes.
    if row["holder"] == "codex" and row["thread"]:
        return (ACTING/f"{seat}-{row['id']}"/"full").is_file()
    return offered(seat) or can_enable(seat)


def adjustable(seat, row):
    project = TARGETS.get(seat)
    return full(seat,row) or bool(project and project.codex_scope and not kept(project))


def view(store, seat, now=None):
    """Who is on duty, for every page all the time."""
    with store.db() as db:
        row = current(db, seat)
    here = row["holder"] == "codex" or able(store, seat)
    return {"number": row["id"], "holder": row["holder"], "name": NAMES[row["holder"]], "state": row["state"], "why": row["why"],
            "needsRestart": not here and row["holder"] == "claude" and (offered(seat) or can_enable(seat)),
            "full": full(seat, row), "since": row["began"] or row["at"], "offered": here,
            "suggest": suggestion(store, now, seat) if here and row["holder"] == "claude" else trouble(store, seat, row, now) if row["state"] == "on" else None}


def trouble(store, seat, row, now=None):
    """The same for Codex on duty, from what its own process keeps."""
    from controller.hook import HOLDS
    now = now or time.time()
    if row["holder"] != "codex":
        return None
    _, saved = store.cache(HOLDS+seat)
    held = {reason for _, reason in saved[1]} if saved and saved[0] == row["id"] else ()
    for kind in ("login", "quota"):
        if kind in held:
            return {"kind": kind, "reset": None}
    return absent(away(store, seat, now, "codex"), now)


def stuck(store, now=None):
    """Every chat whose controller cannot answer, for the line on every page. Only the owner's tap switches."""
    now, rows = now or time.time(), []
    for target in shown():
        if target.kind == "agent" or not able(store, target.id):
            continue
        duty = view(store, target.id, now)
        if duty["state"] == "on" and duty["suggest"] and duty["suggest"]["kind"] != "low":
            rows.append({"id": target.id, "duty": duty})
    return rows


def mark(store, seat):
    with store.db() as db:
        row = current(db, seat)
    return row["id"], row["state"]


def quota(store, provider, now):
    """The tightest window of an account: what is left, when it renews, and how old the reading is."""
    from .usage import exhausted, lasts, remaining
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
            "brief": text and text["checked"], "codex": quota(store, "codex", now), "claude": quota(store, "claude", now), "signedIn": signed_in, "keys": sign_ins(seat)}
