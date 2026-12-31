# What is new

[中文](CHANGELOG.zh.md)

The newest comes first, dates in UTC. Before updating, follow [the setup guide](docs/setup.md#update-or-remove-the-hub) for backups and stopping all chats. For a Git checkout with user services, run `git pull --ff-only` in the folder of the Hub. Then restart the page with
`systemctl --user restart agents-hub` and restart each chat you stopped, for example `systemctl --user restart agents-seat@host`
("agents" is `slug` in your settings). On Windows run `bin\hub.cmd stop` before `git pull --ff-only` and `bin\hub.cmd start` after it. Your chats, questions, pictures and settings stay: Git does not touch `data/` and `config/hub.json`.

## 31 December 2026: take your words back, put a chat away, a lighter server

- Follow **Your own words** back to the original message. Choose **Take back** for one project. An unread copy stays undelivered. If the controller already received it, the Hub tells it to stop. Completed work stays.
- Open **••• → Remove from the left** for a [chat run by a project](docs/session-bridge.md). **Removed → Put back** restores the conversation. Removing the chat leaves the program for the project controller to stop.
- **Restore picture** brings back the wallpaper group even if you deleted its last picture.
- Try the blue cape message and **Critic · Gemini** in Pixel Game, in the demo or its static export. Export works without Codex installed.
- Several open devices and chats cost the server less: it shares what it has read and skips what has not changed.

## 30 December 2026: Codex can lead, clearer tasks, locks you can open

**Before you update:** new pictures in chats and reports are now files under `data/objects`, and older versions cannot read them. Back up the whole `data/` folder first. Then stop the page and all chats, update, and start them again together. See [picture files](docs/picture-files.md).

**New**

- **Codex can lead a project** just as Claude does. In a project you added, it edits files directly and runs programs by default, so look at the access shown before you switch. A line on every page says when a controller is gone or its account is nearly empty, with a button to switch.
- **Tasks** shows one task for each thing you asked for, with its plan, the current step, a rough time and the result. People and tasks are counted apart. If nothing moves, the page says why.
- **Settings → Access** shows which places are closed to Codex, who closed them and why. Only you can open one. Sign-in files start closed.
- **Keep going by itself:** a switch for each project, off at first. Open the project in Tasks, then **More about the people**. When work is left and nobody works, the Hub wakes the controller with a short message. This uses quota.
- **Effort:** open a task to choose the reasoning effort for it alone.
- **Pass on your words:** what you tell one controller about another project reaches that project's chat with a mark that only the Hub gives, so you say it once.
- **Quota:** enter an earlier reset. The Codex card estimates what will be left at the reset.
- **Search** also finds messages, decisions and reports.
- **Translation** can use DeepSeek V4.1 Flash alone, with a key of its own.
- `python3 -I -B tools/restore_drill.py` practises five recoveries with invented data.
- **On Windows without WSL** Codex cannot lead a project, pictures stay in the database, and the recovery practice is missing.

**Better**

- The chat opens first and the rest loads when it is needed. Typing stays quick in long chats.
- An answer names the messages it replies to.
- Tasks shows how long each session has worked, how often its context was shortened, and who is due for a change.
- A translation shows its good parts at once. A doubtful paragraph shows the original beside it.
- Settings is a short list and opens one part at a time.
- A report needs something you can open. The morning report is much shorter.

**Repaired**

- When Codex refuses a message or its quota is empty, the Hub tries again by itself after 1, 3 and 10 minutes.
- A chat takes over changed rules without a new start, and keeps its tasks after its context was shortened.
- A decision card shows one arrow, not two.

## 27 December 2026: new sessions, quota goals and a full disk

**New**

- **A new session for a tired chat:** after ten shortened contexts the controller writes a handover and runs `bin/hub session ready`. The chat then shows "Start the new session". Nothing changes without your tap, the old conversation is kept, and it comes back if the new one does not start.
- **Quota goals:** say by when a quota should be used up and how much to keep. The page tells you whether the pace fits. You can also give each project a share of the week.
- **When a quota is back,** a chat that was cut off by it goes on by itself, once.
- **Storage** shows which folder grew since yesterday and in seven days.
- **Git:** tap a file to see its changed lines. Closed files stay closed, and what looks like a secret is covered.
- **Group,** off at first (`bin/hub plugin group on`): open issues and pull requests of a public GitHub repository, read only. See [working together](docs/groups.md).
- A command on a decision card names the computer it is for. Incomplete questions go back to their writer.
- **Many agents at once:** shorter rows, model and effort where they are known, the quiet ones first, the ended ones folded.
- The Sessions page says when a chat still runs older code.

**Repaired**

- **Full disk:** a message, a draft and an upload survive it, you are told what is wrong, and you hear of it before it happens.
- Short reports and translations: the check now catches more sentences that turn a result round.

## 26 December 2026, night: search, Stop, travel and a year of data

**New**

- Search takes words in any order, and Back returns to your results.
- An address on a decision card is a link. A question about a command must bring the command along.
- When clocks go back, the page tells the two equal hours apart.
- A project can work in its own language: with its id in `as_is` of `config/hub.json` nothing of it is translated. A project with its own `code` module can also set `language`, which its instructions and shifts then use.

**Repaired**

- **Stop:** a message you stopped no longer starts after a restart, and a second Stop does not free the first one. A daily request of the Hub no longer takes Stop away from your message. When a newer message already waits, Stop ends only the running answer, and the waiting one starts next.
- **Send and Stop** were tried in every order of events, with crashes, restarts and a busy database. A message sent while a turn is being stopped goes into the next one.
- **Tasks:** a task no longer names a helper that only started at the same time, and a renamed or reused helper takes its new task with it.
- **Undo** stays when refreshing the page fails.
- **Quota** is read by the server's time, even if the clock of your phone is wrong.
- **Morning report:** it counts the work of its own hours and asks again only what is still open.
- A new sign-in link hides the old code on other open pages. You can paste the whole link where the code goes.
- After a project folder has moved, an old page no longer opens files of the folder that took its place. A private project stays private behind a link.
- Error texts say what is known and what to do next.
- **Shifts:** a crash or a full limit in the middle of a change loses no open order, and the bar says since when Claude or Codex is on duty.
- **Machine:** numbers stay right with a full disk, an unreadable GPU, after sleep and inside a container.
- **Chat:** a message the server refused is not sent a second time. An error at the end of a very long answer is no longer cut off.
- **After a restart** an order that was already answered no longer counts as open, and work that was cut off is named once.
- **Decisions:** after "Ask first" the next answer starts without your old choice.
- **Daily copy:** a database copy with an unfinished journal beside it no longer counts as good, and does not push out an older good one.

**Better**

- With a year of data the task list and the short quota report answer more than ten times faster.
- The microphone buttons are gone from this edition, because it has no speech recognition.
- The README says more exactly what the demo leaves out, what Codex may read and what happens without a network.

## 26 December 2026, evening: two devices, a weak line and New Year

Several hundred repairs, found by made-up weeks, broken lines and full disks, and by reading every part again.

**New**

- Storage says how many days the disk will last and which project grows fastest. It warns before the disk is full.
- A project can put links of its own into the list on the left.
- Setup offers a checked daily copy of the Hub on another disk. The README says how to come back from it on a new computer.
- The page says when a browser is too old for it, and works with Chrome 100, Safari 15.4 and Firefox 105 or newer.

**Repaired**

- **Two devices or an old page:** a page from yesterday no longer brings back an old model, reopens a closed request or cancels a new sign-in link.
- **Nothing is made twice** when the answer of the server gets lost: tasks, rules, requests and questions.
- **A weak line:** the page opens sooner, a chat finds another way after a few seconds, and a restart of the Hub does not disturb it.
- **Undo** gives you the full time, brings back your words, and also works when one of several answers was refused.
- **Quota:** a week that starts over early shows at once. An old reading no longer comes back, and no warning comes twice.
- **Translation** is asked again when a "not", a limit, a unit, a file name or a question gets lost. If a doubt stays, the original stands beside it.
- **Dates** keep their year around New Year, and hours are clear when the clocks change.
- A folder whose files come and go is measured all the same.
- Setup finds a busy port, a missing service manager and an AI program that the services cannot see, and says what to do.
- A sudden stop, a full disk or a locked database no longer leaves half a file or half an answer.

**Better**

- Pages ask the database only for what they show, and long chats need less memory. A phone loads only the pictures you look at.
- On small tablets every view fits, and buttons are large enough for a finger.
- The pages use the same word for the same thing more often. The word list is part of the source.

## 26 December 2026: chats, decisions, the dashboard and a self-check

**New**

- `python3 tools/self_check.py` compares what the page says with what really runs on the computer, and names every difference. It changes nothing.

**Repaired**

- The page says "unknown" where it could not look, instead of "nobody" or an old number. Codex workers without a name show up too.
- A chat that falls silent while others still talk connects again by itself. A message you stopped no longer looks sent, and one unreadable project folder no longer hides the others.
- When a project becomes private, saved file and branch names disappear at once, and its words go only to the AI you allowed.
- **Stop** works right after Send and during a long reply. It leaves the next message in the queue. In the terminal, two answers typed in quick succession both get through.
- After a restart, the chat can tell a new message from an older one. Garbled text or a clock change no longer stalls the chat.
- Codex keeps its handover note if the database is busy. You can bring Claude back even if settings changed. The Claude-only rule follows a project under all its names.
- You can ask a quick question even when the controller is offline. A failed start leaves a chat you can archive.
- On the Decisions page, a quick retry no longer sends a question twice. Undo keeps your words and language.
- Translation follows the privacy rules of the chat that asked, even in briefs and morning reports. It checks for lost English names and a missing “not”.
- A copied tab keeps its own draft. Attachments survive a lost connection, and an upload for an old chat stays out of a new one.
- Dictation keeps the last words if your phone locks after you press Stop or Send. It keeps spaces in commands and picks up edits made while you speak.
- On phones that cannot save WebP, photos use JPEG. Small and very large PNGs have previews again. You can close a picture or a mini chat and get back to your work.

**Better**

- The top bar keeps free GPU memory and low quota in view. Text stands out on bright wallpapers. Cards wrap, and you can read the full goal and latest report in a brief.
- Keyboard focus stays in place when lists refresh. Screen readers announce new messages and counts. The workspace switcher still signals news when faces are hidden.
- The number on Tasks counts the agents at work, the same as below each workspace, and each agent stands beside its task. General rules come first. Session cards show the length of each chat and any compactions the Hub saw.
- Reports cover the right day. Usage goes to the right project. Quotas and suggestions to switch AIs use the time of the reading, even after a clock change.
- The dashboard flags missing sensors and failed services. Git skips unreadable folders and hides branch names for Claude-only projects. A plain terminal pane no longer looks like a disconnected agent.
- Setup checks that services can run each AI. Without systemd it shows the command to start a chat by hand. The sign-in page keeps project names private.

**Correction** The update of 25 December 2026 added 178 tests. Its commit message said 260 by mistake.

## 25 December 2026: chats in a bad network

**Repaired**

- When the live connection for all chats failed, for example on a phone in a bad network, the open chats could take every connection of the
  browser: some chats stayed empty and messages hung until a reload. Now only the chat on the screen keeps a connection of its own, the others
  take turns, and after a minute the page goes back to the common one.
- A page that wants to load itself again waits while you write or dictate, and no longer scrolls the chat you are reading.
- On the page Tasks a task belongs to one worker only, and a helper is no longer joined to the task of another one that has just ended.

## 24 December 2026, later: chats on an iPhone

**Repaired**

- **On an iPhone the page opened, but every chat stayed empty,** in Safari, Chrome and any other browser there. They send some requests of
  a page without its address, and the Hub refused those.
- A chat no longer goes away when its live connection is refused or stays silent: it then asks in another way.
- A page that was open while its chat got a new session loads itself again, shows the conversation and keeps your unsent words.

**Better**

- The page Tasks shows a helper of a controller and its task as one line, with model and level. Put the task ID at the end of the helper's name, or
  let the task say "start" within two minutes after the helper has begun.
- A Codex run that goes on with an earlier thread shows the model of that thread.

## 24 December 2026: the translation is a plugin

**New**

- **Chinese and English is a plugin with a switch,** off until you turn it on. You speak and read Chinese, the AIs work in English. Settings → Plugins
  in the Hub's own chat, or `bin/hub plugin language on`. Each half can be used alone, and the card shows who reads your texts and what it cost in the
  last 24 hours. The two lines in `config/hub.json` still count until somebody uses the switch.
- It works without a DeepSeek key too: then Claude translates.
- A question with its options is translated as one piece, so an option is understood by its question. Where money, publication, deletion or a command
  depends on it, a second call compares the result. If that does not agree, the English stands below the Chinese.
- The morning report is shown line by line in your language. Each line goes only to an AI that may read its project.
- The tab of the browser shows how many decisions wait for you.
- `"usage": {"hide": ["grok"]}` in `config/hub.json` takes the quota of an AI off the page and out of the morning report.

**Repaired**

- A translation in which a number is missing or new, or money has another currency, is not shown. When a "not" seems to be lost, the next translator is
  asked, and if the doubt stays, the English stands below that paragraph.
- Code that is marked as code (between backticks, in a block or indented by four spaces) is not sent to a translator, neither yours nor that of the AIs.
- When you corrected your Chinese words after dictation, the old English could go out. The English now always belongs to the words in the field.
- A message could leave without the files of its restored draft.
- An open chat could show an answer up to 10 seconds late on some Linux kernels.
- More files that usually hold logins stay closed on the Files page.

## 24 December 2026: speak Chinese, use it on a phone

- What you type in Chinese can go out as an English prompt, and answers, questions and tasks can be shown in Chinese.
- One report every morning, at the hour you choose.
- Three pages that only read: the files, the Git folder and the MCP servers of a project.
- A running answer can be stopped with one click. Nothing typed is lost when the page reloads or the network is gone.
- The page suits a phone better and asks for much less data.
- It no longer stands still for seconds when two parts of the Hub open one database.
- Clearer words all over the page.

## 23 December 2026: your own wallpapers

- Add your own pictures as wallpapers, and save any of them. The browser draws each one anew first, so the place of a photo does not come along.
- The steps of a chat follow your latest message.
- A question can carry the commands that you have to type yourself, with a copy button.
- Sound and films play in the chat and can be downloaded.
- The helper no longer covers the button that sends a decision.

## 23 December 2026: version two

- `bin/hub setup` looks at the computer, helps you to sign in to each AI, makes the first project and starts everything.
- A page with the Git state of each project.
- 54 wallpapers, 20 faces and a small helper for each AI, under [a licence of their own](LICENSE-PICTURES.md).
- `bin/hub demo --export FOLDER` writes a trial page that needs no server.
- Runs of Gemini and DeepSeek show in the task view.

## 23 December 2026: the first public version

One private page for the AI agents on your server: chats, tasks, decisions, reports, quota, and what each project does to the computer.
