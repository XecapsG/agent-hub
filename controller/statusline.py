"""Seat status line: show and store the context numbers Claude Code reports about itself.

https://code.claude.com/docs/en/statusline sends one JSON object on stdin. Only counters are kept.
"""
import json
from pathlib import Path
import sqlite3
import sys


USAGE = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def reading(text):
    window = json.loads(text).get("context_window")
    usage = window.get("current_usage") if isinstance(window, dict) else None
    if not isinstance(usage, dict):
        return None
    used = sum(v for k in USAGE if type(v := usage.get(k)) is int and v > 0)
    return used or None


def limits(text):
    """Subscription percentages. Claude Code leaves them out on other plans and before its first answer."""
    found = {}
    for key, row in (json.loads(text).get("rate_limits") or {}).items():
        if key in ("seven_day", "five_hour") and isinstance(row, dict) and type(row.get("used_percentage")) in (int, float):
            found[key] = (row["used_percentage"], row.get("resets_at"))
    return found


def record(path, target, used, size, shift=None):
    db = sqlite3.connect(path, timeout=0.5)
    try:
        with db:
            if shift is not None and db.execute("SELECT 1 FROM shifts WHERE seat=? AND id>?", (target, shift)).fetchone():
                return  # Codex stands in by now, and the numbers on the page are its own.
            db.execute("UPDATE cache SET value=json_set(value,'$.used',?,'$.size',?) WHERE name=? AND "
                       "json_extract(value,'$.used') IS NOT ?", (used, size, "context/live/"+target, used))
    finally:
        db.close()


if __name__ == "__main__":
    try:
        size, target, path = int(sys.argv[1]), sys.argv[2], sys.argv[3]
        text = sys.stdin.read()
        used = reading(text)
        if used:
            print(f"Context {used//1000}K / {size//1000}K")
            record(path, target, used, size, int(sys.argv[4]) if len(sys.argv) > 4 else None)
        quota = limits(text)
        if quota:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from hub.store import Store
            from hub.usage import observe_claude
            observe_claude(Store(Path(path)), quota)
    except (ValueError, IndexError, AttributeError, OSError, sqlite3.Error):
        pass
