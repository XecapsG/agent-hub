"""Where bin/hub.cmd goes on. From the folder of the Hub it starts the demo or a command, as bin/hub does by itself on Linux."""
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent.parent
LATER = """On Windows only the demo runs so far: bin\\hub.cmd demo
To use the Hub for your own projects, run it in WSL 2. README.md says how, under "On Windows"."""


def main():
    word = "".join(sys.argv[1:2]).lower()
    if word == "setup":
        raise SystemExit(LATER)
    if word == "demo":
        del sys.argv[1]
        sys.dont_write_bytecode = True
    os.chdir(ROOT)
    sys.path[0] = str(ROOT)
    runpy.run_module("demo" if word == "demo" else "hub", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
