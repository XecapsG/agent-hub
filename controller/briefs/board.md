# The task board of this project

`board.json` in this folder is the only task list of the project. The project's controller writes it. The {brand} page
reads it every minute and never writes to it.

```json
{"tasks": [], "events": []}
```

A task:

| Field | Value |
|---|---|
| `id` | Letters, digits, `_` and `-`, at most 30, never reused. The page's dispatch form gives an id such as `HUB-1A2B3C4D5E6F`: keep it. |
| `title`, `summary`, `next` | One short line each, in {language}. No paths, addresses, keys or commands: the page hides such lines. |
| `state` | `queued`, `active`, `review`, `blocked`, `paused` or `done` |
| `owner`, `reviewer` | Who does it and who checks it, such as `Codex`, `Claude` or `Gemini`. They must differ. |
| `createdAt`, `updatedAt` | UTC, such as `2026-12-22T01:30:00Z`. Change `updatedAt` with every edit. The page leaves out a task without it. |
| `dueAt`, `goal`, `depends` | Optional |
| `pendingDecision` | Optional: `{"question": "…"}`. Use one short sentence only for a decision reserved for the owner. It appears in Decisions. Do not also file it with `hub ask`. Remove it once answered. |

An event records a step: `{"taskId": "…", "at": "…", "kind": "…", "by": "…"}` with the kind `assign`, `start`,
`progress`, `handoff`, `review`, `done`, `pause`, `blocked`, `reopen` or `resume`. The page shows a task as running only
after its owner's own `start` event.

The card `PROJECT` with `"role": "management"` is the controller's own report: what the project is, where it stands, what
comes next.

Write a complete new file beside it and rename it over `board.json`, so that a reader never sees half a file.
