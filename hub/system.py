"""Read-only hardware, storage and service collectors."""
import csv
import heapq
import json
import math
import os
import pwd
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def command(args, timeout=8, moving=False):
    """The output of a program that succeeded. `moving`: files may also vanish while it reads them."""
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if moving else subprocess.DEVNULL, timeout=timeout, check=False,
                                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC",
                                     "HOME": pwd.getpwuid(os.getuid()).pw_dir, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
                                     "GIT_TERMINAL_PROMPT": "0"})
        gone = moving and result.returncode == 1 and all(line.endswith(b": No such file or directory") for line in result.stderr.splitlines())
        if result.returncode == 0 or gone:
            return result.stdout.decode(errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def project_time(value):
    """Project boards write server time when they omit the offset."""
    return timestamp(value, local=True)


def timestamp(value, *, local=False):
    try:
        n = float(value)
        if not math.isfinite(n) or n <= 0:
            return None
        for scale in (1e18, 1e15, 1e12):
            if n >= scale:
                n /= scale / 1e9
                break
        return n
    except (ValueError, TypeError, OverflowError):
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                if not local:
                    dt = dt.replace(tzinfo=timezone.utc)
                elif dt.timestamp() != dt.replace(fold=1).timestamp():
                    return None  # No unique moment in a skipped or repeated hour.
            return dt.timestamp()
        except (ValueError, OSError, OverflowError):
            return None


def fresh(at, now, seconds):
    return at is not None and -30 <= now-at < seconds


def monitor_fresh(at, now):
    return at is not None and -30 <= now-at <= 60


def reverse_lines(file, start, chunk=65536):
    pos = file.seek(0, 2)
    carry = b""
    while pos > start:
        n = min(pos-start, chunk)
        pos -= n
        file.seek(pos)
        parts = (file.read(n) + carry).split(b"\n")
        carry = parts[0]
        yield from reversed(parts[1:])
    if carry:
        yield carry


METRICS = ("cpu_temp_c", "cpu_util_pct", "load1", "gpu_temp_c", "gpu_power_w",
           "gpu_util_pct", "gpu_mem_mib", "gpu_fan_pct")


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def monitor(path, now, more=()):
    """The file of readings that `monitor` in the settings names. `more` are columns of its rows that the header may not name yet, and that most
    rows leave blank: a row without the first of them has none."""
    latest = board = None
    history = {}
    try:
        with Path(path).open("rb") as f:
            header = f.readline(2048).decode("utf-8-sig").strip().split(",")
            extended = header+[k for k in more if k not in header]
            for line in reverse_lines(f, f.tell()):
                values = line.decode(errors="replace").strip().split(",")
                if len(values) < len(header):
                    continue
                row = dict(zip(extended if len(values) > len(header) else header, values))
                at = timestamp(row.get("utc"))
                if at is None or at > now+30:
                    continue
                # The file has a row every few seconds and a day is read each time, but only one row in five minutes is shown.
                had = history.get(int(at//300))
                if at >= now-86400 and latest and had and (not more or board and had[more[0]] is not None):
                    continue
                sample = {"at": at, **{k: number(row.get(k)) for k in METRICS}}
                sensors = {k: number(row.get(k)) for k in more}
                has_board = bool(more) and sensors[more[0]] is not None
                if latest is None:
                    latest = sample
                if board is None and has_board:
                    board = {"at": at, **sensors}
                if at < now-86400:
                    break
                kept = history.setdefault(int(at//300), {**sample, **dict.fromkeys(more)})
                if has_board and kept[more[0]] is None:
                    kept.update(sensors)
    except (OSError, UnicodeError):
        pass
    return {"latest": latest, "board": board, "history": sorted(history.values(), key=lambda s: s["at"])}


def boots(output):
    events = []
    for line in (output or "").splitlines():
        fields = line.split()
        if fields and fields[0] in ("reboot", "shutdown"):
            match = re.search(r"\d{4}-\d\d-\d\dT[^\s]+", line)
            if match and (at := timestamp(match[0])) is not None:
                events.append({"kind": fields[0], "at": at})
    for i, event in enumerate(events):
        preceding = events[i+1:i+2]
        event["unclean"] = event["kind"] == "reboot" and bool(preceding) and preceding[0]["kind"] != "shutdown"
    return events


def read_text(path):
    try:
        return path.read_text()
    except (OSError, UnicodeError):
        return ""


def chips(root=Path("/sys/class/hwmon")):
    """Every temperature and fan that Linux offers under a name (what lm-sensors shows): (chip, label, unit, value)."""
    try:
        folders = sorted(root.iterdir())
    except OSError:
        folders = []
    for chip in folders:
        name = read_text(chip/"name").strip()
        for path in sorted(chip.glob("*_input")):
            kind = path.name[:-6]
            raw = number(read_text(path).strip())
            if re.fullmatch(r"(temp|fan)\d+", kind) and raw is not None:
                temperature = kind.startswith("temp")
                yield name, read_text(chip/(kind+"_label")).strip() or kind, "°C" if temperature else "rpm", raw/1000 if temperature else raw


def sensors(cfg, now, board, root=Path("/sys/class/hwmon")):
    """The readings below the large numbers. `sensors` in the settings names them, each a `column` of the monitor's file or a `sensor` of a
    `chip`. Without it the page shows what the computer offers by itself."""
    found = list(chips(root))
    if cfg.get("sensors") is None:
        return [{"label": f"{chip} · {label}", "unit": unit, "source": "hwmon", "value": value, "at": now} for chip, label, unit, value in found if value][:24]
    values, rows = {(chip, label): value for chip, label, _, value in found}, []
    for row in cfg["sensors"]:
        shown = {"label": row["label"], "unit": row.get("unit", "°C")}
        if "column" in row:
            rows.append({**shown, "source": "monitor", "value": (board or {}).get(row["column"]), "at": board and board["at"], **({"chart": row["column"]} if row.get("chart") else {})})
        else:
            value = values.get((row["chip"], row["sensor"]))
            rows.append({**shown, "source": "hwmon", "value": value, "at": None if value is None else now})
        rows[-1].update({key: row[key] for key in ("warn", "crit", "min", "says") if key in row})
    return rows


def hardware(cfg, now, run=command, proc=Path("/proc"), hwmon=Path("/sys/class/hwmon")):
    gpu = run(["nvidia-smi", "--query-gpu=name,driver_version,power.limit,memory.total",
               "--format=csv,noheader,nounits"])
    cards = [dict(zip(("name", "driver", "limit", "memory"), (v.strip() for v in row)))
             for row in csv.reader((gpu or "").splitlines()) if len(row) == 4]
    mem = {k: int(v)*1024 for k, v in re.findall(r"^(MemTotal|MemAvailable):\s+(\d+) kB",
                                                  read_text(proc/"meminfo"), re.M)}
    def first(name):
        return number((read_text(proc/name).split() or [None])[0])
    readings = {**monitor(cfg["monitor"], now, cfg["monitor_more"]), "set": bool(cfg["monitor"])}
    return {"at": now, "monitor": readings, "gpus": cards, "mem": mem,
            "uptime": first("uptime"), "load": first("loadavg"), "sensors": sensors(cfg, now, readings["board"], hwmon),
            "boots": boots(run(["last", "-x", "--time-format", "iso", "reboot", "shutdown"]))}


def disks(cfg, now, run=command):
    result = []
    for path in cfg["disks"]:
        df = run(["df", "-B1", "--output=size,used,avail,pcent,target", "--", path])
        lines = (df or "").splitlines()
        values = lines[-1].split(None, 4) if len(lines) > 1 else []
        row = {"path": path, "at": now}
        if len(values) == 5 and values[4] == path and all(v.isdigit() for v in values[:2]) \
                and re.fullmatch(r"-?\d+", values[2]) and values[3].removesuffix("%").isdigit():
            row.update(zip(("total", "used", "free", "pct"), (int(v.rstrip("%")) for v in values[:4])))
            # Reserved blocks can leave a negative balance for an ordinary user.
            row["free"] = max(0, row["free"])
            row["mount"] = values[4]
        result.append(row)
    try:
        devices = json.loads(run(["lsblk", "-bJd", "-o", "NAME,TYPE,MODEL,SIZE"]) or "{}")["blockdevices"]
    except (ValueError, TypeError, KeyError, RecursionError):
        devices = None
    if not isinstance(devices, list):
        return {"at": now, "disks": result, "devices": [], "skipped": None}
    valid = [d for d in devices if isinstance(d, dict) and isinstance(d.get("type"), str)]
    return {"at": now, "disks": result, "devices": [d for d in valid if d["type"] == "disk"],
            "skipped": len(devices) - len(valid)}


def sensitive(name):
    return (name.lower().startswith(".env") or name in (".ssh", ".aws", ".gnupg", ".kube", ".pki", ".netrc")
            or bool(re.search(r"credential|password|secret|(?:^|[._-])tokens?(?:$|[._-])|private.key|"
                              r"^id_(rsa|ed25519|dsa|ecdsa)|\.(pem|key|p12|pfx|kdbx)$", name, re.I)))


def discover(cfg):
    base = Path(cfg["project_root"])

    def usable(path):
        try:
            path.name.encode("utf-8")  # A database key must name the real folder without replacing any bytes.
            return not path.is_symlink() and path.is_dir()
        except (OSError, UnicodeError):
            return False

    try:
        dirs = sorted(p for p in base.iterdir() if not p.name.startswith(".") and p.name not in cfg["exclude"] and usable(p))
    except OSError:
        dirs = []
    return [{"name": p.name, "path": str(p), "title": p.name, "group": "Projects", "note": "", "hub_url": "",
             **{k: v for k, v in cfg["projects"].get(p.name, {}).items()
                if k in ("title", "group", "note", "hub_url")},
             # Hidden projects stay in resource and session views but leave the briefing overview.
             "hidden": cfg["projects"].get(p.name, {}).get("hidden") is True,
             "links": links(cfg["projects"].get(p.name, {}).get("links"))} for p in dirs]


def links(value):
    # Quick links shown on a project's block: [{"label": ..., "url": http(s) URL}].
    if not isinstance(value, list):
        return []
    return [{"label": str(v["label"])[:40], "url": str(v["url"])} for v in value
            if isinstance(v, dict) and v.get("label") and re.fullmatch(r"https?://\S+", str(v.get("url", "")))]


def size_project(path, run=command):
    from .shut import shut
    from .store import dump
    out = run(["nice", "-n", "19", "ionice", "-c", "3", "du", "-x", "-B1",
               "--max-depth=3", "--null", "--", path], timeout=1800, moving=True)
    if not out:
        return None
    # du prints children before their parent, with the project total last.
    end = out.rfind("\0", 0, -1)+1
    size, _, root = out[end:-1].partition("\t")
    if root != path or not size.isdigit():
        return None
    total = int(size)
    rules = shut(path)
    if rules is None:
        return None
    levels = [[], [], []]
    deep = []
    branch = None
    start = 0
    while start < end:
        stop = out.index("\0", start)
        size, _, full = out[start:stop].partition("\t")
        start = stop+1
        if not size.isdigit() or not full.startswith(path+"/"):
            continue
        name, n = full[len(path)+1:], int(size)
        depth = name.count("/")
        if depth > 2:
            continue
        heap = deep if depth == 2 else levels[depth]
        if (len(heap) < 11 or n > heap[0][0]) and "\ufffd" not in name and not rules.hides_name(name):
            heapq.heappush(heap, (n, name))
            if len(heap) > 11:
                heapq.heappop(heap)
        if depth == 0:
            if n*2 > total and (n, name) in heap:
                branch, levels[2] = name, deep
            deep = []
    # The extra candidate tells readers when absence might just mean a lower rank.
    folders, complete = [], []
    room = 16384-128
    for depth, heap in enumerate(levels):
        for n, name in sorted(heap, reverse=True)[:10]:
            item = {"name": name, "bytes": n}
            room -= len(dump(item).encode())+2
            if room < 0:
                break
            folders.append(item)
        if len(heap) <= 10 and room >= 0:
            complete.append(depth)
    if folders and (levels[1] or levels[2] or len(levels[0]) >= 10 or branch):
        folders[0]["complete"] = complete
        if branch:
            folders[0]["deep"] = True
    return total, folders


def services(cfg, now, run=command, user_units=None, running=None):
    listed = run(["systemctl", "--user", "list-unit-files", "--state=enabled", "--type=service",
                  "--no-legend", "--no-pager"])
    enabled, linked = [], set()
    if listed is not None:
        enabled.extend(u for s in listed.splitlines()
                       if (parts := s.split()) and (u := parts[0]).endswith(".service") and not u.endswith("@.service"))
        xdg = os.environ.get("XDG_CONFIG_HOME", "")
        base = Path(user_units) if user_units is not None else (Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home()/".config")/"systemd/user"
        for kind in ("*.wants", "*.requires"):
            try:
                links = sorted(base.glob(f"{kind}/*@*.service"))
            except OSError:
                links = ()
            for path in links:
                if path.is_symlink() and not path.name.startswith("@") and not path.name.endswith("@.service"):
                    enabled.append(path.name)
                    linked.add(path.name)
        # list-unit-files never prints instantiated @instance units; --plain omits the leading marker on failed rows.
        active = run(["systemctl", "--user", "list-units", "--all", "--plain", "--type=service",
                      "--no-legend", "--no-pager"])
        enabled.extend(u for s in (active or "").splitlines()
                       if len(parts := s.split()) > 1 and parts[1] == "loaded" and "@" in (u := parts[0])
                       and not u.startswith("@") and u.endswith(".service") and not u.endswith("@.service"))
    complete = listed is not None and active is not None
    rows = []
    associations = {}
    for scope, names in (("system", cfg["services"]), ("user", enabled)):
        for unit in dict.fromkeys(names):
            args = ["systemctl"] + (["--user"] if scope == "user" else [])
            out = run(args + ["show", "--no-pager", "-p",
                              "Type,Result,ActiveState,SubState,LoadState,UnitFileState,MainPID,ExecMainStartTimestamp,WorkingDirectory,ExecStart", "--", unit])
            props = dict(line.split("=", 1) for line in (out or "").splitlines() if "=" in line)
            if scope == "user" and "@" in unit and not (out is None and unit in linked):
                if not props.get("UnitFileState"):
                    complete = False
                if props.get("UnitFileState") not in ("enabled", "enabled-runtime") or props.get("LoadState") in ("masked", "not-found"):
                    continue
            rows.append({"unit": unit, "scope": scope, "state": props.get("ActiveState") or "unknown",
                         "type": props.get("Type", ""), "result": props.get("Result", ""),
                         "substate": props.get("SubState", ""), "load": props.get("LoadState", ""), "at": now})
            if scope == "user":
                pid = props.get("MainPID", "")
                if running is not None and rows[-1]["state"] == "active" and pid.isdigit() and int(pid):
                    try:
                        start = datetime.strptime(props.get("ExecMainStartTimestamp", ""), "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        start = None
                    running[unit] = (int(pid), start)
                associations[unit] = (props.get("WorkingDirectory", ""), props.get("ExecStart", ""),
                                      int(pid) if pid.isdigit() else None)
    return rows, associations, complete


def queue(url):
    from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(url, timeout=2) as response:
        return json.loads(response.read(4_000_001))


def queues(cfg, now, fetch=queue):
    from http.client import HTTPException
    from urllib.error import URLError
    result = []
    for name, place in cfg["queues"].items():
        # An address, or {"url": address, "optional": true} for one that is not always there.
        url, optional = (place["url"], place.get("optional")) if isinstance(place, dict) else (place, False)
        row = {"name": name, "at": now}
        try:
            data = fetch(url)
            running, pending = data["queue_running"], data["queue_pending"]
            if not isinstance(running, list) or not isinstance(pending, list):
                raise ValueError
            row.update(state="Running", running=len(running), pending=len(pending))
        except (URLError, OSError, HTTPException) as err:
            refused = isinstance(getattr(err, "reason", err), ConnectionRefusedError)
            row["state"] = "Not running" if optional and refused else "Cannot be read"
        except (ValueError, KeyError, TypeError):
            row["state"] = "Cannot be read"
        result.append(row)
    spool = {"at": now, "set": bool(cfg["spool"]), "name": cfg["spool_name"]}
    if not spool["set"]:
        return result, dict(spool, incoming=None, running=None, failed=None)
    root = Path(cfg["spool"])
    for key in ("incoming", "running", "failed"):
        try:
            spool[key] = sum(p.is_file() and not p.is_symlink() for p in (root/key).iterdir())
        except OSError:
            spool[key] = None
    try:
        path = root/"heartbeat.json"
        with path.open() as fp:
            heartbeat = json.loads(fp.read(65536))
        if isinstance(heartbeat, dict):
            spool["heartbeat"] = next((at for k in ("utc", "timestamp", "updated_at", "ts", "at")
                                       if (at := timestamp(heartbeat.get(k))) is not None), None)
            spool["heartbeat_mtime"] = path.stat().st_mtime
    except (OSError, ValueError):
        pass
    return result, spool
