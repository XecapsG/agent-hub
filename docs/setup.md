# From a fresh copy to the first chat

You need a Linux computer with Git, Python 3.12 or newer at `/usr/bin/python3`, and an account at an AI provider. **A chat needs Claude today**, see [the table of providers](providers.md). The Hub
brings no AI and sells none: it uses your own accounts, under the terms and at the costs of each provider.

## With the assistant

    bin/hub setup

It looks at the computer, asks for your name, the language and the folder of your projects, helps you to sign in to each AI, makes the first project, starts everything
and prints the link that lets your browser in. It asks before each change and shows what it will write. It installs nothing. Stop it with Ctrl+C
whenever you like: the next run does what is still missing. `bin/hub setup claude` connects one AI only, `bin/hub setup --check` changes nothing.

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
3. **The services.** `config/units` holds two templates. Change `%h/agent-hub` in both if the Hub lies elsewhere.

       mkdir -p ~/.config/systemd/user
       cp config/units/hub.service ~/.config/systemd/user/agents-hub.service
       cp config/units/seat@.service ~/.config/systemd/user/agents-seat@.service
       systemctl --user daemon-reload
       systemctl --user enable --now agents-hub agents-seat@host agents-seat@first

   `host` is the chat of the Hub itself, which sets up the projects that you ask for on the page. `first` is the `id` from the settings. A chat that you start like this
   writes first and uses quota for it. To let them wait for you, do this before their first start: `mkdir -p .work/seats/host .work/seats/first && touch .work/seats/host/quiet .work/seats/first/quiet`.
4. **The page.** `bin/hub login` prints a link for your browser. [security.md](security.md) says how to reach the Hub from other computers.

Without systemd, keep `bin/hub serve` and one `python3 -B -m controller.desk first` for each chat running in terminals, from the folder of the Hub.

## What a chat may do

A controller runs as you, with Claude Code in its permission mode `auto`: it changes files and runs commands by itself, and Claude Code checks each step. Nobody asks you and nobody
approves for you. What the check refuses is not done. Administrator commands (`sudo`, `su`, `pkexec`, `doas`) are refused outright. It uses the quota of your
Claude account, with Opus 5.6 at `xhigh` unless you choose another model in the settings of the chat.

## The task board

Each project keeps its tasks in `agents/board.json` in its own folder. (`agents` is `slug` in the settings.) The controller writes the file and the page only reads it. Setup and the page make the first one, never over a file
that is there. The smallest one is `{"tasks": [], "events": []}`. `agents/BOARD.md` beside it explains every field, from the template `controller/briefs/board.md`.

## Signing in twice

Signing in to the Hub lets a browser in, see [security.md](security.md). Signing in to an AI lets this server use your account. The second happens only between you and the
provider's own program. The Hub asks that program for its exit code and never sees a password, code or token. One key is different: DeepSeek has no program to sign
in with, so `bin/hub setup deepseek` keeps the key in `~/.config/agents-hub/deepseek.key`, which only you can read. The server never opens that file. A short process of its own reads it to
ask DeepSeek for the balance. OpenCode can use the same file: `"apiKey": "{file:~/.config/agents-hub/deepseek.key}"`.
