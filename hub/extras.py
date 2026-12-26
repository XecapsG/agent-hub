"""What one workspace needs beyond its board. An ordinary one needs nothing: that is the class Project as it stands.

A row of the table with a `code` (hub/targets.py) gets the class PROJECT of private/<code>.py instead. The folder private/
belongs to one installation and is missing from a public copy, which then has ordinary workspaces only. No other file of the
Hub names a project or looks into private/ by itself.
"""
from functools import cache
from importlib import import_module

from .names import SLUG
from .store import Problem
from .targets import BUILT_IN, CODED, ROWS


class Project:
    language = ""  # A project that works in its own language also belongs in as_is.
    board, manager = SLUG+"/board.json", ""  # The task board in the folder of the project, and the card its controller reports on.
    # How a project shows that a worker runs while its board is silent. window: a tmux session whose windows are named exactly like
    # the workers. services: user services as (prefix, pattern of the ticket, what the ticket adds). Both end with the worker.
    window, services = "", ()
    # Programs of the project that start an AI and stay above it, with its name and its ticket side by side in their line:
    # `starter.py run folder codex:name TICKET`.
    starters = ()
    jobs = ()  # Runs of Gemini and DeepSeek that are services, in the form of JOBS in hub/work.py.
    folders = frozenset(("docs", "hub", "tests", "controller", "tools"))  # Where the files of a submission may lie.
    tools = ()  # Pages of its own, read with read().
    page = {}  # What hub/static/ultra.js has to know about them.

    def __init__(self, target):
        self.id, self.target = target.id, target

    def rules(self, cfg):
        """Published rules for the page of general rules."""
        return {"key": self.id, "name": self.target.title, "rules": [], "url": None}

    def submitted(self, root):
        """Versions handed in for review, and rulings on them. Raises when the records cannot be read."""
        return [], []

    def approvals(self, root, rulings):
        """The rulings that count."""
        return rulings

    def signer(self, row, ruling, team):
        """Who signed a ruling and the name to show, which is empty when that person may not."""
        who = ruling.get("reviewer")
        return who, who if who in team else ""

    def roster(self, root):
        return {role: ["Codex", "Claude", "Gemini"] for role in ("executor", "reviewer")}

    def read(self, cfg, tool):
        """The content of one of its tools."""
        raise Problem(404, "Unknown page of this workspace")

    def original(self, cfg, pin, image, model=False):
        """A picture or model of its archive: the kind and the bytes or open file."""
        raise Problem(404, "There is no such file in the archive")

    def receipts(self, home):
        """Use of paid services by provider, in the form of hub/usage.py save_sample."""
        return {}


@cache
def private(ident):
    return import_module("private."+ROWS[ident]["code"]).PROJECT(BUILT_IN[ident])


def extra(space):
    if space in CODED:
        return private(space)
    return ORDINARY


def coded():
    """The projects with code of their own, by workspace."""
    return {ident: private(ident) for ident in CODED}


ORDINARY = Project(BUILT_IN["host"])
