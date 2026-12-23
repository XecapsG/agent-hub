"""Which versions of the Hub have run well, for the way back when a new one fails.

A version counts once its service has run for a while from committed files. That says nothing about how the page looks, so
Ask before you leave a version that answers.
"""
from pathlib import Path
import subprocess
import time

PROVEN, KEEP = 900, 20


def committed(root):
    """The commit whose files are loaded, or None when some of them were changed or this is no repository."""
    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=20, check=True).stdout.strip()
    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != Path(root).resolve() or git("status", "--porcelain", "--untracked-files=no"):
            return None
        return git("rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None


class Proof:
    def __init__(self, root):
        # Read now: later the files on disk may be newer than what this process runs.
        self.file, self.commit, self.began = Path(root)/".work/good-versions", committed(root), time.monotonic()

    def step(self):
        """Note this version once, newest last."""
        if not self.commit or time.monotonic()-self.began < PROVEN:
            return
        try:
            rows = self.file.read_text().splitlines()
        except FileNotFoundError:
            rows = []
        rows = [row for row in rows if row.split(" ")[0] != self.commit][-(KEEP-1):]
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_text("\n".join([*rows, f"{self.commit} {time.time():.0f}"])+"\n")
        part.replace(self.file)
        self.commit = None
