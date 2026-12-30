"""The DeepSeek key of the owner, for an account that no program signs in to.

`bin/hub setup deepseek` takes it in the terminal and keeps it in a file that only this user can read, outside of the repository. The
server never opens that file. It starts this module for a moment, which asks DeepSeek what is left on the account (free, no model runs),
writes the number down and ends. The key goes nowhere else and never into an argument, a variable of the environment or a message.
https://api-docs.deepseek.com/api/get-user-balance
"""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
from urllib import error, request

from hub import usage
from hub.names import SETTINGS, SLUG

KEY = Path.home()/".config"/(SLUG+"-hub")/"deepseek.key"
ASK = "https://api.deepseek.com/user/balance"
SHAPE = re.compile(r"[\x21-\x7e]{16,200}")
FINE, REFUSED, SILENT, NONE = range(4)  # Exit codes.
RENEW = 30*60


class Refused(Exception):
    """DeepSeek does not know this key."""


class Stay(request.HTTPRedirectHandler):
    """The key is for one address only."""
    def redirect_request(self, *_):
        return None


def ask(key, address=ASK, patience=8):
    """What is left: (amount, currency), then {"currency", "total"} for each other one. Refused, or OSError and ValueError when there was no usable answer."""
    call = request.Request(address, headers={"Authorization": "Bearer "+key, "Accept": "application/json"})
    try:
        with request.build_opener(Stay).open(call, timeout=patience) as answer:
            data = json.loads(answer.read(65536))
    except error.HTTPError as exc:
        with exc:
            if exc.code == 401:
                raise Refused from None
        raise OSError("no balance") from None
    try:
        rows = [(float(row["total_balance"]), row["currency"]) for row in data["balance_infos"] if row["currency"] in usage.CURRENCIES]
        (amount, currency), *others = sorted(rows, reverse=True)
    except (KeyError, TypeError, ValueError):
        raise ValueError("no balance") from None
    if not -1e7 < amount < 1e7:
        raise ValueError("no balance")
    return amount, currency, *({"currency": name, "total": rest} for rest, name in others)


def put(path, text):
    """A whole new file that only this user can read, in place of the old one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, draft = tempfile.mkstemp(dir=path.parent, prefix=".new-")  # Made with 0600.
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
        os.replace(draft, path)
    except BaseException:
        Path(draft).unlink(missing_ok=True)
        raise


def keep(key):
    """No line end: OpenCode takes the file as it is with {file:...}."""
    put(KEY, key)


def kept():
    """Whether there is a key. Only the entry of the folder is looked at."""
    try:
        return stat.S_ISREG(KEY.lstat().st_mode)
    except OSError:
        return False


def translation_path():
    return KEY.with_name("deepseek-translate.key")


def translation_kept():
    """A dedicated translation connection never silently falls back to the shared credential."""
    path = translation_path()
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False if SETTINGS.get("translation_flash_only") else kept()
    except OSError:
        return False


def translation_read():
    path = translation_path()
    if SETTINGS.get("translation_flash_only") or os.path.lexists(path):
        return _read(path)
    return read()


def read():
    return _read(KEY)


def _read(path):
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)) as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("others can read the key")
        key = file.read(300).strip()
    if not SHAPE.fullmatch(key):
        raise ValueError("not a key")
    return key


def note(amount, currency, *others, now=None):
    """Where the page looks. A project that keeps an account of its own writes its file itself, see `usage` in the settings."""
    if not usage.PAID["balance"]:
        put(usage.BALANCE, json.dumps({"at": now or time.time(), "currency": currency, "total": amount, **({"others": others} if others else {})}))


def look(run=subprocess.run):
    """Ask in a process of its own and return its exit code. This one never holds the key."""
    try:
        return run([sys.executable, "-B", "-m", "controller.deepseek"], cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode
    except (OSError, subprocess.SubprocessError):
        return SILENT


def renew(now=None):
    """Called every few minutes by hub/metering.py."""
    if usage.PAID["balance"] or not kept():
        return
    last = usage.balance(now=now)
    if not last or (now or time.time())-last["at"] >= RENEW:
        look()


def main():
    try:
        note(*ask(read()))
        return FINE
    except FileNotFoundError:
        return NONE
    except Refused:
        return REFUSED
    except (OSError, ValueError):
        return SILENT


if __name__ == "__main__":
    sys.exit(main())
