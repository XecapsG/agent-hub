"""What Codex may not read when it stands in for Claude. It belongs to another provider, so what it reads leaves this server.

Its sandbox opens only its own copy of the project and the programs it needs. The project folder and everything else on this
machine stay closed, because nobody opens them. So only what is in the copy counts, and controller/stand_in.py leaves out:

- what Git ignores, and folders and files that hold secrets or private records in any project (FOLDERS and FILES below);
- the paths and patterns that config/stand-in.json names for the project.

A project without an entry in that file has no stand-in: somebody has to look first.

An entry may open single files again that Git ignores or that lie in one of its closed folders: "also": {"take": [...], "not": [...]}.
Such a pattern goes from the project's folder, * stays within one folder and ** stands for any number of them. "not" wins over
"take" and closes what it names in the whole copy. FOLDERS, FILES and the "files" of the project win over both.
A running seat reads the file anew but keeps its old program: leave a folder in its entry also when FOLDERS covers it by now.
"careful" names what Claude has to read line by line before it takes a change over (controller/handover.py).
"names": true leaves out every file, whatever it is called, that holds a login of the owner or a private link (secret_words()).
"""
from fnmatch import fnmatchcase
import json
import os
import re
from pathlib import Path, PurePosixPath
import unicodedata

from .config import FOLDER

def node_program(node):
    """Read the binary alone unless it belongs to a dedicated Node install or version manager."""
    home = Path.home().resolve()
    prefix = node.parent.parent
    if home.is_relative_to(prefix):
        return node
    if node.parent.name == "shims" and prefix in (home/".asdf", home/".nodenv", home/".local/share/mise"):
        return prefix
    if node.parent.name == "bin" and (prefix.parent == home/".nvm/versions/node" or re.fullmatch(r"node-v[0-9][\w.-]*", prefix.name)):
        return prefix
    return node


LISTS = FOLDER/"stand-in.json"
# By name, at any depth, in small letters. The history in .git may hold what was removed long ago, and its settings a password.
FOLDERS = frozenset((".git", ".aws", ".azure", ".bundle", ".cache", ".claude", ".codex", ".docker", ".gemini", ".gnupg", ".handoff", ".kube", ".ssh",
                     ".fly", ".gcloud", ".huggingface", ".kaggle", ".m2", ".pulumi", ".terraform.d", ".wrangler",
                     ".tools", ".work", "credentials", "private", "secrets", "uploads"))
FILES = (".env", ".env.*", "*.env", ".git-credentials", ".netrc", "netrc", "_netrc", ".npmrc", ".yarnrc*", ".pgpass", "pgpass.conf", ".pypirc", ".claude.json*",
         ".dockercfg", ".dockerconfigjson", "*.kubeconfig", "kubeconfig", "application_default_credentials.json", ".terraformrc", "terraform.rc", "*.tfrc.json",
         ".dev.vars*", ".vault-token", ".databrickscfg", ".sentryclirc", ".cdsapirc", "kaggle.json", "ngrok.yml", ".passwd-s3fs", ".mylogin.cnf", ".authinfo", "token", "stored_tokens", "*.pem", "*.key", "*.p12", "*.pfx", "*.ppk",
         "*.kdbx", "id_rsa*", "id_ed25519*", "id_ecdsa*", "auth.json", "*_key", "*_token", "token.txt", "credentials", "secrets",
         *(f"{name}.{kind}" for name in ("credentials", "secrets") for kind in ("json", "txt", "yml", "yaml", "toml", "ini")),
         "cookies.*", "*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*", "*.db", "*.db-*")


def plain(path):
    """The names of a path as somebody reads them, in small letters: wide letters, invisible signs and spaces around a name hide nothing."""
    return [unicodedata.normalize("NFKC", "".join(c for c in unicodedata.normalize("NFKC", part) if unicodedata.category(c) != "Cf")).strip().lower()
            for part in PurePosixPath(path).parts]


def fits(pattern, parts):
    """Does this path match, folder by folder?"""
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(fits(pattern[1:], parts[i:]) for i in range(len(parts)+1))
    return bool(parts) and fnmatchcase(parts[0], pattern[0]) and fits(pattern[1:], parts[1:])


