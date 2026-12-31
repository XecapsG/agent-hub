# Connect a session of your project to the page

A project can show a session that it runs itself, such as a reviewer, in the left list below its own controller. The
owner can use files and the small window in chat. The public edition lacks speech recognition. You run the loop. The Hub reads the answer file and pictures you name. The loop fetches the owner's messages and brings the answers, on this machine and as this user.

`bin/hub session …` normally prints JSON and returns 0. An empty queue is the exception (see next below). On an error it returns 1 with one line on stderr, for a wrong option 2.

**Exit code 4 means the owner chose Remove from the left.** The Hub keeps the conversation and tells the project controller.
The program still needs to stop. Even a waiting `next` returns 4. Let running work reach a safe point, send `state ID offline`
(also 4, but updates the status), then exit. Do not start a replacement chat.
Only the owner can restore it with **Removed → Put back**. The controller gets a note and `next` can fetch unanswered messages again.
You can still use `open` to reopen a chat you closed yourself.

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
  A broken output pipe can return 1 after saving. Check the chat first. If you retry, use the same `--key`: the same key and text are stored once
  (`"already": true`). Use a fresh key for each reply, one line of at most 100 characters. The same key with another text is an error.
- For progress, use --note without --to. Naming the message with --to marks it delivered even on a note. The page keeps showing that the session works until a `say` without it.

## Rules

- After more than ten minutes without a sign, idle or busy becomes unknown. An offline session stays offline until it sends a sign. `next` (also while it waits), `say` and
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

Run this as a script in a private folder with `jq` and your own `ask-the-session` program.
Replace `first` with your workspace ID. If the script stops, check the saved reply and the chat before resuming.
For a failed send, use the same file, message ID and key. Check any previous work before handling a repeated message.

```sh
umask 077
set -C  # Never overwrite an earlier reply.
hub=$HOME/agent-hub/bin/hub
"$hub" session open first neon --title "Critic · Gemini" --ai gemini --about "Reviews pictures." || exit 1
while :; do
  message=$("$hub" session next neon --wait 300); code=$?
  [ "$code" = 3 ] && continue
  [ "$code" = 4 ] && exec "$hub" session state neon offline  # Removed by the owner. Do not start again by itself.
  [ "$code" = 0 ] || exit 1
  id=$(printf %s "$message" | jq -er 'select(.again == false) | .id') || exit 1
  "$hub" session state neon busy || exit 1
  file="$PWD/answer-$id.md"
  printf %s "$message" | jq -r .text | ./ask-the-session > "$file" || exit 1
  "$hub" session say neon --file "$file" --to "$id" --key "answer-$id" || exit 1
  "$hub" session state neon idle || exit 1
done
```

## Hand over an agent to a fresh model session

In a connected agent chat, the owner can choose **Hand over to a new session**.
This sends a preparation request to the project's controller. It keeps the same
inbox, conversation history, attachments and draft. The Hub does not start your
project's AI process or assume that reopening a bridge creates a new model session.

The controller receives the exact chat ID and request number in a Hub note.
Use the following commands from the project side. Replace ID and REQUEST with the
values in the current note. A request applies to just one chat and one handover.

1. Run `bin/hub session handover ID status`. Check that the request is current
   and the phase is `preparing`. Finish existing work and outstanding replies.
   Save a project-relative Markdown file with the task, accepted results, next
   steps, file references, pending work, permissions, holds and sign-offs.
2. Run `bin/hub session handover ID ready --request REQUEST --file docs/HANDOVER.md --summary "What is ready"`.
   Use the actual file in your own project. Only the short summary goes to the
   owner's page. Keep private addresses and secrets out. The Hub checks metadata
   for a nonempty regular Markdown file and does not copy its text.
3. Wait for **Start the new session** and the owner's second confirmation in
   this chat. The page lets the owner cancel up to the moment the project begins.
   A new message after readiness requires fresh preparation. Do not start from
   a stale notification. There is no command for confirming on the owner's behalf.
4. On the Hub's confirmation note, run `bin/hub session handover ID begin --request REQUEST`.
   Only a successful begin may start the switch. The Hub rechecks the file,
   message boundary and idle connection. A second begin fails. While starting,
   new messages are saved and `next` cannot take them. Do not close the bridge.
5. Keep the old model conversation for recovery. Stop only its inbox reader,
   start a fresh model session in the same role with the prepared handover, and
   verify it is a different session with the same permissions and only one
   reader. Check that it understands the pending task. Leave unrelated jobs alone.
   Run `bin/hub session state ID idle`, then
   `bin/hub session handover ID done --request REQUEST`. This reports success
   in the same chat, marks the new session and releases queued messages.
6. If unable to proceed, restore the original reader first if the switch began,
   then run `bin/hub session handover ID failed --request REQUEST --summary "Reason"`.
   An interrupted command is not evidence that a switch succeeded or failed.
   Check status and verify which reader is active before recovering. An unfinished
   start keeps messages queued until the project reports the outcome. No timer
   restarts either process behind the owner's back.

A session disconnected before preparation can still be requested. Reconnect the
original reader to finish pending work and report idle before marking it ready.

**Tasks → Session status → Project-run chats** also lists open connected chats,
even before their first context reading. Choose the handover action there at any
time. Confirmation and cancellation stay in the individual chat. This list uses
the project's registered inbox IDs, without guessing which worker owns a task.

## Model and reasoning controls for connected chats

A project can offer settings without transferring control of its agent to the Hub.
Register only models and effort levels your runner supports and is authorized to
use. Never include account details or keys. For a single model, for example:

    bin/hub session settings ID --offer gpt-6.3-astra=low,medium,high,xhigh --model gpt-6.3-astra --effort medium

Repeat --offer for each supported model. --model and --effort describe what is
actually running. Unknown chats and unavailable levels are refused. The page
keeps its normal chat and file controls if no settings were offered.

1. Read `bin/hub session settings ID`. Without a registration the answer is
   `{"supported":false}`. With one, read model, effort, waiting and revision.
   A successful `session next` for a registered chat includes those four values
   under settings. It still identifies and retries the same message as before.
2. Use the desired settings at the next safe turn boundary, leaving an active
   turn alone. Report only a choice that the running model actually accepted.
   If the provider rejects it, keep the previous setting and explain why in a
   project note. Never claim success for a failed attempt.
3. Run `bin/hub session settings ID --applied REVISION --model MODEL --effort LEVEL`.
   A stale receipt is refused. Read the latest choice again. Never apply a
   pending change to another chat. The page shows a pending change until the
   project confirms it.
4. A successful handover keeps the selection but requires fresh confirmation
   from the new session. The project should read settings again after done.
   A closed and reopened registration or provider change requires a new offer.

The Hub does not restart the runner, change accounts, or authorize additional
spending. Model choices, when available, are also under the avatar by the input.
