"""The story of the demo: one person, three small projects and five AIs on a Tuesday morning at 10:24. The words name
weekdays, so the story begins on a Tuesday, see clock.py.

Everything here is invented. Moments are written as seconds before the start. `tell` fills an empty Hub with it. What
happens afterwards is in stage.py, which also keeps the readings fresh.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import time

from controller import bridge
from hub import collaboration, contexts, crew, engines, health, helpers, seal, shifts, todos, usage
from hub.config import DEFAULTS
from hub.targets import BUILT_IN, HOST_LEDGER, TARGETS
from . import build, words

MINUTE, HOUR, DAY = 60, 3600, 86400
ME = "demo"
PICTURES = Path(__file__).resolve().parent/"pictures"
OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"
# Sessions that a project connects itself: id, workspace, title, AI, what one can talk about here.
GUESTS = (("taste", "pixel", "Critic · Gemini", "gemini", "Only looks at pictures and gives an opinion. Changes no files."),
          ("data", "weather", "Data · DeepSeek", "deepseek", "Looks up where weather data comes from and what it costs."),
          ("tester", "journal", "Tester · Grok", "grok", "Uses the app like anyone would and notes what feels awkward."))

CHATS = {
    "host": [
        ("owner", 82*MINUTE, "Good morning. What did everyone get done last night?"),
        ("note", 81.6*MINUTE, "Let me look at the three task boards and last night’s reports."),
        ("agent", 81*MINUTE, """Good morning. All three projects moved forward last night:

| Project | Done last night | Now |
|---|---|---|
| Weather Site | When it rains, it rains on the home page | 7-day forecast on phones |
| Journal App | Stickers can be dragged, turned and resized | Calendar page |
| Pixel Game | Level 1 is playable | The scene for level 2 |

**A few things need your decision.** Click “Decisions” at the top right. Each one comes with my recommendation."""),
        ("owner", 44*MINUTE, "Task “J8 · Swipe the calendar to change months”: Codex took over the journal last night. Can it pick up where Claude "
                             "left off? Please don’t start over."),
        ("note", 43.6*MINUTE, "Checking the brief from the handover, then the task board."),
        ("agent", 43*MINUTE, """Yes, it can. You chose Codex as controller last night. It read the brief before starting work.

- **The goal and everything you decided** are in the brief, for example “no cloud sync for now”
- The stickers were not redone. It went straight on with the calendar page
- Codex works directly in the project. Claude must review the changes independently before they can be merged

Claude’s quota resets on Thursday morning. You decide whether to switch controllers."""),
        ("owner", 12*MINUTE, "Good. And what is the one marked “May be stuck”?"),
        ("agent", 11*MINUTE, """That is the program that renders a scene for the Pixel Game. It has shown **no sign of life for 47 minutes** and is not using the CPU either. Nothing else is affected.

I have told its controller. If nothing changes in ten minutes, it will be stopped and restarted. Everything drawn so far is saved."""),
    ],
    "weather": [
        ("owner", 15*HOUR, "When it rains, could the home page feel a little rainy too? Nothing too flashy."),
        ("agent", 13.2*HOUR, """Done. The rain is very light and follows the real rainfall, so the text stays easy to read.

![The home page in the rain](art/weather-rain.jpg)

In power saving mode, phones show a still picture instead."""),
        ("owner", 3*MINUTE, "The 7-day forecast is too cramped on phones, and the text is tiny. Also, my mom doesn’t get “apparent temperature”. Can we say it another way?"),
        ("note", 2.6*MINUTE, "Measuring first: the text is only 10 px, with seven days squeezed into one row."),
        ("note", 1.2*MINUTE, "claude:layout is now changing it to one day per row. Meanwhile I am looking for better words for “apparent temperature”."),
    ],
    "journal": [
        ("owner", 20*HOUR, "I want to drag, turn and resize the stickers, like in a real paper journal."),
        ("agent", 14*HOUR, """You can now. Tap a sticker and four corners appear. Drag a corner to resize it, or the small dot on top to turn it.

![Stickers](art/journal-stickers.jpg)

The drawer on the right starts with 8 stickers. You can add your own later."""),
        ("hub", 11.2*HOUR, "Codex is the controller and can edit the project directly, commit, deploy, use the network and start programs."),
        ("codex", 11*HOUR, """I’m Codex, the journal controller. I’ve read the brief.

> Goal: writing in the journal feels as good as on paper

The stickers are done, so I am going on with the calendar page. You said no cloud sync for now, so I will leave that alone."""),
        ("owner", 55*MINUTE, "Can the calendar show at a glance which stickers I used on each day?"),
        ("codex", 40*MINUTE, """Yes. Each day shows its first sticker, and a tap opens the whole page.

![Calendar page](art/journal-calendar.jpg)

| Part | Status |
|---|---|
| Month view with stickers | Done, waiting for Claude to check |
| Swipe to change months | In progress |
| Tap an empty day to write | Later |"""),
    ],
    "pixel": [
        ("owner", 26*HOUR, "Level 1 is too hard. My mom tried three times and never got through it."),
        ("agent", 24*HOUR, """I made three things easier: the first gap is narrower, the enemies walk a little slower, and after a fall you start again right there instead of at the beginning.

![Level 1](art/pixel-level1.jpg)

Out of ten test games, 8 now reach the end. It was 2 before."""),
        ("owner", 70*MINUTE, "Make the hero a bit cuter. Draw a few so I can pick one."),
        ("note", 69*MINUTE, "Asking Claude, Gemini and Grok for one each: same size, standing, running and jumping."),
        ("agent", 31*MINUTE, """All three are ready. Open “Picture review” on the left to see them side by side or enlarge them.

