# The Hub on Windows without WSL

Plan of 2026-12-23. Goals in order: **A** the demo, **B** `bin\hub.cmd setup`, **C** real chats and the numbers of the computer, **D** what
cannot work there is absent or says so in one sentence. Linux keeps its behaviour: each function of `hub/machine.py` is there what stood
at the place that calls it now. "Tried" below means on Linux with `tests/like_windows.py`, until a run on GitHub is noted at the end.

## What we found

| Question | Answer | Source |
|---|---|---|
| UNIX sockets in Python on Windows | none: Python defines `AF_UNIX` only with `sys/un.h`, also in 3.14 | `Modules/socketmodule.h` of CPython |
| A port on 127.0.0.1 | any program and account of the computer reaches it. `SO_REUSEADDR` lets another program take the same port, `SO_EXCLUSIVEADDRUSE` prevents it. `http.server` sets the first one by default | [Microsoft](https://learn.microsoft.com/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse) |
| Claude Code | native: `%USERPROFILE%\.local\bin\claude.exe`; npm: `%APPDATA%\npm\claude.cmd` in front of a real `claude.exe`; WinGet. Windows 10 1809 or newer, no administrator. Without Git for Windows it uses PowerShell only. No sandbox there | [setup](https://code.claude.com/docs/en/setup) |
| Its rules | `Bash(sudo *)` does not restrict the PowerShell tool. With Git Bash such a rule switches that tool off, without Git Bash `PowerShell(...)` rules are needed as well. Those match without regard to capitals, for each command of a line, and for the short names of a command. A star may stand anywhere. They are no wall | [tools](https://code.claude.com/docs/en/tools-reference#powershell-tool), [rules](https://code.claude.com/docs/en/permissions#powershell) |
| Its update | renames the running `claude.exe` for a moment, so a start may find none | [troubleshooting](https://code.claude.com/docs/en/troubleshoot-install) |
| Codex | script: `%LOCALAPPDATA%\Programs\OpenAI\Codex\bin\codex.exe`; npm: `codex.cmd` starts Node. Settings in `%USERPROFILE%\.codex`. Its sandboxes: `mxc` (new Windows 11), `elevated` (an administrator sets it up), `unelevated` (cannot refuse reading) | [installer](https://github.com/openai/codex/blob/main/scripts/install/install.ps1), [sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) |
| `.cmd` as a chat program | Windows runs it through `cmd.exe`, which reads `&`, `%` and line breaks in our texts as its own. Only an `.exe` may be started with them | [Python](https://docs.python.org/3/library/subprocess.html) |
| Start after sign-in | the Startup folder of the account. No page of Microsoft says that Task Scheduler takes a sign-in trigger without an administrator, and its example uses that group | [example](https://learn.microsoft.com/windows/win32/taskschd/logon-trigger-example--scripting-) |
| Programs that end with their parent | a job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. Children join the job, and jobs can be nested since Windows 8 | [Microsoft](https://learn.microsoft.com/windows/win32/procthread/job-objects) |
| Files | Python writes the code page of the computer unless it runs with `-X utf8` (the rule from 3.15 on). An open file cannot be replaced, renamed or deleted | [Python](https://docs.python.org/3/using/windows.html) |

## What works how

- **Start.** `bin\hub.cmd` finds Python 3.12 or newer (`py -3`, `python`, `python3`), forbids Python's install manager to download one, and runs
  `bin/start.py` with `-X utf8`. The batch file ends before Python starts, so Ctrl+C asks nothing. Whoever starts without UTF-8 is refused.
- **Page.** 127.0.0.1 only, with the port taken for us alone. No header names a person: `serve` refuses `sign_in: tailscale`, and
  `local_peer()` is always no. `device` works as on Linux, with its key and the checks of Host and Origin. An https address needs
  `serve --tcp 127.0.0.1:PORT`, which the supervisor does not give, so `setup` refuses one and `serve` without a port says why it ends.
- **Locks.** The first byte of the lock file (`msvcrt.locking`). Windows frees it when the process ends.
- **Files of the projects.** No descriptor-by-descriptor walk there. Instead the true name of the file has to equal the name asked for, before
  and after opening. That refuses links, junctions, `SECRET~1.TXT`, a dot at the end and `name:stream`. Names of devices (`NUL`, `nul.txt`) are refused first.
- **Private files.** The folder of the account keeps other accounts out. Modes do nothing. `setup` says so when the Hub lies elsewhere, because a
  folder like `C:\hub` can be read by every account of the computer.
- **Codes to sign in.** Their age is counted by `QueryInterruptTimePrecise` (or `GetTickCount64` where that is missing), which nobody can set and which is the same for every process.
- **Running (`controller/services.py`).** One supervisor for each account and Hub, held to one by a lock. It starts the page and one process per chat, and
  starts what has ended again after 5 or 15 seconds, then twice as long each time up to two minutes. Before it starts anything it joins a job object
  that ends all its processes with it, and each `controller.desk` does the same for its AI program. So nothing outlives the one that started it, and
  there is no moment in between. It has a hidden console, and `stop` reaches the others over it as Ctrl+Break. After 30 seconds they are ended by force.
- **After the sign-in.** One `.cmd` file in the startup folder of the account, shown before it is written. A black window appears for a moment.
- **Administrator.** `setup` refuses a terminal that was opened as administrator. Where user account control is off there is no other one, and it goes on.
- **`bin/hub` for the AIs.** The text about their seat names `~/agent-hub/bin/hub`, which Git Bash starts, and says once that it is `bin/hub.ps1` in the
  PowerShell tool. There a file without an ending is opened like a document, with nothing done and no error. Both hand the words over in one variable (base64, each word ends with a zero) and `bin/hub.cmd`
  finds Python. So no shell in between reads `&`, `%`, quotation marks, line breaks or `/words` as its own. Git Bash turns the name of a picture that
  exists into one of Windows. A person types `bin\hub.cmd`, because Windows does not let everybody start a `.ps1`. Claude starts PowerShell so that it may.
- **Files, Git and MCP tools.** The same rules as on Linux. Every file is opened by `beneath`, and a junction in the place of a folder of Git counts as a link.
  The commands for a terminal are written for PowerShell, whose old version knows no `&&`.
- **Whether the database has changed.** The time of a file that others have open may be late and is coarse. So the counter in the head of the file is read,
  which SQLite raises with every write. On Linux nobody may do that: closing the file would drop the locks of the process.
- **Uploads.** `NUL.txt` gets a `_` in front, and `a:b.txt` becomes `a_b.txt`.
- **Chinese page.** As the English prompts: a process of its own with UTF-8 and no window.
- **Morning report.** Python on Windows has no list of time zones. Without the package `tzdata` the report and `usage reset` follow the clock of the computer, and `zone` in the settings has no effect.
- **English prompts.** They work as on Linux: a process of its own with UTF-8 and no window, then Claude as the spare.
- **Pictures of reports, questions and chats.** The database keeps them, as before the files of [picture-files.md](picture-files.md): no folder can be held
  open there, and not every disk knows a second name for a file. Pictures that come from Linux with their files are still read.
- **Which chat calls.** There is no `/proc`, so the seat gives its session the name of its chat and the number of its duty in `HUB_CHAT`. A call from a
  terminal belongs to the project in whose folder it is made (`HUB_FROM`).
- **AI programs.** Only an `.exe` counts, in the folders of the installers or on the PATH, and never one of the Store.

## Left out there

tmux windows, systemd, the journal, temperatures and fans, `bin/heavy`, speech, small pictures (the page shows the large ones), and Landlock (C
opens foreign databases read-only and copies one that is in use). Codex as a controller stays off: its proof that closed files cannot be read needs a
sandbox that refuses reading, which `unelevated` cannot. DeepSeek and Gemini as
workers run in `bwrap` here and are not offered there. `LACKS` in `hub/machine.py` has one sentence for each of these. The page shows it in place of the
empty numbers (hardware, storage, projects, sessions, accounts, the microphone) and all of them under Hardware and services.

## hub/machine.py

`started` refuse a start without UTF-8 · `up`, `tongue`, `zone`, `administrator` · `OURS`, `mine`, `private`, `place`, `replace`, `passing`, `plain`, `reserved`, `savable`, `led_away`, `beneath`, `version`, `aside` files ·
`hold` locks · `SOCKETS`, `local_peer`, `free`, `Loopback` who asks and where the page listens · `NEEDED`, `needed`, `environment`, `nest`, `QUIET` variables and
windows of a program · `GROUP`, `ALONE`, `APART`, `TIED`, `GENTLE`, `few_heaps`, `gather`, `ask_to_end`, `end_all`, `ENDINGS` starting and ending · `SYSTEMD`, `startup`, `PROGRAMS`, `EXE`, `which`,
`typed`, `there`, `HUB`, `PYTHON`, `DENIED`, `STANDS_IN`, `LACKS` services and programs · `user`, `library`, `limit`, `TICK`, `PAGE`.
To come (C): `processes`, `load`, `memory`, `disks` for the numbers. Until then the places that read `/proc` find nothing.

## Rounds

1. **A.** `.github/workflows/windows.yml` on GitHub: the tests of the public copy in ten parts, and `bin\hub.cmd demo` from cmd and PowerShell, from a folder with
   a difficult name, with a look at four addresses, Ctrl+Break, and no file left. Done when all parts pass on 3.12 and 3.14.
2. **B.** `tests/test_services.py` is one life with a made-up Claude, from a folder with a difficult name: `setup` with prepared answers, the page answers, a second
   supervisor is refused, a message and its answer, a crash in the middle and the start after it, the supervisor ended by force and nothing left, the file of the
   startup folder, `stop`, `remove`. The same test runs on Linux under the imitation. The made-up Claude also files questions with a picture and tasks, in
   Windows PowerShell, PowerShell 7 and Git Bash, with a title full of difficult signs, and the page shows them.
3. **C.** `bin/hub` for the AIs is done (run 8). Left: the numbers against `Get-CimInstance`, Git page, projects. A real chat needs an account, so the
   last step is a person with a Windows computer: one message to Claude, one restart in the middle, one night.

## Since run 8, not yet on a real Windows

The branch has everything of 2026-12-23 from the main line. Tried on Linux and under the imitation only: English prompts, the morning report, own wallpapers and the
token counter. The next run covers own wallpapers (`test_wallpapers`), and in `test_machine` the report without time zones and Chinese text on its way to the other process.
Found and repaired: DeepSeek's balance and the English prompts started Python without UTF-8, so settings with Chinese in them could not be read there; the
morning report used a zone and a date sign that Windows does not have; the usage page spoke of a graphics card for speech; the sign-in page named only `bin/hub login`.

On 2026-12-24 everything up to 1987ec8 of `second` came in: Chinese speech as English prompts, the Chinese page, Files, Git and MCP tools, Stop, drafts, the phone, packed
streams. Later that day the translation as a plugin, the number of open decisions in the tab and the list of what is new followed. There the stamp of the database is still
its own counter, read by opening the file for a moment: on Windows that ends nobody's lock. Repaired for Windows on the way, tried on Linux and under the imitation only: `serve` asked the C library of Linux for its heaps and would not have
started; a file of a project was opened folder by folder; a folder counted for its project only when it was the project itself; the token counter was started
through `nice` and `ionice`, so it never counted; the Chinese page and `demo --export` started Python without UTF-8. The next run covers `test_files` and `test_mcp` too.

On 2026-12-31 everything up to 7414e2f of `second` came in: words that the owner takes back, chats that they put away, the short brief and a lighter server. Repaired
for Windows on the way, tried on Linux and under the imitation only: the server knows a file of the page again by its number, which Windows leaves out in a list of
names, so no browser would have kept one; the short brief sent its reader to `systemctl`. The imitation now leaves that number out too. The next run shows in
`test_machine` whether a file has the same numbers when it is found by its name and when it is open.

## Risks

- A GitHub runner is an administrator, is Windows Server, and has no virus scanner like a private computer. Rights and slow file access show only at a real person.
- A connection that the Hub cuts is over for the browser at once, but the thread that waits for a silent one stays for up to 60 seconds.
- `SO_EXCLUSIVEADDRUSE` may keep the port for a while after the page was ended by force with open connections. The supervisor tries again.
- Some programs that offer a terminal end everything that was started in it, also the supervisor. Then the next sign-in or `start` brings it back.
- `~` in the name of the command is the home folder of the shell. Where a company puts `HOMEDRIVE` on a network drive, Windows PowerShell looks there.
- `beneath` compares names and cannot lock the way there. Somebody who can change that folder can already do what the Hub can.
- Tailscale's header could be trusted if the Hub asked the `tailscaled` of the computer who is behind the address (`whois` of its local interface), and
  if nobody but Serve could reach the port. The second is not given on Windows, so this is not built.

## Runs on GitHub

- Run 1 (51278175349): the demo on 3.12, the export, the language and three more groups passed at once. Red: the clock for sign-in codes, `NUL`, two tests with paths of Linux.
- Run 2 (81a13fb): everything passed on 3.12 and 3.14, with the demo from cmd and PowerShell, but one test about threads of silent connections.
- Run 3 (6afe252): the first one with `setup`. It stopped at the startup folder, which Windows looks for below `USERPROFILE` and refuses to name when it is not there.
- Run 4 (65dfd06): `setup`, the page, a message and its answer, the crash and the start after it, a second supervisor refused, and no process left after the
  supervisor was ended by force, on 3.12 and 3.14. Red: the start from the startup file, called by the test without the quotes that `cmd.exe` needs.
- Run 5 (7ba887e): everything passed on 3.12 and 3.14, now also the start from the startup file, `stop` and `remove`. Not covered: a real sign-in to Windows,
  a real Claude, a terminal without administrator rights, Ctrl+C.
- Run 6 (d5b3e21): the first one with the commands of the AIs. Red only there: `bin/hub` did not know Git Bash when the variable `OS` was missing, and Git Bash
  starts a `.cmd` in a folder with a `&` in its name in a way that `cmd.exe` cuts. `bin/hub` now calls it by its short name. Typed there, `bin/hub.cmd`
  still fails in such a folder, `bin/hub` does not.
- Run 7 (c786705): the commands work in Git Bash. In PowerShell `~/agent-hub/bin/hub ask` ended with 0 and had done nothing, so the AIs now write `bin/hub.ps1` there.
  Red as well, for the first time in seven runs: `test_nothing_is_lost_or_doubled`, where not every chat came back within 15 seconds after a connection
  had gone silent. Seen once and not explained: nothing of this round touches it, and run 8 passed. If it comes again, find the cause before the limit is touched.
- Run 8 (eefcf2c): everything passed on 3.12 and 3.14, now also questions with a picture and tasks from Windows PowerShell and Git Bash, and PowerShell 7
  where the computer has it. Not covered: the same as after run 5.
- Run 12 (d546935): 9 of 11 groups. Two tests asked for what Windows does not have: `test_heavy` loaded `fcntl` before it was left out, and `test_files` made a folder
  whose name ends with a space. The program was not changed.
