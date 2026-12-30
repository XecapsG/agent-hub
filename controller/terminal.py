"""Opus seat that the owner reaches from both the Claude app and the Hub page.

Remote Control needs an interactive session, so this keeps one in a private tmux server. Claude
Code's hooks (controller/hook.py) copy both sides of the conversation to the Hub. Web messages are
typed into the empty input box. When anything else is on screen, nothing is confirmed: a dialog is
only ever cancelled, and the message waits.
"""
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import time

from hub import caller, contexts, machine, shifts
from hub.store import disk_full
from hub.names import BRAND, SEAT
from hub.targets import TARGETS, agent
from . import accounts, hook, media, renewal, seat, startup
from .desk import CLAUDE, DENIED, Desk
from .hook import CONTINUE, EVENTS, HELPERS, MARK, MARKS, NOTE, PEER, SEAL

HERE = Path(__file__).resolve().parent
TMUX = "/usr/bin/tmux"
PROC = Path("/proc")
# Resuming a long conversation would otherwise wait at a question about summarizing it.
QUIET = {"CLAUDE_CODE_RESUME_THRESHOLD_MINUTES": "10000000", "CLAUDE_CODE_RESUME_TOKEN_THRESHOLD": "100000000"}
RULE = re.compile(r"─{10}.*─$")
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
PASTE = re.compile(r"\[Pasted text #\d+(?: \+\d+ lines?)?\]")
# What moves on the screen by itself while nothing happens: the time that has passed, and the sign in front of the line.
CLOCKS = re.compile(r"\d+(?:\.\d+)? ?(?:h|m|s|ms)\b|^\W+", re.M)
RETRY = re.compile(r"\bretrying in\b.{0,40}\battempt (\d+)", re.I)
QUESTION = re.compile(r"(?:esc(?:ape)? to cancel|(?:enter|↵) to (?:confirm|select|accept))", re.I)
COMPACT = re.compile(r"\bcompacting (?:conversation|context)\b", re.I)
KEPT = seat.ROOT/".work/window"
STUCK = "Input busy. Web message saved. Wait for the input box to clear."


def title(target):
    """What the Claude app calls this window."""
    return ((BRAND if BRAND.endswith("Hub") else BRAND+" Hub") if target == "host" else TARGETS[target].title)+" · Opus 5.6 controller"


def bare(text):
    return SGR.sub("", text)


def lit(line, skip=0):
    cells, dim, rev = [], False, False
    for index, part in enumerate(SGR.split(line)):
        if index % 2 == 0:
            if skip:
                drop = min(skip, len(part))
                part, skip = part[drop:], skip-drop
            cells.extend((ch, dim, rev) for ch in part)
        else:
            codes, i = [c.lstrip("0") or "0" for c in part.split(";")], 0
            while i < len(codes):
                code = codes[i]
                if code == "0":
                    dim = rev = False
                elif code == "2":
                    dim = True
                elif code == "22":
                    dim = False
                elif code == "7":
                    rev = True
                elif code == "27":
                    rev = False
                elif code in ("38", "48", "58") and i+1 < len(codes) and codes[i+1] in ("2", "5"):
                    i += 4 if codes[i+1] == "2" else 2
                i += 1
    return "".join(ch for i, (ch, is_dim, is_rev) in enumerate(cells)
                   if not is_dim and not (is_rev and (i == 0 or not cells[i-1][2]) and i+1 < len(cells) and cells[i+1][1]))


def field(screen):
    """Text of the input box, or None when a dialog or another view covers it. Dim hints count as empty."""
    lines = screen.splitlines()
    plain = [bare(line).rstrip() for line in lines]
    rules = [i for i, line in enumerate(plain) if RULE.match(line.strip())]
    if len(rules) < 2:
        return None
    top, bottom = rules[-2:]
    if bottom-top < 2 or not plain[top+1].startswith("❯"):
        return None
    # A question of Claude Code itself can stand right above an empty box and take every key.
    above = next((line for line in reversed(plain[:top]) if line.strip()), "")
    controls = "\n".join([above, *plain[bottom+1:]])
    if QUESTION.search(controls) or COMPACT.search(controls):
        return None
    return "\n".join(lit(line, 1 if i == 0 else 0).rstrip() for i, line in enumerate(lines[top+1:bottom])).strip()


