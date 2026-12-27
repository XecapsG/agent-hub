import argparse
import errno
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid

from . import machine
from .config import NO_WAY, ROOT, english, load_config
from .collaboration import SPACES
from .dashboard import brief, health
from .names import LANGUAGE, WAY, room
from .server import serve
from .store import PRIORITIES, REQUEST_FIELDS, STATUSES, Problem, Store, require
from .targets import AIS, BUILT_IN, EXAMPLE, TARGETS


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse quotes the rejected words, which may be part of a private note.
        if message.startswith(("unrecognized arguments:", "ambiguous option:")):
            message = "Unexpected words or options"
        elif message.startswith("argument "):
            field, _, reason = message.partition(": ")
            choices = reason.startswith("invalid choice:") and reason.rpartition("(choose from ")[2].rstrip(")")
            if choices:
                message = f"{field} must be one of {choices}"
            elif not reason.startswith("expected "):
                message = field + (" needs a whole number" if reason.startswith("invalid int value") else " has an invalid value")
        self.exit(2, f"{self.prog}: {message}. See {self.prog} --help.\n")


def closed(err):
    """Has the reader of our output gone? Windows says EINVAL for that, without the name of a file."""
    return isinstance(err, BrokenPipeError) or machine.WINDOWS and isinstance(err, OSError) and err.errno == errno.EINVAL and err.filename is None


def main(argv=None, root=ROOT):
    # Added projects are known to this call only, not to whoever imported the module.
    with TARGETS.attached(None):
        try:
            try:
                return run(argv, root)
            finally:
                sys.stdout.flush()
        except OSError as err:
            if not closed(err):
                raise
            # Do not flush a broken pipe a second time at interpreter shutdown.
            with open(os.devnull, "w") as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
            print("Output pipe closed. Check the result before trying again.", file=sys.stderr)
            return 1


