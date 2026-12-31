"""`bin/hub demo`. The order matters: everything that could lead out of the folder is closed before the Hub is loaded.
Only hub/machine.py comes earlier, which knows where a home folder is named and does nothing by itself."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile
import time

from hub import machine
from hub.command import Parser
from . import clock, guard, words


def arguments(argv):
    parser = Parser(prog="hub demo", description="The whole Hub with invented projects, chats and numbers, on this computer only.")
    parser.add_argument("--port", type=int, default=8190, help="Of 127.0.0.1. Default: 8190. 0 takes a free one")
    parser.add_argument("--address", default="", metavar="NAME:PORT", help="Also answer the owners in config/hub.json at this private "
                        "address, when Tailscale Serve hands it on. The page can then begin the story again, for a service that restarts it")
    parser.add_argument("--seed", type=int, default=7, help="The same number gives the same story and the same numbers")
    parser.add_argument("--at", metavar="'YYYY-MM-DD HH:MM'", help="When the story begins. Default: the last Tuesday at 10:24")
    parser.add_argument("--freeze", action="store_true", help="The clock on the page stands still. Answers still arrive")
    parser.add_argument("--speed", type=float, default=1, help="2: answers and events come twice as fast")
    parser.add_argument("--lang", choices=("zh", "en"), default="en", help="Language of the story and of the page. zh: Chinese")
    parser.add_argument("--export", metavar="FOLDER", help="Write both languages as static files in a new or empty folder. No server starts")
    parser.add_argument("--figures", action="store_true", help="With --export: take the characters of this server along. Never for a public place, see "
                        "LICENSE-PICTURES.md")
    args = parser.parse_args(argv)
    if args.figures and not args.export:
        parser.error("--figures belongs to --export")
    if not 0 <= args.port <= 65535 or not .1 <= args.speed <= 100:
        parser.error("--port 0 to 65535, --speed 0.1 to 100")
    try:
        args.at = time.mktime(time.strptime(args.at, "%Y-%m-%d %H:%M")) if args.at else clock.morning()
    except ValueError:
        parser.error("--at looks like '2026-12-22 10:24'")
    if args.address and not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(:[0-9]{1,5})?", args.address):
        parser.error("--address looks like box.example.ts.net:8445")
    # The only thing of this installation that the demo knows, and only then: who may open it.
    settings = Path(__file__).resolve().parent.parent/"config/hub.json"
    args.owners = []
    if args.address:
        try:
            args.owners = json.loads(settings.read_text())["owners"]
        except (OSError, ValueError, KeyError, TypeError):
            parser.error("--address needs config/hub.json with the owners who may open it")
        if (not isinstance(args.owners, list) or not args.owners or
                not all(isinstance(name, str) and name.strip() for name in args.owners)):
            parser.error("--address needs a nonempty list of owners in config/hub.json")
    return args


def main(argv=None):
    args = arguments(argv)
    if args.export:
        from . import export
        return export.main(Path(args.export).resolve(), args.figures)
    # In memory when that is possible, because a story begins with several hundred small writes.
    memory = Path("/dev/shm")
    place = str(memory) if "TMPDIR" not in os.environ and os.access(memory, os.W_OK) else None
    folder = Path(tempfile.mkdtemp(prefix="hub-demo-", dir=place)).resolve()
    try:
        home = folder/"home"
        home.mkdir()
        # A home folder of its own. The Hub finds its settings, seats, sockets and accounts from there.
        for key in [k for k in os.environ if k not in ("PATH", "LANG", "LC_ALL", "TZ", *machine.NEEDED)]:
            del os.environ[key]
        os.environ.update(machine.nest(home, folder))
        tempfile.tempdir = str(folder)
        os.chdir(folder)
        closed = guard.Guard(folder).close()
        clock.install(args.at, args.freeze)
        from hub import config
        config.FOLDER = words.use(args.lang)
        from hub import providers
        # The demo does not look which programs this computer has.
        providers.find = lambda row, home=None: None
        return play(args, home, closed)
    finally:
        remove(folder)


def remove(folder):
    """An answer that is still on its way can write a last file, so look again until nothing is left."""
    for _ in range(50):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        # Windows keeps a folder as long as a program stands in it.
        os.chdir(guard.ROOT)
        time.sleep(.05)
    print("Demo cleanup failed. Files remain. Check the temporary folder named "+folder.name+".", file=sys.stderr)


def begin(args, home):
    """The story at its first moment. Nothing moves yet."""
    from . import outside
    outside.first()
    from hub.store import Store
    from hub.targets import TARGETS
    from . import content, stage
    store = Store(home.parent/"hub.sqlite3")
    TARGETS.attach(store, home)
    outside.replace(store)
    story = content.Story(store, home, clock.now(), args.seed)
    story.tell()
    content.sizes(store, clock.now())
    return stage.Stage(story, args.speed)


def play(args, home, closed):
    life = begin(args, home)
    from hub.targets import BRAND
    from . import web
    life.start()
    try:
        server = web.Server(args.port, life, home.parent.name, args.address, args.owners, args.lang)
    except OSError:
        life.close()
        print(f"Port {args.port} is unavailable. Demo not started. Run {machine.HUB} demo --port 0", file=sys.stderr)
        return 1

    def leave(*_):
        raise KeyboardInterrupt
    for sign in machine.ENDINGS:
        signal.signal(sign, leave)
    print(f"The {BRAND} demo is open: http://127.0.0.1:{server.server_port}/\n"
              "Its projects, chats and numbers are invented. It connects to no AI, account or network. Ctrl+C ends it and removes its files.", flush=True)
    try:
        with server:
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        life.close()
        if closed.refused:
            print("Demo access outside its folder was blocked. Check the demo settings.", file=sys.stderr)
    print("The demo has ended.")
    return 0


if __name__ == "__main__":
    machine.started()
    sys.exit(main())
