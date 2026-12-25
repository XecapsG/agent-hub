# What is new

[中文](CHANGELOG.zh.md)

The newest comes first, dates in UTC. To update, run `git pull` in the folder of the Hub. Then restart the page with
`systemctl --user restart agents-hub` and, when a chat is not busy, the chat too, for example `systemctl --user restart agents-seat@host`
("agents" is `slug` in your settings). On Windows run `bin\hub.cmd stop` before `git pull` and `bin\hub.cmd start` after it. Your chats, questions, pictures and settings stay: Git does not touch `data/` and `config/hub.json`.

## 25 December 2026: chats in a bad network

**Repaired**

- When the live connection for all chats failed, for example on a phone in a bad network, the open chats could take every connection of the
  browser: some chats stayed empty and messages hung until a reload. Now only the chat on the screen keeps a connection of its own, the others
  take turns, and after a minute the page goes back to the common one.
- A page that wants to load itself again waits while you write or dictate, and no longer scrolls the chat you are reading.
- On the page Tasks a ticket belongs to one worker only, and a helper is no longer joined to the task of another one that has just ended.

## 24 December 2026, later: chats on an iPhone

**Repaired**

- **On an iPhone the page opened, but every chat stayed empty,** in Safari, Chrome and any other browser there. They send some requests of
  a page without its address, and the Hub refused those.
- A chat no longer goes away when its live connection is refused or stays silent: it then asks in another way.
- A page that was open while its chat got a new session loads itself again, shows the conversation and keeps your unsent words.

**Better**

- The page Tasks shows a helper of a controller and its task as one line, with model and level. Put the ticket at the end of the helper's name, or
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
