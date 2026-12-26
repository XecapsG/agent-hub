"""What the tests need from the system they run on. The Hub's own part of this is hub/machine.py."""
import os
import signal
import socket
import subprocess
import sys
import unittest

from hub import machine, server

LINUX_ONLY = "Windows does not have this: docs/windows-plan.md"
# Python as the Hub starts it: on Windows with UTF-8 for every file, which is the rule elsewhere.
PYTHON = [sys.executable, *(["-X", "utf8"] if machine.WINDOWS else [])]
if machine.WINDOWS and os.name != "nt":
    PYTHON += ["-B", os.path.join(os.path.dirname(os.path.abspath(__file__)), "like_windows.py")]  # What is started from there imitates it too.
# A program started with these can be asked to end by interrupt().
APART = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if machine.WINDOWS else {}


def link(path, target):
    """Only some Windows accounts can make a symbolic link."""
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            raise unittest.SkipTest("This Windows account cannot make links") from exc
        raise


def interrupt(process):
    """As Ctrl+C in its terminal. Windows can send only Ctrl+Break to a single program."""
    process.send_signal(signal.CTRL_BREAK_EVENT if machine.WINDOWS else signal.SIGINT)


def surroundings(home, folder=None, path="/usr/bin:/bin", **more):
    """The variables of a program with a home folder of its own and nothing of ours."""
    return {**machine.needed(), "PATH": os.environ["PATH"] if machine.WINDOWS else path, **machine.nest(home, folder or home), **more}


def listen(folder, handler):
    """The server of the Hub: on a socket file, or on a free port where there are none."""
    if machine.SOCKETS:
        return server.UnixServer(str(folder/"web.sock"), handler)
    from controller.door import LocalServer
    return LocalServer(("127.0.0.1", 0), handler)


def connect(web, seconds=5):
    link = socket.socket(web.address_family)
    link.settimeout(seconds)
    link.connect(web.server_address)
    return link
