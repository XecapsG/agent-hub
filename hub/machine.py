"""What differs between Linux and Windows. The rest of the Hub asks here and holds no `if windows` of its own.

On Linux each function is what stood at the place that calls it now. On Windows there are no UNIX sockets in Python, no file modes, no
user numbers and no signals to a program. docs/windows-plan.md says what takes their place and what is left out.
This file imports nothing of the Hub, because the setup needs it before there are settings, and little else, because every hook of a
session loads it.
"""
import errno
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import time

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import ctypes  # It asks Windows for functions here and not later, because the guard of the demo refuses that.
    import msvcrt
    TICKS = ctypes.WinDLL("kernel32").GetTickCount64
    TICKS.restype, TICKS.argtypes = ctypes.c_ulonglong, ()
else:
    import fcntl
    import pwd
    import resource


def started():
    """Ends a program that was started without UTF-8. Windows would read and write every file in the code page of the computer."""
    if WINDOWS and not sys.flags.utf8_mode:
        raise SystemExit("Start the Hub with bin\\hub.cmd, or with python -X utf8")


def up():
    """Seconds since the computer started, with the time it slept. The same for every process, and nobody can set this clock."""
    return TICKS()/1000 if WINDOWS else time.clock_gettime(time.CLOCK_BOOTTIME)


# ---- files

# For os.open() on a file that is ours alone: never through a link, and no program started from here gets it. Windows has no such flag
# for links. There the folder of the account keeps others out, and beneath() looks for links where a name comes from outside.
OURS = os.O_NOINHERIT | os.O_BINARY if WINDOWS else os.O_NOFOLLOW | os.O_CLOEXEC


def mine(info):
    """Whether a file belongs to this account. Windows gives no number for that. There the rights of the folder decide."""
    return WINDOWS or info.st_uid == os.getuid()


def replace(draft, path):
    """Put a finished file in the place of another one. Windows refuses that as long as somebody reads the old one, which is a moment."""
    for _ in range(100 if WINDOWS else 0):
        try:
            return os.replace(draft, path)
        except PermissionError:
            time.sleep(.02)
    os.replace(draft, path)


def plain(link, root):
    """How somebody names a file, turned into the way it is written on Linux. On Windows an address of a file may have a drive and strokes
    to the left, or look like /c/folder in Git Bash. What lies below `root` is named from there, anything else keeps its colon."""
    if not WINDOWS:
        return link
    text, base = re.sub(r"^/([a-zA-Z])/", r"\1:/", link.replace("\\", "/")), Path(root).as_posix().rstrip("/")+"/"
    return text[len(base):] if text.lower().startswith(base.lower()) else text


DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", *(port+digit for port in ("COM", "LPT") for digit in "0123456789\u00b9\u00b2\u00b3")}


def reserved(name):
    """Whether Windows reads one part of a path as something else than a file of that name: a device such as NUL, also as nul.txt, another
    file, or a pattern. Python knows this by itself from 3.13 on, and both are asked."""
    return (name.partition(".")[0].rstrip(" ").upper() in DEVICES or name[-1:] in (".", " ") or any(sign in '<>:"/\\|?*' or sign < " " for sign in name)
            or getattr(os.path, "isreserved", lambda _: False)(name))


def beneath(root, path):
    """Open one file below a folder for reading, without following a link at any step. Returns its number."""
    if WINDOWS:
        # The true name of the file has to be the name that was asked for. That refuses links and junctions, and also the other ways to
        # write a name there, which a check of the name would not have seen: SECRET~1.TXT, "name.txt." and name.txt:stream.
        whole = os.path.join(os.path.realpath(root), *path.parts)
        def straight():
            return not any(map(reserved, path.parts)) and os.path.normcase(os.path.realpath(whole)) == os.path.normcase(whole)
        if not straight():
            raise OSError(errno.ELOOP, "not a plain name")
        fd = os.open(whole, os.O_RDONLY | OURS)
        try:
            if not straight() or not os.path.samestat(os.fstat(fd), os.lstat(whole)):
                raise OSError(errno.ELOOP, "not a plain name")
        except BaseException:
            os.close(fd)
            raise
        return fd
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in path.parts[:-1]:
            inner = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = inner
        return os.open(path.name, flags | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def hold(fd, shared=False):
    """Lock an open file until it is closed, or raise BlockingIOError at once. The system lets go when the process ends, however it
    ends. `shared` is for a look whether somebody holds it: two looks do not disturb each other."""
    if not WINDOWS:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        return
    # The first byte of the file, which nobody reads. Every lock is exclusive here, so a look that meets another look tries again.
    for left in reversed(range(5 if shared else 1)):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            return msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EDEADLK):
                raise
            if not left:
                raise BlockingIOError(errno.EAGAIN, "locked by somebody else") from None
            time.sleep(.01)


