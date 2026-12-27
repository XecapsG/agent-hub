#!/usr/bin/python3
"""Renew one quiet chat after its controller agrees. See docs/controller.md."""
from contextlib import closing, nullcontext
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from controller import seat
from controller.renewal import quiet
from hub import names, targets
from hub.projects import cgroup_unit


def service(target, restart=False):
    unit = names.unit(target)
    if restart:
        subprocess.run(["systemctl", "--user", "try-restart", unit], check=True, timeout=60)
        return
    pid = subprocess.check_output(["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"],
                                  timeout=8, text=True).strip()
    if pid.isdigit() and int(pid):
        child = subprocess.run(["pgrep", "-P", pid, "-x", "claude"], capture_output=True, text=True, timeout=8)
        if child.returncode == 0 and child.stdout.strip().isdigit():
            return pid, child.stdout.strip()


def identity(db, target, after=0):
    # The seat records the choices used at launch. Never read prompts from process arguments.
    row = db.execute("SELECT value FROM cache WHERE name=? AND at>=?", ("engine/live/"+target, after)).fetchone()
    if row:
        engine = json.loads(row[0])
        session = seat.pin(target).read_text().strip()
        if session and isinstance(engine, list) and len(engine) == 2 and all(engine):
            return session, *engine


def renew(db, target):
    registry = targets.Registry()
    registry.attach(SimpleNamespace(db=lambda: nullcontext(db)))
    chat = targets.BUILT_IN.get(target) or registry.read().get(target)
    if not chat or chat.ai or not chat.ready:
        raise SystemExit("Unknown or unavailable chat.")
    if cgroup_unit(Path("/proc/self/cgroup")) == names.unit(target):
        raise SystemExit("Cannot renew this chat from itself.")
    end, calm = time.monotonic()+90, 0
    while time.monotonic() < end:
        calm = calm+1 if quiet(db, target, strict=True) else 0
        if calm >= 3:
            old = service(target)
            before = identity(db, target)
            if not old or not before:
                raise SystemExit("Could not verify the running chat. Nothing changed.")
            if quiet(db, target, strict=True) and time.monotonic() < end:
                break
            calm = 0
        time.sleep(2)
    else:
        raise SystemExit("Not quiet for 90 seconds. Nothing changed.")

    start = time.time()
    service(target, restart=True)
    end = time.monotonic()+60
    while time.monotonic() < end:
        new = service(target)
        if new and new[0] != old[0] and identity(db, target, start):
            time.sleep(8)
            after = identity(db, target, start)
            if after and service(target) == new:
                return ", ".join(f"{key} {'same' if a == b else 'changed'}"
                                 for key, a, b in zip(("conversation", "model", "effort"), before, after))
        time.sleep(.5)
    raise SystemExit("Restart requested. Could not verify the new chat.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: ops/renew.py TARGET")
    try:
        with closing(sqlite3.connect((ROOT/"data/hub.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            print(renew(db, sys.argv[1]))
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
        sys.exit("Could not verify renewal. Check the service. "+type(error).__name__)
