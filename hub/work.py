"""Small, read-only projection of published work orders for the home page."""
import re
from pathlib import Path

from .extras import coded
from .readonly import read_json
from .system import project_time

# Gemini and DeepSeek can work in closed boxes that hide the project from them, so neither folder nor window tells whose they are.
# Each run is a service of its own: prefix, name, AI, and where NAME/ABOUT says "T12 | what it does" (the newest one counts).
# Without such a place the name is a ticket with one more letter, a first reading of that ticket.
# These are the runs of the host's controller. A project with code of its own has its `jobs`, see extras.py.
JOBS = (("hub-gemini-", r"[A-Za-z0-9_-]{1,36}", "gemini", ".work/gemini"), ("hub-ds-", r"[A-Za-z0-9_-]{1,36}", "deepseek", ".work/deepseek"))
# A work card is not a transcript. Never export events, paths, attachments,
# private contact details, command lines, credentials or arbitrary metadata.
PRIVATE = re.compile(
    r"(?i)https?://|www\.|@|(?<!\d)/|/(?!\d)|\\|\.env\b|\.ssh\b|\b(?:bearer|password|passwd|cookie|credential|token|secret)\b"
    r"|api[ _-]?key|[a-z0-9_.-]{32,}|[a-f0-9]{16,}|[\x00-\x1f\u202a-\u202e\u2066-\u2069]")
HANDLE = re.compile(r"[a-zA-Z0-9_-]{1,30}(?::[a-zA-Z0-9_-]{1,36})?")
LIMITS = {"active": 12, "blocked": 6, "review": 2, "done": 1}


def plain(value, size=80, strip_id=True):
    if not isinstance(value, str) or not value:
        return ""
    line = value[:1000].strip().split("\n", 1)[0]
    line = re.sub(r"\[([^\]\n]+)\]\([^()\n]+\)", r"\1", line)
    if strip_id:
        line = re.sub(r"^[A-Z][A-Z0-9_-]+\s*·\s*", "", line)
    if PRIVATE.search(line) or "`" in line or re.search(r"[a-zA-Z0-9]+\s*=|[{}<>]", line):
        return ""
    return line if len(line) <= size else line[:size-1].rstrip()+"…"


def handle(value):
    return value if isinstance(value, str) and HANDLE.fullmatch(value) and not PRIVATE.search(value) else ""


def task_rows(board):
    rows = board.get("tasks") if isinstance(board, dict) else None
    if not isinstance(rows, list):
        raise ValueError("invalid task board")
    if rows and not any(isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"].strip() for t in rows):
        raise ValueError("invalid task board")
    return rows


def project_work(board, manager, now):
    grouped = {state: [] for state in LIMITS}
    report = None
    skipped = 0
    for row in task_rows(board):
        if not isinstance(row, dict) or not handle(row.get("id")):
            skipped += 1
            continue
        at = project_time(row.get("updatedAt"))
        if not at or at > now+30:
            skipped += 1
            continue
        if row["id"] == manager:
            report = {"at":at, "summary":plain(row.get("summary")), "next":plain(row.get("next"))}
            continue
        state = row.get("state")
        if not isinstance(state, str):
            skipped += 1
            continue
        if state in grouped and row.get("role") != "management" and row.get("owner") != "studio:inbox":
            grouped[state].append((at, row))
    result = {"report":report, "counts":{}, "skipped":skipped}
    for state, items in grouped.items():
        result["counts"][state] = len(items)
        result[state] = []
        for at, row in sorted(items, key=lambda item:item[0], reverse=True)[:LIMITS[state]]:
            result[state].append({"at":at, "id":row["id"], "owner":handle(row.get("owner")),
                                  "title":plain(row.get("title")), "summary":plain(row.get("summary")),
                                  "next":plain(row.get("next")) if state != "done" else ""})
    return result


def collect(cfg, now):
    """Called by the 30-second sampler only. One missing board cannot break the other."""
    result = {}
    for key, extra in coded().items():
        try:
            project = extra.target.folder.name
            if project in cfg.get("exclude", ()) or cfg.get("projects", {}).get(project, {}).get("hidden"):
                result[key] = None
                continue
            root = Path(cfg["project_root"])/project
            result[key] = project_work(read_json(root/extra.board), extra.manager, now)
        except (OSError, KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError):
            result[key] = None
    return result
