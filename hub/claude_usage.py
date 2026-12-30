"""Token counts of Claude Code from its session files. The only code that may open files under ~/.claude/projects.

The decoder sees the whole line. `keep` drops message content during decoding. Only usage counts, model,
time, a hash of the answer ids and the project folder leave answer(). Never store or log the line or a decoder error.

An answer stands on several lines with the same counts. It counts once, under message id + request id, also when a
resumed session repeats it in another file. What was counted stays counted when Claude Code deletes a file.
Tables: usage_slots (for the page, shared with other providers), claude_calls (one row per answer), claude_files.
`python3 -m hub.claude_usage` makes one pass. The service starts it as a process of its own at low priority.
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from . import machine
from .config import ROOT, load_config
from .files import opened
from .health import reference
from .metering import studio
from .store import Store
from .system import command, discover, sensitive
from .targets import BUILT_IN, HOST_LEDGER
from .usage import NAMES, PAID, UNKNOWN, valid

SLOT = 300  # Seconds.
PIECE = 32 * 1024 * 1024  # Bytes read between two short transactions.
PAUSE = 0.02
STATE = "usage/claude-files"
COUNTS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
HOUR = "ephemeral_1h_input_tokens"
KEYS = {"type", "timestamp", "requestId", "cwd", "message", "id", "model", "usage", "cache_creation", HOUR, *COUNTS}


def keep(pairs):
    return {k: v for k, v in pairs if k in KEYS}


def answer(line):
    """The numbers of one line. None: no answer of a model. False: an answer that cannot be read."""
    if b'"usage"' not in line or b'"assistant"' not in line:
        return None
    try:
        row = json.loads(line, object_pairs_hook=keep)
        if row.get("type") != "assistant":
            return None
        message = row["message"]
        usage, model = message["usage"], message["model"]
        if model == "<synthetic>":  # Claude Code's own error lines.
            return None
        counts = [usage[k] for k in COUNTS]
        hour = (usage.get("cache_creation") or {}).get(HOUR)
        if not all(map(valid, counts)) or not re.fullmatch(r"[A-Za-z0-9._:@/\[\]-]{1,80}", model):
            return False
        if not isinstance(message["id"], str) or not message["id"]:
            return False
        ident = f"{message['id']} {row.get('requestId') or ''}"
        return {"ref": int.from_bytes(hashlib.sha256(ident.encode()).digest()[:8], "big") >> 1,
                "at": int(datetime.fromisoformat(row["timestamp"]).timestamp()), "model": model, "cwd": row.get("cwd"),
                "fresh": counts[0], "cached": counts[1], "cache_write": counts[2], "output": counts[3],
                "hour_write": hour if valid(hour) else None}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        return False  # Never pass the error on: a JSONDecodeError carries the whole line.


def encoded(path):
    """How Claude Code turns a folder into a name."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def owner(folder, home, names, base=None):
    """The project of a session folder. None: begun in the home folder or in /tmp, so the working folder decides."""
    places = {encoded(BUILT_IN["host"].folder): HOST_LEDGER}
    for name, label in names.items():
        key = encoded(home/name)
        if home/name != BUILT_IN["host"].folder:
            places[key] = label if places.get(key, label) == label else UNKNOWN
    for start in sorted(places, key=len, reverse=True):
        if folder == start or folder.startswith(start+"-"):  # Worktrees and subfolders included.
            return places[start]
    return None if folder in (encoded(home), encoded(base or home)) or re.match(r"-tmp(-|$)", folder) else UNKNOWN


def place(cwd, root, names):
    if isinstance(cwd, str) and ".." not in Path(cwd).parts and Path(cwd).is_relative_to(BUILT_IN["host"].folder):
        return HOST_LEDGER
    return studio(cwd, root, names)


