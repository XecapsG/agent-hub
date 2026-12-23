# Agent Hub

[中文](README.zh.md)

One page for all the AI agents that work on your own server.

![A chat with the controller of a project. On the left are its helpers and how long they have been busy, at the top the accounts and all projects](docs/pictures/chat.webp)

Each project has one AI you talk to, its **controller**. It hands work to helpers, keeps the task board, and asks you when something is yours
to decide. So with several projects running at once you can see:

- who is working right now, on what, and with which model
- what is waiting for your answer
- what was finished since you last looked
- how much is left of each AI account, and which project uses it
- what keeps the computer busy

## Try it in one minute

You need Linux and Python 3.12. There is nothing to install, and no account is asked for.

```
git clone https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin/hub demo
```

Open `http://127.0.0.1:8190`. `--port 8191` takes another port. If the demo runs on a remote server, run
`ssh -L 8190:127.0.0.1:8190 you@server` on your own computer first and open the same address there.

It is the whole Hub with invented projects, chats and numbers. Answers come from a script. It connects to no AI, account or network. Ctrl+C ends
it and removes its files. All pictures on this page show the demo.

## What it does

### Chats that stay

Every project has one lasting chat with its controller. You can send files and pictures, and add something while it is still working. The
helpers it has started are listed under it. Click the face beside the message box to change the model and the reasoning effort.

Controllers run on Claude Code. A project can also show sessions of other AIs that it runs itself, such as a reviewer on Gemini or Grok:
[docs/session-bridge.md](docs/session-bridge.md).

### Who is doing what

The task page puts all projects one below the other: the controller's own words on where things stand, the task counts, and everyone who is
working, each with task, model, effort and start time. When there is no sign of who is on a task, the page says so and does not guess.

![The task overview of a project, with four agents at work, their models and efforts, and a question that is waiting](docs/pictures/tasks.webp)

### Decisions in one list

Questions from the AIs do not get lost in a chat. Each one says why it matters, what it costs, what goes on until you answer, and which option
the controller recommends. Pick one, write your own answer, ask something back, or put it off. An unanswered question never counts as a yes.

![A question with two options, one of them recommended, and a note that the other one costs money](docs/pictures/decisions.webp)

### Reports, and a chat that comes along

When something big is done, the controller writes a short report with pictures. A second list shows what you asked for and which tasks came of
it. The small round helper opens a mini chat on any page, so you can talk about a report while you look at it.

For pictures there is a page of its own: variants side by side, with buttons to choose one, send it back or discuss it.

