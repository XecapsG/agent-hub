# Agent Hub

[中文](README.zh.md) · [What is new](CHANGELOG.md)

Agent Hub gives one person a single page for AI chats, tasks and decisions across projects.
Run it on Linux with Git and Python 3.12 or newer, with no account needed for the demo.
Setup uses Claude Code for your first chat. Messages go to the selected AI provider on your account. The Hub keeps chats and attachments locally under `data/`.

![A chat with the controller of a project. On the left are its helpers and how long they have been busy, at the top the accounts and all projects](docs/pictures/chat.webp)

These screenshots show the English demo and include [licensed artwork](LICENSE-PICTURES.md). This edition has no speech recognition, so it has no microphone buttons.

Each project has one AI you talk to, its **controller**. It hands work to helpers, keeps the task board, and asks you when something is yours
to decide. So with several projects running at once you can see:

- who is working right now, on what, and with which model
- what is waiting for your answer
- what was finished since you last looked
- how much is left of each AI account, and which project uses it
- what keeps the computer busy

## Try it in one minute

On Windows try [the native beta or WSL 2](#on-windows). macOS is not supported as a host. Ubuntu 24.04, Debian 13, Fedora 40 and later versions include a suitable Python. Run `git --version` and `/usr/bin/python3 --version` in Linux. If either is missing, ask your administrator to install Git and Python 3.12 or newer. Start in your Linux home folder.

```
git clone https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin/hub demo
```

It prints two lines and stays in this terminal until you press Ctrl+C:

```
The Agent Hub demo is open: http://127.0.0.1:8190/
Its projects, chats and numbers are invented. It connects to no AI, account or network. Ctrl+C ends it and removes its files.
```

Now open that address in your browser. `--port 8191` takes another port. If the demo runs on a remote server, run
`ssh -L 8190:127.0.0.1:8190 you@server` on your own computer first and open the same address there.

The projects, chats, numbers, devices and even the clock are invented. Answers come from a script.
The demo skips wallpaper uploads, AI translation and device sign-in. Its content has the language it was started with: `bin/hub demo --lang zh` tells the story in Chinese. The
language switch in the settings changes only the page around it.

**The first five minutes:**

1. **Answer a question.** The number at the top right counts what waits for your decision. Open the list, tap a question, choose an option and send it. The controller
   answers in its chat.
2. **Write to a controller.** The rings at the top are the projects. Choose one and ask how it is going, or ask for a change. You talk, and the
   controller makes and changes the tasks, so there is no "new task" button. What you write in a chat may become a task, also when it was a question.
3. **Open Tasks** at the top to see who is working on what. Click a task for its history.
4. **Open the settings** at the bottom left, on a phone behind the menu button: language, wallpapers, AI accounts.
5. **Try taking a message back.** In Pixel Game, find the blue cape request. Follow **Your own words** to the original in Agent Hub and choose **Take back** beside Pixel Game.
   You can also remove **Critic · Gemini** from the left and put it back. Both actions work in the static demo too.

`bin/hub demo --export FOLDER` writes plain files in both languages with simple figures. Choose a new or empty folder for `index.html` and its files. Any place for web pages can hand them out, such as GitHub
Pages. Open the site over HTTPS or localhost. This static demo needs no running Hub and does not accept file uploads.

## On Windows

### Without WSL (being tried)

For Windows 10 and 11. Install [Python 3.12 or newer](https://www.python.org/downloads/windows/) and [Git for Windows](https://git-scm.com/downloads/win),
then type in PowerShell, opened in the usual way and not as administrator:

```
git clone -b windows https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin\hub.cmd demo
```

`-b windows` is needed: this version lies on a branch of its own for now. Open the address that it prints, and end the demo with Ctrl+C. For your own projects, install
[Claude Code](https://code.claude.com/docs/en/setup) and run `bin\hub.cmd setup`. It asks a few questions, makes the first project and starts the page
and the chats in the background, now and after each sign-in to Windows. For that it puts one small file into the startup folder of your account.
`bin\hub.cmd stop` ends everything until the next sign-in, `bin\hub.cmd start` starts it again, and `bin\hub.cmd remove` ends it and takes that file
away. Then you can delete the folder.

- **This is new.** We try it on the Windows computers that GitHub lends for tests, with a stand-in for Claude. Nobody has used it on a computer of
  their own yet. If something does not work, please open an issue with what it said.
- **Some things are missing there:** the numbers of the computer (processor, memory, graphics card, disks and how much each project takes), the lists of
  programs and services, how long a session has worked, small previews of pictures, speech, the queue for heavy jobs, work for Gemini and DeepSeek, and Codex as a
  controller. The page says so in these places, and all of it under Hardware and services.
- **The page opens on that computer only.** `setup` refuses an https address there. For a phone or another computer you would have to start the page yourself
  with `bin\hub.cmd serve --tcp 127.0.0.1:8190` behind a proxy as in [docs/security.md](docs/security.md). Nobody has tried that on Windows.
- **Clone it into your own user folder.** Other accounts of the computer may be able to read other places.

### With WSL 2

WSL 2 is the Linux that Microsoft provides for Windows 10 (version 2004 or newer) and 11. In it the Hub has everything that it has on Linux.

1. [Install WSL](https://learn.microsoft.com/windows/wsl/install): `wsl --install` in PowerShell as administrator, then restart. That sets up Ubuntu
   with WSL 2.
2. Open Ubuntu and finish creating your Linux user. Check Git and Python inside Ubuntu as above. Install AI programs there too.
3. Clone and run the Hub in your Linux home folder. Keep it outside `/mnt/c`. Files on the Windows drive are
   [slower from Linux](https://learn.microsoft.com/windows/wsl/filesystems).
4. Open the printed address in your Windows browser. WSL [passes `localhost` on](https://learn.microsoft.com/windows/wsl/networking).

The services of `bin/hub setup` need systemd. It is [on by default](https://learn.microsoft.com/windows/wsl/systemd) in the current Ubuntu that
`wsl --install` sets up. `bin/hub setup --check` says if it is off.

Two things to know first:

- **We have not tried WSL on a Windows computer yet.** This part follows Microsoft's documentation.
- **WSL may stop its Linux part when no terminal is open, and the Hub ends with it.** Microsoft says that
  [systemd services do not keep it alive](https://learn.microsoft.com/windows/wsl/systemd#how-does-enabling-systemd-affect-wsl-architecture).
  So keep an Ubuntu window open while the Hub should run.

## What it does

### Chats that stay

Every project has one lasting chat with its controller. You can send files and pictures, and add something while it is still working: the
steps after that stand below your latest message. A sound or a film that it links plays in the chat and can be downloaded. The helpers
it has started are listed under it. Click the face beside the message box to change the model and the reasoning effort.

What you typed stays until the server has it, also when the page reloads. A running answer can be stopped with one click.

Claude Code or Codex can lead an eligible chat. A project can also show sessions it runs itself, such as a reviewer on Gemini or Grok.
For one of these [project sessions](docs/session-bridge.md), open **••• → Remove from the left** and confirm.
The conversation stays. The Hub tells the project controller, which handles any running program. Choose **Removed → Put back** to see the chat again.

When a controller passes your words to another project, the Hub marks the copy. Follow **Your own words** to the original.
Choose **Take back** for one destination. An unread copy stays undelivered. If the controller already got it, it gets a notice to stop.
Work already done stays in place.

### Who is doing what

The task page puts all projects one below the other: the controller's own words on where things stand, the task counts, and everyone who is
working, each with task, model, effort and start time. When there is no sign of who is on a task, the page says so and does not guess.

![The task page: ten people at work across all projects, then the tasks of one project, one of them waiting for an answer](docs/pictures/tasks.webp)

### Decisions in one list

Controllers choose their own tools and what to read within their access. They ask only about open internet publication, destructive changes,
new spending, steps you must do as administrator, or a taste or product choice only you can make.

Open questions come first, one short sentence per card. Past answers stay folded away. Tap a question to see why it matters, what it costs,
what goes on until you answer, and which option
the controller recommends. Pick one, write your own answer, ask something back, or put it off. A command
that you have to type yourself stands on the same card, with a button to copy it. An unanswered question never counts as a yes.

![A question with two options, one of them recommended, and a note that the other one costs money](docs/pictures/decisions.webp)

### Reports, and a chat that comes along

When something big is done, the controller puts the result in the title. Links follow it. Tap **Details** for the text and pictures. A second list shows what you asked for and which tasks came of
it. The small round helper opens a mini chat on any page, so you can talk about a report while you look at it.

For pictures there is a page of its own: variants side by side, with buttons to choose one, send it back or discuss it.

![The list of reports, with a mini chat with another project's controller open on top](docs/pictures/reports.webp)

### One report every morning

If you like, the Hub asks each controller once a day what is finished, what was tried and what came out, and what is stuck, and puts it into one report
at the hour you choose. In 120 words or fewer, you can see what finished, what is running, what needs your answer and what is at risk. Tap **Details** for the rest. To turn it on, set `"morning": {"at": "08:00", "zone": "Europe/Berlin"}` in `config/hub.json`.

### Speak your language, while the AIs read English

A plugin for people who read and write Chinese, off until you switch it on in Settings → Language → More, or with
`bin/hub plugin language on`. What you type in Chinese goes out as an English prompt, and your own words stay with the message. The page shows the English
answers, questions and tasks in Chinese, with a button for the original. Each half has a switch of its own.
Setup offers the plugin if you choose Chinese. When you turn on Chinese display for replies, chats switch to English at their next start.
Use `bin/hub plugin language off` to turn off both parts. Reload open pages after either command.
If setup set `language` to English, set it to `"Simplified Chinese"` in `config/hub.json` and restart the Hub and chats for replies in Chinese.

By default the plugin uses DeepSeek if you gave its key, or else Claude, which counts in its quota. So the texts go to that provider. When DeepSeek does not
answer, Claude gets what you wrote. Code that is marked as code goes to neither. For Chinese versions of AI replies, the Hub pauses new DeepSeek batches when its 24-hour estimate reaches $3.
Work already started can take it over $3. This check excludes your outgoing prompts. Projects that you list in
`claude_only` go to Claude alone. The lines `"prompts": "en"` and `"shown": "zh"` in `config/hub.json` do the same until somebody uses the switch:
[docs/language.md](docs/language.md).

To use only DeepSeek V4.1 Flash, set `"translation_flash_only": true` in `config/hub.json`, run `bin/hub setup translate` for a separate key and restart the Hub and chats. In this mode, excluded and Claude-only projects stay untranslated.

### Files, Git and MCP tools

Three pages that only read: the files of a project, the state of its Git folder, and the MCP servers its AIs can use. Files that usually hold passwords or keys are
left out.

### The brief, and somebody to stand in

Each controller keeps a brief: goal, progress, next steps, what you decided and what must not be touched. The page adds what it can read
itself, such as open tasks and versions, and says when the brief is out of date.

- **A session gets long.** The page marks it and prepares the message that asks the controller for a handover. You decide when to switch.
- **Change controllers.** Where allowed, you can switch between Claude and Codex. Check the access shown before you switch. The new controller receives the brief and chat history.
  Codex can commit, deploy, use the network and start services in the project. Claude gets a summary on return.
  Existing restrictions, holds and sign-offs still apply.
  If the new account is signed out or out of quota, sign in or wait for a reset before switching.

![Codex leading a project as its controller, with a helper at work](docs/pictures/stand-in.webp)

### What is left of each account

The page shows limits and reset times when available. Compare weekly use with time left. DeepSeek shows a balance instead of a reset time. Below that, tokens by project for the last hour,
day or week. The numbers come from what the AI programs record on this computer. The Hub takes only counts, times, model names and folders from
those records, never the text. For Grok you enter the reading yourself.

On Usage, choose **Set earlier reset** in device time or run
`bin/hub usage reset codex tomorrow at 4 pm`. The command uses Los Angeles time.
A clock alone means today. A weekday or date also works. Use `clear` to undo it.
This plan leaves provider stops in force. A confirmed fall clears the plan.
A sudden drop within a minute or a fall to zero needs another weekly reading.

The Codex card projects the balance at reset from at least an hour of readings
today in Los Angeles. If at least 10% would remain, a line appears in the host
chat 6, 3 and 1 hours before reset. Estimates and notices need fresh readings.
With an hour of readings and recorded helper time, it estimates how many helpers in total
would reach 97% by reset. Other users of the account can affect that estimate.

![Quota cards for Claude, Codex, Gemini, Grok and DeepSeek](docs/pictures/usage.webp)

### What each project does to the computer

CPU, memory and NVIDIA GPU by project, with the last hour as a line, and a list of jobs that may be stuck. `bin/heavy COMMAND` puts builds and
tests into a queue, so ten agents do not start ten builds at once.

![Load of the computer by project: CPU, memory, GPU compute and GPU memory](docs/pictures/computer.webp)

### New projects from the page

Give the project a name and a first sentence. Choose Claude or Codex to lead. Claude is the default and is required for Claude-only projects.
**More** shows the suggested folder. Expand it to pick an existing folder, change the new folder name or tune the model and effort.
The host controller reviews the request. Follow setup and the first reply under **Submitted projects**.

### Your own look

55 wallpapers, for the whole Hub, one project or a single chat, or a new one each day, 20 faces for the chats, and a small helper for each AI. **Upload** below the pictures adds some of your own: the browser
draws each one anew first, so where a photo was taken does not come along. Every picture can be saved. How bright they are and how much of them shows through
the page is up to you. The pictures were made with AI for this project, some of them after the characters of other authors. They have [a licence of their own](LICENSE-PICTURES.md),
which does not allow commercial use. The page is in English, and one click in the settings switches it to Chinese.

Under **Settings → Appearance → Wallpaper → Choose a picture**, open the deleted count and choose **Restore picture**.
If that was the last picture in a group, the group comes back with it. `bin/hub wallpapers` lists deleted pictures.

![The appearance settings: wallpapers for one chat, a project or the whole Hub](docs/pictures/wallpapers.webp)

### On the phone

First set up [private access](docs/security.md#ways-to-reach-the-hub). On a phone, `127.0.0.1` means the phone itself.
Run `bin/hub login` on the server and use the link, QR code or short code in your phone browser. Each browser signs in separately.
After 400 days without a visit, or if you clear the browser data, sign in again.
If you lose a device, open Settings → Access → Devices on another signed-in browser. Press Remove, then Click again within four seconds.
Check that the device disappears and follow [the lost computer guide](docs/security.md#a-computer-is-lost).
If you lose the network, keep the chat open and leave the message unchanged. It can retry up to 3 times. Check the chat before sending again. The menu has a switch for reading in bright light.

<p align="center">
  <img src="docs/pictures/phone-chat.webp" width="300" alt="A chat on the phone, with a before and after picture and a table">
  &nbsp;&nbsp;
  <img src="docs/pictures/phone-decisions.webp" width="300" alt="A decision on the phone, with a picture of the three options">
</p>

## Use it for your own projects

Stop the demo with Ctrl+C. Install [Claude Code](https://code.claude.com/docs/en/setup) in Linux. From the Hub folder run

```
bin/hub setup --check
bin/hub setup
```

Setup asks for your language, name, projects folder and page address, and offers to sign you in to the AI programs you installed.
**Setup needs Claude for the first chat.** If setup skips the first project, install Claude Code, sign in and run `bin/hub setup` again.
It asks before it writes settings or starts services, and installs no packages. Without systemd, run each command it prints in a separate terminal.
Stop with Ctrl+C whenever you like and run it again to go on. Once the page is running, open the sign-in link. `bin/hub login` prints a fresh one.

[The setup guide](docs/setup.md) covers the first chat, the first task, the same way by hand and running without systemd.
**This part is new.** It has been tried from start to end with stand-ins for the AI programs and for systemd, not yet on a second server with
real accounts. The demo needs none of it.

### Connect your AI accounts

The Hub brings no AI and sells none. It uses the accounts that you sign in to on your server, under the terms and at the costs of each provider.

Connect Claude for setup. Sign in to Codex to use it as a controller. See [the provider table](docs/providers.md) for roles, install pages and sign-in commands.

You install the program of each AI from its official page and sign in to it yourself, in the terminal or in your browser. `bin/hub setup` starts
these sign-ins for you, `bin/hub setup claude` only one of them. The page shows the state of each account under Settings → Access → AI accounts. The Hub never
sees a password, a code or a token of these programs. Only the DeepSeek key is typed into setup, which keeps it in a file that only you can read.

### Before you start a chat

- Claude Code uses permission mode `auto` and checks commands before they run. `sudo`, `su`, `pkexec` and `doas` are always
  refused.
- It uses the quota of your Claude account, by default with Opus 5.6 at effort `xhigh`. You can change both on the page. A chat that setup has opened
  waits for your first message and uses nothing before that.
- Codex is optional. For projects with a custom `code` module, `bin/codex-window` with `--standby` can give Codex full access to your files.
  For a restricted worker or reviewer use `--workspace-only` with `--folder`. In `config/stand-in.json`, give each built-in controller you want to enable a `"full"` entry.
  See `demo/config/stand-in.json`. Added projects get the same role when enabled. Set `"list": true` to close sign-in files
  and honor `ops/closed-paths.txt`. Use `closed` for extra sealed paths. An entry without `full` blocks a switch.
  Even in an existing folder, Codex can edit files directly, run programs and deploy by default. See [access settings](docs/providers.md).
  To supply the optional list, create `ops/closed-paths.txt` in the project folder with one name or relative path per line.
  Sign-in files and keys stay closed by default. Claude-only projects stay with Claude.

`language` in `config/hub.json` is the language in which the AIs write to you. It is separate from the language of the page.

The page shows the temperatures and fans that Linux reports. To choose which, and to be warned, list them under `sensors`, for example
`{"label": "Processor", "chip": "coretemp", "sensor": "Package id 0", "warn": 85, "crit": 95}`.

## How it is built

```
 browser, phone
      │  HTTP
      ▼
 bin/hub serve ─────────── reads ──▶  task boards of the projects,
 hub/         page, API               Git, /proc, nvidia-smi,
 controller/  sign-in, chats          usage records of the AIs
      │
      ▼
 data/hub.sqlite3          chats, questions, reports, briefs, usage
      ▲
      │
 controller.desk ID ─────  starts ──▶ Claude Code or Codex
 one process per chat                 in the folder of the project
```

- The server uses only the Python standard library. One SQLite file, `data/hub.sqlite3`, holds chats, plans and reports.
  Keep [picture files](docs/picture-files.md) in `data/objects` and the shared links in `data/backups/objects`.
  Back up the whole `data/` folder for attachments, wallpapers and daily database copies (`data/backups`). Keep `config/hub.json` and project folders too.
- The page is plain HTML, CSS and JavaScript. There is no build step, and nothing is loaded from other sites.
- The page and the chats are separate processes. You can restart the page while the AIs go on working.
- Each project keeps its own task board, `agents/board.json` in its folder (`agents` is `slug` in the settings). The page reads it and never writes to it.

Run the tests in a fresh clone with `python3 -B -m unittest discover -s tests`. Some page tests need Node.js.

## Security

Anyone who is signed in can do, through the AIs, whatever your account can do. So the Hub never listens on the network by itself. It is
reachable on the server only, until you put Tailscale, an SSH tunnel or a proxy with HTTPS in front of it.

Read [docs/security.md](docs/security.md) before you do that. It also says what to do when a device is lost.

## What is missing

- **An iPhone.** The phone page was checked in Chrome and in Safari's engine at the size of a phone, not on a real iPhone.
- **More people.** It is made for one person per server.
- **Moving characters.** The small figure of each AI is a few still pictures for now, one for each state.
- **Other systems.** It has been tried on one Linux server, with Chrome. [On Windows](#on-windows) it is being tried.

## Language

The page, the demo, the terminal and the code are in English. The page and the demo also speak Chinese (`bin/hub demo --lang zh`).
[docs/language.md](docs/language.md) explains how that works.

## Licence

The code: [MIT](LICENSE). The wallpapers, faces and small figures: [CC BY-NC-SA 4.0](LICENSE-PICTURES.md), after characters of
[ZipZipPipe](https://space.bilibili.com/4168597) and, for the whale girl, [Shangshan Wuxing](https://space.bilibili.com/4456176). Claude, Codex, Gemini, Grok and DeepSeek are names of their makers. This project is not connected with them.

## A daily copy on another disk

Mount a trusted Linux disk before running `bin/hub setup` in your Git clone.
Use ext4 or XFS and a writable mount point with no spaces. You must arrange the mount and access yourself.
Setup needs user services, `ionice` and enough space. Leave the folder `agents-copy` (or `SLUG-copy`) for setup to create.
Setup asks once when it finds a suitable disk. Say yes only if you can keep the disk safe.
It stores plain files, including signing keys. Write down the folder shown as `copy_folder` in
`config/hub.json`. Choosing no saves `false`. Remove that entry to ask again. Run `bin/hub setup --check`
to see the age of the last good copy. The timer runs at 11:30 UTC and catches up after downtime.

The job keeps the latest 14 days with copies and the last copy in each of the latest 8 weeks and 12 months with copies.
It removes older copies outside that set. Keep a separate copy of any day you need longer.

Each day holds the latest finished daily database, its picture files, uploads, wallpapers, films, installers,
settings, private rules, holds, handover, signing keys, user units and committed Git history.
Changes since that database may be missing. Keep separate copies of projects and uncommitted code.
AI sign-ins and device logins do not come back. Never edit a day, as unchanged files may share space.

A missing disk, another partition on the same drive, low space or a shared folder stops the job.
Keep at least 20 GB or 5% free after copying, whichever is larger. Use a folder you own with mode 700. Others must have no write access to its parent.
Some USB formats cannot keep permissions, make hard links or sync folders. Use a different disk.
Leave old days alone. Reconnect the right disk or free space elsewhere. For the default name check
`systemctl --user status agents-copy.service` (replace agents with your slug).

### Recover on a new computer

Use Bash in a fresh Linux home with Git, Python 3.12 and ionice. Keep workers off.
Mount your original trusted disk read-only if possible. Anyone who could change the script could also
change the checksums. Enter the full copy folder and a day before the fault. Stop at any error.

<!-- disk restore -->
```bash
(
set -eu
umask 077
cd "$HOME"
read -r -p 'Copy folder  ' disk
read -r -p 'Day YYYY-MM-DD  ' day
[[ $disk = /* && $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || exit 1
test ! -e agent-hub && test ! -L agent-hub || exit 1
mkdir hub-rescue
/usr/bin/python3 -I -B "$disk/$day/second_copy.py" "$disk" --restore "$day" "$HOME/hub-rescue"
git clone hub-rescue/hub.bundle agent-hub
saved=$(git bundle list-heads hub-rescue/hub.bundle HEAD)
test "$saved" = "$(git -C agent-hub rev-parse HEAD) HEAD"
git -C agent-hub log -1 --oneline
git -C agent-hub fsck --full
for name in config private data .work; do
    if test -d "hub-rescue/$name"; then cp -a "hub-rescue/$name" agent-hub/; fi
done
cd agent-hub
set -- data/backups/hub-????-??-??.sqlite3
test "$#" = 1 && test -s "$1" || exit 1
for file in data/hub.sqlite3{,-wal,-journal,-shm}; do
    test ! -e "$file" && test ! -L "$file" || exit 1
done
install -m 600 "$1" data/hub.sqlite3
)
```

Expect `Checked.` and one database in `~/agent-hub/data/backups`. Keep `~/hub-rescue`.
Review saved units, holds and sign-in. Restore projects at their old paths.
In `~/agent-hub/config/hub.json`, update `address` if the private URL changed.
Setup can start the copy timer before asking about workers. To keep it off, note the old path
and set `"copy_folder": false` in the restored settings. Put the path back and rerun setup only when the disk is ready.
After reviewing unfinished work and pending sends, run `cd ~/agent-hub` then `bin/hub setup`
to sign in again and set up services. Check your last chat and attachments. Never resend on a guess.
