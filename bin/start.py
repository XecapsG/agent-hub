"""Where bin/hub.cmd goes on. From the folder of the Hub it starts the demo or a command, as bin/hub does by itself on Linux."""
import base64
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent.parent
# These cannot go through `python -m hub`, which needs the settings before it can be loaded.
MODULES = {"demo": "demo", "setup": "controller.setup", **dict.fromkeys(("start", "stop", "remove"), "controller.services")}


def main():
    if sys.argv[1:] == ["--words"]:
        # From bin/hub in Git Bash or bin/hub.ps1: each word ends with a zero.
        sys.argv[1:] = base64.b64decode(os.environ.pop("HUB_WORDS", "")).decode().split("\0")[:-1]
    else:
        os.environ["HUB_FROM"] = os.getcwd()  # As bin/hub does: the folder of the caller names the project, see hub/caller.py.
    word = "".join(sys.argv[1:2]).lower()
    module = MODULES.get(word, "hub")
    if module in ("demo", "controller.setup"):
        del sys.argv[1]
    if word in MODULES:
        sys.dont_write_bytecode = True
    os.chdir(ROOT)
    sys.path[0] = str(ROOT)
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