def reached(folder, pattern, above=()):
    """The regular files that a pattern names, as paths from the project's folder. No link is followed on the way."""
    if pattern[0] == "**" and len(pattern) > 1:
        yield from reached(folder, pattern[1:], above)
    try:
        entries = list(os.scandir(Path(folder, *above)))
    except OSError:
        return
    for entry in entries:
        here = (*above, entry.name)
        if entry.is_dir(follow_symlinks=False):
            if pattern[0] == "**":
                yield from reached(folder, pattern, here)
            elif len(pattern) > 1 and fnmatchcase(entry.name, pattern[0]):
                yield from reached(folder, pattern[1:], here)
        elif len(pattern) == 1 and entry.is_file(follow_symlinks=False) and (pattern[0] == "**" or fnmatchcase(entry.name, pattern[0])):
            yield "/".join(here)


class Closed:
    def __init__(self, paths=(), files=(), take=(), never=(), careful=(), names=False):
        self.paths = tuple(PurePosixPath(p) for p in paths)
        self.files = (*FILES, *files)
        self.take = tuple(tuple(p.split("/")) for p in take)
        self.never = tuple(tuple(p.lower().split("/")) for p in never)
        self.careful = tuple(careful)
        self.names = names

    def named(self, name):
        return any(fnmatchcase(word, pattern.lower()) for word in {name.lower(), *plain(name)} for pattern in self.files)

    def added(self, path):
        """Is it one of the files that the entry opens again?"""
        return any(fits(pattern, PurePosixPath(path).parts) for pattern in self.take)

    def shut(self, path):
        """Is this path of the project closed, itself or by a folder above it?"""
        path = PurePosixPath(path)
        small = plain(path)
        return (any(part in FOLDERS for part in small) or self.named(path.name) or
                any(fits(pattern, small[:i]) for pattern in self.never for i in range(1, len(small)+1)) or
                any(path == p or p in path.parents for p in self.paths) and not self.added(path))

    def more(self, folder):
        """What the entry opens again and is there now. The folder is the project's real one."""
        return {name for pattern in self.take for name in reached(folder, pattern)
                if not self.shut(name) and (folder/name).resolve() == folder/name}


def secret_words(cfg, links):
    """What no file of the copy may hold where the entry says so: the owner's logins and the links with a key in them. `links` is the
    file that hub/config.py reads them from."""
    words = {name.strip() for name in cfg.get("owners", ()) if isinstance(name, str) and name.strip()}
    try:
        rows = json.loads(Path(links).read_text())
    except FileNotFoundError:
        rows = {}
    for project in rows.values():
        for url in project.values():
            # The key alone, too: it is the last part of the link.
            words |= {url, *(part for part in re.split(r"[#?&=/]", url) if len(part) >= 16)}
    return sorted({word.lower().encode() for word in words if word.strip()})


def closed(seat):
    """The list of one project, or None when nobody has made one, or it cannot be read."""
    try:
        entry = json.loads(LISTS.read_text())[seat]
        paths, files, also, careful = entry["folders"], entry["files"], entry.get("also", {"take": [], "not": []}), entry.get("careful", [])
        take, never, names = also["take"], also["not"], entry.get("names", False)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    # A misspelt key could leave something open that was meant to be closed.
    if set(entry) - {"folders", "files", "also", "careful", "names"} or set(also) != {"take", "not"} or type(names) is not bool:
        return None
    good = all(isinstance(rows, list) and all(isinstance(p, str) and p.strip() and "\n" not in p for p in rows)
               for rows in (paths, files, take, never, careful))
    wild = set("*?[")
    if not good or any("/" in p for p in files) or \
            any(set(p.split("/")) & {"", ".", ".."} or set(p) & wild for p in (*paths, *careful)):
        return None
    for pattern in (*take, *never):
        parts = pattern.split("/")
        # From a named folder on, never from anywhere, and ** only for whole folders.
        if set(parts) & {"", ".", ".."} or set(parts[0]) & wild or any("**" in part and part != "**" for part in parts):
            return None
    return Closed(paths, files, take, never, careful, names)
