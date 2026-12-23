"""Nothing of this computer is read, started or called, whatever the code above tries.

Python tells an audit hook about every file it opens, folder it lists, program it starts, connection it makes and database
it opens (https://docs.python.org/3/library/audit_events.html). The hook below lets through only what lies in the folder of
this run, in the code of this repository and in Python itself. Everything else gets a PermissionError before it happens.
The hook cannot be taken away again while the process lives.

It does not see a question for the size or date of a file (os.stat). For those the moved home folder in __main__.py is the
protection: nothing in the demo knows a path outside. tests/test_demo.py checks both.
"""
import os
from pathlib import Path
import sys
from urllib.request import url2pathname

from hub import machine

ROOT = Path(__file__).resolve().parent.parent
# Parts of the repository's folder that belong to the real Hub.
CLOSED = {"data", "config", ".work", ".git"}
FILES = {"open", "os.listdir", "os.scandir", "os.chdir", "os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.chown", "os.utime",
         "os.rename", "os.link", "os.symlink", "os.setxattr", "os.getxattr", "shutil.rmtree", "shutil.copyfile", "shutil.move", "shutil.copytree",
         "tempfile.mkstemp", "tempfile.mkdtemp", "glob.glob", "sqlite3.connect", "ctypes.dlopen"}
NEVER = ("subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.startfile", "pty.", "socket.connect", "socket.send",
         "socket.get", "urllib.", "http.client.", "ftplib.", "smtplib.", "webbrowser.", "ctypes.dlsym", "winreg.", "_winapi.")


class Outside(PermissionError):
    """The demo tried to leave its folder. That is a fault of the demo, and nothing was read or changed."""


class Guard:
    def __init__(self, folder):
        self.own, self.library, self.refused = Path(folder).resolve(), machine.library(), []

    def inside(self, name):
        """A name without a folder belongs to the folder of this run: the demo works there, and it never holds another one open."""
        path = Path(os.path.normpath(os.path.join(self.own, name)))
        if path.is_relative_to(self.own) or str(path) in ("/dev/null", "/dev/urandom"):
            return True
        if path.is_relative_to(ROOT):
            return not set(path.relative_to(ROOT).parts[:1]) & CLOSED
        return any(path.is_relative_to(place) for place in self.library)

    def allows(self, event, args):
        if event.startswith(NEVER):
            return False
        if event == "socket.bind":
            return isinstance(args[1], tuple) and args[1][0] == "127.0.0.1"
        if event not in FILES:
            return True
        names = args[:2] if event in ("os.rename", "os.link", "os.symlink", "shutil.copyfile", "shutil.move", "shutil.copytree") else args[:1]
        for name in names:
            if name is None or isinstance(name, int):
                continue  # A file that is open already.
            name = os.fsdecode(name)
            if event == "sqlite3.connect" and name.startswith("file:"):
                # As SQLite reads it: file:///C:/a%20folder/x on Windows, file:///folder/x elsewhere.
                name = url2pathname(name[5:].split("?")[0].split("#")[0].removeprefix("//"))
            if name != ":memory:" and not self.inside(name):
                return False
        return True

    def __call__(self, event, args):
        if not self.allows(event, args):
            self.refused.append((event, str(args[0]) if args else ""))
            raise Outside(f"the demo may not do this: {event}")

    def close(self):
        sys.addaudithook(self)
        return self
