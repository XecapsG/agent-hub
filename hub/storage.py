"""Disk totals and project sizes. Only the background sampler visits folders."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from . import closed, system
from .shut import Shut, shut

ROOT_RULES = Shut("/", [closed.Closed()])


def locations(cfg):
    projects = [p for p in system.discover(cfg) if not ROOT_RULES.hides_name(p["name"])]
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


def visible(folders, project=""):
    # Recheck saved paths under today's rules without visiting any folder.
    return filtered(folders, shut(project))


def filtered(folders, rules):
    return [dict(name=f["name"], bytes=f["bytes"]) if "complete" in f else f
            for f in folders if rules and not rules.hides_name(f["name"])]


def changes(rows, now):
    """Compare UTC dates on this disk. An omitted rank need not be zero."""
    today = int(now//DAY)
    by_day = {int(r["at"]//DAY): r for r in rows}
    current = rows[-1]
    bases = {key: by_day.get(today-days) if today in by_day else None
             for key, days in (("day", 1), ("week", 7))}
    result = {key: current["bytes"]-r["bytes"] if r else None for key, r in bases.items()}
    names = set()

    def lookup(row):
        folders = json.loads(row["folders"]) if row else []
        sizes = {f["name"]: f["bytes"] for f in folders}
        names.update(sizes)
        first = folders[0] if folders else {}
        complete = first.get("complete", [0] if len(folders) < 10 else [])

        def value(name):
            if name in sizes:
                return sizes[name]
            top = name.partition("/")[0]
            depth = name.count("/")
            covered = depth < 2 or first.get("deep") and top == first["name"]
            if row and (not row["bytes"] or (top not in sizes and 0 in complete)
                        or (depth in complete and covered)
                        or (depth == 2 and 1 in complete and name.rsplit("/", 1)[0] not in sizes)):
                return 0
        return value

    latest = lookup(current)
    before = {key: lookup(row) for key, row in bases.items()}
    items = []
    for name in sorted(names):
        size = latest(name)
        item = dict(name=name, bytes=size)
        for key, read in before.items():
            old = read(name)
            item[key] = size-old if size is not None and old is not None else None
        items.append(item)
    result["changes"] = sorted(items, key=order, reverse=True)
    return result


def order(row):
    return tuple(row[k] if row.get(k) is not None else float("-inf") for k in ("day", "week", "daily", "bytes"))


def check_leader(disk):
    # The cached overview can predate a change in the private names.
    if disk.get("leader") and ROOT_RULES.hides_name(disk["leader"]):
        disk["leader"] = None
    folder = disk.get("growth_folder")
    if folder:
        rules = disk.get("leader") and shut(disk["leader"])
        if not rules or rules.hides_name(folder):
            disk.pop("growth_folder")


def parts(disk, now):
    check_leader(disk)
    if "parts" not in disk:
        return []
    disk["parts"] = [p for p in disk["parts"] if not ROOT_RULES.hides_name(p["name"])]
    for part in disk["parts"]:
        refresh(part, now)
    return disk["parts"]


def refresh(part, now):
    rules = shut(part["name"])
    for key in ("folders", "changes"):
        if key in part:
            part[key] = filtered(part[key], rules)
    if part["at"]//DAY != now//DAY or part["at"] > now+30:
        for row in (part, *part.get("changes", ())):
            row["day"] = row["week"] = None


def growing_folder(rows, now, project):
    # Only ranked folders were kept. Absence never means zero.
    rules = shut(project)
    samples, latest = {}, []
    for row in rows:
        latest = filtered(json.loads(row["folders"]), rules)
        for item in latest:
            samples.setdefault(item["name"], []).append(dict(at=row["at"], bytes=item["bytes"]))
    rates = {f["name"]: rate(samples[f["name"]], now) or 0 for f in latest}
    return max((name for name in rates if rates[name] > 0), key=rates.get, default=None)


def measure(db, data, now):
    names = [p["name"] for p in data.get("projects", ()) if not ROOT_RULES.hides_name(p["name"])]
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
        known, histories = [], {}
        parts = d["parts"] = []
        for name in names:
            rows = history(db, name if disk == "/" else key+name, now+30)
            if not rows:
                continue
            last = rows[-1]
            folders = json.loads(last["folders"])
            change, at = growth(rows, now)
            if change is not None:
                known.append((change, at))
                histories[name] = rows
            parts.append(dict(name=name, at=last["at"], bytes=last["bytes"], daily=change,
                              folders=[f for f in folders if "/" not in f["name"]], **changes(rows, now)))
            refresh(parts[-1], now)
            parts[-1]["folders"] = parts[-1]["folders"][:3]
        parts.sort(key=order, reverse=True)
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
        if not d["warning"]:
            db.execute("DELETE FROM cache WHERE name=?", ("disk-notice/"+disk,))
        elif fastest:
            d["growth_folder"] = growing_folder(histories[d["leader"]], now, d["leader"])


def warning(d):
    check_leader(d)
    path = d["path"]
    free = f'{100*d["free"]/d["total"]:.1f}%'
    if 0 < d["free"] < d["total"]:
        if free == "0.0%":
            free = "<0.1%"
        elif free == "100.0%":
            free = ">99.9%"
    days = "—" if d["days"] is None else f'{d["days"]:.1f}'
    name = " ".join((d["leader"] or "—").split())
    folder = d.get("growth_folder")
    if folder:
        name += "/"+" ".join(folder.split())
    return f"{path} has {free} free · Days left {days} · Fastest growth {name}"


def warnings(store, now, space=None, *, day=None):
    from .config import english
    from .targets import folders
    at, snap = store.cache("overview")
    if not snap or not system.fresh(at, now, 120):
        return []
    owners = folders() if space else {}
    lines, projects = [], {}
    for d in snap.get("storage", {}).get("disks", ()):
        for part in parts(d, now):
            if not space and part.get("day") is not None:
                projects.setdefault(part["name"], []).append((d["path"], part))
        if not d.get("warning") or space and owners.get(d["leader"], (None,))[0] != space:
            continue
        if day:
            # Publish once per outage, in the report transaction. A preview cannot claim it.
            key = "disk-notice/"+d["path"]
            _, sent = store.cache(key)
            if sent and sent != day:
                continue
            if not sent and store.writing():
                with store.db() as db:
                    db.execute("INSERT INTO cache VALUES(?,?,?)", (key, now, json.dumps(day)))
        lines.append(english(warning(d)))
    for name, copies in projects.items():
        if max(p["day"] for _, p in copies) <= 30_000_000_000:
            continue
        details = []
        for path, part in copies:
            line = f"{clean(path)} {pair(part)}"
            biggest = max((f for f in part["changes"] if f["day"]),
                          key=lambda f: (abs(f["day"]), f["name"].count("/")), default=None)
            if biggest:
                line += f' ({clean(biggest["name"])} {pair(biggest, part)})'
            details.append(line)
        lines.append(f"{clean(name)} since yesterday / in seven days · "+", ".join(details))
    return lines


def clean(value):
    return "".join(c if c.isprintable() else " " for c in value)


def pair(row, project=None):
    def signed(key):
        n = row.get(key)
        if n is None:
            return "?" if project and project.get(key) is not None else "missing day"
        return ("+" if n > 0 else "")+amount(n)
    return signed("day")+" / "+signed("week")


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

    _, snap = store.cache("overview")
    lines, projects = [], []
    for d in (snap or {}).get("storage", {}).get("disks", ()):
        path = clean(d["path"])
        days = d.get("days")
        left = "?" if days is None else f"{days:.1f}"
        lines.append(f'{path} {amount(d.get("used"))} used, {amount(d.get("free"))} free, '
                     f'{amount(d.get("daily"))}/day (sample {age(d.get("rate_at", d["at"]))}), {left} days left · {age(d["at"])}')
        projects.extend((path, p) for p in parts(d, now))
        if d.get("warning") and system.fresh(d["at"], now, 120):
            lines.append("! "+clean(english(warning(d))))
    if projects:
        lines.append("Changes · since yesterday / in seven days")
    projects.sort(key=lambda item: order(item[1]), reverse=True)
    for path, p in projects:
        lines.append(f'{path} {clean(p["name"])} {amount(p["bytes"])} {pair(p)} · {amount(p["daily"])}/day · {age(p["at"])}')
    for path, p in projects:
        for f in p.get("changes", p["folders"]):
            lines.append(f'  {path} {clean(p["name"])}/{clean(f["name"])} {amount(f["bytes"])} {pair(f, p)}')
    text = "\n".join(lines) or "No disk readings yet."
    return text if full or len(text) <= 1499 else text[:1475].rsplit("\n", 1)[0]+"\n… hub storage --all"
