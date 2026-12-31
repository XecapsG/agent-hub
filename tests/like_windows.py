"""Run a Python program on Linux without what Windows does not have:

    env -u HOME USERPROFILE="$HOME" python3 -X utf8 tests/like_windows.py -m MODULE ARGUMENTS

A program that finds only HOME has no home folder, and Python that is started from here by its own name runs under this file too. It takes away the modules, functions and constants that Python has only on UNIX, and says to be Windows. A file that is open cannot be
replaced or deleted, and a folder in which the program stands stays. Paths, line ends and the calls of Windows itself are not
imitated: .github/workflows/windows.yml tries those on a real one. Programs that the tests start by ground.PYTHON run like this too.
"""
import builtins
import errno
import io
import os
import runpy
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace

# These look at the system once, when they are loaded.
import asyncio  # noqa: F401
import concurrent.futures  # noqa: F401
import ctypes.util
import http.server  # noqa: F401
import sqlite3  # noqa: F401
import ssl  # noqa: F401
import tempfile  # noqa: F401
import unittest.mock  # noqa: F401
import urllib.request  # noqa: F401
import uuid  # noqa: F401
import webbrowser  # noqa: F401
import zoneinfo

import fcntl

GONE = ("fcntl", "grp", "pty", "pwd", "resource", "termios", "tty", "syslog", "posix_ipc")


