"""Every AI provider the Hub knows, one row each. The settings page, `bin/hub setup`, the usage numbers and the seats read this table.

docs/providers.md shows how to add one. Nothing here signs in, reads a key or asks a program: controller/accounts.py asks, and only for
an exit code. This file reads no settings, because setup needs it before there are any.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import re
import shlex

from . import machine

# Where installers put programs. The services of the Hub get the same folders as their PATH.
USUAL = (".local/bin", "/usr/local/bin", "/usr/bin")
USUAL = machine.PROGRAMS or USUAL
# A key in the terminal of `bin/hub setup` would count as signed in there, but the services never see it. Its value is not looked at.
HIDDEN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN")
CLOSED = "A helper, never a controller. On Windows it cannot be given work yet, because nothing there can keep it inside its own box."
CONTROLLER, STAND_IN, HELPER = "controller", "stand-in", "helper"


@dataclass(frozen=True)
class Provider:
    id: str  # In addresses and on the accounts page.
    maker: str  # Its name in the usage numbers, the rules and the names of its figures.
    company: str
    name: str  # Of the program, on the accounts page.
    called: str  # Of the AI, wherever it is short.
    programs: tuple  # Names of the program, the first one that is found counts.
    billing: str
    install: str  # The official page that says how to install it.
    login: str  # The official sign-in, without the name of the program.
    guide: str
    portal: tuple  # Name and address of the provider's own page about the account.
    role: str  # CONTROLLER: controller/desk.py can run a chat with it. STAND_IN: controller/stand_in.py can take over a chat. HELPER: neither.
    does: str  # What it does here and what it cannot do.
    help: str
    places: tuple = ()  # More folders for the program, from the home folder.
    status: tuple = ()  # Arguments that ask for the sign-in: exit code 0 means signed in, 1 signed out. Nobody reads what it prints.
    reading: str = ""  # Under which name hub/metering.py keeps what is left of its quota.
    bar: str = ""  # In the top bar and the usage page, where the account has another name than the AI.


PROVIDERS = (
    Provider("codex", "codex", "OpenAI", "Codex", "Codex", ("codex",), "ChatGPT subscription or API",
             "https://github.com/openai/codex", "login --device-auth",
             "https://learn.chatgpt.com/docs/auth", ("ChatGPT", "https://chatgpt.com/"), STAND_IN if machine.STANDS_IN else HELPER,
             "Cannot be a controller for good. In projects listed in config/stand-in.json it can stand in while Claude is away. Otherwise a "
             "controller gives it work as a helper." if machine.STANDS_IN else
             "A helper, never a controller. On Windows it cannot stand in for one either, because nothing there reliably keeps it from reading the "
             "files that a project keeps closed.",
             "Start the device sign-in in a terminal on the server and confirm it on the official page. All controllers share this background "
             "service, so another sign-in can affect them.",
             status=("login", "status"), reading="codex"),
    Provider("claude", "claude", "Anthropic", "Claude Code", "Claude", ("claude",), "Claude subscription or API",
             "https://code.claude.com/docs/en/setup", "auth login",
             "https://code.claude.com/docs/en/authentication", ("Claude", "https://claude.ai/"), CONTROLLER,
             "Can be a controller, and today it is the only one. It answers in the chat of every workspace and can give work to helpers.",
             "Start the official sign-in in a terminal on the server and open the browser when asked. Being signed in does not depend on whether the "
             "Claude controller of the server is on duty.",
             status=("auth", "status"), reading="claude"),
    Provider("neon", "gemini", "Google", "Antigravity · Gemini Neon", "Gemini", ("agy",), "Google account",
             "https://antigravity.google/docs/getting-started", "login --no-browser",
             "https://antigravity.google/docs/install/?tab=cli", ("Antigravity", "https://antigravity.google/"), HELPER,
             "A helper, never a controller. A controller gives it work, or a project connects a session of it to the page." if machine.STANDS_IN else CLOSED,
             "Get the sign-in link in a terminal on the server. Finish the sign-in only on the official page and in that terminal. Neon is a choice "
             "of model, and the account decides which levels are available.",
             status=("login", "--status"), reading="gemini"),
    Provider("grok", "grok", "xAI", "Grok Build", "Grok", ("grok-xai", "grok"), "Grok account",
             "https://docs.x.ai/build/overview", "login --device-auth",
             "https://docs.grok.com/build/cli/reference", ("Grok", "https://grok.com/"), HELPER,
             "A helper, never a controller. It does not tell other programs whether it is signed in, so this page can only say “Check in the client”.",
             "After the device sign-in, type /usage in grok-xai to check the quota. This page does not read account details.",
             places=(".grok-xai/bin", ".grok/bin"), reading="grok-xai"),
    Provider("deepseek", "deepseek", "DeepSeek", "OpenCode adapter", "DeepSeek", ("opencode",), "API, pay as you go",
             "https://opencode.ai/docs/", "bin/hub setup deepseek",
             "https://api-docs.deepseek.com/", ("DeepSeek platform", "https://platform.deepseek.com/"), HELPER,
             "A helper, never a controller. Every use costs money." if machine.STANDS_IN else CLOSED,
             "Can be connected through OpenCode. Manage API keys on the DeepSeek platform and set them up only in the official client on this server "
             "or in a terminal you trust. Projects with their own access are not checked here.",
             places=(".opencode/bin",)),
)
BY_ID = {row.id: row for row in PROVIDERS}
BY_MAKER = {row.maker: row for row in PROVIDERS}


def folders(row, home=None):
    return [(home or Path.home())/place for place in (*USUAL, *row.places)]


def windows_drive(path):
    """On WSL a Windows npm shim can also be linked into a Linux bin folder."""
    try:
        return bool(re.match(r"/+mnt/[a-z](/|$)", str(path.resolve()), re.I))
    except (OSError, RuntimeError):
        return True


def find(row, home=None):
    """The program of a provider, or None. A name counts more than a folder. A PATH with more folders is asked last."""
    wsl = "microsoft" in platform.release().lower()
    for name in row.programs:
        for folder in folders(row, home):
            path = folder/(name+machine.EXE)
            if path.is_file() and os.access(path, os.X_OK) and not (wsl and windows_drive(path)):
                return path
        if home is None:
            extra = os.environ.get("PATH")
            if wsl and extra:
                extra = os.pathsep.join(entry for entry in extra.split(os.pathsep) if not windows_drive(Path(entry)/name))
            if other := machine.which(name, path=extra):
                return Path(other)
    return None


def place(ident, home=None):
    """Where the program is, or where its installer would put it."""
    row = BY_ID[ident]
    return find(row, home) or (home or Path.home())/(row.places or USUAL)[0]/(row.programs[0]+machine.EXE)


def typed(row, path):
    """How somebody types the program: by its name where a shell finds it."""
    if path is None or path.parent in folders(row)[:len(USUAL)] and (machine.SYSTEMD or machine.which(path.stem) == str(path)):
        return path.stem if path else row.programs[-1]
    if machine.WINDOWS:
        return machine.typed(path)
    home = Path.home()
    return "~/"+shlex.quote(str(path.relative_to(home))) if path.is_relative_to(home) else shlex.quote(str(path))


def page(hidden=()):
    """What the scripts of the page need: names only, and whose quota the owner does not want to see."""
    return [{"id": row.id, "maker": row.maker, "name": row.called, "bar": row.bar or row.called, **({"quiet": True} if row.maker in hidden else {})} for row in PROVIDERS]
