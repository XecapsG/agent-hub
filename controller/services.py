"""Keeps the page and the chats running where there is no systemd, which is on Windows. Nothing here needs an administrator.

One supervisor for each account and each Hub: it starts the page and one process for each chat, starts what has ended again after a pause
that grows, and takes all of them along when it ends. Which ones it runs lies as empty files in .work/services, next to what they print.
`bin\\hub.cmd setup` puts one small file into the startup folder of the account, so that Windows starts the supervisor after the sign-in.

    bin\\hub.cmd start     start the supervisor, if it is not there
    bin\\hub.cmd stop      end it with all it has started, until the next sign-in
    bin\\hub.cmd remove    end it and take away what setup has put outside of the folder of the Hub

systemctl() answers the few words that controller/workspaces.py and controller/setup.py say to systemd elsewhere.
"""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time

from hub import machine
from hub.config import ROOT, either
from hub.names import LOGS as FOLDER, RUN, SEAT, SLUG
from hub.providers import HIDDEN, PROVIDERS, folders

PAGE = SLUG+"-hub"
LOCK, STOP = RUN/"services.lock", FOLDER/"stop"
WAIT = 0.5  # Seconds between two looks.
PAUSE = {PAGE: 5}  # Seconds until something that has ended is started again the first time. As in config/units.
CHAT = 15
LONGEST, STEADY = 120, 600  # The pause doubles up to this one, and begins anew after so many seconds without an end.
GRACE = 30  # Seconds to end in an orderly way.
LARGEST = 10**6  # Bytes of what one of them has printed. Then a new file begins, and one old one is kept.


def stem(service):
    return service.removesuffix(".service")


def mark(service):
    return FOLDER/(stem(service)+".on")


def wanted():
    """What should run, the page first."""
    names = [path.stem for path in FOLDER.glob("*.on")]
    return sorted((name for name in names if name == PAGE or name.startswith(SEAT+"@")), key=lambda name: (name != PAGE, name))


def command(name):
    return [*machine.PYTHON, "-m", *(("hub", "serve") if name == PAGE else ("controller.desk", name.removeprefix(SEAT+"@")))]


