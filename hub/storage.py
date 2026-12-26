"""Disk totals and project sizes. Only the background sampler visits folders."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from . import system


def locations(cfg):
    projects = [p for p in system.discover(cfg) if not system.sensitive(p["name"])]
    for p in projects:
        yield p["name"], p["path"]
    # A home project key never contains a slash. A second copy uses its full path.
    for disk in cfg.get("disks", ()):
        base = Path(disk)
        if disk == "/" or base.is_symlink() or not os.path.ismount(base):
            continue
        for p in projects:
            path = base/p["name"]
            try:
                info = path.lstat()
                if not path.is_symlink() and path.is_dir() and info.st_dev == base.stat().st_dev:
                    yield path.as_posix(), str(path)
            except FileNotFoundError:
                # A removed folder should stop contributing to this disk.
                if os.path.ismount(base):
                    yield path.as_posix(), None
            except OSError:
                continue


DAY = 86400


def rate(rows, now):
    return growth(rows, now)[0]


def growth(rows, now):
    """Use up to seven daily changes. Do not stretch a gap into several votes."""
    recent = [r for r in rows if -30 <= now-r["at"] <= 8*DAY]
    pairs = [(a, b)
             for a, b in zip(recent, recent[1:]) if DAY/2 <= b["at"]-a["at"] <= DAY*1.5]
    if len(pairs) >= 3 and now-pairs[0][0]["at"] >= 3*DAY and now-pairs[-1][1]["at"] <= DAY*1.5:
        daily = median((b["bytes"]-a["bytes"])*DAY/(b["at"]-a["at"]) for a, b in pairs[-7:])
        return daily, pairs[-1][1]["at"]
    return None, None


def history(db, key, until=float("inf")):
    return db.execute("SELECT at,bytes,folders FROM sizes WHERE project=? AND at<=? ORDER BY at DESC LIMIT 8",
                      (key, until)).fetchall()[::-1]


def visible(folders):
    # A saved reading may predate the current rules for folder names.
    return [f for f in folders if not system.sensitive(f["name"])]


def measure(db, data, now):
    names = [p["name"] for p in data.get("projects", ()) if not system.sensitive(p["name"])]
    for d in data.get("storage", {}).get("disks", ()):
        if not d.get("total") or "used" not in d or "free" not in d:
            continue
        disk = d["path"]
        # Keep the first reading each UTC day. A trailing slash distinguishes
        # disk totals from both home names and copies on other disks.
        key = Path(disk).as_posix().rstrip("/")+"/"
        db.execute("INSERT OR IGNORE INTO sizes VALUES(?,?,?,?,?)",
                   (key, datetime.fromtimestamp(now, timezone.utc).date().isoformat(), now, d["used"], "[]"))
        readings = history(db, key, now+30)
        daily, measured = growth(readings, now)
        known = []
        parts = d["parts"] = []
        for name in names:
            rows = history(db, name if disk == "/" else key+name, now+30)
            if not rows:
                continue
            last = rows[-1]
            folders = visible(json.loads(last["folders"]))
            change, at = growth(rows, now)
            if change is not None:
                known.append((change, at))
            parts.append(dict(name=name, at=last["at"], bytes=last["bytes"], daily=change,
                              folders=folders[:3]))
        if daily is None and known:
            # A disk that has just come into the records: its projects have been measured for longer.
            daily = sum(change for change, _ in known)
            measured = min(at for _, at in known)
        d["rate_at"] = measured if measured is not None else (readings[-1]["at"] if readings else now)
        d["daily"] = daily
        d["days"] = d["free"]/daily if daily and daily > 0 else None
        fastest = max((p for p in parts if (p["daily"] or 0) > 0),
                      key=lambda p: p["daily"], default=None)
        d["leader"] = fastest and fastest["name"]
        d["warning"] = d["free"]*10 < d["total"] or d["days"] is not None and d["days"] < 14


def warning(d):
    path = d["path"]
    free = f'{100*d["free"]/d["total"]:.1f}%'
    if 0 < d["free"] < d["total"]:
        if free == "0.0%":
            free = "<0.1%"
        elif free == "100.0%":
            free = ">99.9%"
    days = "—" if d["days"] is None else f'{d["days"]:.1f}'
    name = " ".join((d["leader"] or "—").split())
    return f"{path} has {free} free · Days left {days} · Fastest growth {name}"


def warnings(store, now, space=None):
    from .config import english
    from .targets import folders
    at, snap = store.cache("overview")
    if not snap or not system.fresh(at, now, 120):
        return []
    owners = folders() if space else {}
    return [english(warning(d)) for d in snap.get("storage", {}).get("disks", ())
            if d.get("warning") and (not space or owners.get(d["leader"], (None,))[0] == space)]


def amount(n):
    if n is None:
        return "?"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.4g} {unit}"
        n /= 1024


def report(store, now, full):
    from .config import english

    def age(at):
        seconds = int(now-at)
        return "clock ahead" if seconds < -30 else f"{max(0, seconds)//60}m ago"

    def clean(value):
        return "".join(c if c.isprintable() else " " for c in value)

    _, snap = store.cache("overview")
    lines, projects = [], []
    for d in (snap or {}).get("storage", {}).get("disks", ()):
        path = clean(d["path"])
        days = d.get("days")
        left = "?" if days is None else f"{days:.1f}"
        lines.append(f'{path} {amount(d.get("used"))} used, {amount(d.get("free"))} free, '
                     f'{amount(d.get("daily"))}/day (sample {age(d.get("rate_at", d["at"]))}), {left} days left · {age(d["at"])}')
        if d.get("warning") and system.fresh(d["at"], now, 120):
            lines.append("! "+clean(english(warning(d))))
        for p in d.get("parts", ()):
            folders = ", ".join(f'{clean(f["name"])} {amount(f["bytes"])}' for f in visible(p["folders"]))
            line = f'{path} {clean(p["name"])} {amount(p["bytes"])} {amount(p["daily"])}/day · {age(p["at"])}  {folders}'
            projects.append((p["daily"] if p["daily"] is not None else float("-inf"), p["bytes"], line.rstrip()))
    lines.extend(line for _, _, line in sorted(projects, reverse=True))
    text = "\n".join(lines) or "No disk readings yet."
    return text if full or len(text) <= 1499 else text[:1475].rsplit("\n", 1)[0]+"\n… hub storage --all"