# ---- who asks, and where the page listens

SOCKETS = not WINDOWS  # Whether the Hub can listen on a file that only this account and the ones before it can open.


def local_peer(connection):
    """Whether the other end is this account or the system itself, by the word of the kernel. Only then a header may name a person. Any
    program and any other account can reach a port, so over a port the answer is no."""
    if not SOCKETS or connection.family != socket.AF_UNIX:
        return False
    return struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] in (0, os.getuid())


class Loopback:
    """What a server on 127.0.0.1 has before ThreadingHTTPServer in its bases."""
    # One page asks for more than twenty files at once.
    request_queue_size = 512
    # On Linux this only means not to wait after a restart. On Windows any other program could then listen on the same port.
    # https://learn.microsoft.com/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse
    allow_reuse_address = not WINDOWS

    def server_bind(self):
        if WINDOWS:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not the bind of http.server, which asks the network for the name of this computer.
        from socketserver import TCPServer
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


# ---- programs

# Steps of the processor's clock in a second and bytes in a page of memory, as /proc counts them. Windows has no /proc.
TICK, PAGE = (100, 4096) if WINDOWS else (os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE"))

# Without these no program starts there, and Python opens no connection.
NEEDED = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT") if WINDOWS else ()
# So that a small program does not flash a black window.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
# What asks a program to end in an orderly way, besides Ctrl+C. On Windows SIGBREAK also comes when somebody closes the window.
ENDINGS = (signal.SIGTERM, signal.SIGBREAK) if WINDOWS else (signal.SIGTERM,)
# What starts a program apart from this one, for end_all().
APART = QUIET if WINDOWS else {"start_new_session": True}


def end_all(process):
    """End a program that was started with APART, and everything that it has started."""
    if not WINDOWS:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    tool = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
    try:
        subprocess.run([tool, "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, **QUIET)
    except (OSError, subprocess.SubprocessError):
        pass
    process.kill()


def user():
    return os.environ.get("USERNAME") or "owner" if WINDOWS else pwd.getpwuid(os.getuid()).pw_name


def needed(*more):
    """What every program needs of the variables of this one. Nothing on Linux."""
    return {name: os.environ[name] for name in (*NEEDED, *more) if name in os.environ} if WINDOWS else {}


def environment():
    """For a small program of the system: nothing of what the caller has set."""
    if WINDOWS:
        return {**needed("PATH", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), "LC_ALL": "C", "TZ": "UTC", "GIT_TERMINAL_PROMPT": "0"}
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC", "HOME": pwd.getpwuid(os.getuid()).pw_dir,
            "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "GIT_TERMINAL_PROMPT": "0"}


def nest(home, folder):
    """What moves the home folder and the temporary files of a program to another place."""
    if WINDOWS:
        return {"HOME": str(home), "USERPROFILE": str(home), "TEMP": str(folder), "TMP": str(folder), "TMPDIR": str(folder)}
    return {"HOME": str(home), "TMPDIR": str(folder)}


def library():
    """Where Python and its library lie."""
    if WINDOWS:
        # python.exe, Lib and DLLs lie in one folder of their own, and Python looks through all of it for a module.
        return {Path(sys.base_prefix).resolve()}
    import sysconfig
    return {Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "platstdlib")}


def limit(memory, seconds, written):
    """What this process may use at most. Only called where the pictures are made smaller, which Windows leaves out."""
    if not WINDOWS:
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds+1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (written, written))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
