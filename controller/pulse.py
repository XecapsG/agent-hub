"""Optional hook for the Claude workers other projects start: tell the Hub that a session began or was compacted.

    {"hooks": {"SessionStart": [{"hooks": [{"type": "command",
      "command": "/usr/bin/python3 -B FOLDER_OF_THE_HUB/controller/pulse.py"}]}]}}

in the settings a project passes to its own `claude` command. Only the session id, the folder and the kind of start are
read, and only a hash of the id is stored. It prints nothing: Claude Code would add that to the conversation. It never
fails, so a missing or busy database does not touch the worker.
"""
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]


def note(store, event):
    from hub import health
    ident, how = event["session_id"], event.get("source")
    space = health.place(event["cwd"])
    if event.get("hook_event_name") != "SessionStart" or event.get("agent_id") or not space:
        return
    if how == "compact":
        with store.db(True) as db:
            health.compacted(db, ident)
    else:
        health.opened(store, ident, space, how in ("startup", "clear"))


def main():
    sys.path.insert(0, str(ROOT))
    from hub.store import Problem, Store
    from hub.targets import TARGETS
    path = ROOT/"data/hub.sqlite3"
    try:
        event = json.load(sys.stdin)
        if path.is_file():
            store = Store(path)
            TARGETS.attach(store)
            note(store, event)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, Problem) as exc:
        print("pulse skipped:", type(exc).__name__, file=sys.stderr)


if __name__ == "__main__":
    main()