def files(home, onerror=None):
    """Every session file with its state, the latest first. Links are not followed."""
    base, found = home/".claude/projects", []
    if machine.led_away(base.parent) or machine.led_away(base):
        if onerror:
            onerror(OSError("linked session folder"))
        return []
    for folder, folders, names in os.walk(base, onerror=onerror):
        if machine.WINDOWS:
            folders[:] = [name for name in folders if not machine.led_away(Path(folder)/name)]
        if Path(folder) == base:  # No project or session to attribute here.
            continue
        for name in names:
            path = Path(folder)/name
            if path.suffix != ".jsonl":
                continue
            try:
                info = path.lstat()
            except OSError as exc:
                if onerror:
                    onerror(exc)
                continue
            if stat.S_ISREG(info.st_mode):
                found.append((info.st_mtime, path, path.relative_to(base).parts, info))
    return [row[1:] for row in sorted(found, key=lambda row: row[0], reverse=True)]


def piece(home, path, info, offset, marker):
    """Answers from the next part of a file: rows, unreadable lines, new offset. A line still being written waits."""
    rows, bad, start = {}, 0, offset
    with opened(home, path.relative_to(home)) as handle:
        if not os.path.samestat(os.fstat(handle.fileno()), info):
            return [], 0, None  # Replaced since the folder was read. The next pass takes the new file.
        # A session can be cut and grow again between passes. Check only the
        # last counted answer, using the same permitted fields as the ledger.
        if marker:
            handle.seek(marker[0])
            previous = answer(handle.readline())
            if not previous or [previous["ref"], total(previous)] != marker[1:]:
                marker.clear()
                return [], 0, 0
        handle.seek(offset)
        while offset-start < PIECE:
            line = handle.readline()
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            row = answer(line)
            if row is False:
                bad += 1
            elif row and total(row):
                marker[:] = [offset-len(line), row["ref"], total(row)]
                rows[row["ref"]] = merged(rows.get(row["ref"]), row)
    return list(rows.values()), bad, offset


def total(row):
    return row["fresh"]+row["cached"]+row["cache_write"]+row["output"] if row else 0


def merged(old, row):
    """Keep the first time, model and owner with the largest complete set of counts."""
    if not old:
        return row
    first = row if row["at"] < old["at"] else old
    counts = row if total(row) > total(old) else old
    if first is counts:
        return first
    return {**first, **{k: counts[k] for k in ("fresh", "cached", "cache_write", "hour_write", "output")}}


