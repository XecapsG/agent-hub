"""Private owner settings. Only status() is used by the CLI and health checks."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from urllib.parse import urlencode, urlsplit

from . import machine
from .config import ROOT
from .names import SLUG

HOME = Path.home()/".config"/(SLUG+"-hub")
OAUTH = "https://oauth2.googleapis.com/"
ERRORS = {"login", "denied", "expired", "google", "free", "daily", "large",
          "source", "disk", "restic", "verify", "delete", "settings", "key", "paused"}


class Stop(Exception):
    pass


def ready():
    """Only offer Drive where the host installed the job and its inputs."""
    if not machine.SYSTEMD:
        return False
    binary = ROOT/".work/cloud/bin/restic"
    units = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")/"systemd/user"
    try:
        if not ((ROOT/"config/cloud.json").is_file() and binary.is_file() and os.access(binary, os.X_OK)
                and (ROOT/"ops/cloud_copy.py").is_file()
                and all((units/(SLUG+"-cloud."+kind)).is_file() for kind in ("service", "timer"))
                and (units/"timers.target.wants"/(SLUG+"-cloud.timer")).is_file()):
            return False
        from ops import cloud_copy as job
        folder = job.second.configured(ROOT, json.loads((ROOT/"config/hub.json").read_text()))
        settings = json.loads((ROOT/"config/cloud.json").read_text())
        return (isinstance(settings, dict) and isinstance(settings.get("sources"), list)
                and folder == str(job.DISK) and job.second.mounted(ROOT, job.DISK)
                and all(p.resolve() == p and p.is_dir() and p.stat().st_uid == os.getuid()
                        and p.stat().st_mode & 0o777 == 0o700 for p in (job.DISK, job.REPO))
                and (ROOT/"data/second-copy.json").is_file()
                and json.loads((ROOT/"data/second-copy.json").read_text()).get("good", 0) > 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def installed(store):
    return getattr(store, "path", None) == ROOT/"data/hub.sqlite3" and ready()


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.resolve() != path or path.stat().st_uid != os.getuid():
        raise Stop("settings")
    path.chmod(0o700)


@contextmanager
def lock(name="settings", blocking=True):
    private(HOME)
    with open(HOME/name, "a", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600)) as file:
        machine.hold(file, blocking=blocking)
        yield


def save(name, value):
    with tempfile.NamedTemporaryFile(dir=HOME, delete=False) as file:
        try:
            file.write((value if isinstance(value, str) else json.dumps(value)).encode())
            file.flush()
            os.fsync(file)
            os.replace(file.name, HOME/name)
        finally:
            Path(file.name).unlink(missing_ok=True)
    fd = os.open(HOME, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(name):
    try:
        with open(HOME/name, opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as file:
            if os.fstat(file.fileno()).st_mode & 0o077:
                raise Stop("settings")
            return json.load(file)
    except FileNotFoundError:
        return {}


def update(*, expected_epoch=None, **changes):
    with lock():
        current = read("status")
        if expected_epoch is not None and current.get("epoch") != expected_epoch:
            raise Stop("paused")
        save("status", current | changes)


def status():
    try:
        s = read("status")
        result = {k: bool(s.get(k)) for k in ("enabled", "connected", "confirmed", "paused", "shown")}
        result.update({k: int(s.get(k, 0)) for k in ("good", "size", "usage", "limit", "skipped", "skipped_since")})
        result["error"] = s.get("error") if s.get("error") in ERRORS else ""
        now = datetime.now(timezone.utc)
        run = now.replace(hour=13, minute=0, second=0, microsecond=0)
        if run <= now:
            run += timedelta(days=1)
        if result["connected"] and not (HOME/"auth").is_file():
            result.update(connected=False, error="login")
        active = result["enabled"] and not result["paused"]
        result["next"] = int(run.timestamp()) if active and result["connected"] else 0
        result["late"] = active and (not result["connected"] or not -30 <= now.timestamp()-result["good"] <= 259200)
        return result
    except Exception:
        raise Stop("settings") from None


def warning(store):
    if installed(store):
        try:
            if not status()["late"]:
                return {}
        except Stop:
            pass
        return {"cloud_late": True}
    return {}


def recovery_key():
    try:
        with open(HOME/"key", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as file:
            if os.fstat(file.fileno()).st_mode & 0o077:
                raise Stop("key")
            key = file.read(72)
            if re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{8}){7}", key):
                return key
    except (OSError, UnicodeError):
        pass
    raise Stop("key")


def request(method, url, body=None, headers=None, guard=lambda: None):
    """No redirects. Never log a response or a session URL."""
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc not in ("www.googleapis.com", "oauth2.googleapis.com", "content.googleapis.com"):
        raise Stop("google")
    for attempt in range(6):
        guard()
        conn = http.client.HTTPSConnection(target.netloc, timeout=60)
        try:
            conn.request(method, target.path+("?"+target.query if target.query else ""), body, headers or {})
            reply = conn.getresponse()
            data = reply.read()
            # A server error can arrive after a folder was created.
            if method != "GET" and reply.status >= 500:
                raise Stop("google")
            if reply.status != 429 and reply.status < 500 and not (
                    reply.status == 403 and (b"rateLimitExceeded" in data or b"userRateLimitExceeded" in data)):
                return reply.status, reply.headers, data
        except (OSError, http.client.HTTPException):
            # A lost reply to a write needs a fresh inventory or a session query.
            if method != "GET":
                raise Stop("google") from None
        finally:
            conn.close()
        time.sleep(2**attempt)
    raise Stop("google")


def oauth(endpoint, **fields):
    code, _, body = request("POST", OAUTH+endpoint, urlencode(fields).encode(),
                            {"Content-Type": "application/x-www-form-urlencoded"})
    data = json.loads(body)
    if code != 200 and not isinstance(data.get("error"), str):
        raise Stop("google")
    return data


def refresh(epoch):
    with lock():
        s = read("status")
        if s.get("epoch") != epoch or not s.get("connected") or s.get("paused"):
            raise Stop("paused")
        auth = read("auth")
    data = oauth("token", grant_type="refresh_token", **auth) if auth else {}
    if data.get("error") == "invalid_grant" or not auth:
        with lock():
            if read("status").get("epoch") == epoch:
                save("auth", {})
                save("status", read("status") | dict(connected=False, error="login"))
        raise Stop("login")
    if not data.get("access_token"):
        raise Stop("google")
    return data["access_token"]


def action(body):
    with lock():
        s = read("status")
        op = body.get("action")
        if op == "status":
            return status()
        if op == "show":
            if s.get("shown") and body.get("again") is not True:
                raise Stop("key")
            key = HOME/"key"
            if not key.exists() and not s.get("shown"):
                raw = secrets.token_hex(32)
                save("key", "-".join(raw[i:i+8] for i in range(0, 64, 8)))
            value = recovery_key()
            save("status", s | dict(shown=True))
            return status() | {"key": value}
        if op == "confirm":
            if not s.get("shown") or not secrets.compare_digest(
                    str(body.get("last", "")).strip().lower(), recovery_key().split("-")[-1]):
                raise Stop("key")
            s.update(confirmed=True)
        elif op == "disconnect":
            save("auth", {})
            save("sessions", {})
            save("pending", {})
            s.update(enabled=False, connected=False, paused=False, epoch=secrets.token_hex(), error="")
        elif op in ("pause", "resume"):
            s.update(paused=op == "pause", epoch=secrets.token_hex())
        elif op == "connect" and not status()["connected"]:
            client = {k: body.get(k) for k in ("client_id", "client_secret")}
            if not all(isinstance(v, str) and 0 < len(v.strip()) <= 1024 for v in client.values()):
                raise Stop("settings")
            data = oauth("device/code", client_id=client["client_id"], scope="https://www.googleapis.com/auth/drive.file")
            if not data.get("device_code"):
                raise Stop("google")
            now = time.time()
            interval = max(1, int(data.get("interval", 5)))
            save("pending", dict(client=client, code=data["device_code"], until=now+int(data["expires_in"]),
                                 interval=interval, poll=now+interval, id=secrets.token_hex()))
            return status() | dict(code=data["user_code"], id=read("pending")["id"])
        elif op == "poll":
            p = read("pending")
            if not p or p["id"] != body.get("id"):
                return status()
            if time.time() < p["poll"]:
                return status() | dict(wait=True)
            data = (oauth("token", **p["client"], device_code=p["code"],
                          grant_type="urn:ietf:params:oauth:grant-type:device_code")
                    if time.time() < p["until"] else {"error":"expired_token"})
            err = data.get("error")
            if err in ("authorization_pending", "slow_down"):
                p["interval"] += 5 if err == "slow_down" else 0
                save("pending", p | dict(poll=time.time()+p["interval"]))
                return status() | dict(wait=True)
            save("pending", {})
            if err or not data.get("refresh_token"):
                s["error"] = {"access_denied":"denied", "expired_token":"expired"}.get(err, "google")
            else:
                save("auth", p["client"] | dict(refresh_token=data["refresh_token"]))
                s.update(enabled=True, connected=True, epoch=secrets.token_hex(), error="")
        else:
            raise Stop("settings")
        save("status", s)
        return status()
