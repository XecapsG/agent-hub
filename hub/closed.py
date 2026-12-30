"""Project rules for the controller, sign-in choices and file views.

Every entry requires "full". Its read and write lists add absolute paths. Its
closed patterns stay shut. With list enabled the controller also closes keys,
extra sign-in names and ops/closed-paths.txt. Only the owner can pick a file
for one duty. The keys list names specific choices inside a closed directory.
Sealed paths and hidden names protect file views independently of work rights. The repos list names
nested repositories for the Locks page to check.

Every lock says who set it, since when and why, because the owner reads that on the page (hub/locks.py). So a list may hold, beside plain names,
{"paths": [...], "group": "users", "who": "owner|claude|codex|project|unknown", "since": "YYYY-MM-DD", "why": "English", "zh": "Chinese"}. "own" in
"full" holds the same without paths, for the project's ops/closed-paths.txt. tests/test_locks.py refuses an entry without a reason.
"""
from fnmatch import fnmatchcase, translate
import json
import os
import re
import stat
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
         "*.kdbx", "*.jks", "*.keystore", "*.ovpn", ".htpasswd", "rclone.conf", ".s3cfg", ".boto", "oauth.json", "*service-account*.json", "*service_account*.json",
         "*firebase-adminsdk*.json", "*.tfvars", "id_rsa*", "id_ed25519*", "id_ecdsa*", "auth.json", "*_key", "*_token", "token.txt", "credentials", "secrets",
         *(f"{name}.{kind}" for name in ("credentials", "secrets") for kind in ("json", "txt", "yml", "yaml", "toml", "ini")),
         "cookies.*", "*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*", "*.db", "*.db-*")


def plain(path):
    """The names of a path as somebody reads them, in small letters: wide letters, invisible signs and spaces around a name hide nothing."""
    return [unicodedata.normalize("NFKC", "".join(c for c in unicodedata.normalize("NFKC", part) if unicodedata.category(c) != "Cf")).strip().lower()
            for part in PurePosixPath(path).parts]


# What of these is a sign-in or a key. The owner may hand single ones over, see sign_ins(). Databases are not among them.
KEY_FOLDERS = frozenset(("credentials", "secrets"))
KEY_FILES = tuple(p for p in FILES if "sqlite" not in p and "*.db" not in p)
KEY_NAME = re.compile("|".join(map(translate, KEY_FILES)))
SAMPLES = (".env.example", ".env.sample", ".env.template", "example.env", "sample.env", "template.env")  # They show which settings exist, without a value.
PASS = frozenset(("node_modules", ".venv", "venv", "__pycache__"))
# The folders of that list that a project's entry may open, when the owner said so. Never those that hold sign-ins.
OWN = frozenset(("private", ".work"))


def fits(pattern, parts, *, prefix=False):
    """Match a whole path, or an ancestor when looking for a sign-in choice."""
    if prefix and not parts:
        return True
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(fits(pattern[1:], parts[i:], prefix=prefix) for i in range(len(parts)+1))
    return bool(parts) and fnmatchcase(parts[0], pattern[0]) and fits(pattern[1:], parts[1:], prefix=prefix)


def below(patterns, parts):
    """A match on a parent closes its children too."""
    return any(fits(pattern, parts[:i]) for pattern in patterns for i in range(1, len(parts)+1))


REASON = frozenset(("group", "who", "since", "why", "zh"))


def names_of(rows, reasons):
    """The plain names of one list. What an entry says about them goes into `reasons`. Anything misspelt closes the project."""
    if not isinstance(rows, list):
        return rows
    plain_rows = []
    for row in rows:
        facts = row if isinstance(row, dict) else {"paths": [row]}
        if set(facts)-REASON-{"paths"} or not isinstance(facts["paths"], list) or not all(isinstance(facts.get(k, ""), str) for k in REASON):
            raise ValueError("a lock is misspelt")
        reasons.append(facts)
        plain_rows += facts["paths"]
    return plain_rows