![Three heroes](art/pixel-heroes.jpg)

The critic finds **B Little Cape** the easiest to spot: in the night of level 2, the red stands out at once. Your call."""),
    ],
    "paint": [
        ("owner", 28*HOUR, "Please draw a set of stickers for the Journal App. Rounder shapes, warmer colors."),
        ("agent", 27*HOUR, "I drew 8: a cat, a cake, a leaf, a star, a cup, a ticket, a sun and a cloud. They all have a white edge, so they stand "
                           "out on dark paper too.\n\n![Sticker drawer](art/journal-stickers.jpg)"),
    ],
    "taste": [
        ("owner", 33*MINUTE, "Which of the three heroes do you like best?"),
        ("agent", 32*MINUTE, "**B Little Cape.** You can recognize it even at the smallest size, and it does not blend into the night scene. The "
                             "ears of A are cute, but on grass the color is too close to the coins."),
    ],
    "data": [
        ("agent", 5*HOUR, "| Source | Updated | Per month |\n|---|---|---|\n| Free public data | every hour | 0 |\n| Paid radar data | every 10 "
                          "minutes | about $5 |\n\nIf the question is only whether to take an umbrella, the free one is enough."),
    ],
    "tester": [
        ("agent", 2*HOUR, "I used it for 20 minutes and noted three awkward spots:\n\n1. To change months you have to hit a tiny arrow. I wanted to "
                          "swipe\n2. A crooked sticker is hard to straighten\n3. Nothing says “Saved” when you finish writing, so I was never sure"),
    ],
}


def task(ident, state, title, owner, made, changed, summary="", next="", **more):
    return dict(id=ident, state=state, title=title, owner=owner, createdAt=made, updatedAt=changed, summary=summary, next=next, **more)


# Per workspace: what the controller reports, then the tasks. The times are seconds before the start.
BOARDS = {
    "weather": (("The 7-day forecast for phones is being laid out again, and the air quality card is in progress", "Once both are done, look at them together on a phone"), [
        ("W12", "active", "7-day forecast on phones", "claude:layout", 3*MINUTE, 70, "One day per row, text enlarged to 18 px", "Check it at three phone widths"),
        ("W11", "active", "Small air quality card", "codex:cards", 3*HOUR, 4*MINUTE, "Colors and numbers are in", "Add a plain sentence such as “good time to open a window”"),
        ("W10", "review", "Rain on the home page when it rains", "claude:motion", 15*HOUR, 13*HOUR, "The rain follows the real rainfall", "Ask Gemini to look at the animation"),
        ("W9", "blocked", "Switch to more accurate weather data", "data:deepseek", 30*HOUR, 5*HOUR, "Both sources have been tried", "Waiting for the owner to choose one"),
        ("W13", "queued", "Typhoon path map", "", 8*HOUR, 8*HOUR),
        ("W14", "queued", "Desktop widget", "", 8*HOUR, 8*HOUR),
        ("W8", "done", "Sunrise and sunset times", "codex:cards", 50*HOUR, 21*HOUR),
        ("W7", "done", "Find cities despite typos", "claude:layout", 70*HOUR, 40*HOUR),
        ("W6", "done", "Show the last weather when offline", "claude:layout", 90*HOUR, 64*HOUR)]),
    "journal": (("Swiping through the calendar is in progress, and the stickers are done", "When swiping works, ask Grok to try it again"), [
        ("J8", "active", "Swipe the calendar to change months", "codex:calendar", 11*HOUR, 2*MINUTE, "Swiping follows the finger", "Make the bounce softer when you let go"),
        ("J7", "review", "Show the day’s sticker in the calendar", "codex:calendar", 11*HOUR, 40*MINUTE, "Merge after independent review by Claude", ""),
        ("J9", "queued", "Say “Saved” after writing", "", 2*HOUR, 2*HOUR),
        ("J10", "queued", "Straighten crooked stickers", "", 2*HOUR, 2*HOUR),
        ("J5", "paused", "Cloud sync", "claude:sync", 60*HOUR, 22*HOUR, "The owner said not now", ""),
        ("J11", "paused", "Import large files of old journals", "claude:import", 30*HOUR, 6*HOUR, "Small files can be imported", "Waiting for the owner to decide about large files"),
        ("J6", "done", "Stickers can be dragged, turned and resized", "claude:stickers", 40*HOUR, 14*HOUR),
        ("J4", "done", "Dotted paper", "claude:stickers", 70*HOUR, 44*HOUR)]),
    "pixel": (("Level 1 is playable, and the scene for level 2 is being drawn", "Put the new hero into both levels once the owner has chosen"), [
        ("P6", "active", "Scene for level 2: moon and castle wall", "claude:scenes", 5*HOUR, 3*MINUTE, "The background is done, placing the platforms", "Send the owner a picture"),
        ("P7", "active", "How jumping feels", "codex:feel", 6*HOUR, 6*MINUTE, "A little more weight when landing", "Have ten games played by testers"),
        ("P5", "blocked", "Put in the new hero", "claude:scenes", 70*MINUTE, 31*MINUTE, "All three versions are drawn", "Waiting for the owner to choose"),
        ("P8", "queued", "Sound of the coins", "", 9*HOUR, 9*HOUR),
        ("P9", "queued", "Gamepad support", "", 9*HOUR, 9*HOUR),
        ("P4", "done", "Make level 1 easier", "codex:feel", 26*HOUR, 24*HOUR),
        ("P3", "done", "Start again where you fell", "codex:feel", 26*HOUR, 25*HOUR),
        ("P2", "done", "Level 1 playable from start to finish", "claude:scenes", 80*HOUR, 28*HOUR)]),
}
TODOS = (  # Title, verb, who, note, begun or changed before, made before
    ("Write a morning update on all three projects", "start", "Morning agent", "", 40*MINUTE, 80*MINUTE),
    ("Watch the quiet program of the Pixel Game", "start", "", "", 11*MINUTE, 12*MINUTE),
    ("Make a new opening wallpaper", "wait", "Art Agent", "What mood should it have?", 2*HOUR, 9*HOUR),
    ("Sort old screenshots into the album", None, "", "", 9*HOUR, 9*HOUR),
    ("Back up every night, and really restore it once", "done", "", "", 9*HOUR, 30*HOUR),
    ("Choose a controller for the Journal App", "done", "", "", 11*HOUR, 12*HOUR),
)
HELPERS = (  # Seat, id, name, begun before, ended before
    ("host", "morning1", "Morning agent", 40*MINUTE, None), ("host", "backup01", "Backup agent", 12*HOUR, 9*HOUR),
    ("weather", "layout01", "Layout agent", 2.5*MINUTE, None), ("weather", "checks01", "Phone width check", 1*MINUTE, None),
    ("weather", "motion01", "Animation agent", 15*HOUR, 13*HOUR), ("pixel", "scenes01", "Scene agent", 50*MINUTE, None),
    ("pixel", "sounds01", "Sound agent", 7*HOUR, 6*HOUR))
EFFORTS = {"morning1": "medium", "layout01": "medium", "checks01": "low"}  # Of helpers. The others name none.
# Who does a task in work: AI, model, effort, begun before. The controllers chose these.
WORKERS = {"W12": ("claude", OPUS, "high", 3*MINUTE), "W11": ("codex", "gpt-6.3-astra", "medium", 2*HOUR), "J8": ("codex", "gpt-6.3-astra", "high", 5*HOUR),
           "P6": ("claude", OPUS, "medium", 4*HOUR), "P7": ("codex", "gpt-6.3-astra", None, 50*MINUTE)}
BRIEFS = {
    "host": (3*HOUR, {"goal": "Three small projects move forward while the owner spends half an hour a day looking and deciding.",
                      "state": ["All three projects are progressing. Codex controls the journal.", "Last night’s backup was restored once and works."],
                      "next": ["Write down clearly what needs the owner’s decision.", "Watch the quiet program of the Pixel Game.", "Ask Claude to review the journal changes independently on Thursday."],
                      "decided": ["{day-3} Ask me before going public, spending or deleting.", "{day-1} If a quota runs out, go on with another AI."]}),
    "weather": (2*HOUR, {"goal": "See at a glance whether to take an umbrella and what to wear.",
                         "state": ["The 7-day forecast for phones is being laid out again.", "The air quality card is half done.", "The rain animation is waiting for a check."],
                         "next": ["Check the 7-day forecast at three phone widths.", "Add a plain sentence to the air quality card.", "Connect the data source once it is decided."],
                         "decided": ["{day-6} No ads on the home page.", "{day-1} Animation stays light and never gets in the way of reading."],
                         "holds": ["Nobody has checked yet whether the typhoon map may be used commercially."]}),
    "journal": (11.3*HOUR, {"goal": "Writing in the journal feels as good as on paper.",
                            "state": ["The stickers are done. The calendar page has been started.", "You chose Codex as controller."],
                            "next": ["Finish swiping on the calendar page.", "Say “Saved” after writing.", "Ask Grok to try it again."],
                            "decided": ["{day-2} No cloud sync for now.", "{day-4} It has to work without signing in."],
                            "holds": ["Importing old journals has not been tested with large files."],
                            "onward": ["The code is on the branch calendar. Everything not merged yet is there.", "Read the paper sizes in docs before changing any styles."]}),
    "pixel": (4*HOUR, {"goal": "Three minutes per game, and grandparents can finish level 1.",
                       "state": ["Level 1 is playable from start to finish.", "The background of level 2 is done, and the platforms are being placed.", "Three heroes are waiting for the owner’s choice."],
                       "next": ["Send a picture of level 2.", "Put in the hero that was chosen.", "Have ten games played by testers and note where they fall."],
                       "decided": ["{day-5} No in-app purchases.", "{day-1} Level 1 has to be easy."]}),
}
REPORTS = (  # Workspace, title, words, pictures, tasks, link, before, seen
    ("pixel", "Level 1 is playable, three minutes per game", "It works with the keyboard, and after a fall you start again right there.\nEight of "
                                                             "ten test games reached the end.\nNext comes the art for level 2.", ["art/pixel-level1.jpg"], ["P2", "P4"], "", 24*HOUR, True),
    ("host", "The backups really can be restored", "Last night the backups of all three projects were restored into another folder and opened one by "
                                                   "one. All of them are fine. From now on this happens every night.", [], [], "storage", 9*HOUR, True),
    ("journal", "Stickers can be dragged, turned and resized", "A tap shows four corners, just like handling a real sticker.\nThere are 8 stickers "
                                                               "to start with, and you can add your own later.", ["art/journal-stickers.jpg", "art/journal-calendar.jpg"], ["J6"], "", 14*HOUR, False),
    ("weather", "When it rains, it now rains on the home page", "The rain is very light and follows the real rainfall.\nIt stops by itself when a phone saves power.", ["art/weather-rain.jpg"], ["W10"], "", 13*HOUR, False),
)
ASKS = (  # Key, chat, question, before, options, recommended, why, tasks, pictures, meanwhile, more
    ("hero", "pixel", "Which hero should we use?", 31*MINUTE, ("A Round Ears", "B Little Cape", "C Blueberry"), 2, "Both levels use it, and changing it later means redrawing it. The "
                                                                                                                   "critic also picks B.", ["P5"],
     ["art/pixel-heroes.jpg"], "Work on how jumping feels first.", {"waits": "Putting in the new hero has to wait for this."}),
    ("source", "weather", "Which weather data should we use?", 5*HOUR, ("Free, updated every hour", "Paid, updated every ten minutes"), 1, "For knowing whether to take an umbrella, the free one is enough. We "
                                                                                                                                           "can still switch later if you want a radar map.", ["W9"], [],
     "Use the free one for now and go on with the rest.", {"costs": "about $5 a month for the paid one"}),
    ("sync", "journal", "When should we build cloud sync?", 22*HOUR, ("In the next version", "Not now, keep it on the phone only"), 2, "It would need accounts and a server. You said the app has to work "
                                                                                                                                       "without signing in.", ["J5"], [], "Finish the calendar and the stickers first.", {}),
    ("wall", "paint", "What mood should the opening wallpaper have?", 2*HOUR, (), None, "", ["T3"], [], "Draw the icons first.", {"waits": "The new wallpaper is on hold."}),
)
SETTLED = (("weather", "Do we want an ad on the home page?", ("A small one", "No ads"), 2, 2, "", 6*DAY), ("pixel", "How long is one game?", ("Three minutes", "Ten minutes"), 1, 1, "Short enough to finish while waiting for the bus", 3*DAY),
           ("journal", "Which paper should we use?", ("Plain white", "Dotted", "Squared"), 2, 2, "", 2.5*DAY))
PLANS = (("Let friends try the Journal App", "Planned", "Journal App", "High", ["trial"], "- [x] Stickers\n- [ ] Calendar page\n- [ ] Write a getting-started page"),
         ("Clothing tips for the Weather Site", "Idea", "Weather Site", "Normal", [], "One sentence on what to wear, based on how warm it feels."),
         ("Record a video of the Pixel Game", "Idea", "Pixel Game", "Normal", [], "Thirty seconds, from the start to the finish."))
SHARES = {"claude": {"weather": .34, "journal": .22, "pixel": .3, "host": .14}, "codex": {"journal": .6, "pixel": .25, "weather": .15},
          "grok": {"journal": .7, "pixel": .3}, "deepseek": {"weather": 1}}
LEDGER = {ident: HOST_LEDGER if ident == "host" else usage.NAMES[t.folder.name] for ident, t in BUILT_IN.items() if t.kind == "controller"}
# What each session has in mind now: used, of, compactions, worked seconds, AI, busy.
SEATS = {"host": (182000, 500000, 2, 5.5*HOUR, "claude", False), "weather": (241000, 500000, 1, 3*HOUR, "claude", True),
         "journal": (96000, 272000, 0, 1.6*HOUR, "codex", True), "pixel": (431000, 500000, 10, 14*HOUR, "claude", False),
         "paint": (60000, 500000, 0, 40*MINUTE, "claude", False)}


def board_file(home, space):
    return home/TARGETS[space].folder.name/collaboration.BOARD


class Story:
    def __init__(self, store, home, now, seed):
        self.store, self.home, self.start, self.seed = store, home, now, seed
        self.cfg = {**DEFAULTS, "owners": [ME], "project_root": str(home), "exclude": [], "projects": {}, "services": [], "queues": {},
                    "disks": [], "monitor": "", "spool": ""}
        self.asks = {}  # Number of a question to its name in ASKS.

    def tell(self):
        now = self.start
        self.folders()
        self.boards(now)
        for ident, parent, title, ai, about in GUESTS:
            bridge.open_session(self.store, ME, parent, ident, title, ai, about)
            bridge.tell(self.store, ident, "idle")
        self.duty(now)
        self.talk(now)
        self.list(now)
        for space, title, words, pictures, tasks, link, before, seen in REPORTS:
            build.report(self.store, self.cfg, ME, space, title, words, now-before, pictures, tasks, link, seen=now-before+600 if seen else None)
        for space, (before, given) in BRIEFS.items():
            build.brief(self.store, ME, space, now-before, **{**given, "decided": [self.day(line) for line in given["decided"]]})
        for title, status, project, priority, tags, body in PLANS:
            self.store.save(ME, {"title": title, "status": status, "project": project, "priority": priority, "tags": tags, "body": body}, key=title)
        self.sessions(now)
        self.numbers(now)

    def day(self, line):
        return re.sub(r"\{day-(\d)\}", lambda m: time.strftime("%Y-%m-%d", time.localtime(self.start-int(m[1])*DAY)), line)

    def folders(self):
        for target in (t for t in BUILT_IN.values() if t.kind == "controller"):
            art = target.folder/"art"
            art.mkdir(parents=True, exist_ok=True)
            for name in ("weather", "journal", "pixel", "hero") if target.id == "host" else {"pixel": ("pixel", "hero")}.get(target.id, (target.id,)):
                for path in PICTURES.glob(name+"-*.*"):
                    shutil.copyfile(words.picture(path.name), art/path.name)
        # The three heroes side by side, in the form of hub/pictures.py.
        root = self.home/TARGETS["pixel"].folder.name
        base, stamp = root/"artifacts/compare", lambda ago: datetime.fromtimestamp(self.start-ago, timezone.utc).isoformat()
        (base/"hero-1").mkdir(parents=True)
        cells = []
        for pose in ("stand", "run", "jump"):
            cells.append([])
            for hero in "abc":
                name = f"hero-{hero}-{pose}.png"
                shutil.copyfile(PICTURES/name, base/"hero-1"/name)
                cells[-1].append({"path": "artifacts/compare/hero-1/"+name, "width": 480, "height": 480,
                                  "sha256": hashlib.sha256((PICTURES/name).read_bytes()).hexdigest()})
        (base/"index.json").write_text(json.dumps({"sets": [{"id": "hero-1", "title": "Three heroes, three poses", "at": stamp(31*MINUTE)}]}))
        (base/"hero-1/manifest.json").write_text(json.dumps({
            "title": "Three heroes, three poses", "at": stamp(31*MINUTE), "note": "Same size, same number of colors. Click a picture to enlarge it, or "
                                                                                  "just say which one you choose.",
            "rows": ["Standing", "Running", "Jumping"], "cells": cells,
            "columns": [{"label": "A Round Ears", "author": "Claude", "version": ""}, {"label": "B Little Cape", "author": "Gemini", "version": ""},
                        {"label": "C Blueberry", "author": "Grok", "version": ""}]}))

    def boards(self, now):
        for space, ((summary, next_), rows) in BOARDS.items():
            tasks = [task(row[0], row[1], row[2], row[3], now-row[4], now-row[5], *row[6:]) for row in rows]
            tasks.insert(0, task("PROJECT", "active", TARGETS[space].title, "controller", now-9*DAY, now-20*MINUTE, summary, next_, role="management"))
            events = []
            for ident, state, _, owner, made, changed, *_ in rows:
                events.append(dict(taskId=ident, at=now-made, kind="assign", by=owner or "controller"))
                if owner:
                    events.append(dict(taskId=ident, at=now-made+(made-changed)*.1, kind="start", by=owner))
                if state in ("active", "review", "done", "paused", "blocked"):
                    if made-changed > HOUR:
                        events.append(dict(taskId=ident, at=now-made+(made-changed)*.6, kind="progress", by=owner))
                    events.append(dict(taskId=ident, at=now-changed, kind={"active": "progress", "paused": "pause"}.get(state, state), by=owner))
            path = board_file(self.home, space)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"tasks": tasks, "events": sorted(events, key=lambda e: e["at"])}, ensure_ascii=False))

    def duty(self, now):
        """Codex controls the journal. Claude controls the other projects."""
        for space in ("weather", "journal", "pixel"):
            self.store.cache_put(shifts.ABLE+space, now, True)
        with self.store.db(True) as db:
            number = shifts.begin(db, "journal", "codex", "owner", ME, now-11.3*HOUR)
            db.execute("UPDATE shifts SET state='on',began=?,told=?,model='gpt-6.3-astra',effort='high' WHERE id=?", (now-11.2*HOUR, now-11.2*HOUR, number))
        for seat, (_, _, _, _, ai, _) in SEATS.items():
            if ai == "claude":
                engines.started(self.store, seat, engines.chosen(self.store, seat))

    def talk(self, now):
        for seat, rows in CHATS.items():
            for who, before, text in rows:
                role = "owner" if who == "owner" else "agent"
                number = build.message(self.store, seat, role, text, now-before, who != "note", None if role == "owner" else who if who in ("codex", "hub") else "claude")
                if who == "hub":
                    build.moved(self.store, "seat_messages", number, ref="shift/1/began")
        # A delivered copy. The visitor can follow its seal and take it back from the original chat.
        said = "Try a blue cape for the hero of the Pixel Game."
        original = build.message(self.store, "host", "owner", said, now-8*MINUTE)
        build.message(self.store, "host", "agent", "I passed your words on to the Pixel Game.", now-7*MINUTE, author="claude")
        whole = f"[OWNER] Your words from {TARGETS['host'].title}:\n> {said}"
        copy = build.message(self.store, "pixel", "owner", whole, now-7*MINUTE, author=seal.AUTHOR)
        build.moved(self.store, "seat_messages", copy, ref=seal.REF+str(original), said=said)
        build.message(self.store, "pixel", "agent", "I kept the red cape. I have yet to draw the blue one.", now-6*MINUTE, author="claude")

    def list(self, now):
        """What the host controller keeps with `bin/hub todo`, and who helps where."""
        made_now = [todos.add(self.store, ME, [row[0]], None, row[2])[0]["id"] for row in TODOS]
        self.decisions(now)  # One of the tasks waits for the owner, and for that a question has to name it.
        for ident, (_, verb, _, note, changed, made) in zip(made_now, TODOS):
            if verb:
                todos.change(self.store, ME, verb, [ident], note=note)
            number = int(ident[1:])
            with self.store.db(True) as db:
                db.execute("UPDATE todos SET at=?,started=?,changed=? WHERE id=?", (now-made, now-changed if verb else None, now-changed, number))
                db.execute("UPDATE todo_log SET at=CASE state WHEN 'todo' THEN ? ELSE ? END WHERE todo=?", (now-made, now-changed, number))
        with self.store.db(True) as db:
            db.executemany("INSERT INTO helpers(seat,ident,kind,title,started,ended,name) VALUES(?,?,'general-purpose',?,?,?,?)",
                           [(seat, ident, name, now-began, ended and now-ended, name) for seat, ident, name, began, ended in HELPERS])
        for seat, ident, _, _, ended in HELPERS:
            self.sign(seat, ident, now-(ended or 20))

        crew.workers.look = self.people

    def people(self):
        """In the place of hub/crew.py's look at the processes: the controllers, and one worker for each task in work."""
        now, rows = time.time(), []
        row = lambda key, space, chat, task, ai, model, effort, since: {
            "key": key, "space": space, "chat": chat, "name": None, "task": task, "ai": ai, "model": model, "effort": effort,
            "since": since, "sign": now-20, "busy": True}
        for space in TARGETS:
            if space in SEATS and SEATS[space][4] == "claude" and TARGETS[space].kind == "controller":
                rows.append(row("seat-"+space, space, space, None, "claude", *engines.chosen(self.store, space), None))
        for space in BOARDS:
            active = {t["id"] for t in json.loads(board_file(self.home, space).read_text())["tasks"] if t["state"] == "active"}
            rows += [row("w-"+t, space, None, t, *WORKERS[t][:3], self.start-WORKERS[t][3]) for t in WORKERS if t in active]
        return rows

    def sign(self, seat, ident, at):
        """Claude Code shows that a helper works by writing its file. Here it is empty."""
        place = helpers.folder(seat)
        place.mkdir(parents=True, exist_ok=True)
        (place/f"agent-{ident}.jsonl").touch()
        os.utime(place/f"agent-{ident}.jsonl", (at, at))
        if ident in EFFORTS:
            (place/f"agent-{ident}.meta.json").write_text(json.dumps({"model": OPUS, "effort": EFFORTS[ident]}))

    def decisions(self, now):
        for key, seat, question, before, options, recommend, why, tasks, pictures, meanwhile, more in ASKS:
            self.asks[build.ask(self.store, self.cfg, ME, seat, question, now-before, options, recommend, why, tasks, pictures, meanwhile, **more)] = key
        for seat, question, options, recommend, choice, words, before in SETTLED:
            number = build.ask(self.store, self.cfg, ME, seat, question, now-before-HOUR, options, recommend)
            with self.store.db(True) as db:
                # Answered long ago, so the message that carried the answer is no longer in the part of the chat that is shown.
                sent = db.execute("SELECT min(id) FROM seat_messages WHERE seat=? AND role='owner'", (seat,)).fetchone()[0]
                db.execute("UPDATE asks SET choice=?,words=?,decided=?,decider=?,message=? WHERE id=?", (choice, words, now-before, ME, sent, number))

    def sessions(self, now):
        """Numbers about each AI session for the page Sessions, in the form of hub/health.py."""
        rows = [(seat, TARGETS[seat].parent or seat, seat, TARGETS[seat].title, TARGETS[seat].kind, ai, worked, busy, count)
                for seat, (_, _, count, worked, ai, busy) in SEATS.items()]
        rows += [("w1", "weather", None, "claude:layout", "worker", "claude", 12*MINUTE, True, 0), ("w2", "journal", None, "codex:calendar", "worker", "codex", 5*HOUR, True, 1),
                 ("w3", "pixel", None, "claude:scenes", "worker", "claude", 4*HOUR, True, 3), ("w4", "weather", None, "codex:cards", "worker", "codex", 2*HOUR, True, 0)]
        with self.store.db(True) as db:
            for name, space, chat, title, role, ai, worked, busy, count in rows:
                ref = health.reference(ai, "demo-"+name if chat and ai == "claude" else name)
                db.execute("INSERT INTO session_health(ref,space,chat,name,role,provider,model,task,started,worked,busy,changed,compactions) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (ref, space, chat, title, role, ai, None, {"w1": "W12", "w2": "J8", "w3": "P6", "w4": "W11"}.get(name), now-worked*1.6,
                            worked, now-60 if busy else None, now-60, count))
                db.executemany("INSERT INTO session_compactions VALUES(?,?,?,?)", [(ref, now-worked*(i+.5)/count, 480000, 60000) for i in range(count)])

    def numbers(self, now):
        """Eight days of invented use, each hour drawn from the seed."""
        rng = random.Random(self.seed)
        totals = {name: {} for name in SHARES}
        with self.store.db(True) as db:
            for at, busy in build.rhythm(rng, now, 9):
                for space, share in SHARES["claude"].items():
                    fresh, model = int(260000*busy*share*rng.uniform(.5, 1.5)), OPUS if rng.random() < .8 else SONNET
                    if fresh > 800:
                        build.answers(db, "claude", LEDGER[space], at, model, fresh, fresh*14, fresh//5, max(1, fresh//9000))
                for space, share in SHARES["grok"].items():
                    if (amount := int(90000*busy*share*rng.uniform(.3, 1.4))) > 3000:
                        build.answers(db, "grok", LEDGER[space], at, "grok-build", amount, amount*6, amount//6, max(1, amount//7000))
                for name, size in (("codex", 3000000), ("deepseek", 60000)):
                    for space, share in SHARES[name].items():
                        # Codex controls the journal and does more of its work.
                        more = 2.2 if (name, space) == ("codex", "journal") and now-at < 11.3*HOUR else 1
                        if amount := int(size*busy*share*more*rng.uniform(.5, 1.4)):
                            db.execute("INSERT INTO usage_increments VALUES(?,?,?,?)", (at+1, name, LEDGER[space], amount))
                            totals[name][LEDGER[space]] = totals[name].get(LEDGER[space], 0)+amount
        self.totals = totals
        self.store.cache_put("usage/claude-files", now, {"complete": True, "since": now-9*DAY, "bad": 0})
        for at in (now-9*DAY, now-1):
            self.quota(at)
        usage.limit_by_hand(self.store, {"account": "grok-xai", "used": 47, "reset": int(now+3*DAY)}, now-2*HOUR)

    def quota(self, now):
        """Five accounts: Claude nearly used up, the others with room."""
        start, week = self.start, "7 days"
        claude = [{"label": "5 hours", "used": 71.0, "reset": int(start+2.2*HOUR)}, {"label": week, "used": 94.0, "reset": int(start+46*HOUR)}]
        readings = {name: {"rows": [usage.Counter(k, k, v) for k, v in self.totals[name].items()]} for name in ("codex", "deepseek")}
        limits = {"claude": claude, "codex": [{"label": week, "used": 38.0, "reset": int(start+4.4*DAY)}],
                  "gemini": [{"label": "Gemini · 7 days", "used": 22.0, "reset": int(start+5*DAY)}]}
        usage.save_sample(self.store, readings, json.loads(json.dumps(limits)), sorted(LEDGER.values()), now)
        self.store.cache_put("usage/claude", now, claude)
        usage.BALANCE.parent.mkdir(parents=True, exist_ok=True)
        usage.BALANCE.write_text(json.dumps({"at": now, **({"currency": "USD", "total": 12.4} if not words.chinese() else {"currency": "CNY", "total": 86.4})}))


# ---- the computer. The same moment always gives the same reading.

def sway(at, seed, low, high, slow=900.0):
    """A number that wanders between two limits."""
    phase = random.Random(seed).uniform(0, 6.3)
    return low+(high-low)*(.5+.28*math.sin(at/slow+phase)+.14*math.sin(at/slow*3.7+phase*2)+.08*math.sin(at/slow*11+phase*3))


def readings(at, seed):
    value = lambda name, low, high, slow=900.0: round(sway(at, f"{seed}/{name}", low, high, slow), 1)
    return {"at": at, "cpu_temp_c": value("cpu", 46, 63), "cpu_util_pct": value("load", 12, 48), "load1": value("load1", 4, 13),
            "gpu_temp_c": value("gpu", 44, 61), "gpu_power_w": value("power", 60, 210), "gpu_util_pct": value("video", 5, 58),
            "gpu_mem_mib": round(value("memory", 5200, 9800)), "gpu_fan_pct": round(value("fan", 30, 46))}


GIB, GB = 2**30, 10**9
CARD = 24576


def snapshot(now, seed):
    """What hub/dashboard.py would have collected."""
    latest = readings(now, seed)
    history = [readings(at, seed) for at in range(int(now-DAY)//300*300, int(now), 300)]
    rows = []
    for number, (ident, branch, subject, dirty, disk) in enumerate((("host", "main", "Morning update in three lines", 0, 1.8), ("weather", "phone-week", "One day per row in the 7-day forecast", 4, .9),
                                                                   ("journal", "calendar", "Stickers of the day in the calendar", 7, 1.2), ("pixel", "level-2", "Moon and castle wall for level 2", 3, 2.6))):
        target = BUILT_IN[ident]
        ai, pid = SEATS[ident][4], 4100+number*37
        unit = f"agents-seat@{ident}.service"
        path = "/home/demo/"+target.folder.name
        count = lambda n, ago: {"count": n, "latest": now-ago}
        rows.append({"name": target.folder.name, "path": path, "title": target.title, "group": "Projects", "note": "", "hub_url": "", "hidden": False, "links": [],
                     "at": now, "proc_ok": True, "panes": [], "activity": now-30,
                     "processes": [{"pid": pid, "kind": ai, "cwd": path, "start": now-20*HOUR, "at": now, "remote": None}],
                     "units": [{"name": unit, "pid": pid, "at": now, "agent_container": True, "agent_pids": [pid]}],
                     "claude": count(14+number*5, 30), "codex": {**count(6+number, 90), "threads": []}, "gemini": count(3, 4000),
                     "git": {"state": "Has commits", "branch": branch, "commit": now-(50+number*41)*MINUTE, "subject": subject, "dirty": dirty, "at": now}})
    services = [{"unit": unit, "scope": scope, "state": "active", "type": "simple", "result": "success", "substate": "running", "load": "loaded", "at": now}
                for unit, scope in (("agents-hub.service", "user"), *((f"agents-seat@{i}.service", "user") for i in ("weather", "journal", "pixel")), ("backup.timer", "user"))]
    disk = lambda path, total, used: {"path": path, "at": now, "total": int(total*GB), "used": int(used*GB), "free": int((total-used)*GB),
                                      "pct": round(100*used/total), "mount": path}
    return {"hardware": {"at": now, "monitor": {"latest": latest, "board": None, "history": history},
                         "gpus": [{"name": "Example GPU 24 GB", "driver": "000.00", "limit": "300", "memory": str(CARD)}],
                         "mem": {"MemTotal": 64*GIB, "MemAvailable": 39*GIB}, "uptime": 12.3*DAY, "load": latest["load1"], "sensors": [{"label": "CPU fan", "unit": "rpm", "value": 1180, "at": now}, {"label": "Case fan", "unit": "rpm", "value": 820, "at": now}],
                         "boots": [{"kind": "reboot", "at": now-12.3*DAY, "unclean": False}]},
            "storage": {"at": now, "disks": [disk("/", 1000, 412), disk("/data", 4000, 3080)],
                        "devices": [{"name": "disk0", "type": "disk", "model": "Example SSD", "size": 1000*GB}, {"name": "disk1", "type": "disk", "model": "Example hard disk", "size": 4000*GB}]},
            "services": services, "user_units_ok": True, "queues": [], "projects": rows, "unmatched": [],
            "spool": {"at": now, "incoming": 0, "running": 1, "failed": 0, "heartbeat": now-3, "heartbeat_mtime": now-3}}


def load(now, start, seed):
    """Who uses the computer, the last hour, and the one program that has got stuck."""
    folder = {ident: BUILT_IN[ident].folder.name for ident in LEDGER}
    core = lambda name, low, high, slow=300.0: round(sway(now, f"{seed}/{name}", low, high, slow), 2)
    use, half = build.use, core("scene", 2, 5)
    projects = {folder["weather"]: use(core("w", 1, 5), 3.1, 0, 0, [("node", core("w", .8, 4), 2.1*GIB, 0, 0), ("claude", .2, .6*GIB, 0, 0)], 22),
                folder["journal"]: use(core("j", 1.5, 6), 4.4, 0, 0, [("node", core("j", 1.2, 5), 3*GIB, 0, 0), ("codex", .3, .5*GIB, 0, 0)], 31),
                folder["pixel"]: use(half, 6.8, 6100, core("g", 12, 44), [("blender", half*.9, 5*GIB, 6100, core("g", 12, 44)), ("claude", .2, .7*GIB, 0, 0)], 17),
                folder["host"]: use(core("h", .3, 1.4), 1.9, 0, 0, [("python", core("h", .2, 1), .7*GIB, 0, 0), ("claude", .2, .8*GIB, 0, 0)], 12)}
    busy = sum(row["cpu"] for row in projects.values())+60
    data = {"at": now, "threads": 32, "busy": busy, "memory": {"total": 64*GIB, "used": 25*GIB}, "video": {"total": CARD, "used": 7900},
            "projects": projects, "open": use(.3, 1.4, 0, 0, count=60),
            "queue": [build.job(folder["pixel"], now-7*MINUTE, now, name="blender"), build.job(folder["weather"], now-50, now, True)],
            "stuck": [build.odd("stuck", "job", folder["pixel"], "blender", start-47*MINUTE, .01, 1.6, 1800)]}
    hour = {str(int(now//60)-ago): {folder[ident]: [build.wave(ago+shift, low, high), video and build.wave(ago+shift, 10, video)]
                                    for shift, (ident, low, high, video) in enumerate((("weather", 90, 480, 0), ("journal", 150, 600, 0), ("pixel", 200, 520, 42), ("host", 30, 140, 0)))}
            for ago in range(60)}
    return data, hour


def repos(now, seed):
    """The Git page: three repositories and one project that is no repository."""
    minute, hour = 60, 3600

    def made(subject, before):
        return {"id": f"{(seed*1000003 + int(before)) % 0xfffffff:07x}", "at": now-before, "subject": subject}

    def row(ident, branch, changed, new, deleted, ahead, behind, subject, files, hidden=0):
        commits = [made(subject, 40*minute), made(f"{subject}, second round", 9*hour), made(f"{subject}, first version", 30*hour)]
        return {"name": BUILT_IN[ident].folder.name, "title": BUILT_IN[ident].title, "at": now, "branch": branch,
                "detached": False, "empty": False, "changed": changed, "new": new, "deleted": deleted,
                "files": files, "more": 0, "hidden": hidden, "ahead": ahead, "behind": behind,
                "last": commits[0], "commits": commits}
    return {"at": now, "every": 60, "rows": [
        row("host", "main", 2, 1, 0, 0, 0, "Morning update in three lines", ["bin/hub", "hub/static/load.css", "docs/language.md"]),
        row("weather", "phone-week", 4, 0, 1, 3, 0, "One day per row in the 7-day forecast", ["src/forecast.ts", "src/rain.css", "art/weather-week.jpg", "src/old.ts"]),
        row("journal", "calendar", 7, 2, 0, 1, 2, "Stickers of the day in the calendar", ["src/calendar.ts", "src/stickers.ts"], hidden=1),
    ], "rest": [BUILT_IN["pixel"].title]}


def pulse(story, now, working):
    """Everything that a page calls old after a minute or two. `working`: which chats work right now."""
    store = story.store
    store.cache_put("overview", now, snapshot(now, story.seed))
    data, hour = load(now, story.start, story.seed)
    store.cache_put("load", now, data)
    store.cache_put("load/hour", now, hour)
    store.cache_put("git", now, repos(now, story.seed))
    store.cache_put("mcp/pixel", now-240, [{"name": "calendar", "state": "connected", "tools": ["find_free_time", "list_events"]},
                                           {"name": "blender", "state": "connected", "tools": ["get_scene", "render_view", "run_script"]}])
    store.cache_put("health/pass", now, True)
    for seat, (used, size, *_) in SEATS.items():
        contexts.observe(store, seat, used+int(max(0, now-story.start)*11), size, bool(working.get(seat)), now)
    with store.db(True) as db:
        for seat in SEATS:
            db.execute("UPDATE session_health SET busy=?,changed=CASE WHEN ? THEN ? ELSE changed END WHERE chat=?",
                       (now if working.get(seat) else None, bool(working.get(seat)), now, seat))
        db.execute("UPDATE session_health SET busy=?,changed=? WHERE chat IS NULL AND busy IS NOT NULL", (now, now))
        db.execute("UPDATE bridges SET sign=?,state='idle' WHERE state!='offline' AND closed IS NULL", (now,))


def sizes(store, now):
    folders = {"host": (1.8, (("art", 1.1), ("docs", .2))), "weather": (.9, (("art", .3), ("src", .1))), "journal": (1.2, (("art", .6), ("src", .2))),
               "pixel": (2.6, (("art", 1.4), ("artifacts", .7)))}
    for ident, (whole, parts) in folders.items():
        name = BUILT_IN[ident].folder.name
        for days, share in ((8, .8), (0, 1)):
            at = now-days*DAY-20*MINUTE
            store.size_put(name, time.strftime("%Y-%m-%d", time.gmtime(at)), at, int(whole*share*GB), [{"name": n, "bytes": int(size*GB)} for n, size in parts])
        store.cache_put("du/"+name, now-20*MINUTE, "Collected")
