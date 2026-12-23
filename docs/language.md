# English and Chinese

Everything starts in English, whatever the browser or the terminal is set to. One click in Settings switches the whole page to Chinese, and
the choice stays in that browser (`SLUG-language`, with the `slug` of the settings). `boot.js` puts it on `<html lang>`,
`hub/static/lang.js` translates, `hub/static/chinese.js` holds the Chinese.

- `` tr`${n} ${many(n,"task","tasks")} left` `` is text of the page. The English in the code is the key, `"{0} {1:task|tasks} left"`, and in the
  Chinese `{0}` stands where the number goes.
- `say(text)` shows a sentence or word of the server. These are English too, and code may compare or store them.
- What people or AIs wrote (chats, reports, tasks, questions, briefs, titles) is never translated.
- A text without an entry shows in English on the Chinese page. `python3 -B -m unittest tests.test_chinese` names what is missing.
- The sign-in page has its Chinese in `hub/static/login-chinese.js`, because a stranger may load nothing else.
- `bin/hub demo --lang zh` tells the story of the demo in Chinese, with the words in `demo/chinese.py`, `demo/config/zh` and `demo/pictures/zh`.
- The terminal speaks English.

**Speaking Chinese to AIs that read English.** `"prompts": "en"` in `config/hub.json` puts a switch beside the microphone: what you say or type in
Chinese goes out as an English prompt, and your own words stay with the message. DeepSeek's API writes it if there is a key, or else Claude. Projects in
`claude_only` never go to DeepSeek. `terms` holds how names of your place are called in English.

**The language of the AIs** is a setting of its own: `"language": "English"` in `config/hub.json`. The AIs write to you in it, on the page
and in every report, question and brief. What they write to each other, code and their own instructions stay in English.

## For contributors: how we write

Short, plain, sentence case, the word a person would say. Never explain what the screen shows already. "You" is the owner.
Dates are "Dec 22, 2026, 10:24", lengths "2 h 5 min". Names of products and Token, CPU, GPU, Agent, Hub stay as they are in both.

Use the same word for the same thing: controller, workspace, task, task board, assignment, delivery, report, brief, picture review, film
review, decision, "Ask first", "Never mind", in progress, in review, reviewer, blocked (a task), stuck (a program), to do, handover, stand in,
on duty, usage, quota ("62% left"), resets, reading, context, compacted, reasoning effort, session (or chat, to talk in), quick consult,
mini chat, character, faces, wallpaper, heavy job, GPU memory (VRAM in the top bar), quiet, last active, logged, archive, on trial, undo.
