# From a fresh copy to the first chat

You need a Linux computer with Git, Python 3.12 or newer at `/usr/bin/python3`, and an account at an AI provider. **A chat needs Claude today**, see [the table of providers](providers.md). The Hub
brings no AI and sells none: it uses your own accounts, under the terms and at the costs of each provider.

## Browser

Use HTTPS and a current browser. The page targets Chrome or Android System WebView 100+, Safari 15.4+ (iOS 15.4+) or Firefox 105+.
On Android, check WebView separately in Google Play. On iPhone, update iOS.
Older versions may show a blank page or fail to open a chat. If the device cannot update, use another device.

## With the assistant

    bin/hub setup

Choose your language, name, projects folder and page address. Setup offers to sign you in to the AI programs you installed.
**Only Claude can run chats.** If setup skips the first project, install Claude Code, sign in and run `bin/hub setup` again.
You can skip the other accounts.

Setup asks before it writes the settings and starts services. Without systemd, run each command it prints in a separate terminal
and keep those terminals open. Once the page is running, open the sign-in link. For a fresh link, run `bin/hub login`.
Setup installs no packages. You can stop with Ctrl+C and run it again to continue. Run `bin/hub setup --check` for a read-only check.
Use `bin/hub setup claude` to connect just Claude.

On Windows it is `bin\hub.cmd setup`, and it is being tried. There is no systemd, so [a small supervisor](../controller/services.py) keeps the page and the chats running,
and a file in the startup folder of your account starts it after the sign-in. What they print lies in `.work\services`. Inside of WSL 2 it is the same as on Linux. The check
then also says when systemd is off there, and when the folder lies on a Windows drive. Services do not keep WSL running: [the README](../README.md#on-windows) says what that means.

You still do by hand:

- install the program of each AI, from its official page
- sign in, in the terminal or in your browser, when that program asks
- `loginctl enable-linger`, if the Hub should go on after you log out

## By hand

1. **The AI.** Install [Claude Code](https://code.claude.com/docs/en/setup), then run `claude auth login`. `claude auth status` ends with exit code 0 when you are signed in. The
   program has to lie in `~/.local/bin`, `/usr/local/bin` or `/usr/bin`, because services do not know the PATH of your terminal.
2. **The settings.** `cp config/example.json config/hub.json`. Put your own name into `owners`, as the only one. Each row of `workspaces` is one project: an `id`, a `title` and its `folder`,
   written from your home folder, such as `code/first-project`. Make the folder if it is not there. If your projects live in a subfolder like `code`, set `project_root` to its full path
   (it ends with `/code` then): Files, Git, MCP tools, Load, Storage and Usage all look directly under `project_root` (empty means your home folder).
3. **The services.** Use `hub.service` and `seat@.service` in `config/units` for the page and chats. Change `%h/agent-hub` in both if the Hub lies elsewhere.
   For a second Hub, choose a free port in `address` and a different `slug` in `config/hub.json`. Replace `agents` below with that slug.
   Run the whole block together. It stops if a service file already exists.

       (
         set -eC
         mkdir -p ~/.config/systemd/user
         cat config/units/hub.service > ~/.config/systemd/user/agents-hub.service
         cat config/units/seat@.service > ~/.config/systemd/user/agents-seat@.service
         systemctl --user daemon-reload
         systemctl --user enable --now agents-hub agents-seat@host agents-seat@first
       )

   `host` is the chat of the Hub itself, which sets up the projects that you ask for on the page. `first` is the `id` from the settings. A chat that you start like this
   writes first and uses quota for it. To let them wait for you, do this before their first start: `mkdir -p .work/seats/host .work/seats/first && touch .work/seats/host/quiet .work/seats/first/quiet`.
4. **The page.** `bin/hub login` prints a link for your browser. [security.md](security.md) says how to reach the Hub from other computers.

Without systemd, use the same quiet files above if you want the chats to wait. Keep each command running in a separate terminal in the Hub
folder, then use one more for `bin/hub login`. If you used setup, use the commands it printed.

    bin/hub serve
    /usr/bin/python3 -B -m controller.desk host
    /usr/bin/python3 -B -m controller.desk first

Replace `first` with your project ID. Repeat the last command for each further project with its own ID.

## What a chat may do

A controller runs as you, with Claude Code in its permission mode `auto`: it changes files and runs commands by itself, and Claude Code checks each step. Nobody asks you and nobody
approves for you. What the check refuses is not done. Administrator commands (`sudo`, `su`, `pkexec`, `doas`) are refused outright. It uses the quota of your
Claude account, with Opus 5.6 at `xhigh` unless you choose another model in the settings of the chat.

## Your first message

Choose your project by name at the top of the page. A chat opened by setup waits for you. Try “What is in this folder? Please only read.”
The first reply can take longer while Claude reads the project brief. This uses your account.
If the chat says it is offline, check the chat terminal or the service for that project. A saved message can still arrive when it reconnects.
If no chat opened, run `bin/hub setup --check` in the Hub folder. Check that Claude Code is installed and signed in.
After fixing that, run the full `bin/hub setup` again. Signing in to Codex or Gemini alone cannot start a chat.

## The task board

For a first task, ask in the project chat, “Add a task called Review the project notes. Leave it queued.”
Open Tasks and look under the project name once the controller has updated the board.

Each project keeps its tasks in `agents/board.json` in its own folder. (`agents` is `slug` in the settings.) The controller writes the file and the page only reads it. The page records a request. Setup or the host controller running bin/hub project open ID creates the first board and keeps any existing one. The smallest one is `{"tasks": [], "events": []}`. `agents/BOARD.md` beside it explains every field, from the template `controller/briefs/board.md`.

## Signing in twice

Signing in to the Hub lets a browser in, see [security.md](security.md). Signing in to an AI lets this server use your account. The second happens only between you and the
provider's own program. The Hub asks that program for its exit code and never sees a password, code or token. One key is different: DeepSeek has no program to sign
in with, so `bin/hub setup deepseek` keeps the key in `~/.config/SLUG-hub/deepseek.key`, which only you can read. Replace `SLUG` with your `slug` (default `agents`). The server never opens that file. Separate processes read it for balance checks and, if enabled, [translation](language.md). OpenCode can use the same file. For the default slug use `"apiKey": "{file:~/.config/agents-hub/deepseek.key}"`.

## Update or remove the Hub

Use your own account in the Hub folder. Wait for work to finish in every chat. Keep a private backup of your settings, data and project folders.
For a consistent file copy, stop the page and all chats first.
If you enabled daily copies, stop the timer before updating and wait for any running copy to finish.
Use `systemctl --user stop agents-copy.timer` and, after updating, `systemctl --user start agents-copy.timer`. Keep the whole data folder together.

**Find your services.** These examples use the default name `agents`. If you changed `slug`, use that name instead.
Check both lists for the page and every chat, including the Hub chat, project chats and any stopped services set to start at login.

    systemctl --user list-units --all 'agents-hub.service' 'agents-seat@*.service' 'agents-copy.timer' 'agents-copy.service'
    systemctl --user list-unit-files 'agents-hub.service' 'agents-seat@*.service' 'agents-copy.timer' 'agents-copy.service'

Use the actual names from those lists in place of the examples below. Include only this installation.
Without systemd, press Ctrl+C in each chat terminal and the page terminal. Keep the start commands printed by setup.

**Update.** Check `git status` and save any local edits first. Run `git pull --ff-only`. If Git stops, keep your changes and resolve the problem before restarting.
The public copy leaves `config/hub.json`, `config/stand-in.json` and `data/` alone. Your chats and device list stay in the database.
Git does not update installed service files. Compare them with `config/units` and keep your own paths. After unit changes run `systemctl --user daemon-reload`.
Then restart the page and each chat you were running, or repeat the terminal commands.

    systemctl --user restart agents-hub.service agents-seat@host.service agents-seat@first.service

**Remove from use.** Stop any forwarding you set up for this Hub. For services, stop and disable each instance before moving the unit files.
If you enabled daily copies, stop the timer first. Wait for any running copy to finish.

    systemctl --user disable --now agents-copy.timer
    systemctl --user is-active agents-copy.service

For the page and chats, use your own list.

    systemctl --user disable --now agents-seat@host.service agents-seat@first.service agents-hub.service

Run both lists again. Check for running or enabled instances. Once none remain, move this Hub's `agents-hub.service` and `agents-seat@.service`
and, if installed, `agents-copy.timer` and `agents-copy.service`
from `~/.config/systemd/user/` (or your own systemd user folder) into your private backup. Run `systemctl --user daemon-reload` and check both lists again.
Keep the Hub folder, including `.work/`, private. Project boards, AI sign-ins and any separate DeepSeek key stay in place.