class Terminal(Desk):
    WINDOW = True

    def __init__(self, target, store, run=subprocess.run, label=None):
        super().__init__(target, store)
        self.run_tool, self.label = run, label or f"{SEAT}-{target}"
        self.stuck = self.pressed = None
        self.told = False
        self.blocked = "cover"
        # The text this process left in the box, and when it last pressed Enter for one.
        self.typed = self.entered = self.entered_up = None
        # The change of duty that the session still has to hear about, and its note after Enter until that is stored.
        self.owed = self.noted = None
        # Pending initial context/live reset when start() met a busy database: None once stored, else (used,).
        self.initial = self.reset = None
        self.again = False
        self.seen = None  # What the screen showed at the last look, without its clock.

    def tmux(self, *args, text=None, check=True):
        return self.run_tool([TMUX, "-L", self.label, *args], input=text, text=True, capture_output=True,
                             timeout=20, check=check, env={**os.environ, **accounts.FILE_SIGN_IN, **QUIET,
                                                         **({} if agent(self.target) else {"HUB_CALL": "local"})})

    def hook(self):
        return shlex.join([str(HERE/"hook.py"), str(self.store.path), self.target])

    def settings(self):
        # With the number of the shift, so that a hook of a relieved session stores nothing, however late it runs.
        shift = f" {self.store.number}" if isinstance(self.store, shifts.Seated) else ""
        mirror = {"type": "command", "command": f"/usr/bin/python3 -B {self.hook()}{shift}"}
        line = f"/usr/bin/python3 -B {shlex.join([str(HERE/'statusline.py'), str(self.applied), self.target, str(self.store.path)])}{shift}"
        # A helper never waits for its own entry, and a hook that hangs is given up.
        aside = [{**mirror, "async": True, "timeout": 20}]
        return {"hooks": {**{name: [{"hooks": [mirror]}] for name in EVENTS},
                          **{name: [{"matcher": tool, "hooks": aside}] for name, tool in HELPERS.items()}},
                "statusLine": {"type": "command", "command": line}}

    def command(self, sid, known):
        return [str(CLAUDE), "--resume" if known else "--session-id", sid, "--model", self.engine[0],
                "--effort", self.engine[1], "--autocompact", str(self.applied), "--permission-mode", "auto",
                "--settings", json.dumps(self.settings()),
                "--disallowedTools", *DENIED, "AskUserQuestion", "EnterPlanMode",
                "--append-system-prompt", self.instructions(),
                "--remote-control", title(self.target)]

    def instructions(self):
        return super().instructions()+(f"\n\nThe owner also talks to this session from the Claude app, and both places show the same conversation. A message "
            f"that starts with {' or '.join(MARKS)} was typed in the workspace page. One that starts with [HUB] Shift comes from the Hub after Codex was the "
            "controller. Read the file it names, all of it, before anything else.")

    def start(self):
        sid, known = self.session()
        self.sid = sid
        self.counted(sid, known)
        self.prepare()
        back = self.returned()
        # What the page shows after a stand-in is the context of Codex.
        used = None if back or not known else (contexts.live(self.store, self.target) or {}).get("used")
        self.clear()
        self.cut()
        self.typed = self.stuck = self.pressed = None
        self.told = False
        self.reset = contexts.reset_time()
        self.initial = None if contexts.observe(self.store, self.target, used, self.applied, False, reset=self.reset) else (used,)
        if isinstance(self.store, shifts.Seated):
            # Closing the old window may have taken a while.
            self.store.duty()
        command = self.command(sid, known)
        startup.record(self.store, self.target, self.guide, "claude-window", sid, known)
        pid = self.tmux("new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", "seat",
                        "-x", "200", "-y", "50", "-c", str(self.root), *command).stdout.strip()
        caller.register(self.store, self.AUTHOR, int(pid) if pid.isdecimal() else None)
        startup.renew(self.store, self.target, "claude", sid, self.instructions(), known)
        if known and not back:
            self.interrupted()

    def returned(self):
        """A handover from Codex. The note goes in with the first pass, when the box is there."""
        row = self.store.duty() if isinstance(self.store, shifts.Seated) else shifts.FIRST
        self.owed = None if row["told"] else row
        if self.owed:
            with self.store.db() as db:
                self.again = db.execute("SELECT 1 FROM cache WHERE name=? AND json_extract(value,'$.shift')=?",
                                        (hook.TYPED+self.target, row["id"])).fetchone() is not None
        return bool(self.owed)

    def announce(self, now):
        """Type the note about the return. It names a file, because a long text could be taken for a paste of the owner. Until the
        session has answered, every new window gets it again."""
        number = self.owed["id"]
        path = seat.INBOX/f"{self.target}-shift-{number}.md"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(self.return_note(self.owed), errors="replace")
        self.noted = number, None, False, None
        self.settle()
        if not self.write(f"you are on duty in this chat again. Read {path} first, all of it."
                          +(" (The program was interrupted. If you have read it already, go on and do nothing twice.)" if self.again else ""),
                          mark=NOTE.format(number)):
            return False
        self.owed, self.noted = None, (number, self.entered, bool(now["busy"]), self.entered_up)
        self.settle()
        return True

    def settle(self):
        """Store how far the note got. With a busy database the next pass does it, and the note is not typed twice."""
        if self.noted:
            with self.store.db(True) as db:
                hook.expect(db, self.target, *self.noted)
            self.noted = None

    def windows(self):
        """The Claude Code of this seat's window, also when its tmux server is gone. Only what this program itself has started: our
        user, this very program, and in its --settings the hooks with this database and this chat. The session alone says nothing, it
        may be open somewhere else, and a line that merely mentions all this belongs to somebody else."""
        marks, names, found = [json.dumps(self.hook())[1:-1]+end for end in (" ", '"')], {str(CLAUDE), str(CLAUDE.resolve())}, []
        for folder in PROC.iterdir():
            if folder.name.isdigit():
                try:
                    if folder.stat().st_uid != os.getuid():
                        continue
                    words = (folder/"cmdline").read_bytes().decode(errors="replace").split("\0")
                except OSError:
                    continue
                given = words[words.index("--settings")+1:][:1] if "--settings" in words else []
                # The program itself, or a script behind its interpreter. The tmux server carries the whole line as well.
                name = Path(words[0]).name
                runs = words[1:3] if name.startswith(("python", "node", "bun")) or name in ("sh", "bash", "env") else words[:1]
                if any(run in names for run in runs) and any(mark in text for text in given for mark in marks):
                    found.append(int(folder.name))
        return found

    def signal(self, stop):
        for number in self.windows():
            try:
                held = os.pidfd_open(number)
            except ProcessLookupError:
                continue
            try:
                # Looked at again with the process held, because its number could belong to another one by now.
                if number in self.windows():
                    signal.pidfd_send_signal(held, stop)
            except ProcessLookupError:
                pass
            finally:
                os.close(held)

    def clear(self, patience=10):
        """Close the window and wait until its program is really gone. A tmux server that ends does not wait for that, and systemd
        keeps the window in a scope of its own, so it can also be left over from a seat that was killed."""
        self.close()
        if machine.WINDOWS:
            return  # No tmux process or Linux process table to drain.
        for stop in (None, signal.SIGTERM, signal.SIGKILL):
            if stop:
                self.signal(stop)
            deadline = time.monotonic()+patience
            while self.windows():
                if time.monotonic() >= deadline:
                    break
                time.sleep(.1)
            else:
                return
        raise OSError("the window does not end")

    def end(self, patience=10):
        """Codex takes over, now or since a seat that was killed. What Claude was just saying stays on the page."""
        self.clear(patience)
        self.cut()

    def cut(self):
        hook.catch_up(self.store.path, self.target)
        with self.store.db() as db:
            at = db.execute(f"SELECT max(at) FROM seat_parts WHERE {hook.OWN}", hook.own(self.target)).fetchone()[0]
        if at is not None:
            self.record({"hook_event_name": "Cut"}, at)

    def screen(self):
        return self.tmux("capture-pane", "-p", "-e", "-t", "=seat:").stdout

    def until(self, test, limit=3):
        end = time.monotonic()+limit
        while True:
            if test(field(self.screen())):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.2)

    def write(self, text, files=(), mark=MARK, ident=None):
        """Type one owner message. Return False, with nothing submitted, unless the box is free."""
        screen = self.screen()
        found = field(screen)
        key = (ident, mark, text)
        strict = mark in (CONTINUE, NOTE.format(0))
        self.blocked = "paste"
        if found is None:
            words = bare(screen)
            self.blocked = "compact" if COMPACT.search(words) else "question" if QUESTION.search(words) else "cover"
            if strict:
                return False
            if self.blocked == "question":
                self.escape(screen)
            if not self.until(lambda box: box == "", 2):
                return False
        elif found and (not self.typed or self.typed[0] != key):
            self.blocked = "draft"
            # Even a marked draft may belong to a stopped turn. Never submit it for a new row.
            return False
        if not found and (not self.typed or self.typed[0] != key):
            # The mark comes first, so a leading ! or / is text and never a shell or slash command.
            paths = " ".join(self.keep(files, ident))
            value = mark+text+("\nPictures: "+paths if paths else "")
            self.tmux("load-buffer", "-b", "owner", "-", text=value)
            self.tmux("paste-buffer", "-p", "-r", "-d", "-b", "owner", "-t", "=seat:")
            self.typed = key, value

        # A prefix can be a partial paste. Claude may wrap long lines or replace a paste with one chip.
        expected = self.typed[1]

        def matches(box):
            if not box or strict:
                return box == expected
            if box == expected or PASTE.fullmatch(box):
                return True
            # The screen can omit spaces at a wrap. Spaces within a visible line must match.
            rest = expected
            for line in box.splitlines():
                line = line.lstrip()
                if not rest.startswith(line):
                    return False
                rest = rest[len(line):].lstrip()
            return not rest

        if not self.until(matches):
            return False
        if ident is not None:
            # The hook may see both prompt and answer before submitted() can run, even after a crash.
            self.store.cache_put(hook.ENTERING+self.target, time.time(), [ident, hook.paste_id(expected), hook.uptime()])
        if isinstance(self.store, shifts.Seated):
            self.store.duty()
        if ident is not None and not matches(field(self.screen())):
            return False
        self.entered, self.entered_up = time.time(), hook.uptime()
        self.enter()
        return True

    def enter(self):
        self.tmux("send-keys", "-t", "=seat:", "Enter")
        # Giving up restarts the session and sends the message again, so give a busy machine time to take it.
        if not self.until(lambda box: not box, 20):
            raise ConnectionError("message not submitted")
        self.typed = None

    def keep(self, files, ident=None):
        for position, data in files:
            seat.INBOX.mkdir(mode=0o700, parents=True, exist_ok=True)
            tag = int(time.time()) if ident is None else ident
            path = seat.INBOX/f"{self.target}-{tag}-{position}.{media.mime(data).split('/')[1]}"
            path.write_bytes(data)
            path.chmod(0o600)
            yield str(path)

    def close(self):
        self.tmux("kill-server", check=False)

    def report(self):
        if time.monotonic() >= self.beat:
            if self.tmux("has-session", "-t", "=seat", check=False).returncode:
                raise ConnectionError("session ended")
            contexts.touch(self.store, self.target)
            self.beat = time.monotonic()+20

    def unheard(self):
        """A window that hangs at rest takes no message: it does not show the words, or nothing follows the Enter key."""
        if self.stuck is not None and self.blocked == "paste":
            return True
        with self.store.db() as db:
            return db.execute("SELECT 1 "+seat.WAITING+"AND author IS NOT 'hub' AND handed IS NOT NULL LIMIT 1", (self.target,)).fetchone() is not None

    def pulse(self):
        """A window that hangs stands still. One that waits only counts the seconds."""
        words = bare(self.screen())
        moving = CLOCKS.sub("", words)
        if moving != self.seen:
            self.seen = moving
            self.life.sign()
        found = RETRY.search("\n".join([line for line in words.splitlines() if line.strip()][-12:]))
        if found and int(found[1]) > 1:
            self.lost("down", self.life.at)
        elif not found:
            self.found("down")
        return self.windows(), False

    def remind(self):
        """Never here. Everything typed into this window carries the owner's mark, and the Hub does not speak as the owner."""

    def helping(self):
        with self.store.db() as db:
            return db.execute("SELECT 1 FROM helpers WHERE seat=? AND ended IS NULL LIMIT 1", (self.target,)).fetchone() is not None

    def ready_live(self):
        """Retry a skipped start before reading hooks or acting on an old row."""
        now = contexts.live(self.store, self.target)
        if self.initial is not None or now is None or (now.get("turned_up") or 0) > hook.uptime():
            used = self.initial[0] if self.initial is not None else (now or {}).get("used")
            if not contexts.observe(self.store, self.target, used, self.applied, False, reset=self.reset):
                return False
            self.initial = None
        return True

    def step(self, wait=1):
        time.sleep(wait)
        if not self.ready_live():
            return
        hook.catch_up(self.store.path, self.target)
        self.report()
        now = contexts.live(self.store, self.target)
        if now and self.life.due():
            self.look_alive((now["busy"] or self.unheard()) and not now.get("compacting"))
            now = contexts.live(self.store, self.target)  # The look at the window takes a moment, and what is typed next depends on this.
        if not now or self.stopping or now.get("compacting"):
            return
        if not now["busy"] and self.wanted() != (self.applied, self.engine) and not self.helping():
            self.close()
            self.start()
            return
        self.settle()
        if not self.claimable():
            return
        if self.owed:
            # Before anything else, so that nothing is done twice.
            self.went(self.announce(now))
            return
        if not now["busy"] and not self.stopping:
            if renewal.check(self):
                return
        else:
            self.calm = 0
        item = self.log.claim()
        if not item:
            if not now["busy"]:
                self.resume_quota()
            return
        sent, self.entered, self.entered_up = False, None, None
        try:
            peer = item["author"] == "hub" and item["text"].startswith(PEER)
            mark = PEER if peer else SEAL if item["author"] == "owner" else MARK
            sent = self.write(item["text"][0 if mark == MARK else len(mark):]+("" if peer else self.news(item))+seat.again(item), item["files"], mark, item["id"])
        except OSError as exc:
            if self.entered or not disk_full(exc):
                raise
            self.log.delay("disk", item["id"])
            return  # The pictures can wait. Keep the running turn alive.
        finally:
            # A note can wait on its own only before Enter. Never replace an existing paste or draft.
            if not self.entered:
                if item["id"] == self.log.note:
                    self.log.defer_note(item["id"], self.blocked)
                else:
                    self.log.release(item)
        if sent:
            if item["id"] == self.log.note:
                self.log.arrived(item["id"])  # Enter was accepted and the input box cleared.
            else:
                self.log.submitted(item["id"], self.entered, now["busy"], self.entered_up)
        self.went(sent, item["id"])

    def free_box(self, mark=CONTINUE, text=""):
        # A slow paste can finish after the first check. Only take our own unchanged note.
        found = field(self.screen())
        return found == "" or bool(mark and self.typed == ((None, mark, text), mark+text) and found == mark+text)

    def continue_work(self):
        return self.write("", mark=CONTINUE)

    def escape(self, screen):
        # A stale idle signal alone is not enough. Escape can also interrupt work.
        now = contexts.live(self.store, self.target)
        words = bare(screen)
        if (now and now["fresh"] and not now["busy"] and not now.get("compacting") and "esc to interrupt" not in words.lower()
                and not COMPACT.search(words) and (self.pressed is None or time.monotonic()-self.pressed > 60)):
            self.pressed = time.monotonic()
            self.tmux("send-keys", "-t", "=seat:", "Escape")

    def went(self, sent, number=None):
        """After a try to type something. The page hears it once when the window stays occupied."""
        if sent:
            if self.stuck is not None:
                self.log.delay(None)
            self.stuck, self.pressed, self.told = None, None, False
            return
        self.stuck = self.stuck or time.monotonic()
        self.log.delay(self.blocked, number)
        if time.monotonic()-self.stuck <= 45:
            return
        screen = self.screen()
        if not self.told:
            self.remember(screen)
            self.tell(STUCK, final=False, author="hub")
            self.told = True
        # Something that write() does not know covers the box. At rest one Escape closes it and can stop nothing. Two in a row would
        # open the list of earlier messages, so the next one waits. Text in the box can be a draft: it stays.
        if field(screen) is None:
            self.escape(screen)

    def remember(self, screen):
        """What covered the box, to find the cause later. Private: it can show the end of the conversation."""
        try:
            KEPT.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = KEPT/f"{self.target}.txt"
            path.touch(0o600)
            path.write_text(time.strftime("%F %T UTC\n", time.gmtime())+"\n".join(screen.splitlines()[-25:])+"\n")
        except OSError:
            pass  # Only a help for a repair. The messages matter more.

    def cut_off(self):
        self.signal(signal.SIGKILL)

    def leave(self):
        self.close()
        with contexts.heartbeat():
            contexts.idle(self.store, self.target)
