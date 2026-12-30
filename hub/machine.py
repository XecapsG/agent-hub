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
import stat
import struct
import subprocess
import sys
import time

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import ctypes  # It asks Windows for functions here and not later, because the guard of the demo refuses that.
    import msvcrt

    def of(library, name, gives, *takes):
        """One function of Windows. Its types are written out, because a handle or an address would be cut to 32 bits otherwise."""
        function = getattr(ctypes.WinDLL(library, use_last_error=True), name)
        function.restype, function.argtypes = gives, takes
        return function
    TICKS = of("kernel32", "GetTickCount64", ctypes.c_ulonglong)
    try:
        # In steps of 100 ns. The old clock stands still for up to 16 ms, so two events can have the same time. Microsoft's own packages take
        # it from this library, its page names kernel32: https://learn.microsoft.com/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryinterrupttimeprecise
        FINE = of("api-ms-win-core-realtime-l1-1-1", "QueryInterruptTimePrecise", None, ctypes.POINTER(ctypes.c_ulonglong))
    except (OSError, AttributeError):
        FINE = None
    SPOKEN = of("kernel32", "GetUserDefaultUILanguage", ctypes.c_ushort)
else:
    import fcntl
    import pwd
    import resource


def unsupported():
    if sys.platform in ("win32", "linux"):
        return None
    return "macOS" if sys.platform == "darwin" else sys.platform


def started():
    """Ends a program that was started without UTF-8. Windows would read and write every file in the code page of the computer."""
    if WINDOWS and not sys.flags.utf8_mode:
        raise SystemExit("Start the Hub with bin\\hub.cmd, or with python -X utf8")


def up():
    """Seconds since the computer started, with the time it slept. The same for every process, and nobody can set this clock."""
    if WINDOWS:
        if FINE is None:
            return TICKS()/1000
        ticks = ctypes.c_ulonglong()
        FINE(ctypes.byref(ticks))
        return ticks.value / 10_000_000
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def tongue():
    """The language of the desktop, "zh" or nothing. On Linux the variables of the terminal say it."""
    return "zh" if WINDOWS and SPOKEN() & 0x3ff == 4 else ""  # The low ten bits are the language without the country, 4 is Chinese.


def hour(at):
    """A time of day in English, such as 8:05 AM. Windows has no %-I."""
    return at.strftime("%I:%M %p").removeprefix("0")


def zone(name):
    """A time zone by its name, or None for the clock of this computer. Windows has no list of those names, and Python brings none along:
    https://docs.python.org/3/library/zoneinfo.html#data-sources. The package tzdata would be one, and is used where somebody has it."""
    if not name:
        return None
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if WINDOWS:
            return None
        raise


def administrator():
    """Whether programs started from here could change the whole computer, although this person can work without that. On Windows: a terminal
    that was opened "as administrator". Where Windows asks nobody for that (user account control is off), there is no other terminal."""
    if not WINDOWS:
        return os.getuid() == 0
    handle, size, kind = ctypes.c_void_p(), ctypes.c_ulong(), ctypes.c_ulong()
    of("advapi32", "OpenProcessToken", ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)(
        of("kernel32", "GetCurrentProcess", ctypes.c_void_p)(), 8, ctypes.byref(handle))  # TOKEN_QUERY
    of("advapi32", "GetTokenInformation", ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)(
        handle, 18, ctypes.byref(kind), 4, ctypes.byref(size))  # TokenElevationType: 1 there is only this one, 2 raised, 3 not raised
    of("kernel32", "CloseHandle", ctypes.c_int, ctypes.c_void_p)(handle)
    return kind.value == 2


# ---- files

# For os.open() on a file that is ours alone: never through a link, and no program started from here gets it. Windows has no such flag
# for links. There the folder of the account keeps others out, and beneath() looks for links where a name comes from outside.
OURS = os.O_NOINHERIT | os.O_BINARY if WINDOWS else os.O_NOFOLLOW | os.O_CLOEXEC


def mine(info):
    """Whether a file belongs to this account. Windows gives no number for that. There the rights of the folder decide."""
    return WINDOWS or info.st_uid == os.getuid()


def private(info):
    """Whether only this account can read a file, as far as the file itself says it."""
    return WINDOWS or info.st_uid == os.getuid() and not info.st_mode & 0o077


def place(draft, path):
    """Give a finished file its name, but only when nobody has that name: FileExistsError otherwise. The draft may still be there after it."""
    (os.rename if WINDOWS else os.link)(draft, path)  # Windows never puts one in the place of another here, and some of its disks know no links.


