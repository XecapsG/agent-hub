"""The settings: config/hub.json over the defaults below, which name nobody and nothing of one server."""
from functools import cache
import json
import os
from pathlib import Path
import re

from . import machine

ROOT = Path(__file__).resolve().parent.parent
# Where this program finds its settings. The demo names a folder of its own before it loads anything else of the Hub.
FOLDER = ROOT/"config"
# The table of an installation that has not written one: its own workspace only. hub/targets.py explains the fields.
ALONE = [{"id": "host", "short": "Hub", "folder": ".", "colour": "#ffb27a", "fill": "#ca6d2c", "pet": "claude"}]
DEFAULTS = {
    "owners": [],  # Who may sign in. Nothing starts before the settings name somebody.
    "project_root": "",  # The folder that holds the projects. Empty: the home folder.
    "exclude": [], "projects": {}, "services": [], "queues": {}, "spool": "", "spool_name": "", "monitor": "", "monitor_more": [], "sensors": None, "disks": ["/"],
    "thresholds": {"disk_warn": 85, "cpu_warn": 90, "cpu_crit": 95,
                   "gpu_warn": 85, "gpu_crit": 88, "activity_seconds": 600, "sensor_stale_seconds": 300},
}
# Who checks the login, in words for the AIs. tailscale: Tailscale Serve, which stands before the Hub and names the person in a header.
# device: the Hub itself, by a key that each computer keeps, see controller/door.py. There is no default: whoever forgets the line
# would otherwise trust a header that anybody can send.
WAYS = {"tailscale": "Tailscale login", "device": "device sign-in"}


spoken = ""  # "zh" or "en" once somebody has chosen it in `bin/hub setup`. Until then the terminal decides.