![The list of reports, with a mini chat with another project's controller open on top](docs/pictures/reports.webp)

### The brief, and somebody to stand in

Each controller keeps a brief: goal, progress, next steps, what you decided and what must not be touched. The page adds what it can read
itself, such as open tasks and versions, and says when the brief is out of date.

- **A session gets long.** The page marks it and prepares the message that asks the controller for a handover. You decide when to switch.
- **The Claude account runs out.** One click lets Codex stand in. It reads the brief first and works on a copy of the project, on a branch of
  its own. It cannot merge, deploy or publish. When Claude is back, it gets a summary of what happened.

![Codex standing in as controller of a project, with a button to bring Claude back](docs/pictures/stand-in.webp)

### What is left of each account

Limits and reset times per account, and whether you are using it faster than the week passes. Below that, tokens by project for the last hour,
day or week. The numbers come from what the AI programs record on this computer. The Hub takes only counts, times, model names and folders from
those records, never the text. For Grok you enter the reading yourself.

![Quota cards for Claude, Codex, Gemini, Grok and DeepSeek](docs/pictures/usage.webp)

### What each project does to the computer

CPU, memory and NVIDIA GPU by project, with the last hour as a line, and a list of jobs that may be stuck. `bin/heavy COMMAND` puts builds and
tests into a queue, so ten agents do not start ten builds at once.

![Load of the computer by project: CPU, memory, GPU compute and GPU memory](docs/pictures/computer.webp)

### New projects from the page

Write down what you want to build and choose a folder. The controller of the server then sets up the workspace and gives it a controller of
its own. "New agent" asks a controller for another worker.

### Your own look

Six wallpapers, for the whole Hub, one project or a single chat, or a new one each day. How bright they are and how much of them shows through
the page is up to you. The wallpapers are landscapes made for this project with OpenAI's image generation, from written descriptions, and come under the same licence. The page is in English, and one click in the settings switches it to Chinese.

![The settings: language, wallpapers, brightness and transparency](docs/pictures/wallpapers.webp)

### On the phone

It is the same page with everything in it. A device signs in once, by link, QR code or a short code, and stays signed in until you remove it.

<p align="center">
  <img src="docs/pictures/phone-chat.webp" width="300" alt="A chat on the phone, with a before and after picture and a table">
  &nbsp;&nbsp;
  <img src="docs/pictures/phone-decisions.webp" width="300" alt="A decision on the phone, with a picture of the three options">
</p>

## Use it for your own projects

**This is not finished.** The demo works today. The set-up for your own projects is still being worked on, and a guided `bin/hub setup` will
follow as an update. Until then:

- **Works:** the page with your projects, signing in, the load of the computer, usage, plans.
- **Does not work yet:** the chat with the controller of the server itself (`host`), and so new projects from the page. A project whose folder
  is not directly in your home folder keeps the Hub from starting.
- **Not tried on a second server yet:** the chats of your projects.

If you want to look at it already, you should be comfortable in a terminal.

1. Copy `config/example.json` to `config/hub.json`. Put your name into `owners` and your projects into `workspaces`. `folder` is the name of a
   folder directly in your home folder.
2. Run `bin/hub serve`.
3. Run `bin/hub login` in a second terminal and open its link. The Hub remembers this browser.
4. A project's controller needs [Claude Code](https://code.claude.com/docs), signed in, at `~/.local/bin/claude`. Read this before you start one:

   - It begins a turn at once and uses the quota of your Claude account, by default with Opus 5.6 at effort `xhigh`. You can change both on the
     page.
   - It works in the permission mode `auto`: nobody is asked before a command runs. Only `sudo`, `su`, `pkexec` and `doas` are always refused.

   ```
   python3 -B -m controller.desk first
   ```

   `first` is the `id` of the workspace. The controller runs as long as this command does.
5. Codex is needed only if you want it to stand in. A Codex session that the Hub's own tools open for a configured project has full access to
   your files, not just to the project's folder. For the stand-in, write `config/stand-in.json`. It names the files that Codex must not see, project by project. The demo has an example in
   `demo/config/stand-in.json`. A project that is not in it gets no stand-in.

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
 controller.desk ID ─────  starts ──▶ Claude Code, or Codex standing in
 one process per chat                 in the folder of the project
```

- The server uses only the Python standard library, and one SQLite file holds everything except attachments.
- The page is plain HTML, CSS and JavaScript. There is no build step, and nothing is loaded from other sites.
- The page and the chats are separate processes. You can restart the page while the AIs go on working.
- Each project keeps its own task board, `agents/board.json` in its folder. The page reads it and never writes to it.

Run the tests with `python3 -m unittest discover -s tests`.

## Security

Anyone who is signed in can do, through the AIs, whatever your account can do. So the Hub never listens on the network by itself. It is
reachable on the server only, until you put Tailscale, an SSH tunnel or a proxy with HTTPS in front of it.

Read [docs/security.md](docs/security.md) before you do that. It also says what to do when a device is lost.

## What is missing

- **The guided set-up** for your own projects, see [above](#use-it-for-your-own-projects).
- **Voice input.** The page can record and has the button, but the speech recognition that belongs to it is not part of this version.
- **More people.** It is made for one person per server.
- **Drawn characters.** Every AI has one simple face for now.
- **Other systems.** It has been tried on one Linux server, with Chrome.

## Language

The page, the demo, the terminal and the code are in English. The page and the demo also speak Chinese (`bin/hub demo --lang zh`).
[docs/language.md](docs/language.md) explains how that works.

## Licence

[MIT](LICENSE). Claude, Codex, Gemini, Grok and DeepSeek are names of their makers. This project is not connected with them.
