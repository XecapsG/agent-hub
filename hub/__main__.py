import argparse
import errno
import json
import os
from pathlib import Path
import sqlite3
import sys

from . import machine
from .command import Parser
from .config import NO_WAY, ROOT, StartupError, english, load_config
# Invalid settings can stop the imports before the command parser runs.
try:
    from .names import LANGUAGE, WAY, room
    from .store import PRIORITIES, REQUEST_FIELDS, STATUSES, Problem, Store, disk_full, require
    from .targets import AIS, BUILT_IN, EXAMPLE, TARGETS
except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
    if __name__ != "__main__":
        raise
    reason = str(exc) if isinstance(exc, ValueError) else ""
    if not reason.startswith("config/hub.json: ") or not reason.isprintable() or len(reason) > 107:
        reason = "Unreadable config/hub.json"
    sys.exit(f"{reason}. Nothing ran. Check setup.")


def serve(*args, **kwargs):
    from .server import serve
    return serve(*args, **kwargs)


def brief(store, cfg, cursor):
    from .dashboard import brief
    return brief(store, cfg, cursor)


def failure(exc, command):
    """Keep command help useful without showing system diagnostics or long lists."""
    if disk_full(exc):
        return "The disk is full. Saving is unconfirmed. Check free space."
    if isinstance(exc, sqlite3.Error):
        if (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return "The database is busy. Changes are unconfirmed. Check the result before trying again."
        return "The database is unavailable. Changes are unconfirmed. Check the database storage."
    if isinstance(exc, OSError):
        return "The Hub could not open a file or connection. Changes are unconfirmed. Check access on the server."
    if isinstance(exc, ValueError) and not isinstance(exc, StartupError):
        return "The Hub could not read the data. Changes are unconfirmed. Check the file format."
    message = english(str(exc))
    if message.startswith(("New helper held", "Codex helper held", "No free ")) and command == "staff":
        return "Helper on hold. No job started. Check the account limits."
    if isinstance(exc, Problem) and message.startswith(("Use ", "Give ", "Write ", "Name ", "Choose ", "Include ", "Ask ", "Update ", "Supply ", "Report ", "Leave ")):
        message = "Request declined. No update confirmed. " + message
    elif command == "staff" and isinstance(exc, Problem):
        return "Job or account unavailable. No change confirmed. Check the job."
    if not message or not message.isprintable() or len(message) >= 140:
        return f"The {command} command stopped. Changes are unconfirmed. Check bin/hub {command} --help."
    return message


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
            print("Output pipe closed. Part of the reply may be missing. Check the result before trying again.", file=sys.stderr)
            return 1


def run(argv, root):
    if argv is None:
        argv = sys.argv[1:]
    if argv is None:
        argv = sys.argv[1:]
    parser = Parser(prog="hub")
    subs = parser.add_subparsers(dest="cmd", required=True)
    if not argv or argv[0] == "cloud" or argv[0].startswith("-"):
        from . import cloud
        if cloud.ready():
            subs.add_parser("cloud", help="Show cloud copy status")
    subs.add_parser("serve").add_argument("--tcp", metavar="127.0.0.1:8190")
    # bin/hub starts these two itself, because this program cannot be loaded without settings. Here they are only named.
    subs.add_parser("demo", help="Look around first, with invented projects and no account: bin/hub demo")
    subs.add_parser("setup", help="Connect your AIs and set up the page and chats: bin/hub setup")
    login = subs.add_parser("login", help="With `sign_in: device`: a single-use link valid for ten minutes. The browser stays signed in")
    login.add_argument("--list", action="store_true", help="Show the devices that are signed in")
    login.add_argument("--remove", metavar="ID", help="Remove a device, or all of them: --remove all")
    from .extras import has_owner_pages, owner_pages
    if has_owner_pages():
        staff = subs.add_parser("staff", help="See a project's helper limits or register a worker before starting it")
        staff.add_argument("--all", action="store_true", help="Show account labels, available models and efforts, and empty daily limits")
        staff.add_argument("fields", nargs="*", metavar="WORD",
                           help="[CHAT] [start|renew|finish|fail ACCOUNT JOB], or [CHAT] why \"...\" to say why places stay free. Use fail only if no work began. "
                                "A JOB that begins with the ID of a task gets the effort that the owner chose for it. Only a running controller may omit CHAT.")
        staff.add_argument("--external", action="store_true", help="With start: reserve six hours for a worker the Hub cannot see")
        staff.add_argument("--effort", help="With start: only a place that allows this reasoning effort. Without it the reply names that of the place")
        staff.add_argument("--model", help="With start: only a place that allows this model")
    subs.add_parser("health")
    from . import locks
    locks.arguments(subs)
    launch = subs.add_parser("startup", help="Last session startup signals and Hub skill versions")
    launch.add_argument("space", nargs="?", metavar="CHAT")
    storage = subs.add_parser("storage", help="Disk space and the five largest changes")
    storage.add_argument("--all", action="store_true", help="Show all projects and their folders")
    subs.add_parser("rules")
    size = subs.add_parser("context", help="Show or set context sizes: context [WORKSPACE role provider [size|default]]")
    if argv and argv[0] == "context":
        from . import contexts
        limits = ", ".join(f"{name} {low//1000}k to {high//1000}k" for name, (low, high) in contexts.LIMITS.items())
        size.description = "Choose manager, worker or reviewer. Context limits in tokens: "+limits+"."
    size.add_argument("choice", nargs="*")
    engine = subs.add_parser("engine", help="Show or set a controller's or agent's model and effort: engine WORKSPACE [model effort]")
    engine.add_argument("--all", action="store_true", help="Also check idle status and list supported effort levels for Codex")
    engine.add_argument("space", metavar="WORKSPACE")
    engine.add_argument("choice", nargs="*")
    shift = subs.add_parser("shift", help="Who is on duty in a chat, or change it when the page cannot: shift WORKSPACE [codex|claude]")
    shift.add_argument("--all", action="store_true", help="Include display name, start time and empty fields")
    shift.add_argument("space", metavar="WORKSPACE")
    shift.add_argument("holder", nargs="?", choices=("codex", "claude"))

    def limit(size):
        return f"{size} characters" if room(size) == size else f"{room(size)} characters ({size} in Chinese projects)"

    report = subs.add_parser("report", help="Tell the owner about one finished big task or important version")
    # Added projects are known only after the database is open, so each command checks the id itself.
    report.add_argument("--all", action="store_true", help="Include the picture count even when zero")
    report.add_argument("space", metavar="WORKSPACE", nargs="?", help="Omit in your own chat or with --add")
    report.add_argument("--title", help=f"State the result in one line, at most {limit(60)}")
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
    message = subs.add_parser("note", help="Send a controller note or list the last day with delivery states")
    message.add_argument("--all", action="store_true", help="Include times in the last day of delivery receipts")
    message.add_argument("target", nargs="?")
    message.add_argument("words", nargs="?", help="Up to 2000 characters, at most 20 notes per sender per hour")
    message.add_argument("--local-zh", nargs=2, metavar=("NOTE","BODY_SHA256"),
                         help="Attach a local Chinese reading of a known unattributed controller note. Sends no message.")
    way = subs.add_parser("pass", help="Hand one message of the owner on to another controller, copied by the Hub with its mark [OWNER]",
                          description="Only the controller on duty in the original chat can pass the owner's words. "
                                      "The owner can choose Take back beside the destination on the original message.")
    way.add_argument("message", type=int, metavar="MESSAGE", help="Its number in your own chat, from todo list")
    way.add_argument("target", metavar="WORKSPACE")
    way.add_argument("--remark", default="", metavar="TEXT", help="Your own words about it, up to 500 characters, shown as yours")
    check = subs.add_parser("owner", help="Check the mark [OWNER]: what the owner said in this message, where, when, and to whom it was passed",
                            description="Check the original message number and delivery status. On the page, follow the mark "
                                        "to the original and choose Take back. Completed work stays.")
    check.add_argument("message", type=int, metavar="MESSAGE")
    chat = subs.add_parser("todo", help="Your chat's owner messages and the tasks that came from them")
    todo = chat.add_subparsers(dest="verb", required=True)
    add = todo.add_parser("add", help="Every request of one message in one call")
    add.add_argument("titles", nargs="+", metavar="ITEM", help=f"One request: 'Title | who | step ; step | time' in plain {LANGUAGE}. All after the title can be left out. "
                     f"The title has at most {room(60)} characters. The ID of a task links it to the message. 'nothing: words' asks for no work. One fault, and nothing is saved")
    for verb, about in (("start", "Someone works on it"), ("wait", "It waits for the owner"), ("park", "Put it aside. --note says why"), ("done", "Finished"),
                        ("drop", "It will not be done"), ("note", "Add to it without moving it")):
        todo.add_parser(verb, help=about).add_argument("ids", nargs="+", metavar="ID")
    for verb in ("add", "start", "wait", "park", "done", "drop", "note"):
        todo.choices[verb].add_argument("--all", action="store_true", help="Include task titles in the receipt")
        todo.choices[verb].add_argument("--from", type=int, dest="source", metavar="MESSAGE",
                                        help="Number of the owner's message. 0 for a task that no message asked for" if verb == "add" else
                                        "Log a positive owner message number with this change")
        todo.choices[verb].add_argument("--who", metavar="NAME", help="Who does it. By default the controller" if verb == "add" else
                                        "Who does it. Omit to keep the current worker")
        todo.choices[verb].add_argument("--note", metavar="TEXT", help=f"At most {room(500)} characters")
    todo.choices["note"].add_argument("--title", metavar="TITLE", help=f"A better title for one task, at most {room(60)} characters. The log keeps the old one")
    from .asked import MOST, RESULT
    plan = todo.add_parser("plan", help="How a task will be done. The owner reads it in Tasks. What is left out stays as it was")
    plan.add_argument("id", metavar="ID")
    plan.add_argument("steps", nargs="*", metavar="'STEP | WHO'", help=f"Two to {MOST} short steps in plain {LANGUAGE}, each with who does it. Without WHO it is the one who does the task")
    plan.add_argument("--by", metavar="ROUGHLY", help="When it is done, roughly: '7:30 PM', 'tomorrow 9 AM', 'in 40 min', 'tonight', 'after the merge'. '' for not known")
    plan.add_argument("--begin", metavar="ROUGHLY", help="When it begins, for a task that has to wait")
    plan.add_argument("--runs", metavar="PROGRAM", help="The program that does it by itself, so the owner sees how far it is. '' for none")
    step = todo.add_parser("step", help="The step of its plan that a task is at now")
    step.add_argument("id", metavar="ID")
    step.add_argument("number", type=int, metavar="N")
    todo.choices["done"].add_argument("--result", metavar="SENTENCE", help=f"What came of it, in one sentence of at most {RESULT} characters")
    todo.choices["done"].add_argument("--link", metavar="NAME=ADDRESS[|WHO]", help="Where the owner can see it, as in a report")
    todo.add_parser("nothing", help="These messages need no task").add_argument("messages", nargs="+", metavar="MESSAGE", help="12, or 3-12")
    named = todo.add_parser("name", help=f"Give a helper of yours the name in {LANGUAGE} that the owner sees. Tasks with this --who are its tasks")
    named.add_argument("agent", metavar="AGENT", help="Its id, or the first characters of it")
    named.add_argument("name", metavar="NAME")
    todo.add_parser("read", help="Show the owner's words again. Without a number: their last ten messages and the last three answers").add_argument(
        "messages", nargs="*", metavar="MESSAGE")
    todo.add_parser("list", help="Messages not sorted yet, and every open task").add_argument("--all", action="store_true", help="Include closed tasks, task update times and both helper labels")
    for one, default in ((chat, None), *((verb, argparse.SUPPRESS) for verb in todo.choices.values())):
        one.add_argument("--chat", default=default, metavar="CHAT", help="Whose list. By default that of the calling controller, or of the project in whose folder you are")
    ask = subs.add_parser("ask", help="File or update an owner decision")
    kind = ask.add_argument("--kind", default="")
    if argv and argv[0] == "ask":
        from . import asks
        ask.description, kind.help = asks.OWNER_STEPS, asks.HINT
    ask.add_argument("space", nargs="?", metavar="CHAT", help="Defaults to your own chat. "+", ".join(BUILT_IN)+" or an added project")
    ask.add_argument("--question", metavar="TEXT", help=f"One short sentence in plain words, at most {limit(120)}")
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
    ask.add_argument("--all", action="store_true", help="With --list, include answer times, empty fields and false flags")
    ask.add_argument("--reopen", nargs=2, metavar=("ENTRY", "REVISION"), help="Return a marked question to the owner after review")
    ask.add_argument("--withdraw", type=int, metavar="ID")
    ask.add_argument("--explain", nargs=2, metavar=("ID", "TEXT"), help=f"Add an explanation to an open question, at most {room(300)*2} characters")
    ask.add_argument("--answered", nargs=2, metavar=("ID", "WORDS"), help="The owner answered in the chat: close it with their words")
    session = subs.add_parser("session", help="A session that a project runs itself and shows below its controller: docs/session-bridge.md")
    session = session.add_subparsers(dest="verb", required=True)
    options = session.add_parser("settings", help="Read, publish or confirm a connected chat's model and reasoning settings")
    options.add_argument("id", metavar="ID")
    options.add_argument("--offer", action="append", metavar="MODEL=LEVELS", help="Repeat for each supported model. Separate levels with commas.")
    options.add_argument("--model", help="Actual model ID")
    options.add_argument("--effort", help="Actual reasoning level")
    options.add_argument("--applied", metavar="REVISION", help="Acknowledge the settings actually applied by this chat")
    change = session.add_parser("handover", help="Prepare or acknowledge an owner-requested handover for a project-run chat")
    change.add_argument("id", metavar="ID")
    change.add_argument("phase", nargs="?", default="status", choices=("status","ready","begin","done","failed"))
    change.add_argument("--file", help="Project-relative handover file for ready, ending in .md")
    change.add_argument("--request", help="Request from this chat, issued only by its owner page")
    change.add_argument("--summary", help="Short public description for ready or failed")
    ready = session.add_parser("ready", help="Name the handover file for a new session")
    ready.add_argument("target")
    ready.add_argument("file")
    ready.add_argument("--early", action="store_true", help="Offer a handover before the automatic reminder. The owner still starts it in the chat.")
    verbs = {verb: session.add_parser(verb, help=about, description=about,
              epilog="Exit code 4 means the owner removed this chat. Only the owner can restore it with Removed → Put back. "
                     "See docs/session-bridge.md.") for verb, about in (
        ("open", "Show it, or change its title and words. Exit code 4 of any command: the owner removed the chat"),
        ("next", "Wait for the owner's next message and print it as JSON. Exit code 3: none came"),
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
    subs.add_parser("wallpapers", help="The wallpapers that the owner deleted from the gallery",
                    description="List deleted wallpapers. To restore one, open Settings → Appearance → Wallpaper → "
                                "Choose a picture, open the deleted count and choose Restore picture.")
    usage_command = subs.add_parser("usage")
    usage_command.add_argument("change", nargs="*", metavar="WORD",
                               help="reset ACCOUNT TIME, e.g. reset codex tomorrow at 4 pm (Los Angeles), a date with Z or offset, or clear")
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
    note.add_argument("--all", action="store_true", help="The whole brief: every line that the short one only counts, with reports, quota and versions")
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
    project.add_argument("--controller", choices=("claude","codex"), default="claude")
    project.add_argument("--model", default=None)
    project.add_argument("--effort")
    args = parser.parse_args(argv)
    if args.cmd == "cloud":
        try:
            print(json.dumps(cloud.status()))
        except cloud.Stop:
            parser.error("Cloud status unavailable. No files changed. Check backup settings")
        return
    if args.cmd in ("demo", "setup"):
        parser.error("start it as bin/hub "+args.cmd)
    bound = None
    try:
        for name, value in vars(args).items():
            if type(value) is int:
                option = "from" if name == "source" else name
                require(-2**63 <= value < 2**63, f"Number too large for --{option}. Nothing ran. Check the number.")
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
            from .server import serve
            serve(store, cfg, args.tcp, unix_handler=OwnerHandler)
            return 0
        if args.cmd == "login":
            from controller import door
            return door.command(store, cfg, args)
        if args.cmd in ("report", "ask", "todo", "staff"):
            from . import caller
            if args.cmd == "staff":
                fields = args.fields
                said = len(fields) in (2, 3) and fields[-2] == "why"
                require(said or len(fields) in (0, 1, 3, 4), "Use staff [CHAT] [start|renew|finish|fail ACCOUNT JOB], or staff [CHAT] why \"...\".")
                args.space = fields.pop(0) if len(fields) == 3 and said or not said and len(fields) in (1, 4) else None
                require(not args.external or fields and fields[0] == "start", "Use --external only with start.")
            if args.cmd == "todo":
                args.space = args.chat
                require(args.space is None or args.space in TARGETS and TARGETS[args.space].kind == "controller", "There is no such chat.")
            with store.db() as db:
                place, proven = caller.whose(db, args.space, "todo --chat CHAT" if args.cmd == "todo" else args.cmd+" CHAT",
                                             args.verb == "list" if args.cmd == "todo" else args.cmd == "staff" and not fields)
            own = place if proven else None
            if own:
                bound = store
                store.check_write = lambda db: require(caller.chat(db) == own, "Controller changed. No update saved. Check who is on duty.")
            if args.cmd == "staff":
                if fields and fields[0] == "approved":
                    # Existing host checks still require an explicit destination and their own approvals.
                    require(args.space and own in (None, "host"))
                    print(json.dumps(owner_pages().approved_check(store, args.space, *fields[1:]), ensure_ascii=False))
                    return 0
            if args.cmd != "todo" and not (args.cmd == "report" and args.add is not None):
                require(place, f"Name the chat: bin/hub {args.cmd} CHAT, or call from the folder of its project.")
                args.space = place
        if args.cmd == "staff":
            limits = owner_pages().staffing()
            if fields and said:
                result = limits.why(store, args.space, fields[1])
            elif fields:
                require(fields[0] in ("start", "renew", "finish", "fail") and all(fields), "Give start, renew, finish or fail, the account and a unique job name.")
                result = limits.job(store, args.space, *fields, effort=args.effort, model=args.model, **({"external":True} if args.external else {}))
            else:
                result = limits.view(store, args.space, details=args.all)
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            return 0
        if args.cmd == "storage":
            import time
            from .storage import report
            print(report(store, time.time(), args.all))
            if args.all and (pages := owner_pages()) and (summary := pages.archive(store)):
                counts = f' {summary["done"]}/{summary["bytes"]} bytes' if summary["bytes"] else ""
                print(f'Model archive {summary["phase"]} · {summary["state"]}{counts} · originals retained')
            return 0
        if args.cmd == "usage":
            from . import usage
            require(args.use_by or args.reserve is None, "Give --use-by with --reserve.")
            if args.change:
                require(len(args.change) >= 3 and args.change[0] == "reset" and
                        not (args.refresh or args.share or args.grok or args.read_at or args.use_by),
                        "Use hub usage reset ACCOUNT TIME.")
                key, value = args.change[1], " ".join(args.change[2:])
                end = usage.reset_time(value)
                require(value == "clear" or end, "Give a Los Angeles time like 16:00 or Friday at 4 pm, or a date and time with Z or an offset.")
                usage.set_reset(store, dict(earlyReset="grok-xai" if key=="grok" else key, time=end), cli=True)
            if args.share:
                key, project, value = args.share
                require(not args.grok and (value == "clear" or value.isascii() and value.isdigit() and len(value)<=3))
                usage.set_share(store, dict(provider=key, project=project, share=None if value=="clear" else int(value)), cli=True)
            if args.refresh:
                from . import metering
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
            result = usage.report(store, short=not args.all)
            if not args.all and result["balance"] is None:
                del result["balance"]
        elif args.cmd == "context":
            if len(args.choice) == 3:
                result = contexts.size(store, *args.choice)
            elif len(args.choice) == 4:
                result = contexts.save(store, actor, *args.choice[:3], contexts.parse(args.choice[3]))
            else:
                contexts.require(not args.choice, "Incomplete context settings. Nothing changed. See bin/hub context --help.")
                result = contexts.listing(store)
        elif args.cmd == "report":
            from . import reports
            if args.add is not None:
                require(not (args.space or args.title or args.summary or args.picture or args.task), "Conflicting options. Nothing sent. Use --add with --link only.")
                result = reports.add_links(store, cfg, args.add, args.link, space=own)
            else:
                require(args.space and args.title and args.summary, "Give the workspace, --title and --summary.")
                result = reports.add(store, cfg, actor, args.space, args.title, args.summary, args.picture, args.task, links=args.link)
                if not args.all and not result["pictures"]:
                    del result["pictures"]
                if not args.link:
                    # Beside the JSON, which programs read.
                    print(reports.HINT.format(result["id"]), file=sys.stderr)
        elif args.cmd == "morning":
            from . import morning
            result = morning.run(store, cfg, actor, args)
        elif args.cmd == "ask":
            asks.require(args.space in TARGETS, "There is no such chat. Nothing sent. Check the chat name.")
            asks.require(args.withdraw is None or 0 < args.withdraw < 2**63, "Invalid number. Nothing changed. Check --list.")
            asks.require(not args.all or args.list, "Use --all with --list.")
            noted = args.explain or args.answered
            asks.require((args.question is not None)+args.list+(args.withdraw is not None)+bool(args.explain)+bool(args.answered)+bool(args.reopen) == 1,
                         "Choose one of --question, --list, --explain, --answered, --reopen or --withdraw.")
            asks.require(not noted or noted[0].isascii() and noted[0].isdigit() and len(noted[0]) < 16, "Invalid number. Nothing changed. Check --list.")
            result = (asks.listing(store, args.space, details=args.all) if args.list else
                      asks.reopen(store, cfg, actor, args.space, *args.reopen) if args.reopen else
                      asks.explain(store, actor, args.space, int(noted[0]), noted[1]) if args.explain else
                      asks.answered(store, args.space, int(noted[0]), noted[1]) if args.answered else
                      asks.withdraw(store, args.space, args.withdraw) if args.withdraw is not None else
                      asks.add(store, cfg, actor, args.space, args.question, args.option, args.recommend, args.why,
                               args.task, args.picture, args.until, args.meanwhile, args.waiting, args.costs, args.public,
                               args.run, complete=args.complete, machine=args.machine, kind=args.kind))
            if args.question is not None and "updated" in result:
                print(f"Question {result['id']} was open already. The owner still sees one card"+(", with your changes." if result["updated"] else ". Nothing changed."), file=sys.stderr)
            elif args.question is not None and not result.get("kind"):
                print("Card filed. "+asks.HINT, file=sys.stderr)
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
        elif args.cmd == "note":
            from . import notes
            if args.local_zh:
                result = notes.local_reading(store,args.target,*args.local_zh,args.words)
            else:
                result = notes.recent(store, details=args.all) if args.target is None else notes.send(store, args.target, args.words)
        elif args.cmd in ("pass", "owner"):
            from . import seal
            result = seal.record(store, args.message) if args.cmd == "owner" else seal.pass_on(store, args.message, args.target, args.remark)
        elif args.cmd == "todo":
            from . import todos
            result = todos.run(store, actor, args, place or "host", cfg)
            if args.verb == "list" and not args.all:
                for agent in result["agents"]:
                    if not agent["name"]:
                        del agent["name"]
                    if not agent["title"] or agent["title"] == agent.get("name"):
                        del agent["title"]
            if args.verb == "done" and args.result is None:
                print("The owner reads the result in Tasks. Add it: todo done ID --result \"one sentence\" --link \"NAME=ADDRESS\"", file=sys.stderr)
            if args.verb == "add" and args.source:
                from . import alignment
                with store.db() as db:
                    count = len(alignment.references(db, place or "host", [args.source]).get(args.source, ()))
                print(f"{count} task{'s'*(count != 1)} from this message now. Every request in it?", file=sys.stderr)
            if args.verb in ("add", "start", "wait", "park", "done", "drop", "note") and not args.all:
                for task in result:
                    task.pop("title", None)
        elif args.cmd == "session" and args.verb == "ready":
            from controller import renewal
            result = renewal.ready(store, args.target, args.file, early=args.early)
        elif args.cmd == "session":
            from controller import bridge
            result = bridge.run(store, cfg, actor, args)
            if result is None:
                return bridge.NOTHING
        elif args.cmd == "locks":
            result = locks.command(store, args)
            if result is None:
                return 0
        elif args.cmd == "startup":
            from controller import startup
            require(not args.space or args.space in TARGETS)
            result = startup.report(store, args.space)
        elif args.cmd == "engine":
            from . import engines
            engines.require(len(args.choice) in (0, 2), "Incomplete engine settings. Nothing changed. Give both model and effort.")
            result = engines.command(store, actor, args.space, args.choice, details=args.all)
        elif args.cmd == "shift":
            from . import shifts
            if args.holder:
                number, _ = shifts.mark(store, args.space)
                from controller import accounts
                result = shifts.ask(store, actor, args.space, args.holder, number, absent=accounts.installed(args.holder) is None)
            else:
                result = shifts.view(store, args.space)
            if not args.all:
                del result["name"], result["since"]
                if not result["suggest"]:
                    del result["suggest"]
                if not result["why"]:
                    del result["why"]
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
            from .dashboard import health
            result = health(store)
        elif args.cmd == "brief":
            from . import briefs
            given = {name: getattr(args, name) for name in briefs.NAMES if getattr(args, name) is not None}
            briefs.require(args.space or not given and not args.versions, f'Name the workspace first, such as hub brief {EXAMPLE} --next "...".')
            briefs.require(not given or not args.versions, "Version history is read-only. Brief not saved. Leave out --versions to edit.")
            briefs.require(args.space or not args.all, f"Name the workspace first, such as hub brief {EXAMPLE} --all.")
            if not given and not args.versions:
                # Without --all the same text that a successor gets.
                print(brief(store, cfg, args.since_cursor) if not args.space else briefs.export(store, cfg, args.space, every=True)["text"] if args.all
                      else briefs.short(store, cfg, args.space))
                return 0
            result = briefs.write(store, actor, args.space, given) if given else briefs.versions(store, args.space)
        elif args.cmd == "plan" and args.verb == "add":
            import uuid
            fields = {k: getattr(args, k) for k in ("title", "body", "status", "priority", "project", "target")}
            require(args.key != "", "Give a non-empty retry key or leave out --key.")
            result = store.save(actor, {**fields, "tags": args.tag}, key=args.key or uuid.uuid4().hex)
        elif args.cmd == "plan":
            result = [p for p in store.plans() if bool(p["archived"]) == args.archived]
        elif args.cmd == "project":
            from controller import workspaces
            if args.verb == "add":
                require(args.source and args.title and args.id, "Give the folder, --title and --from.")
                print(json.dumps(workspaces.add(store, cfg, actor, args.source, args.title, args.id,
                      args.model or ("codex" if args.controller=="codex" else "claude-opus-5-6"),
                      args.effort or ("medium" if args.controller=="codex" else "xhigh"), args.controller), ensure_ascii=False))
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
    except (Problem, ValueError, OSError, sqlite3.Error) as exc:
        if closed(exc):
            raise
        print(failure(exc, args.cmd), file=sys.stderr)
        return exc.extra.get("exit", 1) if isinstance(exc, Problem) else 1
    finally:
        if bound is not None:
            bound.check_write = None


if __name__ == "__main__":
    machine.started()
    sys.exit(main())