def passing():
    """The folder for what may be gone after a restart of the computer. Only this account can read it."""
    return Path.home()/".local/run" if WINDOWS else Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def owner_only(path):
    """Windows inherits the rights of the user folder. chmod there only changes the read-only flag."""
    if not WINDOWS:
        path.chmod(0o600)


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


def savable(name):
    """A name for a new file that came from somebody else, without what Windows would read as something else, see reserved()."""
    if not WINDOWS:
        return name
    name = re.sub(r'[:*?"<>|]', "_", name).rstrip(". ")
    return "_"+name if name.partition(".")[0].rstrip(" ").upper() in DEVICES else name


def link_target(path):
    """Read one hop. Windows returns absolute links with a device prefix."""
    target = path.readlink()
    if WINDOWS:
        name = target.as_posix()
        if name.startswith("//?/UNC/"):
            return "//"+name[8:]
        return name.removeprefix("//?/")
    return target


def process_folder(link):
    """Windows readlink gives a device path. Resolve the directory link for comparison with project folders."""
    return str(Path(link).resolve(strict=True)) if WINDOWS else os.readlink(link)


def led_away(path):
    """Whether this name leads somewhere else: a link, or a junction, which anybody can make on Windows and which does not count as a link."""
    return path.is_symlink() or path.is_junction()


def version(path):
    """Changes with every write to a database of SQLite, by any process. On Linux nobody may open and close the file for this: that would drop
    the locks of this process on it. On Windows locks belong to who opened the file, and the time of a file that others have open may be late
    and is coarse, so the counter in the head of the file says it: https://www.sqlite.org/fileformat.html#file_change_counter"""
    if not WINDOWS:
        info = os.stat(path)
        return info.st_ino, info.st_size, info.st_mtime_ns
    fd = os.open(path, os.O_RDONLY | OURS)
    try:
        return os.read(fd, 28)[24:]
    finally:
        os.close(fd)


def aside(path):
    """Whether Windows hides this folder from its owner, such as AppData. Linux does that by a dot in front of the name."""
    try:
        return WINDOWS and bool(getattr(os.stat(path), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN)
    except OSError:
        return True


DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", *(port+digit for port in ("COM", "LPT") for digit in "0123456789\u00b9\u00b2\u00b3")}


def reserved(name):
    """Whether Windows reads one part of a path as something else than a file of that name: a device such as NUL, also as nul.txt, another
    file, or a pattern. Python knows this by itself from 3.13 on, and both are asked."""
    return (name.partition(".")[0].rstrip(" ").upper() in DEVICES or name[-1:] in (".", " ") or any(sign in '<>:"/\\|?*' or sign < " " for sign in name)
            or getattr(os.path, "isreserved", lambda _: False)(name))


def tree(info):
    return f"{info.st_dev}/{info.st_ino}"


def beneath(root, path, *, expected=None):
    """Open one file below a folder for reading, without following a link at any step. Returns its number."""
    if WINDOWS:
        # The true name of the file has to be the name that was asked for. That refuses links and junctions, and also the other ways to
        # write a name there, which a check of the name would not have seen: SECRET~1.TXT, "name.txt." and name.txt:stream.
        whole = os.path.join(os.path.realpath(root), *path.parts)
        def straight():
            return ((expected is None or tree(os.lstat(root)) == expected)
                    and not led_away(Path(root)) and not any(map(reserved, path.parts))
                    and os.path.normcase(os.path.realpath(whole)) == os.path.normcase(whole))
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
        if expected is not None and tree(os.fstat(fd)) != expected:
            raise ValueError("project moved")
        for part in path.parts[:-1]:
            inner = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = inner
        return os.open(path.name, flags | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def open_read(path):
    """Read an installer without following links or waiting on a pipe."""
    if WINDOWS:
        return os.fdopen(beneath(path.parent, Path(path.name)), "rb")
    return open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK))


def sync_folder(directory):
    """Windows can flush the file but cannot open its folder with os.open."""
    if not WINDOWS:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def keep_copy(source, backup):
    """Keep the old release even on Windows disks without hard links."""
    if WINDOWS:
        import shutil
        shutil.copyfile(source, backup)
    else:
        os.link(source, backup)