def run(argv, root):
    parser = Parser(prog="hub")
    subs = parser.add_subparsers(dest="cmd", required=True)
    from . import cloud
    if (not argv or argv[0] in ("cloud", "-h", "--help")) and cloud.ready():
        subs.add_parser("cloud", help="Show cloud copy status")
    subs.add_parser("serve").add_argument("--tcp", metavar="127.0.0.1:8190")
    # bin/hub starts these two itself, because this program cannot be loaded without settings. Here they are only named.
    subs.add_parser("demo", help="Look around first, with invented projects and no account: bin/hub demo")
    subs.add_parser("setup", help="Connect your AIs and set up the page and chats: bin/hub setup")
    login = subs.add_parser("login", help="With `sign_in: device`: a single-use link valid for ten minutes. The browser stays signed in")
    login.add_argument("--list", action="store_true", help="Show the devices that are signed in")
    login.add_argument("--remove", metavar="ID", help="Remove a device, or all of them: --remove all")
    subs.add_parser("health")
    subs.add_parser("storage", help="Disk space and growth").add_argument("--all", action="store_true")
    subs.add_parser("rules")
    from . import contexts
    limits = ", ".join(f"{name} {low//1000}k to {high//1000}k" for name, (low, high) in contexts.LIMITS.items())
    size = subs.add_parser("context", help="Show or set context sizes: context [WORKSPACE role provider [size|default]]",
                           description="Choose manager, worker or reviewer. Context limits in tokens: "+limits+".")
    size.add_argument("choice", nargs="*")
    engine = subs.add_parser("engine", help="Show or set a controller's or agent's model and effort: engine WORKSPACE [model effort]")
    engine.add_argument("space", metavar="WORKSPACE")
    engine.add_argument("choice", nargs="*")
    shift = subs.add_parser("shift", help="Who is on duty in a chat, or change it when the page cannot: shift WORKSPACE [codex|claude]")
    shift.add_argument("space", metavar="WORKSPACE")
    shift.add_argument("holder", nargs="?", choices=("codex", "claude"))

    def limit(size):
        return f"{size} characters" if room(size) == size else f"{room(size)} characters ({size} in Chinese projects)"

    report = subs.add_parser("report", help="Tell the owner about one finished big task or important version")
    # Added projects are known only after the database is open, so each command checks the id itself.
    report.add_argument("space", metavar="WORKSPACE", nargs="?", help="Not needed with --add")
    report.add_argument("--title", help=f"One line, at most {limit(60)}")
    report.add_argument("--summary", help=f"Plain words, at most {limit(600)}")
    report.add_argument("--picture", nargs="+", action="extend", default=[], metavar="FILE",
                        help="At most 8 PNG, JPEG or WebP files, absolute or relative to the project folder")
    report.add_argument("--task", nargs="+", action="extend", default=[], metavar="ID")
    report.add_argument("--link", action="append", default=[], metavar="NAME=ADDRESS[|WHO]",
                        help=f"Up to five times: an https address, a workspace page such as pictures/{EXAMPLE}/head-1, or a file in a public "
                             "folder of the project. WHO is a short word on who can open it. A workspace page may stand without a name")
    report.add_argument("--add", type=int, metavar="ID", help="Add the --link to a report that exists. It does not become unread again")
    dawn = subs.add_parser("morning", help="Your lines for the owner's next morning report. A part given again replaces the older one")
    dawn.add_argument("space", metavar="WORKSPACE", nargs="?")
    for part, about in (("done", "Finished and checked, with the evidence"), ("tried", "A trial or review and what came out"),
                        ("stuck", "Late or stuck, and why"), ("today", "What comes next"), ("waits", "What waits for the owner besides the open questions")):
        dawn.add_argument("--"+part, action="append", default=[], metavar="SENTENCE", help=about)
    dawn.add_argument("--owe", metavar="RESULT", help="Name a result the owner was promised. It stays in every morning report until it is closed")
    dawn.add_argument("--ask", type=int, metavar="ID", help="With --owe: the question in which the owner agreed")
    dawn.add_argument("--paid", type=int, metavar="ID", help="The owner has this result now")
    dawn.add_argument("--show", action="store_true", help="What the next one would say now")
    align = subs.add_parser("align", help="Correct which owner message led to which tasks. Without options: list recent messages")
    align.add_argument("space", metavar="WORKSPACE")
    align.add_argument("--message", type=int, metavar="ID", help="Message number, or 0 when no owner message led to the tasks")
    align.add_argument("--task", nargs="+", action="extend", default=[], metavar="ID")
    align.add_argument("--understood", metavar="SENTENCE", help=f"What you understood, in one sentence of at most {room(200)} characters")
    todo = subs.add_parser("todo", help="The host controller's own list of what the owner asked for").add_subparsers(dest="verb", required=True)
    add = todo.add_parser("add", help="One or more tasks from one message")
    add.add_argument("titles", nargs="+", metavar="TITLE", help=f"One short line in plain {LANGUAGE}, at most {room(60)} characters")
    for verb, about in (("start", "Someone works on it"), ("wait", "It waits for the owner"), ("done", "Finished"),
                        ("drop", "It will not be done"), ("note", "Add to it without moving it")):
        todo.add_parser(verb, help=about).add_argument("ids", nargs="+", metavar="ID")
    for verb in ("add", "start", "wait", "done", "drop", "note"):
        todo.choices[verb].add_argument("--all", action="store_true", help="Include task titles in the receipt")
        todo.choices[verb].add_argument("--from", type=int, dest="source", metavar="MESSAGE",
                                        help="Number of the owner's message. 0 for a task that no message asked for" if verb == "add" else
                                        "Log a positive owner message number with this change")
        todo.choices[verb].add_argument("--who", metavar="NAME", help="Who does it. By default the controller" if verb == "add" else
                                        "Who does it. Omit to keep the current worker")
        todo.choices[verb].add_argument("--note", metavar="TEXT", help=f"At most {room(500)} characters")
    todo.add_parser("nothing", help="These messages need no task").add_argument("messages", nargs="+", metavar="MESSAGE", help="12, or 3-12")
    named = todo.add_parser("name", help=f"Give a helper of yours the name in {LANGUAGE} that the owner sees. Tasks with this --who are its tasks")
    named.add_argument("agent", metavar="AGENT", help="Its id, or the first characters of it")
    named.add_argument("name", metavar="NAME")
    todo.add_parser("read", help="Show the owner's words again").add_argument("messages", nargs="+", metavar="MESSAGE")
    todo.add_parser("list", help="Messages not sorted yet, and every open task").add_argument("--all", action="store_true", help="Include closed tasks and both helper labels")
    ask = subs.add_parser("ask", help="Ask the owner something, open or with options, and keep your questions up to date")
    ask.add_argument("space", metavar="CHAT", help="Your own id: "+", ".join(BUILT_IN)+" or an added project")
    ask.add_argument("--question", metavar="TEXT", help=f"One line in plain words, at most {limit(120)}")
    ask.add_argument("--option", action="append", default=[], metavar="TEXT", help="Two to five short answers, or none for a free answer")
    ask.add_argument("--recommend", type=int, metavar="N", help="Number of the option you recommend, from 1")
    ask.add_argument("--why", default="", help=f"Why it matters, at most {limit(300)}")
    ask.add_argument("--complete", action="store_true", help="Confirm this card alone is clear after a wording warning")
    ask.add_argument("--on", dest="machine", default="", metavar="COMPUTER", help="Where to type the commands")
    ask.add_argument("--run", action="append", default=[], metavar="COMMAND",
                     help="A command that the owner has to type in a terminal, one line. The card shows it with a copy button. Up to five times")
    ask.add_argument("--waiting", default="", metavar="TEXT", help="What stands still until the answer. Leave it out when nothing does")
    ask.add_argument("--costs", default="", metavar="TEXT", help="Money this would spend, such as 'about 10 USD'")
    ask.add_argument("--public", action="store_true", help="This would put something on the open internet")
    ask.add_argument("--meanwhile", default="", help=f"What goes on without an answer, at most {limit(200)}")
    ask.add_argument("--until", default="", metavar="'YYYY-MM-DD HH:MM'", help="Server time. Passing it is never a yes")
    ask.add_argument("--task", nargs="+", action="extend", default=[], metavar="ID")
    ask.add_argument("--picture", nargs="+", action="extend", default=[], metavar="FILE")
    ask.add_argument("--list", action="store_true", help="Show your open questions and the latest answers")
    ask.add_argument("--all", action="store_true", help="With --list, include empty fields and false flags")
    ask.add_argument("--withdraw", type=int, metavar="ID")
    ask.add_argument("--explain", nargs=2, metavar=("ID", "TEXT"), help=f"Add an explanation to an open question, at most {room(300)*2} characters")
    ask.add_argument("--answered", nargs=2, metavar=("ID", "WORDS"), help="The owner answered in the chat: close it with their words")
    session = subs.add_parser("session", help="A session that a project runs itself and shows below its controller: docs/session-bridge.md")
    session = session.add_subparsers(dest="verb", required=True)
    ready = session.add_parser("ready", help="Name the handover file for a new session")
    ready.add_argument("target")
    ready.add_argument("file")
    verbs = {verb: session.add_parser(verb, help=about) for verb, about in (
        ("open", "Show it, or change its title and words"), ("next", "Wait for the owner's next message and print it as JSON. Exit code 3: none came"),
        ("say", "Show an answer or a progress note"), ("state", "After ten minutes of silence idle and busy become unknown. Offline stays offline"),
        ("close", "Take it out of the list. Its messages are kept"))}
    verbs["open"].add_argument("parent", metavar="WORKSPACE")
    for verb in verbs.values():
        verb.add_argument("id", metavar="ID")
    verbs["open"].add_argument("--title", required=True, help="At most 16 characters")
    verbs["open"].add_argument("--ai", required=True, choices=tuple(AIS), help="Whose face it wears")
    verbs["open"].add_argument("--about", default="", metavar="TEXT", help="What the owner can talk about here, at most 120 characters")
    verbs["next"].add_argument("--wait", type=int, default=0, metavar="SECONDS", help="At most 3600")
    verbs["say"].add_argument("--file", required=True, metavar="TEXT.md",
                              help="Markdown, at most 20000 characters, absolute or relative to the project folder. - reads standard input")
    verbs["say"].add_argument("--picture", nargs="+", action="extend", default=[], metavar="FILE", help="As in a report")
    verbs["say"].add_argument("--to", type=int, metavar="MESSAGE", help="The message it answers. Only then `next` goes on to the next one")
    verbs["say"].add_argument("--key", default="", metavar="TEXT", help="One line of at most 100 characters. The same key with the same text is stored once")
    verbs["say"].add_argument("--note", action="store_true", help="Work goes on. The answer follows")
    verbs["state"].add_argument("state", choices=("idle", "busy", "offline"))
    subs.add_parser("wallpapers", help="The wallpapers that the owner deleted from the gallery")
    usage_command = subs.add_parser("usage")
    usage_command.add_argument("--all", action="store_true", help="Include history, estimates and all counters beyond limits and 24-hour project totals")
    usage_command.add_argument("--refresh",action="store_true")
    usage_command.add_argument("--use-by", nargs=2, metavar=("AI", "TIME"), help="Quota target, e.g. codex 2027-03-14T16:00+08:00")
    usage_command.add_argument("--reserve", type=int, help="Percent to keep with --use-by (default 10)")
    usage_command.add_argument("--share", nargs=3, metavar=("ACCOUNT", "PROJECT", "POINTS"),
                               help="Set this week's share (0 to 100 points, or clear)")
    usage_command.add_argument("--grok",nargs=2,metavar=("USED","RESET"),help="What /usage shows inside grok-xai: percent used, and the reset as 2026-12-23T20:04Z")
    usage_command.add_argument("--read-at",metavar="TIME",help="When --grok was read, as 2026-12-22T06:50Z. Default: now")
    plugin = subs.add_parser("plugin", help="List what can be switched on, or switch it: plugin {language,group} on|off. Open pages show it once they are loaded again")
    plugin.add_argument("id", nargs="?", choices=("language", "group"))
    plugin.add_argument("state", nargs="?", choices=("on", "off"))
    note = subs.add_parser("brief", help="Read or renew a workspace's brief. Without a workspace: what is new on the host")
    note.add_argument("space", metavar="WORKSPACE", nargs="?")
    note.add_argument("--since-cursor", default="default", metavar="NAME", help="Without a workspace: whose reading position to use")
    note.add_argument("--goal", metavar="TEXT", help="What the workspace is working towards, one or two sentences")
    for name, text in (("state", "What is reached, what runs and who does it. The first line sums it up"),
                       ("next", "The next steps in order, three to seven"),
                       ("decided", "A decision or limit of the owner in force: '2026-12-21 text'"),
                       ("holds", "What must not be touched, known faults, what is unverified"),
                       ("onward", "For a successor: branch, folder, service, command or document. Never a password")):
        note.add_argument("--"+{"holds": "hold", "onward": "continue"}.get(name, name), dest=name, action="append", metavar="LINE",
                          help=text+". Repeat for more lines, '' clears the section")
    note.add_argument("--versions", action="store_true", help="List the kept versions")
    plans = subs.add_parser("plan").add_subparsers(dest="verb", required=True)
    add = plans.add_parser("add")
    add.add_argument("title")
    add.add_argument("--body", default="")
    add.add_argument("--status", choices=STATUSES, default=STATUSES[0])
    add.add_argument("--priority", choices=PRIORITIES, default=PRIORITIES[0])
    add.add_argument("--project", default="")
    add.add_argument("--target", default="")
    add.add_argument("--tag", action="append", default=[])
    add.add_argument("--key", help="Stable create idempotency key")
    plans.add_parser("list").add_argument("--archived", action="store_true")
    requests = subs.add_parser("request").add_subparsers(dest="verb", required=True)
    add = requests.add_parser("add")
    for field in REQUEST_FIELDS:
        add.add_argument("--"+field.replace("_", "-"), required=True)
    requests.add_parser("list")
    project = subs.add_parser("project", help="Workspaces the owner asked for on the page. The host controller runs open and close")
    project.add_argument("verb", choices=("list", "add", "open", "close"))
    project.add_argument("id", nargs="?", default="", help="For add: the folder name under project_root (defaults to your home folder)")
    project.add_argument("--from", type=int, dest="source", metavar="MESSAGE", help="For add: the owner's message that asks for it")
    project.add_argument("--title")
    project.add_argument("--model", default="claude-opus-5-6")
    project.add_argument("--effort", default="xhigh")
    args = parser.parse_args(argv)
    if args.cmd == "cloud":
        try:
            print(json.dumps(cloud.status()))
        except cloud.Stop:
            parser.error("Cannot read cloud copy status")
        return
    if args.cmd in ("demo", "setup"):
        parser.error("start it as bin/hub "+args.cmd)
    try:
        for name, value in vars(args).items():
            if type(value) is int:
                option = "from" if name == "source" else name
                require(-2**63 <= value < 2**63, f"Number too large for --{option}. Check the number and try again.")
        cfg = load_config(root)
        store = Store(root/"data/hub.sqlite3")
        TARGETS.attach(store, Path(cfg["project_root"]))
        actor = "cli/"+machine.user()
        if args.cmd == "serve":
            if WAY == "device":
                from controller import door
                door.serve(store, cfg, args.tcp)
                return 0
            require(WAY == "tailscale", NO_WAY)
            from controller.gateway import OwnerHandler
            serve(store, cfg, args.tcp, unix_handler=OwnerHandler)
            return 0
        if args.cmd == "login":
            from controller import door
            return door.command(store, cfg, args)
        if args.cmd == "storage":
            import time
            from .storage import report
            print(report(store, time.time(), args.all))
            return 0
        if args.cmd == "usage":
            from . import metering,usage
            require(args.use_by or args.reserve is None, "Give --use-by with --reserve.")
            if args.share:
                key, project, value = args.share
                require(not args.grok and (value == "clear" or value.isascii() and value.isdigit() and len(value)<=3))
                usage.set_share(store, dict(provider=key, project=project, share=None if value=="clear" else int(value)), cli=True)
            if args.refresh:
                metering.collect(store,cfg)
            if args.grok:
                try:
                    used=float(args.grok[0])
                except ValueError:
                    used=None
                at=usage.stamp(args.read_at, require_zone=True) if args.read_at else None
                reset=usage.stamp(args.grok[1], require_zone=True)
                require(reset and (at or not args.read_at), "Include Z or a UTC offset in each time, like 2027-03-14T09:00Z.")
                usage.limit_by_hand(store,{"account":"grok-xai","used":used,"reset":reset},at)
            if args.use_by:
                key, end = args.use_by
                end = usage.stamp(end, require_zone=True)
                require(end, "Give a date and time with Z or a UTC offset.")
                usage.use_by(store, dict(useBy="grok-xai" if key=="grok" else key, deadline=end,
                                         reserve=10 if args.reserve is None else args.reserve))
            result=usage.report(store, short=not args.all)
        elif args.cmd == "context":
            if len(args.choice) == 3:
                result = contexts.size(store, *args.choice)
            elif len(args.choice) == 4:
                result = contexts.save(store, actor, *args.choice[:3], contexts.parse(args.choice[3]))
            else:
                contexts.require(not args.choice, "Usage: hub context ["+"|".join(SPACES)+" manager|worker|reviewer claude|codex [size|default]]"+"".join(
                    f", for an agent {t.id} manager claude" for t in BUILT_IN.values() if t.kind == "agent"))
                result = contexts.listing(store)
        elif args.cmd == "report":
            from . import reports
            if args.add is not None:
                require(not (args.space or args.title or args.summary or args.picture or args.task), "--add goes only with --link.")
                result = reports.add_links(store, cfg, args.add, args.link)
            else:
                require(args.space and args.title and args.summary, "Give the workspace, --title and --summary.")
                result = reports.add(store, cfg, actor, args.space, args.title, args.summary, args.picture, args.task, links=args.link)
                if not args.link:
                    # Beside the JSON, which programs read.
                    print(reports.HINT.format(result["id"]), file=sys.stderr)
        elif args.cmd == "morning":
            from . import morning
            result = morning.run(store, cfg, actor, args)
        elif args.cmd == "ask":
            from . import asks
            asks.require(args.space in TARGETS, "There is no such chat.")
            asks.require(args.withdraw is None or 0 < args.withdraw < 2**63, "The id is a number, see --list.")
            asks.require(not args.all or args.list, "Use --all with --list.")
            noted = args.explain or args.answered
            asks.require((args.question is not None)+args.list+(args.withdraw is not None)+bool(args.explain)+bool(args.answered) == 1,
                         "Give exactly one of --question, --list, --explain, --answered or --withdraw.")
            asks.require(not noted or noted[0].isascii() and noted[0].isdigit() and len(noted[0]) < 16, "The id is a number, see --list.")
            result = (asks.listing(store, args.space) if args.list else
                      asks.explain(store, actor, args.space, int(noted[0]), noted[1]) if args.explain else
                      asks.answered(store, args.space, int(noted[0]), noted[1]) if args.answered else
                      asks.withdraw(store, args.space, args.withdraw) if args.withdraw is not None else
                      asks.add(store, cfg, actor, args.space, args.question, args.option, args.recommend, args.why,
                               args.task, args.picture, args.until, args.meanwhile, args.waiting, args.costs, args.public,
                               args.run, complete=args.complete, machine=args.machine))
            if args.list and not args.all:
                for group in result.values():
                    for row in group:
                        for key in ("until", "overdue", "later", "notes", "choice", "words"):
                            if not row.get(key):
                                row.pop(key, None)
        elif args.cmd == "align":
            from . import alignment
            alignment.require(args.message is not None or not args.task and args.understood is None, "Give the number of a message with --message.")
            result = (alignment.recent(store, cfg, args.space) if args.message is None else
                      alignment.align(store, cfg, actor, args.space, args.message, args.task, args.understood))
        elif args.cmd == "todo":
            from . import todos
            result = todos.run(store, actor, args)
            if args.verb == "list" and not args.all:
                for agent in result["agents"]:
                    if not agent["name"]:
                        del agent["name"]
                    if not agent["title"] or agent["title"] == agent.get("name"):
                        del agent["title"]
            if args.verb in ("add", "start", "wait", "done", "drop", "note") and not args.all:
                for task in result:
                    del task["title"]
        elif args.cmd == "session" and args.verb == "ready":
            from controller import renewal
            result = renewal.ready(store, args.target, args.file)
        elif args.cmd == "session":
            from controller import bridge
            result = bridge.run(store, cfg, actor, args)
            if result is None:
                return bridge.NOTHING
        elif args.cmd == "engine":
            from . import engines
            engines.require(len(args.choice) in (0, 2), f"Usage: hub engine {'|'.join(BUILT_IN)} [model effort]")
            result = engines.save(store, actor, args.space, *args.choice) if args.choice else engines.state(store, args.space)
        elif args.cmd == "shift":
            from . import shifts
            result = shifts.view(store, args.space)
            if args.holder:
                result = shifts.ask(store, actor, args.space, args.holder, result["number"])
        elif args.cmd == "rules":
            from .rules import listing
            result = listing(store)
        elif args.cmd == "plugin":
            from . import plugins
            require(bool(args.id) == bool(args.state), "Give the plugin and on or off: hub plugin language on")
            if args.id:
                plugins.save(store, actor, {"id": args.id, "parts": dict.fromkeys(["read"] if args.id == "group" else plugins.VALUES, args.state == "on")}, cli=True)
            result = [{**row, **{key: english(row[key]) for key in ("name", "about")}} for row in plugins.view(store)["plugins"]]
            result.append({"id": "group", "name": "Group", "about": "Read public GitHub issues and pull requests.", "parts": {"read": plugins.group(store)}})
        elif args.cmd == "wallpapers":
            from . import look
            result = {"deleted": look.deleted(store, cfg["owners"])}
        elif args.cmd == "health":
            result = health(store)
        elif args.cmd == "brief":
            from . import briefs
            given = {name: getattr(args, name) for name in briefs.NAMES if getattr(args, name) is not None}
            briefs.require(args.space or not given and not args.versions, f'Name the workspace first, such as hub brief {EXAMPLE} --next "...".')
            briefs.require(not given or not args.versions, "--versions only lists the versions. It cannot write a brief as well.")
            if not given and not args.versions:
                # The same file that a successor gets.
                print(briefs.export(store, cfg, args.space)["text"] if args.space else brief(store, cfg, args.since_cursor))
                return 0
            result = briefs.write(store, actor, args.space, given) if given else briefs.versions(store, args.space)
        elif args.cmd == "plan" and args.verb == "add":
            fields = {k: getattr(args, k) for k in ("title", "body", "status", "priority", "project", "target")}
            require(args.key != "", "Give a non-empty retry key or leave out --key.")
            result = store.save(actor, {**fields, "tags": args.tag}, key=args.key or uuid.uuid4().hex)
        elif args.cmd == "plan":
            result = [p for p in store.plans() if bool(p["archived"]) == args.archived]
        elif args.cmd == "project":
            from controller import workspaces
            if args.verb == "add":
                require(args.source and args.title and args.id, "Give the folder, --title and --from.")
                print(json.dumps(workspaces.add(store, cfg, actor, args.source, args.title, args.id, args.model, args.effort), ensure_ascii=False))
                return 0
            if args.verb != "list":
                if args.verb == "open":
                    workspaces.open_project(store, cfg, args.id)
                else:
                    workspaces.close_project(store, args.id)
                return 0
            result = workspaces.table(store)
        elif args.verb == "add":
            result = {"id": store.request_add(actor, {k: getattr(args, k) for k in REQUEST_FIELDS})}
        else:
            result = store.requests()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        print("The database is busy. Check the result before trying again.", file=sys.stderr)
        return 1
    except (Problem, ValueError, OSError) as exc:
        if closed(exc):
            raise
        # Some sentences are the page's own, which has them in Chinese and translates them itself.
        print(english(str(exc)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    machine.started()
    sys.exit(main())
