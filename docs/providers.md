# The AI providers, and how to add one

`hub/providers.py` holds one row for each provider. The page Settings → Access → AI accounts, `bin/hub setup`, the usage numbers, the rules and the seats all read it.

| Provider | In the Hub | Program | Official install page | Sign in | How the Hub sees it | Quota |
|---|---|---|---|---|---|---|
| Claude | **runs chats** and helps | `claude` | [Claude Code](https://code.claude.com/docs/en/setup) | `claude auth login` | `claude auth status` | from its own sessions |
| Codex | **runs chats** and helps | `codex` | [Codex](https://github.com/openai/codex) | `codex login --device-auth` | its app-server, or `codex login status` | from its app-server |
| Gemini | helps | `agy` | [Antigravity](https://antigravity.google/docs/getting-started) | `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 agy login --no-browser` | `agy login --status` | `agy usage --json` |
| Grok | helps | `grok-xai` or `grok` | [Grok Build](https://docs.x.ai/build/overview) | `grok-xai login --device-auth` or `grok login --device-auth` | cannot be asked | typed in by you |
| DeepSeek | helps, paid by use | `opencode`, optional | [OpenCode](https://opencode.ai/docs/) | `bin/hub setup deepseek` | asks for the balance | the balance |

- The setup assistant needs Claude Code for the first project. On the page, New project can start an eligible project with either controller.
- The owner chooses the controller for each eligible workspace. The Hub runs Claude Code through `controller/desk.py` and Codex through `controller/stand_in.py`. Both hold the controller role while on duty.
- The project and its active permissions determine what a controller may do. An eligible project added through the Hub can give Codex direct access by default. A workspace listed in `config/hub.json` needs an entry in `config/stand-in.json` for Codex. `demo/config/stand-in.json` shows such entries. An entry without `full` blocks a switch to Codex. The page shows access before you switch. The default full role uses `"list": true` and checks `ops/closed-paths.txt`. Project holds and review rules still apply.
- **Helps:** a controller starts the program for a piece of work, or a project connects a session of it to the page, see [session-bridge.md](session-bridge.md).

An account is not installed, signed out, ready, used up, or unknown. Unknown is an honest answer: a program that hangs or answers something else never counts as signed in or signed out.

## Add a provider

1. Add a `Provider` row in `hub/providers.py`. Every field is explained there. With `role=HELPER` that is enough for the card, for setup and for sessions that a project connects.
   - `status`: only a command whose documentation says that exit code 0 means signed in and 1 signed out. Nobody reads its output, because it may name the account. Without such a command leave it empty.
   - `install` and `guide`: official pages. The Hub never runs an installer.
   - `places`: folders where its installer puts the program, if not `~/.local/bin`. Add them to the `PATH` in `config/units` as well.
2. What is left of its quota: a function in `hub/metering.py` that returns `window(...)` rows, stored under the name in `reading`. Use numbers only, from a command or a file that the provider documents.
3. Its figure: `titles` and `avatar` in `hub/static/faces.js` and pictures named after `maker`. Without them the page shows a letter.
4. The Chinese page needs the sentences of the row in `hub/static/chinese.js`, see [language.md](language.md).
5. `python3 -B -m unittest discover -s tests`

A provider that can **run chats** needs more than a row: a class like `Desk` that keeps one lasting session, hands it the messages of the owner, and marks what has arrived. Then set
`role=CONTROLLER` and let `controller/desk.py` choose it. There is no plug-in system on purpose.
