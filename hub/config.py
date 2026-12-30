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
    """The English of what the server says, from the second table of the page. Match plain text before templates."""
    found = {}
    for path in (ROOT/"hub/static/english.js", ROOT/"private/english.js"):
        table = path.read_text().partition("\n},{")[2] if path.is_file() else ""
        found |= {json.loads(m[1]): json.loads(m[2]) for m in re.finditer(r'^("(?:[^"\\]|\\.)*"):("(?:[^"\\]|\\.)*"),?$', table, re.M)}
    bare = lambda key: re.sub(r"\{\d\}", "", key)
    plain = {key: value for key, value in found.items() if "{" not in key}
    templates = sorted((key for key in found if "{" in key), key=lambda key: -len(bare(key)))
    return plain, [(re.compile("(.*?)".join(map(re.escape, re.split(r"\{\d\}", key))), re.S), re.findall(r"\{(\d)\}", key), found[key])
                   for key in templates]


def english(text):
    """What the page says in both languages, for an AI or a terminal. The same as say() in hub/static/lang.js. Unknown words stay as they are."""
    if not re.search(r"[\u3001-\u9fff\uff00-\uffef]", text):
        return text
    plain, templates = answers()
    if text in plain:
        return plain[text]
    for pattern, places, meaning in templates:
        if found := pattern.fullmatch(text):
            values = dict(zip(places, found.groups()))

            def fill(m):
                value = values[m[1]]
                return (m[3] if value == "1" else m[4]) if m[3] is not None else english(value) if m[2] == "~" else \
                    value[:1].upper()+value[1:] if m[2] == ">" else value[:1].lower()+value[1:] if m[2] == "<" else value
            return re.sub(r"\{(\d)([<>~]|:([^|}]*)\|([^}]*))?\}", fill, meaning)
    return text


class StartupError(ValueError):
    """A short setup instruction that can be shown in the terminal."""


def listen(origin, owners, tcp=None):
    """Where to listen: 127.0.0.1:PORT, or None for the UNIX socket. Refuses what would carry the key in the open."""
    def fits(ok, what):
        if not ok:
            raise StartupError("config/hub.json is wrong: "+what)
    fits(len(owners) == 1, "Device sign-in needs one owner. Nothing started. Put one name in owners.")
    local = re.fullmatch(r"http://(127\.0\.0\.1:([1-9][0-9]{0,4}))", origin)
    secure = re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(?::([1-9][0-9]{0,4}))?", origin)
    fits(local and int(local[2]) <= 65535 or secure and int(secure[1] or 443) <= 65535,
         "Plain http is unsafe outside this server. Nothing started. Use https://NAME or http://127.0.0.1:PORT.")
    fits(not origin.endswith(":443" if origin.startswith("https") else ":80"), "The address has a default port. Nothing started. Remove port 443 or 80.")
    if local:
        fits(tcp in (None, local[1]), f"Port mismatch. Nothing started. Set --tcp to {local[1]}.")
        return local[1]
    return tcp


def no_port():
    """Why an https address cannot be used where the Hub has to be told its port."""
    return ValueError(f"On Windows the setup opens the page on this computer only, so address is http://127.0.0.1:PORT. With an https address you start the page yourself: {machine.HUB} serve --tcp 127.0.0.1:PORT.")


NO_WAY = ('config/hub.json has no valid login. Nothing started. Use "sign_in": "device" '
          'or, behind Tailscale Serve only, "tailscale".')
NOBODY = (f"config/hub.json names no owners. Nobody can sign in yet. Run {machine.HUB} setup.")


def installed():
    """What belongs to the program as a whole and is read once at its start, see hub/names.py: the name, the address, how
    people sign in, the language in which the AIs write to the owner, the workspaces, what folders are called in the usage numbers, and who pays by use: a file with the
    balance, the workspace it belongs to, what to say about it, and `hide`: AIs ("grok") whose quota is shown nowhere.
    `codex_too` names projects of `claude_only` whose chat the owner may also hand to Codex. Nobody else gets more by it, DeepSeek neither.
    `no_keys` names files that hold no key although their name says so, by name and size, see hub/locks.py.
    Set resume_after_quota to false to leave interrupted chats waiting for the owner."""
    try:
        given = json.loads((FOLDER/"hub.json").read_text())
    except FileNotFoundError:
        given = {}
    return {"brand": given.get("brand", "Agent Hub"), "slug": given.get("slug", "agents"), "address": given.get("address", ""),
            "sign_in": given.get("sign_in"), "project_root": given.get("project_root", ""), "heard": given.get("heard", []), "managed_startup": given.get("managed_startup") is True, "page": given.get("page", ""), "prompts": given.get("prompts", ""), "shown": given.get("shown", ""), "translation_flash_only": given.get("translation_flash_only") is True, "as_is": given.get("as_is", []), "terms": given.get("terms", ""), "morning": given.get("morning", {}), "language": given.get("language", "English"), "claude_only": given.get("claude_only", []), "codex_too": given.get("codex_too", []), "rules": given.get("rules", ""),
            "resume_after_quota": given.get("resume_after_quota", True) is True, "no_keys": given.get("no_keys", []),
            "workspaces": given.get("workspaces", ALONE), "ledger": given.get("ledger", {}),
            "usage": {"skip": ["backups"], "balance": "", "payer": "", "notes": {}, "hide": [], **given.get("usage", {})}}


def load_config(root=ROOT):
    try:
        user = json.loads((root/"config/hub.json").read_text())
    except FileNotFoundError:
        user = {}
    owners = user.get("owners")
    if not isinstance(owners, list) or not owners or not all(isinstance(name, str) and name for name in owners):
        raise StartupError(NOBODY)
    if user.get("sign_in") not in list(WAYS):
        raise StartupError(NO_WAY)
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
