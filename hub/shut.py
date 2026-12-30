"""What the pages Files and Git never name or show, though it lies in a project: by name, by config/stand-in.json, and by content.

hub/closed.py says what another AI may not read. This adds what does not belong on a page either.
"""
from fnmatch import translate
import html
import json
from pathlib import Path, PurePosixPath
import re

from . import closed, system, targets

# A name at any depth, in small letters: of a file or of a folder on the way to it.
NAMES = """*.git *.jsonl *.db3 *.sqlite* *.duckdb *.kdb *.keystore *.jks *.ovpn *.age *.p8 *.asc *.gpg .htpasswd transcripts transcript.*
    keys.json storagestate.json *.tfstate* *.tfvars* .my.cnf rclone.conf wg*.conf .dockercfg .mcp.json .*_history *.har *.eml *.mbox chat.json conversations.json *.log
    users.sql *dump*.sql *backup*.sql *.bak.sql *.sql.* *.dump storage_state.json oauth.json session.json .s3cfg .boto my.cnf passwd settings.local.json""".split()
# These are words of programmers as well, so a file with source code keeps its name. cover() still looks at what it says.
WORDS = "*.env* env.* *api_key* *api-key* *apikey* *firebase-adminsdk* *recovery-codes* *recovery_codes* *service-account* *service_account* *oauth*creds* *vault-pass* kubeconfig* *.db.*".split()
SOURCE = (".c", ".cc", ".cjs", ".cpp", ".css", ".go", ".h", ".hpp", ".html", ".java", ".js", ".jsx", ".mjs", ".py", ".rs", ".svelte", ".ts", ".tsx", ".vue")
any_of = lambda patterns: re.compile("|".join(map(translate, patterns)))
NAMED, WORDED = any_of(NAMES), any_of(WORDS)

KEY = re.compile("-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY")
# How the keys of well-known services begin. Before it stands no letter, or the last sign of a written-out line break, tab or %3D.
START = (r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{2}))(?:[sr]k-|[sr]k_(?:live|test)_|gsk_|gh[opusr]_|github_pat_|gl(?:pat|rt)-|AIza|AKIA|ASIA|xox[a-z]-|xapp-|xai-|"
         r"eyJ|hf_|npm_|pypi-|dckr_pat_|ntn_|tskey-|GOCSPX-|SG\.|whsec_|ya29\.|hooks\.slack\.com/services/)")
MARK = "\u2022\u2022\u2022"
# A digit is asked for, because names in programs begin like that as well. An address with a port is no password.
TOKEN = re.compile(rf"""{START}(?=[\w.~+/=-]{{0,200}}[0-9])(?:(?<=services/)[\w/]{{20,}}|[\w.~+=-]{{20,}})|(?<![A-Za-z0-9])A[KS]IA[A-Z0-9]{{16}}
    |(?i:(?<=\bbearer\s))\s*(?:[\w.~+/=-]{{20,}}|(?=[a-z.~+/=-]*[0-9])[\w.~+/=-]{{8,}})
    |(?i:(?<=\bbasic\s))\s*(?=[A-Za-z+/=]*[0-9=])[A-Za-z0-9+/=]{{12,}}
    |(?<=://)[^\s/:@"'<>]{{0,200}}:(?![0-9]{{1,5}}[/?\#])[^\s"'<>]{{1,200}}(?=@)""", re.X | re.A)
# The same at the place where a long text was cut.
TORN = re.compile(rf"(?:{START}[\w.~+/=-]{{0,19}}|(?i:(?<=\bbearer\s))\S{{1,19}}|(?<=://)[^\s/:@\"'<>]{{0,200}}:[^\s/@\"'<>]{{0,200}})\Z", re.A)

# What stands after a key that always holds a login, whatever it looks like. ${NAME} only says where the value comes from.
LOGIN = re.compile(r"""(\b(?:npmAuthToken|npmAuthIdent)\b["']?\s*[:=]\s*["']?|(?<![A-Za-z0-9])_authToken\s*=\s*["']?|\b(?:access_?token|refresh_?token)\\?["']?\s*[:=]\s*(?:\\?["']|(?=[\w+/=.~-]{0,200}[0-9])(?=[\w+/=.~-]{12})))
    (?!\$|["'\\\s]|"""+MARK+r""")[^\s"'\\,;(){}<>\[\]]+""", re.X | re.I | re.A)


def cover(text, cut=False):
    """The text with a mark in the place of everything that looks like a key or a password in an address, and how many there were."""
    if "&" not in text:
        return _cover(text, cut)
    # A reference can change the length of a field. Hide the whole affected
    # line and leave harmless HTML exactly as the author wrote it.
    lines = text.split("\n")
    hidden = 0
    for i, line in enumerate(lines):
        if "&" not in line:
            continue
        try:
            plain = html.unescape(line)
        except ValueError:
            plain = None
        if plain is None or (plain != line and (KEY.search(plain) or _cover(plain, cut and i == len(lines)-1)[1])):
            lines[i] = MARK
            hidden += 1
    text, found = _cover("\n".join(lines), cut)
    return text, found + hidden


def _cover(text, cut):
    text, found = TOKEN.subn(MARK, text)
    text, more = LOGIN.subn(lambda m: m[1]+MARK, text)
    found += more
    if cut:
        text, more = TORN.subn(MARK, text)
        found += more
    return text, found


class Shut:
    """The rules of one project."""
    def __init__(self, root, entries):
        self.root, self.entries, self.inner = Path(root), entries, {}

    def git(self, folder):
        """The inside of a repository, whatever it is called."""
        if folder not in self.inner:
            at = self.root/folder
            try:
                self.inner[folder] = (at/"HEAD").exists() and (at/"objects").is_dir() and (at/"refs").is_dir()
            except OSError:  # A name that is too long, a folder that nobody may read.
                self.inner[folder] = True
        return self.inner[folder]

    def hides(self, path):
        return self.hides_name(path, parents=False) or any(map(self.git, PurePosixPath(path).parents))

    def hides_name(self, path, *, parents=True):
        """Name rules alone, for saved paths that must never cause a disk lookup."""
        path, small = PurePosixPath(path), closed.plain(path)
        last = len(small)-1
        return (any(system.sensitive(part) for part in (*path.parts, *small)) or any(NAMED.match(part) for part in small) or
                any(WORDED.match(part) and not (i == last and part.endswith(SOURCE)) for i, part in enumerate(small)) or
                any(pair in ((".config", "gh"), (".config", "hub"), (".config", "op")) for pair in zip(small, small[1:])) or
                any(rule.shut(path) for rule in self.entries) or bool(TOKEN.search(str(path))) or
                (parents and any(rule.named(part) for rule in self.entries for part in small[:-1])))


def shut(root):
    """The rules of the project in this folder, or None when config/stand-in.json or its entry there cannot be read: then nothing is shown."""
    try:
        entries = json.loads(closed.LISTS.read_text())
        if not isinstance(entries, dict):
            return None
        named = [ident for ident in targets.whose(Path(root).name) if ident in entries]
    except FileNotFoundError:
        named = []
    except (OSError, ValueError, RecursionError):
        return None
    found = [closed.closed(ident) for ident in named]
    return None if None in found else Shut(root, [closed.Closed(), *found])