class Closed:
    reasons = {}  # The labels and history of each group in Locks.

    def __init__(self, full=None, sealed=(), hidden=(), open_=(), keys=(), repos=()):
        self.full = full or {}
        self.repos = tuple(repos)
        self.files = (*FILES, *hidden, *self.full.get("names", ()))
        self.folders = FOLDERS-set(open_)
        self.sealed = [plain(p) for p in sealed]
        self.closed = [plain(p) for p in self.full.get("closed", ()) if not p.startswith("/")]
        self.keys = [plain(p) for p in keys]

    def named(self, name):
        return any(fnmatchcase(word, pattern.lower()) for word in {name.lower(), *plain(name)} for pattern in self.files)

    def shut(self, path):
        """Shared by Files, Git, storage, uploads and disk moves."""
        small = plain(path)
        return (any(part in self.folders for part in small) or self.named(PurePosixPath(path).name) or
                below((*self.sealed, *self.closed, *self.keys), small))

    def key(self, path, *, choosing=False):
        """Only a sign-in file that the owner can choose for this duty."""
        path = PurePosixPath(path)
        small = plain(path)
        if (path.is_absolute() or not small or ".." in small or any(part in self.folders-KEY_FOLDERS for part in small)
                or below(self.sealed, small)):
            return False
        if any(fits(pattern, small) for pattern in self.keys):
            return True
        if below(self.closed, small):
            return False
        if any(part in KEY_FOLDERS for part in small[:-1]):
            return True
        name = path.name.lower()
        return not (choosing and name in SAMPLES) and bool(KEY_NAME.match(name) or KEY_NAME.match(small[-1]))

    def sign_ins(self, folder, most=40):
        """The names of these files, for the owner to choose from. None of them is opened here."""
        def search(path):
            parts = plain(path)
            if parts[-1] in self.folders-KEY_FOLDERS or below(self.sealed, parts):
                return False
            return not below(self.closed, parts) or any(fits(key, parts, prefix=True) for key in self.keys)

        found, seen = [], 0
        for root, dirs, files in os.walk(folder):
            at = Path(root).relative_to(folder)
            dirs[:] = sorted(d for d in dirs if d not in PASS and search(at/d) and not Path(root, d).is_symlink())
            for name in sorted(files):
                seen += 1
                if len(found) >= most or seen > 50000:
                    return found
                if not self.key(at/name, choosing=True):
                    continue
                try:
                    facts = Path(root, name).lstat()
                except OSError:
                    continue
                if stat.S_ISREG(facts.st_mode) and facts.st_size <= 10**6 and name.isprintable():
                    found.append(str(at/name))
        return found


def catalog():
    try:
        data = json.loads(LISTS.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def closed(seat):
    """Only a validated Hub registration can provide a default for a missing entry."""
    entries = catalog()
    if entries is None:
        return None
    if seat not in entries:
        from .targets import BUILT_IN, TARGETS, private
        project = TARGETS.get(seat)
        if not project or seat in BUILT_IN or project.kind != "controller" or private(project.folder.name):
            return None
        # Older registrations used two different labels. Both already grant the whole role.
        return Closed(full={"list": True}) if project.codex_scope in ("full", "project", "copy") else None
    entry = entries[seat]
    if not isinstance(entry, dict) or set(entry) - {"full", "sealed", "hidden", "open", "keys", "repos"}:
        return None
    reasons = {}
    try:
        entry = {**entry, **{key: names_of(entry[key], reasons.setdefault(key, [])) for key in ("sealed", "hidden", "keys") if key in entry}}
        if isinstance(entry.get("full"), dict):
            full = entry["full"] = {**entry["full"]}
            full.update({key: names_of(full[key], reasons.setdefault("full/"+key, [])) for key in ("closed", "names") if key in full})
            if "own" in full:
                names_of([{**full["own"], "paths": []}], reasons.setdefault("own", []))
                del full["own"]
    except (ValueError, KeyError, TypeError):
        return None
    full = entry.get("full")
    if not isinstance(full, dict) or set(full) - {"write", "read", "closed", "names", "note", "list"}:
        return None
    if not isinstance(full.get("note", ""), str) or type(full.get("list", False)) is not bool:
        return None
    sealed, hidden, open_, keys = (entry.get(k, []) for k in ("sealed", "hidden", "open", "keys"))
    write, read, shut, names = (full.get(k, []) for k in ("write", "read", "closed", "names"))
    repos = entry.get("repos", [])
    for rows in (sealed, hidden, open_, keys, repos, write, read, shut, names):
        if not isinstance(rows, list) or not all(isinstance(p, str) and p.strip() and p.isprintable() and
                                                not set(p.removeprefix("/").split("/")) & {"", ".", ".."} for p in rows):
            return None
    if any(p.startswith("/") or set(p) & set("*?[") for p in repos):
        return None
    if not OWN.issuperset(open_) or any("/" in p for p in hidden+names):
        return None
    for pattern in sealed+keys:
        parts = pattern.split("/")
        if not parts[0] or set(parts[0]) & set("*?[") or any("**" in part and part != "**" for part in parts):
            return None
    if not all(p.startswith("/") for p in write+read):
        return None
    if any(p.startswith("/") and not any(PurePosixPath(w) in PurePosixPath(p).parents for w in write) for p in shut):
        return None
    rule = Closed(full, sealed, hidden, open_, keys, repos)
    rule.reasons = reasons
    return rule