def book(db, file, row, project):
    """One answer into both tables. A later line with higher counts adds the difference only."""
    old = db.execute("SELECT * FROM claude_calls WHERE ref=?", (row["ref"],)).fetchone()
    row = merged(old, dict(row, file=file, project=project))
    if row is old:
        return
    at, model, project = row["at"], row["model"], row["project"]
    if old and at < old["at"]:
        # A newer file may have been read first. Move just this answer, in the same transaction.
        slot = (old["project"], old["at"]//SLOT*SLOT, old["model"])
        db.execute("""UPDATE usage_slots SET fresh=fresh-?,cached=cached-?,cache_write=cache_write-?,
                      output=output-?,calls=calls-1 WHERE provider='claude' AND project=? AND at=? AND model=?""",
                   (old["fresh"], old["cached"], old["cache_write"], old["output"], *slot))
        db.execute("DELETE FROM usage_slots WHERE provider='claude' AND project=? AND at=? AND model=? AND calls=0", slot)
        old = None
    db.execute("INSERT OR REPLACE INTO claude_calls VALUES(?,?,?,?,?,?,?,?,?,?)",
               (row["ref"], row["file"], at, project, model, row["fresh"], row["cached"],
                row["cache_write"], row["hour_write"], row["output"]))
    more = [row[k]-(old[k] if old else 0) for k in ("fresh", "cached", "cache_write", "output")]
    db.execute("""INSERT INTO usage_slots(provider,project,at,model,fresh,cached,cache_write,output,calls)
                  VALUES('claude',?,?,?,?,?,?,?,?) ON CONFLICT(provider,project,at,model) DO UPDATE SET
                  fresh=fresh+excluded.fresh,cached=cached+excluded.cached,cache_write=cache_write+excluded.cache_write,
                  output=output+excluded.output,calls=calls+excluded.calls""",
               (project, at-at % SLOT, model, *more, 0 if old else 1))


def collect(store, home, names=NAMES, pause=PAUSE, root=None):
    """One pass over everything that was added since the last one. `root` holds the projects, when that is not the home folder."""
    root = root or home
    last_pass = store.cache(STATE)[0]
    if not last_pass:
        store.cache_put(STATE, time.time(), {"complete": False, "since": None, "bad": 0})
    with store.db() as db:
        known = {r["name"]: r for r in db.execute(
            "SELECT f.*,c.value AS checkpoint FROM claude_files f LEFT JOIN cache c ON c.name='claude-offset/'||f.name")}
    left = 0
    def missed(_):
        nonlocal left
        left += 1

    for path, parts, info in files(home, missed):
        name = hashlib.sha256("/".join(parts).encode()).hexdigest()[:24]
        row = known.get(name)
        same = row and row["inode"] == info.st_ino and row["done"] <= info.st_size
        stamp, marker = json.loads(row["checkpoint"]) if same and row["checkpoint"] else (None, [])
        # Old stores have offsets but no checkpoints. Recheck the prefix on
        # the first change only. book() counts each answer once.
        done = row["done"] if marker else 0
        if same and row["size"] == info.st_size:
            if stamp == info.st_mtime_ns or (stamp is None and last_pass and info.st_mtime <= last_pass):
                continue
            done, marker = 0, []
        project, session = owner(parts[0], root, names, home), Path(parts[1]).stem
        while True:
            try:
                rows, bad, end = piece(home, path, info, done, marker)
            except (OSError, ValueError):
                end = None
            if end is None:
                left += 1
                break
            if end < done:  # The old answer was replaced. Read again from the start.
                done = 0
                continue
            last = end-done < PIECE
            with store.db(True) as db:
                # While the end of a file is still being written its size stays unknown, so the next pass looks again.
                db.execute("""INSERT INTO claude_files(name,session,helper,inode,size,done,bad) VALUES(?,?,?,?,?,?,?)
                              ON CONFLICT(name) DO UPDATE SET inode=excluded.inode,size=excluded.size,done=excluded.done,
                              bad=CASE WHEN ? THEN bad+excluded.bad ELSE excluded.bad END""",
                           (name, reference("claude", session), len(parts) > 2, info.st_ino, end if last else None, end, bad, done))
                db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                           ("claude-offset/"+name, time.time(), json.dumps([info.st_mtime_ns, marker])))
                file = db.execute("SELECT id FROM claude_files WHERE name=?", (name,)).fetchone()[0]
                for item in rows:
                    book(db, file, item, project or place(item["cwd"], root, names))
            done = end
            if last:
                if end < info.st_size:
                    left += 1
                break
            time.sleep(pause)
    with store.db() as db:
        since = db.execute("SELECT min(at) FROM claude_calls").fetchone()[0]
        bad = db.execute("SELECT coalesce(sum(bad),0) FROM claude_files").fetchone()[0]
    store.cache_put(STATE, time.time(), {"complete": not left, "since": since, "bad": bad})


def start():
    """One pass in a process of its own, so that it never holds up the service."""
    return command([*machine.GENTLE, *machine.PYTHON, "-m", "hub.claude_usage"], timeout=1800, cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(prog="hub.claude_usage")
    parser.add_argument("--db", type=Path, default=ROOT/"data/hub.sqlite3")
    args = parser.parse_args()
    cfg = load_config()
    names = {**NAMES, **{p["name"]: NAMES.get(p["name"], p["name"]) for p in discover(cfg)
                         if not sensitive(p["name"]) and p["name"] not in PAID["skip"]}}
    collect(Store(args.db), Path(cfg["home"]), names, root=Path(cfg["project_root"]))


if __name__ == "__main__":
    main()