def tongue():
    return spoken or ("zh" if next(filter(None, map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG"))), machine.tongue()).lower().startswith("zh") else "en")


def either(chinese, english):
    """A sentence for the terminal, in its language. Everything on the page goes by hub/static/lang.js instead."""
    return chinese if tongue() == "zh" else english


@cache
def answers():
    """The English of what the server says, from the second table of the page: [(pattern, places, English)], the most exact first."""
    found = {}
    for path in (ROOT/"hub/static/english.js", ROOT/"private/english.js"):
        table = path.read_text().partition("\n},{")[2] if path.is_file() else ""
        found |= {json.loads(m[1]): json.loads(m[2]) for m in re.finditer(r'^("(?:[^"\\]|\\.)*"):("(?:[^"\\]|\\.)*"),?$', table, re.M)}
    bare = lambda key: re.sub(r"\{\d\}", "", key)
    return [(re.compile("(.*?)".join(map(re.escape, re.split(r"\{\d\}", key))), re.S), re.findall(r"\{(\d)\}", key), found[key])
            for key in sorted(found, key=lambda key: ("{" in key, -len(bare(key))))]


def english(text):
    """What the page says in both languages, for an AI or a terminal. The same as say() in hub/static/lang.js. Unknown words stay as they are."""
    if not re.search(r"[\u3001-\u9fff\uff00-\uffef]", text):
        return text
    for pattern, places, meaning in answers():
        if found := pattern.fullmatch(text):
            values = dict(zip(places, found.groups()))

            def fill(m):
                value = values[m[1]]
                return (m[3] if value == "1" else m[4]) if m[3] is not None else english(value) if m[2] == "~" else \
                    value[:1].upper()+value[1:] if m[2] == ">" else value[:1].lower()+value[1:] if m[2] == "<" else value
            return re.sub(r"\{(\d)([<>~]|:([^|}]*)\|([^}]*))?\}", fill, meaning)
    return text


def listen(origin, owners, tcp=None):
    """Where to listen: 127.0.0.1:PORT, or None for the UNIX socket. Refuses what would carry the key in the open."""
    def fits(ok, what):
        if not ok:
            raise ValueError("config/hub.json is wrong: "+what)
    fits(len(owners) == 1, "with the sign-in `device` there is one person, so owners holds one name.")
    local = re.fullmatch(r"http://(127\.0\.0\.1:([1-9][0-9]{0,4}))", origin)
    secure = re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(?::([1-9][0-9]{0,4}))?", origin)
    fits(local and int(local[2]) <= 65535 or secure and int(secure[1] or 443) <= 65535,
         "with the sign-in `device`, address is https://NAME, or http://127.0.0.1:PORT for this server alone or an SSH tunnel. Plain http is not for other computers.")
    fits(not origin.endswith(":443" if origin.startswith("https") else ":80"), "leave the usual port 443 or 80 out of address, because a browser does not send it.")
    if local:
        if tcp not in (None, local[1]):
            raise ValueError(f"--tcp has to be the same as address in config/hub.json: {local[1]}")
        return local[1]
    return tcp


def no_port():
    """Why an https address cannot be used where the Hub has to be told its port."""
    return ValueError(f"On Windows the setup opens the page on this computer only, so address is http://127.0.0.1:PORT. With an https address you start the page yourself: {machine.HUB} serve --tcp 127.0.0.1:PORT.")


NO_WAY = ('config/hub.json does not say how to sign in, or says it wrong. Write "sign_in": "device" (sign in once, the Hub remembers the device). '
          'Write "sign_in": "tailscale" only when Tailscale Serve stands in front.')
NOBODY = (f"config/hub.json names no owners, so nobody can sign in yet. Run {machine.HUB} setup, or copy config/example.json to config/hub.json and put your name into owners.")


def installed():
    """What belongs to the program as a whole and is read once at its start, see hub/names.py: the name, the address, how
    people sign in, the language in which the AIs write to the owner, the workspaces, what folders are called in the usage numbers, and who pays by use: a file with the
    balance, the workspace it belongs to, what to say about it, and `hide`: AIs ("grok") whose quota is shown nowhere.
    Set resume_after_quota to false to leave interrupted chats waiting for the owner."""
    try:
        given = json.loads((FOLDER/"hub.json").read_text())
    except FileNotFoundError:
        given = {}
    return {"brand": given.get("brand", "Agent Hub"), "slug": given.get("slug", "agents"), "address": given.get("address", ""),
            "sign_in": given.get("sign_in"), "project_root": given.get("project_root", ""), "heard": given.get("heard", []), "page": given.get("page", ""), "prompts": given.get("prompts", ""), "shown": given.get("shown", ""), "as_is": given.get("as_is", []), "terms": given.get("terms", ""), "morning": given.get("morning", {}), "language": given.get("language", "English"), "claude_only": given.get("claude_only", []), "rules": given.get("rules", ""),
            "resume_after_quota": given.get("resume_after_quota", True) is True,
            "workspaces": given.get("workspaces", ALONE), "ledger": given.get("ledger", {}),
            "usage": {"skip": ["backups"], "balance": "", "payer": "", "notes": {}, "hide": [], **given.get("usage", {})}}


def load_config(root=ROOT):
    try:
        user = json.loads((root/"config/hub.json").read_text())
    except FileNotFoundError:
        user = {}
    owners = user.get("owners")
    if not isinstance(owners, list) or not owners or not all(isinstance(name, str) and name for name in owners):
        raise ValueError(NOBODY)
    if user.get("sign_in") not in list(WAYS):
        raise ValueError(NO_WAY)
    cfg = {**DEFAULTS, **user, "thresholds": {**DEFAULTS["thresholds"], **user.get("thresholds", {})}}
    cfg["project_root"] = cfg["project_root"] or str(Path.home())
    # The AI programs keep their records here, wherever the projects lie.
    cfg["home"] = str(Path.home())
    return private_links(cfg, root / PRIVATE_LINKS)


# Links that carry an access key, e.g. a URL whose part after # is the key. The file is
# git-ignored and holds {"<project>": {"<label>": "<url>"}}: a label that matches a
# configured link replaces its URL, any other label adds a link.
PRIVATE_LINKS = "config/private-links.json"


def private_links(cfg, path):
    try:
        extra = json.loads(path.read_text())
    except (OSError, ValueError):
        return cfg
    if not isinstance(extra, dict):
        return cfg
    projects = {name: dict(value) for name, value in cfg.get("projects", {}).items()}
    for name, links in extra.items():
        if not isinstance(links, dict):
            continue
        entry = projects.setdefault(name, {})
        current = [dict(l) for l in entry.get("links", []) if isinstance(l, dict)]
        for label, url in links.items():
            match = next((l for l in current if l.get("label") == label), None)
            if match:
                match["url"] = url
            else:
                current.append({"label": label, "url": url})
        entry["links"] = current
    return {**cfg, "projects": projects}
