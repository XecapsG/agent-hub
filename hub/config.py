"""The settings: config/hub.json over the defaults below, which name nobody and nothing of one server."""
import json
from pathlib import Path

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


NO_WAY = ('config/hub.json does not say how to sign in, or says it wrong. Write "sign_in": "device" (sign in once, the Hub remembers the device). '
          'Write "sign_in": "tailscale" only when Tailscale Serve stands in front.')
NOBODY = ("config/hub.json names no owners, so nobody can sign in yet. Copy config/example.json to config/hub.json and put your name into owners.")


def installed():
    """What belongs to the program as a whole and is read once at its start, see hub/names.py: the name, the address, how
    people sign in, the language in which the AIs write to the owner, the workspaces, what folders are called in the usage numbers, and who pays by use: a file with the
    balance, the workspace it belongs to and what to say about it."""
    try:
        given = json.loads((FOLDER/"hub.json").read_text())
    except FileNotFoundError:
        given = {}
    return {"brand": given.get("brand", "Agent Hub"), "slug": given.get("slug", "agents"), "address": given.get("address", ""),
            "sign_in": given.get("sign_in"), "language": given.get("language", "English"), "claude_only": given.get("claude_only", []), "rules": given.get("rules", ""),
            "workspaces": given.get("workspaces", ALONE), "ledger": given.get("ledger", {}),
            "usage": {"skip": ["backups"], "balance": "", "payer": "", "notes": {}, **given.get("usage", {})}}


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