def two_ends():
    """Two connected ones over 127.0.0.1, as Python makes them where the system has no such call."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        one = socket.create_connection(server.getsockname())
        return one, server.accept()[0]


MISSING = {
    os: "O_CLOEXEC O_DIRECTORY O_NOFOLLOW O_NONBLOCK chown fchown fchmod fork forkpty getegid geteuid getgid getgroups getloadavg getpgid "
        "getpriority getsid getuid killpg lchown major memfd_create minor mkfifo nice openpty pread pwrite sched_getaffinity sched_setaffinity setgid "
        "setpriority setsid setuid statvfs sysconf wait3 wait4",
    time: "clock_gettime CLOCK_BOOTTIME CLOCK_MONOTONIC CLOCK_REALTIME",
    socket: "AF_UNIX SO_PEERCRED SO_REUSEPORT", socketserver: "UnixStreamServer UnixDatagramServer ThreadingUnixStreamServer",
    signal: "SIGKILL SIGHUP SIGQUIT SIGUSR2 SIGSTOP SIGCONT SIGPIPE pidfd_send_signal pthread_kill alarm setitimer"}


def library(name, **more):
    """A few functions of Windows itself, called through ctypes."""
    def ticks():
        return int(clock(BOOT)*1000)

    def fine(out):
        out._obj.value = int(clock(BOOT)*10_000_000)

    def token(handle, what, into, size, needed):
        into._obj.value = 3  # An ordinary terminal.
        return 1

    def join(job, process):
        """The job object: from now on, what this process starts is ended with it."""
        def tie():
            ctypes.CDLL(None).prctl(1, 9)  # PR_SET_PDEATHSIG, SIGKILL

        class Tied(subprocess.Popen):
            def __init__(self, *args, **more):
                super().__init__(*args, **{"preexec_fn": tie, **more})
        subprocess.Popen = Tied
        return 1

    def known(name, flags, account, into):
        into._obj.value = os.path.expanduser("~/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup")
        return 0
    clock, BOOT = CLOCK
    functions = {
        "kernel32": {"GetTickCount64": ticks, "GetUserDefaultUILanguage": lambda: 0x409, "GetCurrentProcess": lambda: -1, "CloseHandle": lambda handle: 1,
                     "CreateJobObjectW": lambda *_: 1, "SetInformationJobObject": lambda *_: 1, "AssignProcessToJobObject": join},
        "api-ms-win-core-realtime-l1-1-1": {"QueryInterruptTimePrecise": fine},
        "advapi32": {"OpenProcessToken": lambda *_: 1, "GetTokenInformation": token},
        "shell32": {"SHGetKnownFolderPath": known}, "ole32": {"CoTaskMemFree": lambda path: None}}
    if name not in functions:
        raise OSError(f"like_windows.py knows no library {name}")
    return SimpleNamespace(**functions[name])  # A function asked of the wrong library is missing, as on Windows.


CLOCK = time.clock_gettime, time.CLOCK_BOOTTIME


def locking(fd, mode, count, lock=fcntl.flock):
    """msvcrt.locking() for a look or a lock that does not wait. Another open file of the same process counts as somebody else."""
    try:
        lock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise PermissionError(errno.EACCES, "Permission denied") from None


def open_here(path, readlink=os.readlink):
    """Whether this program has the file open. Asked number by number, because the guard of the demo refuses to list a folder of the system."""
    path = os.path.realpath(path)
    for number in range(512):
        try:
            if readlink(f"/proc/self/fd/{number}") == path:
                return True
        except OSError:
            continue
    return False


def stubborn(real, which):
    def call(*args, **more):
        if open_here(args[which]):
            raise PermissionError(errno.EACCES, "The process cannot access the file because it is being used by another process", str(args[which]))
        return real(*args, **more)
    return call


def standing(real):
    def call(path, *args, **more):
        try:
            here = os.getcwd()
        except FileNotFoundError:
            here = ""
        if os.path.realpath(path) == here:
            raise PermissionError(errno.EACCES, "The process cannot access the file because it is being used by another process", str(path))
        return real(path, *args, **more)
    return call


def without_folder(real):
    def call(*args, dir_fd=None, **more):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        return real(*args, **more)
    return call


HIDDEN = ("/proc", "/sys", "/run")


def hidden(real, event=""):
    """What only Linux has cannot be found."""
    def call(path=".", *args, **more):
        if isinstance(path, (str, os.PathLike)) and (str(path)+"/").startswith(tuple(place+"/" for place in HIDDEN)):
            if event:
                sys.audit(event, str(path))  # Python tells about the attempt before it looks.
            raise FileNotFoundError(errno.ENOENT, "The system cannot find the path specified", str(path))
        return real(path, *args, **more)
    return call


class Entry:
    """One name of a folder. Windows gives its size and times along with it, but the numbers that say which file it is are all zero."""
    def __init__(self, entry):
        self.entry = entry

    def __getattr__(self, name):
        return getattr(self.entry, name)

    def __fspath__(self):
        return self.entry.path

    def stat(self, *, follow_symlinks=True):
        make, (known, more) = self.entry.stat(follow_symlinks=follow_symlinks).__reduce__()
        return make((known[0], 0, 0, 0, *known[4:]), more)


class Entries:
    def __init__(self, found):
        self.found, self.close = found, found.close

    def __iter__(self):
        return self

    def __next__(self):
        return Entry(next(self.found))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def nameless(real):
    def call(*args):
        return Entries(real(*args))
    return call


def sockets_only(real):
    def call(*lists):
        if any(not isinstance(item, (socket.socket, int)) for some in lists[:3] for item in some):
            raise OSError(errno.ENOTSOCK, "An operation was attempted on something that is not a socket")
        return real(*lists)
    return call


def written(real):
    """Windows knows none of the signs that only the C library of Linux has, such as %-d."""
    def call(form, *args):
        if "%-" in form:
            raise ValueError("Invalid format string")
        return real(form, *args)
    return call


def person(path):
    """The home folder as Windows knows it. HOME is a name that only other systems have."""
    given = os.fspath(path)
    home = os.environ.get("USERPROFILE") or "HOMEPATH" in os.environ and os.environ.get("HOMEDRIVE", "")+os.environ["HOMEPATH"]
    return home+given[1:] if home and isinstance(given, str) and (given == "~" or given.startswith("~/")) else given


def again(start):
    """What a test starts as sys.executable is Python on the same Windows. Without this it would be a program of Linux."""
    def call(self, args, *more, **options):
        if isinstance(args, (list, tuple)) and args and args[0] == sys.executable and os.path.abspath(__file__) not in map(str, args):
            args = [sys.executable, "-X", "utf8", os.path.abspath(__file__), *args[1:]]
        return start(self, args, *more, **options)
    return call


def become():
    os.path.expanduser = person
    subprocess.Popen.__init__ = again(subprocess.Popen.__init__)
    zoneinfo.reset_tzpath(())  # No list of time zones, unless somebody has the package tzdata.
    time.strftime = written(time.strftime)
    ctypes.WinDLL = library
    msvcrt = ModuleType("msvcrt")
    msvcrt.LK_NBLCK, msvcrt.locking = 2, locking
    sys.modules["msvcrt"] = msvcrt
    for name in GONE:
        sys.modules[name] = None
    # The host subprocess implementation still needs SIGKILL for timeouts.
    subprocess.signal = SimpleNamespace(**vars(signal))
    # Python asks Windows itself for the free space of a disk.
    shutil.disk_usage = lambda path, look=os.statvfs, answer=type(shutil.disk_usage("/")): (lambda d: answer(
        d.f_blocks*d.f_frsize, (d.f_blocks-d.f_bfree)*d.f_frsize, d.f_bavail*d.f_frsize))(look(path))
    for module, names in MISSING.items():
        for name in names.split():
            if hasattr(module, name):
                delattr(module, name)
    os.O_BINARY, os.O_NOINHERIT = 0, 0
    socket.SO_EXCLUSIVEADDRUSE = socket.SO_REUSEADDR  # What it does cannot be tried here. This one, as there, gives a port back at once.
    subprocess.CREATE_NO_WINDOW, subprocess.CREATE_NEW_PROCESS_GROUP = 0, 0
    signal.SIGBREAK = signal.CTRL_BREAK_EVENT = signal.SIGUSR1
    shutil._use_fd_functions = False
    shutil.sys = ssl.sys = SimpleNamespace(**vars(sys))  # These go on with what is really here.
    rename = os.rename

    def move(source, target, **options):
        # Windows rename refuses an existing name. Only replace can overwrite.
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, "File exists", str(target))
        return rename(source, target, **options)

    os.replace, os.rename = stubborn(os.replace, 1), stubborn(stubborn(move, 1), 0)
    os.unlink, os.remove, os.rmdir = stubborn(os.unlink, 0), stubborn(os.remove, 0), standing(os.rmdir)
    socket.socketpair = two_ends
    os.open, select.select = without_folder(hidden(os.open, "open")), sockets_only(select.select)
    os.stat, os.listdir, os.scandir = hidden(os.stat), hidden(os.listdir, "os.listdir"), nameless(hidden(os.scandir, "os.scandir"))
    io.open = builtins.open = hidden(open, "open")
    sys.platform = "win32"


if __name__ == "__main__":
    while sys.argv[1:2] and sys.argv[1] in ("-s", "-E", "-B", "-X"):
        sys.dont_write_bytecode |= sys.argv[1] == "-B"
        del sys.argv[1:3 if sys.argv[1] == "-X" else 2]  # Where a test puts them for Python itself.
    if sys.argv[1:2] and sys.argv[1].endswith(".py"):
        sys.argv.insert(1, "-f")
    if len(sys.argv) < 3 or sys.argv[1] not in ("-m", "-c", "-f"):
        raise SystemExit(__doc__)
    become()
    sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[2])) if sys.argv[1] == "-f" else os.getcwd()
    try:
        from hub import machine
        machine.PYTHON = (sys.executable, "-X", "utf8", "-B", os.path.abspath(__file__))  # What the Hub starts from here is no Linux either.
    except ImportError:
        pass  # Not the folder of a Hub.
    _, kind, what, *rest = sys.argv
    sys.argv = [what if kind != "-c" else "-c", *rest]
    if kind == "-f":
        runpy.run_path(what, run_name="__main__")
    elif kind == "-m":
        runpy.run_module(what, run_name="__main__", alter_sys=True)
    else:
        exec(compile(what, "<string>", "exec"), {"__name__": "__main__"})
