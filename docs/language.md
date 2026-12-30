# English and Chinese

The page starts in English, whatever the browser is set to, unless `"page": "zh"` in `config/hub.json` says Chinese. `bin/hub setup` asks for it. One click in Settings switches the whole page to Chinese, and
the choice stays in that browser (`SLUG-language`, with the `slug` of the settings). `boot.js` puts it on `<html lang>`,
`hub/static/lang.js` translates, `hub/static/chinese.js` holds the Chinese.

- `` tr`${n} ${many(n,"task","tasks")} left` `` is text of the page. The English in the code is the key, `"{0} {1:task|tasks} left"`, and in the
  Chinese `{0}` stands where the number goes.
- `say(text)` shows a sentence or word of the server. These are English too, and code may compare or store them.
- What people or AIs wrote (chats, reports, tasks, questions, briefs, titles) stays as it is, unless the plugin below is on.
- A text without an entry shows in English on the Chinese page. `python3 -B -m unittest discover -s tests -p test_chinese.py -k has_its_chinese` names what is missing.
- The sign-in page has its Chinese in `hub/static/login-chinese.js`, because a stranger may load nothing else.
- `bin/hub demo --lang zh` tells the story of the demo in Chinese, with the words in `demo/chinese.py`, `demo/config/zh` and `demo/pictures/zh`.
- The terminal speaks English.

**The plugin "Chinese and English"** is for people who write and read Chinese while their AIs work in English. It is off until you switch it on: in Settings of the Hub's own chat,
under Plugins, or with `bin/hub plugin language on` (and `off`) in a terminal. `bin/hub setup` asks for it once if you choose Chinese. It has two parts, each with a switch of its own. The switch on the page works at
once. After the command load open pages again. `"prompts": "en"` and `"shown": "zh"` in `config/hub.json` are the same two parts for a Hub in which nobody has used the switch. After that the switch counts.

**Translate only.** Before enabling the plugin, set `"translation_flash_only": true` in `config/hub.json`, run `bin/hub setup translate` and restart the Hub and chats.
This uses a separate key (`deepseek-translate.key`) and only DeepSeek V4.1 Flash. If it fails, keep the original or retry.
Projects in `as_is` or `claude_only` stay untranslated. The provider choices below apply when this setting is off.

**Speaking Chinese to AIs that read English** (`prompts`) puts a switch beside every field whose words go to an AI (`prompts.js`):
choose your own words or send Chinese as an English prompt. Use `"prompts": "as-said"` to offer the switch with your original words selected. You can take your own words back before you send, and they stay with the message. DeepSeek's API writes it if there is a key, or else Claude, also when DeepSeek does not answer. Code that you paste stays here if it is marked as code. Projects in
`claude_only` never go to DeepSeek, and neither does the form for a new project. `terms` is one line that says how words of your own, such as names of projects, are called in English.

**Reading Chinese while the AIs write English** (`shown`) lets a page in Chinese show the answers of the controllers and agents, questions, tasks and briefs in
Chinese (`shown.js`). A report keeps its English body and gets a short Chinese summary. A small button shows the original. On a question about money, publication, deletion or a
command another call compares the Chinese, and in doubt the English stands below it. So it does below any paragraph in which a denial may have got lost. DeepSeek's API translates if there is a key (`bin/hub setup deepseek`), or else Claude, which counts in its quota.
For this part the Hub pauses new DeepSeek batches when its 24-hour estimate reaches $3. Work already started can take it over $3.
This check excludes your outgoing prompts. For projects in `claude_only` only Claude translates. Search, links and quotes keep the original text.

**The language of the AIs** is a setting of its own: `"language": "English"` in `config/hub.json`. The AIs write to you in it, on the page
and in every report, question and brief. While the plugin shows you their words in Chinese they write English instead, each chat from its next start. What they write to each other, code and their own instructions stay in English.

## For contributors: how we write

Short, plain, sentence case, the word a person would say. Never explain what the screen shows already. "You" is the owner.
Dates are "Dec 22, 2026, 10:24", lengths "2 h 5 min". Names of products and Token, CPU, GPU, Agent, Hub stay as they are in both.

Use the same word for the same thing: controller, host controller, helper, worker, workspace, task, task ID, task board, assignment, delivery, report, brief, picture review, film
review, decision, "Ask first", "Never mind", in progress, in review, reviewer, blocked (a task), stuck (a program), to do, handover, stand in,
on duty, usage, quota ("62% left"), resets, reading, context, compacted, reasoning effort, session (or chat, to talk in), quick question,
mini chat, character, faces, wallpaper, heavy job, GPU memory (VRAM in the top bar), quiet, last active, logged, archive, on trial, undo.
