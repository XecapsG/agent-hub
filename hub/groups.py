"""Read a small public snapshot. Only the sidebar sees it, never a task board."""
import http.client
import json
import re
import time

from . import plugins
from .store import dump
from .system import timestamp
from .targets import ROWS

LIMIT = 2 * 1024 * 1024
LOGIN = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}"


def repository(row):
    repo = row.get("github")
    if isinstance(repo, str) and re.fullmatch(LOGIN+r"/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}", repo):
        return repo.lower()


def headers(tag):
    result = {"User-Agent": "Agent-Hub", "Accept": "application/vnd.github+json"}
    if tag:
        result["If-None-Match"] = tag
    return result


def fetch(path, tag):
    # Direct HTTPS, no redirects, cookies, credentials or URLs from responses.
    conn = http.client.HTTPSConnection("api.github.com", timeout=8)
    try:
        conn.request("GET", "/repos/"+path, headers=headers(tag))
        response = conn.getresponse()
        if response.status != 200:
            return response.status, "", None
        raw = response.read(LIMIT+1)
        if len(raw) > LIMIT:
            raise ValueError
        etag = response.getheader("ETag", "")
        return 200, etag if re.fullmatch(r'[ -~]{1,256}', etag) else "", json.loads(raw)
    finally:
        conn.close()


def items(rows, pulls=False):
    if not isinstance(rows, list):
        raise ValueError
    result = []
    for row in rows[:4 if pulls else 30]:
        if not pulls and "pull_request" in row:
            continue
        number, title, at = row["number"], row["title"], timestamp(row["updated_at"])
        if type(number) is not int or not 0 < number < 10**10 or not isinstance(title, str) or not at:
            raise ValueError
        title = "".join(c if c.isprintable() else " " for c in title[:140]).strip()
        people = row.get("requested_reviewers" if pulls else "assignees") or []
        names = [p["login"] for p in people[:10] if re.fullmatch(LOGIN, p["login"])]
        item = dict(number=number, title=title, at=at, names=names)
        if pulls:
            sha = row["head"]["sha"]
            if not re.fullmatch("[0-9a-f]{40}", sha):
                raise ValueError
            item.update(sha=sha, draft=bool(row.get("draft")))
        result.append(item)
        if len(result) == 12:
            break
    return result


def checks(data):
    runs = data["check_runs"]
    if not isinstance(runs, list) or len(runs) != data["total_count"] or len(runs) > 100:
        return "unknown"
    if not runs:
        return "none"
    pending = False
    for run in runs:
        if run["status"] != "completed":
            pending = True
        elif run["conclusion"] not in ("success", "neutral", "skipped"):
            return "failed"
    return "pending" if pending else "passed"


def refresh(store, repo, interval):
    key = "group/"+repo
    last, _ = store.cached(key)
    if last is not None and time.time()-last < interval:
        return
    # Reserve before I/O, including on errors and across restarts.
    with store.db(True) as db:
        now = time.time()
        last, old = store.cache(key)
        if last is not None and now-last < interval:
            return
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, now, dump(old or {})))
    pages = {}

    def read(path, clean):
        if path not in pages:
            if not plugins.group(store):
                raise ValueError
            previous = (old or {}).get("pages", {}).get(path)
            status, tag, body = fetch(repo+"/"+path, previous and previous[0])
            if status == 304 and previous:
                pages[path] = previous
            elif status == 200:
                pages[path] = [tag, clean(body)]
            elif status == 404:
                if not path.startswith("commits/"):
                    raise FileNotFoundError
                pages[path] = ["", "unknown"]
            else:
                raise ValueError
        return pages[path][1]

    try:
        read("issues?state=open&per_page=30", items)
        pulls = read("pulls?state=open&per_page=4", lambda rows: items(rows, True))
        for pull in pulls:
            read("commits/"+pull["sha"]+"/check-runs?per_page=100", checks)
        result = dict(at=time.time(), pages=pages)
    except FileNotFoundError:
        result = dict(error="private")
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
        result = dict(error="offline")
    store.cache_put(key, time.time(), result)


def collect(store):
    repos = {repo for row in ROWS.values() if not row.get("parent") and (repo := repository(row))}
    if repos and plugins.group(store):
        for repo in sorted(repos):
            # Up to six requests per project. Share the anonymous hourly quota.
            refresh(store, repo, 600*len(repos))


def view(store, space):
    row = ROWS.get(space, {})
    repo = repository(row)
    if not repo or not plugins.group(store):
        return None
    _, data = store.cache("group/"+repo)
    if not data or "error" in data:
        return data or {"error": "loading"}
    owner = row.get("github_user", repo.split("/")[0])
    pages = data["pages"]
    rows = []
    for path, (_, values) in pages.items():
        if path.startswith("commits/"):
            continue
        for item in values:
            sha = item.pop("sha", None)
            kind = "pull" if sha else "issues"
            if sha:
                item["checks"] = pages["commits/"+sha+"/check-runs?per_page=100"][1]
            item["url"] = f'https://github.com/{repo}/{kind}/{item["number"]}'
            item["mine"] = str(owner).lower() in [name.lower() for name in item["names"]]
            rows.append(item)
    return dict(at=data["at"], rows=rows)