def folder_lock(folder):
    """Linux locks the folder. Windows locks a persistent sibling file."""
    if WINDOWS:
        if led_away(folder):
            raise OSError(errno.ELOOP, "linked directory")
        lock = folder.with_name(folder.name+".lock")
        if led_away(lock):
            raise OSError(errno.ELOOP, "linked lock")
        return os.open(lock, os.O_RDWR | os.O_CREAT | OURS, 0o600)
    return os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def hold(fd, shared=False, *, blocking=False):
    """Lock an open file until it is closed, or raise BlockingIOError at once. The system lets go when the process ends, however it
    ends. `shared` is for a look whether somebody holds it: two looks do not disturb each other."""
    if not WINDOWS:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (0 if blocking else fcntl.LOCK_NB))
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
def free(port):
    """Whether nobody listens on this port of 127.0.0.1."""
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if WINDOWS else socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


TICK, PAGE = (100, 4096) if WINDOWS else (os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE"))

# Without these no program starts there, and Python opens no connection.
NEEDED = ("OS", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT") if WINDOWS else ()
# So that a small program does not flash a black window.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
# What asks a program to end in an orderly way, besides Ctrl+C. On Windows SIGBREAK also comes when somebody closes the window.
ENDINGS = (signal.SIGTERM, signal.SIGBREAK) if WINDOWS else (signal.SIGTERM,)
# What starts a program in a group of its own, for ask_to_end(). On Windows it has to share the console of this one, which may be a hidden one.
GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
# What starts a program that goes on when this one ends and its terminal is closed.
ALONE = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
# How Python starts a part of the Hub.
PYTHON = (sys.executable, "-X", "utf8", "-B") if WINDOWS else ("/usr/bin/python3", "-B")
# In front of a program that has to end with the process that starts it, however that ends. On Windows gather() does this for all of them.
TIED = () if WINDOWS else ("/usr/bin/setpriv", "--pdeathsig", "KILL", "--")
# In front of a program that may take its time. Windows has none of these. There it runs like any other.
GENTLE = () if WINDOWS else ("nice", "-n", "15", "ionice", "-c", "3")
JOB = None  # Open as long as this process lives, which is all that it does.


def gather():
    """On Windows: from here on, whatever this process starts ends with it, also when somebody ends it by force. It joins a job object that
    ends all its processes as soon as nobody holds it open, and only this process does. What it starts joins by itself, so there is no moment
    in between. Jobs may lie in each other: https://learn.microsoft.com/windows/win32/procthread/nested-jobs"""
    global JOB
    if not WINDOWS or JOB:
        return

    class Basic(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", ctypes.c_ulong),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_ulong),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_ulong), ("SchedulingClass", ctypes.c_ulong)]

    class Extended(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_ulonglong*6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
    limits = Extended()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = of("kernel32", "CreateJobObjectW", ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p)(None, None)
    if not (job and of("kernel32", "SetInformationJobObject", ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong)(
                job, 9, ctypes.byref(limits), ctypes.sizeof(limits))  # JobObjectExtendedLimitInformation
            and of("kernel32", "AssignProcessToJobObject", ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(
                job, of("kernel32", "GetCurrentProcess", ctypes.c_void_p)())):
        raise ctypes.WinError(ctypes.get_last_error())
    JOB = job


def ask_to_end(process):
    """Ask a program that was started with GROUP, and what it has started, to end in an orderly way."""
    try:
        if WINDOWS:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except OSError:
        pass  # It has ended by itself.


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


def few_heaps():
    """The C library of Linux gives many threads many heaps that stay large. Two are enough (M_ARENA_MAX). Windows does nothing like that."""
    if WINDOWS:
        return
    import ctypes
    libc = ctypes.CDLL(None)
    if hasattr(libc, "mallopt"):
        libc.mallopt(-8, 2)


# ---- where programs lie, and how they are kept running

SYSTEMD = not WINDOWS  # Whether systemd keeps the page and the chats running. Otherwise controller/services.py does.
# What a chat may not run besides sudo and its like, as rules of Claude Code. There the Bash tool is Git Bash, and PowerShell is another tool with
# rules of its own: matched without regard to capitals, for each command of a line, and for the short names of a command as well. They stop a
# plain try and are no wall: https://code.claude.com/docs/en/permissions#powershell. Windows itself asks a person before it gives more rights.
DENIED = (*(f"{tool}({name}{end} *)" for tool in ("PowerShell", "Bash") for name in ("sudo", "gsudo", "runas") for end in ("", ".exe")
            if (tool, name, end) != ("Bash", "sudo", "")),
          "PowerShell(Start-Process *-Verb*RunAs*)", "Bash(*Start-Process*-Verb*RunAs*)") if WINDOWS else ()
# Whether Codex may take over a chat: only where it can be kept from reading what the project keeps closed. Of its sandboxes for Windows one cannot
# do that, one needs an administrator, and one needs a new Windows 11: https://learn.chatgpt.com/docs/windows/windows-sandbox
STANDS_IN = not WINDOWS
# What the page says where something of Linux is missing: docs/windows-plan.md. The page of the hardware shows all of them.
LACKS = {
    "numbers": "The numbers of the computer (processor, memory, graphics card, temperatures, starts and stops): not read on Windows yet. Look at the Task Manager for now.",
    "processes": "Which project uses how much processor and memory, and which programs run: not shown on Windows yet. There are no tmux windows "
                 "either, every chat is on this page.",
    "sessions": "How long a session has worked and how often it was compacted: not shown on Windows yet. The chats themselves work as usual.",
    "storage": "How much space is left and what each project takes: not read on Windows yet. Look at Storage in the settings of Windows for now.",
    "services": "The list of services: Windows has no systemd. The Hub itself keeps the page and the chats running in the background. bin\\hub.cmd "
                "stop stops them, and bin\\hub.cmd start starts them.",
    "queue": "The queue for heavy jobs, bin/heavy: not on Windows, so several of them run at the same time.",
    "speech": "Voice input: not on Windows yet. Win + H starts the dictation of Windows itself.",
    "previews": "Small previews of pictures: not made on Windows. The page shows the pictures themselves, which takes a little longer when there are many.",
    "helpers": "Work for Gemini and DeepSeek, and Codex as a controller: not on Windows, because nothing there can keep them inside a box of their own.",
} if WINDOWS else {}
# How somebody types a command of the Hub.
HUB = "bin\\hub.cmd" if WINDOWS else "bin/hub"
# For the AIs. There PowerShell opens a file without an ending like a document, which does nothing and reports no error.
SHELLS = ("\nIn the PowerShell tool write bin/hub.ps1 wherever a text of the Hub says bin/hub. There bin/hub does nothing and reports no error. In the Bash "
          "tool bin/hub works as it is written.") if WINDOWS else ""
EXE = ".exe" if WINDOWS else ""
# Where the installers of Windows put programs, from the home folder. In front of its programs npm puts files for cmd.exe, which would read a
# text that is handed over as commands. So only the real program counts: https://docs.python.org/3/library/subprocess.html
PROGRAMS = (".local/bin", "AppData/Local/Programs/OpenAI/Codex/bin", "AppData/Local/Microsoft/WinGet/Links",
            "AppData/Roaming/npm/node_modules/@anthropic-ai/claude-code/bin",
            *(f"AppData/Roaming/npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-{kind}/vendor/{name}-pc-windows-msvc/bin"
              for kind, name in (("x64", "x86_64"), ("arm64", "aarch64")))) if WINDOWS else ()


def which(name, path=None):
    """A program by the PATH. On Windows not the ones of the Store: an older Claude there is the desktop app and answers to the same name."""
    import shutil
    found = shutil.which(name+EXE, path=path)
    return None if WINDOWS and found and "windowsapps" in found.lower().split(os.sep) else found


def typed(path):
    """How somebody types a program that no shell finds by its name."""
    if WINDOWS:
        return f'& "{path}"'
    return "~/"+str(path.relative_to(Path.home())) if path.is_relative_to(Path.home()) else str(path)


def there(folder, home, command):
    """The line for a terminal that runs a command in this folder. The PowerShell that Windows brings along knows no `&&`."""
    if WINDOWS:
        return "cd '"+str(folder).replace("'", "''")+"'; "+command
    from shlex import quote
    place = "~/"+quote(str(folder.relative_to(home))) if folder.is_relative_to(home) else quote(str(folder))
    return f"cd {place} && {command}"


def startup():
    """The folder of this account whose programs Windows starts after the sign-in. The Task Manager shows and stops them too."""
    class Name(ctypes.Structure):  # GUID
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte*8)]
    # FOLDERID_Startup, {B97D20BB-F46A-4C97-BA10-5E3608430854}
    name, path = Name(0xB97D20BB, 0xF46A, 0x4C97, (ctypes.c_ubyte*8)(0xBA, 0x10, 0x5E, 0x36, 0x08, 0x43, 0x08, 0x54)), ctypes.c_wchar_p()
    failed = of("shell32", "SHGetKnownFolderPath", ctypes.c_long, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p)(
        ctypes.byref(name), 0x4000, None, ctypes.byref(path))  # KF_FLAG_DONT_VERIFY: also when nobody has made it yet
    found = path.value
    of("ole32", "CoTaskMemFree", None, ctypes.c_void_p)(path)
    if failed or not found:
        raise OSError(f"no startup folder: {failed & 0xffffffff:#x}")
    return Path(found)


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
