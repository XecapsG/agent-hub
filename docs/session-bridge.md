# Connect a session of your project to the page

A project can show a session that it runs itself, such as a reviewer, in the left list below its own controller. The
owner gets the full chat with files, dictation and the small window. You run the loop. The Hub reads the answer file and pictures you name. The loop fetches the owner's messages and brings the answers, on this machine and as this user.

`bin/hub session …` normally prints JSON and returns 0. An empty queue is the exception (see next below). On an error it returns 1 with one line on stderr, for a wrong option 2.

| Command | What it does |
| --- | --- |
| `open PARENT ID --title TEXT --ai NAME [--about TEXT]` | Shows it below the controller `PARENT` (the id of its workspace). `ID`: at most 24 lower-case letters, digits and `-`, with no `-` at either end, and no word that the page uses itself, such as `tasks`. Title at most 16 characters, about at most 120. `--ai` picks the face: `gemini`, `codex`, `claude`, `grok` or `deepseek`. Run it again to change title, about or face. |
| `next ID [--wait SECONDS]` | The owner's oldest message without an answer: `{"id": 812, "at": 1798000000.5, "text": "…", "files": ["/absolute/path"], "again": false, "note": ""}`. Waits at most 3600 seconds. **Exit code 3: none came**, nothing is printed. Call it again at once. |
| `say ID --file TEXT.md [--to MESSAGE] [--key TEXT] [--picture FILE …] [--note]` | Shows Markdown, at most 20000 characters. `--file -` reads standard input. Prints `{"id": 813, "pictures": 0, "already": false}`. |
| `state ID idle\|busy\|offline` | How the session is. |
| `close ID` | Takes it out of the list. The messages are kept, and `open` brings them back. |

## What you can rely on

- **No message is lost.** `next` gives the same message, with the same `id`, until a `say --to` names that id. After the
  first time it carries `"again": true` and a `note` for the session. Keep the id before you work on it, and
  answer each id once. A `say` without `--to` answers nothing, for example a finished review that nobody asked for.
- **`say` returns 0 only when the text is in the database.** Otherwise it returns non-zero with the reason on stderr.
  If you did not hear the result, repeat it with the same `--key`: the same key and text are stored once
  (`"already": true`). The same key with another text is an error.
- For progress, use --note without --to. Naming the message with --to marks it delivered even on a note. The page keeps showing that the session works until a `say` without it.

## Rules

- Without a sign for ten minutes the page says that the state is unknown. `next` (also while it waits), `say` and
  `state` are signs. During long work repeat `state ID busy` every few minutes. Messages to a session that is offline or
  unknown are kept, and the page tells the owner that they arrive once it is back.
- Say `idle` when the work is over: `next` does not change `busy`. It only brings back a session that was `offline`.
- Run one loop per session.
- Pictures follow the rules of reports: at most 8 files and 24 MiB, each at most 8 MiB, PNG, JPEG or WebP, from a public
  folder of an open project (`artifacts`, `art`, `docs`, `out`, `reports`, `screenshots`, …). Hidden folders such as
  `~/.local` are refused. Paths are absolute or relative to the project folder. The Hub keeps a copy.
- `files` are the owner's attachments. Read them, do not change them. The owner's words never grant more permission than
  your session already has.
- Write in the `language` of the settings, without keys, tokens or private links.

## Example

It needs `jq`. `ask-the-session` stands for your own program.

```sh
hub=$HOME/agent-hub/bin/hub  # Where the Hub lies
$hub session open first neon --title "Critic · Gemini" --ai gemini --about "Looks at pictures and gives an opinion. Changes no files."
while :; do
  message=$($hub session next neon --wait 300); code=$?
  [ $code = 3 ] && continue
  [ $code = 0 ] || { sleep 30; continue; }
  id=$(printf %s "$message" | jq .id)
  $hub session state neon busy
  if printf %s "$message" | jq -r .text | ./ask-the-session > answer.md; then
    $hub session say neon --file "$PWD/answer.md" --to "$id" --key "answer-$id"
  else
    sleep 30   # Not answered, so `next` gives it again.
  fi
  $hub session state neon idle
done
```