def surroundings():
    """As in config/units: the usual folders of the AI programs first, and no key of a terminal, which setup has not counted either."""
    env = {name: value for name, value in os.environ.items() if name not in HIDDEN}
    usual = dict.fromkeys(str(folder) for row in PROVIDERS for folder in folders(row))
    return {**env, "PATH": os.pathsep.join([*usual, env.get("PATH", "")]), "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}


def paper(name):
    """The file for what one of them prints. Nobody has it open when this is called."""
    path = FOLDER/(name+".log")
    if path.exists() and path.stat().st_size > LARGEST:
        machine.replace(path, path.with_suffix(".old.log"))
    return path.open("a")


class Service:
    process = asked = None  # The process, and until when it may take to end after it was asked to.
    began = again = ends = 0  # When it was started, from when on it may be started, and how often it has ended early.
    since = None  # The time of the file that wants it. A new time means: start now.


class Supervisor:
    def __init__(self, command=command, wanted=wanted, clock=time.monotonic):
        self.command, self.wanted, self.clock = command, wanted, clock
        self.all, self.env = {}, surroundings()

    def note(self, text):
        print(time.strftime("%Y-%m-%d %H:%M:%S"), text, flush=True)

    def start(self, name, one):
        try:
            with paper(name) as out:
                one.process = subprocess.Popen(self.command(name), cwd=ROOT, env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=out, **machine.GROUP)
        except OSError as exc:
            self.note(f"{name} did not start: {type(exc).__name__}")
            self.later(name, one)
            return
        one.began, one.asked = self.clock(), None
        self.note(f"{name} started as process {one.process.pid}")

    def later(self, name, one):
        pause = min(PAUSE.get(name, CHAT)*2**one.ends, LONGEST)
        one.ends, one.again = min(one.ends+1, 10), self.clock()+pause
        self.note(f"{name} again in {pause} s")

    def look(self, names):
        """One pass. It never waits, so a chat that takes long to end holds up nothing else."""
        for name in names:
            self.all.setdefault(name, Service())
        for name, one in list(self.all.items()):
            here = name in names
            if here and one.since != (since := changed(name)):
                one.since, one.ends, one.again = since, 0, 0
            if one.process:
                code = one.process.poll()
                if code is None:
                    if not here:
                        self.end(name, one)
                    continue
                self.note(f"{name} ended with {code}")
                one.process = None
                if here and one.asked is None:
                    if self.clock()-one.began >= STEADY:
                        one.ends = 0
                    self.later(name, one)
            if not here:
                del self.all[name]
            elif self.clock() >= one.again:
                self.start(name, one)

    def end(self, name, one):
        if one.asked is None:
            one.asked = self.clock()+GRACE
            machine.ask_to_end(one.process)
        elif self.clock() > one.asked:
            self.note(f"{name} is ended by force")
            machine.end_all(one.process)

    def run(self, stopping=lambda: False):
        try:
            while not stopping():
                self.look(self.wanted())
                time.sleep(WAIT)
        finally:
            while self.all:
                self.look([])
                time.sleep(.1)


def changed(name):
    try:
        return mark(name).stat().st_mtime_ns
    except OSError:
        return None


def supervise():
    """The process that stays."""
    from . import seat
    try:
        with seat.keeping(LOCK, 2):  # Whoever looks whether one runs holds the lock for an instant.
            machine.gather()
            STOP.unlink(missing_ok=True)
            asked = []
            for sign in (*machine.ENDINGS, signal.SIGINT):
                signal.signal(sign, lambda *_: asked.append(True))
            one = Supervisor()
            one.note(f"supervisor started as process {os.getpid()}")
            one.run(lambda: asked or STOP.exists())
            STOP.unlink(missing_ok=True)
            os._exit(0)  # The lock goes with the process and not before it: who sees it free finds no file open any more.
    except BlockingIOError:
        print("It is running already.", file=sys.stderr)
        return 1


# ---- what somebody types, and what setup asks for

def running():
    from . import seat
    return seat.kept(LOCK)


def until(what, seconds):
    limit = time.monotonic()+seconds
    while not what():
        if time.monotonic() > limit:
            return False
        time.sleep(.1)
    return True


def start():
    """Whether the supervisor runs. It gets a hidden console of its own, so closing this terminal does not end it."""
    if running():
        return True
    FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
    with paper("supervisor") as out:
        subprocess.Popen([*machine.PYTHON, "-m", "controller.services", "run"], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=out, **machine.ALONE)
    return until(running, 15)


def stop():
    if not running():
        return True
    STOP.touch()
    return until(lambda: not running(), GRACE+15)


def systemctl(verb, *args):
    """The exit code that systemctl --user would give."""
    names = [name for name in args if not name.startswith("--")]
    if verb == "enable":
        FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in names:
            mark(name).touch()
        return 0 if start() else 1
    if verb == "disable":
        for name in names:
            mark(name).unlink(missing_ok=True)
        return 0
    if verb == "is-active":
        return 0 if running() and all(mark(name).exists() for name in names) else 3
    return 0  # reset-failed and daemon-reload: enable has the same effect here.


def entry():
    """The file in the startup folder and its text. It is read by cmd.exe, in the code page that its third line sets."""
    path = str(ROOT/"bin/hub.cmd").replace("%", "%%")
    return machine.startup()/(PAGE+".cmd"), f"""@echo off
rem Starts Agent Hub after the sign-in. bin\\hub.cmd setup wrote this, bin\\hub.cmd remove takes it away.
chcp 65001 >nul
"{path}" start
"""


def remove():
    """Take away what lies outside of the folder of the Hub. Returns what stays, in words."""
    path, text = entry()
    if path.exists() and path.read_text() == text:
        path.unlink()
    for folder in (FOLDER, RUN):
        shutil.rmtree(folder, ignore_errors=True)
        until(lambda: not folder.exists() or shutil.rmtree(folder, ignore_errors=True), 5)
    return (f"Stopped, and it no longer starts after the sign-in. What stays: the folder of the Hub, {ROOT}, with the settings, the chats and the uploaded files. "
                  "Delete it yourself if you do not want them any more. Your projects stay too, and the AI programs with their sign-ins.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hub", description="Keeps the page and the chats running, where there is no systemd.")
    parser.add_argument("word", choices=["start", "stop", "remove", "run"])
    word = parser.parse_args(argv).word
    if machine.SYSTEMD:
        print("This computer has systemd: bin/hub setup makes the services, and systemctl --user starts and stops them.", file=sys.stderr)
        return 1
    if word == "run":
        return supervise()
    if word == "start":
        if not wanted():
            print(f"Nothing is set up yet. Run {machine.HUB} setup first", file=sys.stderr)
            return 1
        if not start():
            print("It did not start. The reason is in "+str(FOLDER/"supervisor.log"), file=sys.stderr)
            return 1
        print("The page and the chats run in the background. To stop them: "+machine.HUB+" stop")
        return 0
    if not stop():
        print("It has not ended yet. Try again in a minute.", file=sys.stderr)
        return 1
    print(remove() if word == "remove" else "Stopped. It starts again after the next sign-in, or now with "+machine.HUB+" start")
    return 0


if __name__ == "__main__":
    machine.started()
    sys.exit(main())
