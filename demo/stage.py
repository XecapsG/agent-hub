"""What happens while somebody looks: chats answer, tasks move, a report arrives. A script, no AI.

One thread does everything, one step after the other, so the same clicks lead to the same story. Waiting is counted by a
clock that never stands still (time.monotonic), so the story also goes on while the time shown is frozen.
"""
from contextlib import ExitStack
import heapq
import itertools
import json
import random
import re
import sys
import threading
import time
import traceback

from controller import hook, seat, stand_in, workspaces
from hub import asks, collaboration, machine, reports, seal, shifts, todos
from hub.store import Problem
from hub.targets import BUILT_IN, TARGETS
from . import clock, content, outside

# What a controller says to words it knows: [words in the message, steps]. A step is (seconds, text), the last one is the
# answer. {said} is the owner's first line. {table} and the names in STAFF stand for the task boards at that moment.
KNOWN = {
    "host": [
        ("weather progress|weather.*(progress|status|summary|how.s|how is|doing)|(progress|status|summary|how.s|how is|doing).*weather", [(1.4, "Looking at its task board."), (4.2, "{weather}")]),
        ("journal progress|journal.*(progress|status|summary|how.s|how is|doing)|(progress|status|summary|how.s|how is|doing).*journal", [(1.4, "Looking at its task board."), (4.2, "{journal}")]),
        ("pixel progress|pixel.*(progress|status|summary|how.s|how is|doing)|(progress|status|summary|how.s|how is|doing).*pixel", [(1.4, "Looking at its task board."), (4.2, "{pixel}")]),
        ("progress|status|summary|update|how.s|how is (?:it|every)|doing|done|last night|report", [(1.4, "Reading the three task boards once more."), (4.2, "{table}\n\nWhat needs your decision is at the top right. I am keeping "
                                                                                                                                                            "an eye on the quiet program of the Pixel Game.")]),
        ("quota|usage|cost|spend|money|token", [(1.2, "Looking at the readings of all five accounts."), (3.8, """**Claude has only 6% left** and is back on Thursday morning. The others have plenty:

| Account | Left | Who uses it now |
|---|---|---|
| Claude | 6% | Weather, game |
| Codex | 62% | Journal |
| Gemini | 78% | Critic |
| Grok | 53% | Testing |
| DeepSeek | $12 | Looking up data |

At this speed Claude lasts until this afternoon. Should Codex take over the Weather Site as well? You decide.""")]),
        ("stuck|quiet|stop|\\bhang", [(1.4, "Checking when that program last wrote a file."), (4.0, "Still no sign of life. The 38 finished pictures are saved. I asked the "
                                                                                                    "Pixel Game controller to stop it and go on from picture 39.\n\nThat "
                                                                                                    "takes about ten minutes, and you will get a report.")]),
    ],
    "weather": [
        ("rain|animation|snow", [(1.4, "Found the part that controls the rain."), (3.4, "{task}"), (6.5, "Noted: **{said}**\n\nclaude:motion is on it and starts with a light "
                                                                                                         "version for you to look at. You will get a report with a picture.")]),
        ("text|font|phone|cramped|bigger|feels", [(1.4, "Checking it at widths of 360, 390 and 430."), (4.6, "All done. Everything fits in one row even on the narrowest phone, "
                                                                                                             "without making the text smaller again.\n\n![Before and "
                                                                                                             "after](art/weather-week.jpg)")]),
        ("progress|status|summary|how is it going|how.s it going", [(1.4, "Looking at the task board."), (4.2, "{weather}")]),
    ],
    "journal": [
        ("sticker|crooked|\\bturn|rotate", [(1.4, "Looking at the part that turns the stickers."), (3.4, "{task}"), (6.5, "Sure: close to straight, the sticker snaps gently into place, so you "
                                                                                                                          "just let go. To keep it tilted, turn it a little further.\n\nIt is on "
                                                                                                                          "the task list, right after swiping.")]),
        ("calendar|month|swipe", [(1.4, "Swiping already follows the finger. I am still adjusting the bounce."), (4.6, "Done. It bounces gently when you let go and only changes the month "
                                                                                                                       "past the halfway point, so it rarely happens by "
                                                                                                                       "accident.\n\n![Calendar page](art/journal-calendar.jpg)")]),
        ("sync|cloud", [(1.6, "You decided against cloud sync for now, so I have not touched it.\n\nIf you change your mind, choose “In the next "
                              "version” under “Decisions”. I will first write down what it costs and where the data is kept.")]),
        ("progress|status|summary|how is it going|how.s it going", [(1.4, "Looking at the task board."), (4.2, "{journal}")]),
    ],
    "pixel": [
        ("hard|easy|easier|level|jump", [(1.4, "First I am looking at where players fell in the last ten games."), (3.4, "{task}"), (6.5, "Four of ten games ended in the same gap. I am making it one tile "
                                                                                                                                          "narrower and giving a little more time in the air.\n\nThen testers "
                                                                                                                                          "play ten more games, and I will send you the numbers.")]),
        ("hero|cute|cape|\\bcat\\b|blueberry", [(1.6, "All three versions are under “Picture review” on the left, where you can compare them side by "
                                                      "side.\n\nOnce you have chosen, click “Decisions” and both levels switch together.")]),
        ("progress|status|summary|how is it going|how.s it going", [(1.4, "Looking at the task board."), (4.2, "{pixel}")]),
    ],
    "paint": [("", [(1.6, "I will do two sketches first, in the colors you described."), (6, "Two sketches are ready, one warmer and one calmer. Tell me which one, "
                                                                                             "and I will paint it in full size.")])],
    "taste": [("", [(3, "I had a look. The direction is right. **First make sure it is still recognizable when small.** Details can come later.")])],
    "data": [("", [(3, "I checked, and the free source is enough. You only need the paid one for updates every ten minutes. It costs about $5 a month.")])],
    "tester": [("", [(3, "I clicked through it as you described, and even a first-time user would find it. Only one spot made me think for two "
                         "seconds: where to click when I am done writing.")])],
}
FALLBACK = [(1.4, "Got it. Let me look at the parts this touches first."), (3.4, "{task}"), (6.5, "> {said}\n\nUnderstood. It is on the board as task **{id}**, assigned "
                                                                                                  "to {who}. Nothing else has to wait for it, and you will get a report "
                                                                                                  "when it is done.")]
STAFF = {"weather": "claude:layout", "journal": "codex:calendar", "pixel": "codex:feel"}
LIVE = ("{table}", *("{"+space+"}" for space in STAFF))
# What follows from an answer on the page: by question and option, then for an answer in words.
DECIDED = {
    "hero": {None: "OK, I will change the hero the way you said and show you a picture first.", 1: "Settled: **A Round Ears** it is. Both levels switch together, and I "
                                                                                                   "will shift the color of the coins a little so they do not blend.", 2: "Settled: **B Little Cape** it is. Both levels switch together, in "
                                                                                                                                                                          "about twenty minutes.",
             3: "Settled: **C Blueberry** it is. Both levels switch together, and it gets a bright outline in the night scene."},
    "source": {None: "OK, I will connect the data the way you said.", 1: "OK, I am connecting the free one: updated every hour, no cost.", 2: "OK, the paid one. You need to open the account yourself. I will put "
                                                                                                                                              "the steps into a report, and we use the free one until then."},
    "sync": {None: "OK, as you say.", 1: "OK, it goes into the next version. First I will write down where the data is kept and what it costs. "
                                         "Nothing starts before you have read it.", 2: "OK, not now. The journal stays on the phone, and I am putting this away."},
    "wall": {None: "OK, I will do two sketches in that mood first."},
}
TASKS = {"hero": ("pixel", "P5"), "source": ("weather", "W9"), "sync": ("journal", "J5")}


def cut(text, most):
    """The beginning of a long text, with … at its end. Words between spaces stay whole."""
    if len(text) <= most:
        return text
    text = text[:most]
    return (text.rsplit(" ", 1)[0] if " " in text[most//2:] else text[:-1]).rstrip(" …")+"…"


class Stage:
    def __init__(self, story, speed=1.0):
        self.story, self.store, self.cfg, self.speed = story, story.store, story.cfg, speed
        self.rng, self.order, self.due = random.Random(story.seed), itertools.count(), []
        self.busy, self.logs, self.seen, self.opened, self.stop = {}, {}, {}, None, threading.Event()
        self.locks, self.numbers = ExitStack(), itertools.count(20)

    # ---- time

    def later(self, seconds, what, *args):
        heapq.heappush(self.due, (time.monotonic()+seconds/self.speed, next(self.order), what, args))

    def every(self, seconds, what):
        def again():
            what()
            self.later(seconds, again)
        again()

    def start(self):
        for ident in BUILT_IN:
            self.sit(ident)
        self.every(10*self.speed, self.refresh)
        self.every(200*self.speed, lambda: self.story.quota(time.time()))
        self.every(.3*self.speed, self.listen)
        self.every(1*self.speed, self.duty)
        self.thread = threading.Thread(target=self.run, name="stage", daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            while self.due and self.due[0][0] <= time.monotonic():
                _, _, what, args = heapq.heappop(self.due)
                try:
                    what(*args)
                except Exception:
                    # One broken step must not end the story. It is a fault, so it is shown.
                    traceback.print_exc(file=sys.stderr)
            self.stop.wait(.05)

    def close(self):
        self.stop.set()
        self.thread.join(5)
        self.locks.close()

    def first_look(self):
        """The first time that somebody opens the page. The story counts from here."""
        if self.opened is None:
            self.opened = time.monotonic()
            for seconds, what in ((16, self.week_done), (34, self.brief_done), (52, self.scene_report), (75, self.cards_done)):
                self.later(seconds, what)

    # ---- the seats

    def sit(self, ident):
        """A chat counts as running while its lock is held. Here this process holds all of them."""
        outside.named(ident)
        self.locks.enter_context(seat.exclusive(ident))
        self.busy.setdefault(ident, ident == "weather")

    def refresh(self):
        now = time.time()
        with self.store.db() as db:
            # The journal controller also works between two answers.
            working = dict(self.busy, journal=self.busy["journal"] or shifts.current(db, "journal")["holder"] == "codex")
        content.pulse(self.story, now, working)
        with self.store.db() as db:
            helping = db.execute("SELECT seat,ident FROM helpers WHERE ended IS NULL").fetchall()
        for row in helping:
            self.story.sign(row["seat"], row["ident"], now-4)

    def say(self, target, text, final=True, author=None, ref=None):
        if author is None:
            with self.store.db() as db:
                author = shifts.current(db, target)["holder"]
        with self.store.db(True) as db:
            hook.add(db, target, "agent", text, time.time(), final, ref, author)

    def listen(self):
        """Take what the owner wrote, like a seat does, and hand over the answers from the page."""
        now = time.time()
        # With a frozen clock no time passes, so an answer goes out at the next look.
        asks.release(self.store, now+asks.HOLD if self.frozen() else now)
        # Putting a chat back restores its inbox. Only a running guest can take a message.
        with self.store.db() as db:
            offline = {r[0] for r in db.execute("SELECT id FROM bridges WHERE state='offline' OR closed IS NOT NULL")}
        for target in list(TARGETS.values()):
            if target.id in offline or self.busy.get(target.id):
                continue
            item = self.log(target.id).claim()
            if item:
                if item["author"] == "hub" and (item["ref"] or "").startswith("note/chat/"):
                    # A change of the chat list gives the project no task.
                    self.log(target.id).arrived(item["id"])
                    continue
                self.busy[target.id] = True
                self.later(.5, self.answer, target.id, item)

    def frozen(self):
        return clock.still is not None

    def log(self, ident):
        return self.logs.setdefault(ident, seat.Log(self.store, ident))

    def answer(self, target, item):
        self.log(target).arrived(item["id"])
        steps, after = self.plan(target, item)
        total = 0
        for number, (seconds, text) in enumerate(steps):
            total = seconds+self.rng.uniform(0, .5)
            if number == len(steps)-1:
                self.later(total, self.finish, target, text, after)
            else:
                self.later(total, self.say, target, text, False)

    def finish(self, target, text, after=None):
        self.say(target, text)
        self.busy[target] = False
        self.refresh()
        if after:
            after()

    # ---- what to answer

    def plan(self, target, item):
        text = item["text"].strip()
        if (item["ref"] or "").startswith(seal.BACK):
            return [(1, "Taken back. The red cape stays. I will skip the blue one.")], None
        if text.startswith("[DECISION]"):
            return self.decided(target, item)
        if text.startswith("[QUESTION BACK]"):
            return self.asked_back(target, text)
        if target == "host" and text.startswith(("[NEW PROJECT]", "[WORKSPACE SETUP]")):
            match = re.search(r"^Id: (\S+)$", text, re.M)
            if match:
                with self.store.db() as db:
                    row = db.execute("SELECT id,title,at FROM projects WHERE id=? AND at=? AND state='submitted'",
                                     (match[1], item["at"])).fetchone()
                if row:
                    return self.new_project(row)
        try:
            packet = json.loads(text.rsplit("\n", 1)[-1])
            if packet["action"] == "create":
                text = packet["goal"]
        except (ValueError, KeyError, TypeError):
            pass
        said = next((line.lstrip("> ").strip() for line in text.splitlines() if line.strip() and not line.startswith(">")), "Look at this picture")
        said = cut(said, 60)
        steps = next((steps for words, steps in KNOWN.get(target, ()) if re.search(words, text, re.I)), FALLBACK)
        board = target in STAFF
        made = self.file(target, said) if any("{task}" in text for _, text in steps) else None
        who = STAFF.get(target, "" if target == "host" else "me")
        fill = {"{said}": said, "{id}": made or "", "{who}": who or "Layout agent", "{table}": self.table(), **{"{"+space+"}": self.standing(space) for space in STAFF},
                "{task}": f"On the board as task {made}, assigned to {who or 'Layout agent'}."}
        for name, value in fill.items():
            steps = [(seconds, text.replace(name, value)) for seconds, text in steps]
        after = (lambda: self.later(18, self.task_done, target, made, said)) if made and board else None
        return steps, after

    def table(self):
        rows = []
        for space in ("weather", "journal", "pixel"):
            tasks = [t for t in self.board(space)["tasks"] if t.get("role") != "management"]
            now = next((t["title"] for t in tasks if t["state"] == "active"), "")
            if not now:
                queued = next((t["title"] for t in tasks if t["state"] == "queued"), "")
                now = f"Next: {queued}" if queued else "Nothing right now"
            done = max((t for t in tasks if t["state"] == "done"), key=lambda t: t["updatedAt"])
            rows.append(f"| {TARGETS[space].title} | {done['title']} | {now} |")
        return "\n".join(["| Project | Last finished | Now |", "|---|---|---|", *rows])

    def standing(self, space):
        """How things stand in one project."""
        tasks = sorted((t for t in self.board(space)["tasks"] if t.get("role") != "management"), key=lambda t: -t["updatedAt"])
        having = lambda state: [t["title"] for t in tasks if t["state"] == state]
        active, waiting, queued, done = having("active"), having("blocked"), having("queued"), having("done")
        lines = [f"- In progress: **{title}**" for title in active] or ["- Nothing in progress right now"]
        lines += [f"- In review: {title}" for title in having("review")]
        lines += [f"- Waiting for your decision: {title}" for title in waiting]
        lines += [f"- Next: {title}" for title in queued[:1]]
        lines += [f"- Last finished: {title}" for title in done[:1]]
        return f"How **{TARGETS[space].title}** stands:\n\n{"\n".join(lines)}"

    def file(self, target, title):
        """A new task from a message, on the board of the project or in the host's list."""
        title = re.sub(r"[/\\`{}<>=;]", " ", title)
        title = cut(title, 54 if title.rstrip("…").isascii() else 36).strip()
        if target == "host" or target not in STAFF:
            if target != "host":
                return ""
            try:
                ident = todos.add(self.store, content.ME, [title or "Look into this"], None, "Layout agent")[0]["id"]
            except Problem:  # The words do not fit into a title.
                ident = todos.add(self.store, content.ME, [f"Small job {next(self.numbers)}"], None, "Layout agent")[0]["id"]
            todos.change(self.store, content.ME, "start", [ident])
            return ident
        ident = target[0].upper()+str(next(self.numbers))
        now = time.time()
        data = self.board(target)
        data["tasks"].append(content.task(ident, "queued", title, STAFF[target], now, now, "Just added", "Starting now"))
        data["events"].append(dict(taskId=ident, at=now, kind="assign", by="controller"))
        self.write(target, data)
        self.later(4, self.move, target, ident, "active", "start", "In progress", "Send a picture when done")
        return ident

    # ---- boards

    def board(self, space):
        return json.loads(content.board_file(self.story.home, space).read_text())

    def write(self, space, data):
        path = content.board_file(self.story.home, space)
        draft = path.with_name("board.new")
        draft.write_text(json.dumps(data, ensure_ascii=False))
        machine.replace(draft, path)

    def move(self, space, ident, state, kind, summary="", next_=""):
        data, now = self.board(space), time.time()
        for task in data["tasks"]:
            if task["id"] == ident:
                task.update(state=state, updatedAt=now, summary=summary, next=next_)
                data["events"].append(dict(taskId=ident, at=now, kind=kind, by=task["owner"] or "controller"))
        self.write(space, data)

    def sum_up(self, space, summary, next_):
        """What the controller writes about the whole project."""
        data = self.board(space)
        data["tasks"][0].update(summary=summary, next=next_, updatedAt=time.time())
        self.write(space, data)

    def task_done(self, space, ident, said):
        self.move(space, ident, "done", "done", "Finished")
        reports.add(self.store, self.cfg, content.ME, space, cut(f"Done: {said}", 60), "Finished the way you described it, and the checker has seen it "
                                                                                       "too.\nIf you want more changes, just say so in the chat.", (), [ident], f"task/{space}/{ident}")

    # ---- the page: decisions, duty, new projects

    def decided(self, target, item):
        with self.store.db() as db:
            rows = db.execute("SELECT id,choice,words FROM asks WHERE message=? ORDER BY id", (item["id"],)).fetchall()
        words = []
        for row in rows:
            key = self.story.asks.get(row["id"])
            words.append(DECIDED.get(key, {}).get(row["choice"] or None, "OK, as you decided."))
            if key in TASKS:
                space, ident = TASKS[key]
                if (key, row["choice"]) == ("sync", 2):
                    self.later(4, self.move, space, ident, "done", "done", "The owner decided against it for now")
                else:
                    self.later(4, self.move, space, ident, "active", "start", "The owner has decided, work is under way", "Report when done")
        after = None
        if any(self.story.asks.get(row["id"]) == "hero" for row in rows):
            after = lambda: self.later(20, self.hero_done)
        return [(1.4, "I see your decision and am starting right away."), (3.6, "\n\n".join(words) or "OK, as you decided.")], after

    def asked_back(self, target, text):
        with self.store.db() as db:
            row = db.execute("SELECT entry FROM ask_notes WHERE seat=? AND owner=1 ORDER BY id DESC LIMIT 1", (target,)).fetchone()
        words = "Both can be changed later, and the recommended one is the least work to start with. If it does not feel right, switching takes about half a day and nothing else has to be redone."
        if row and len(row["entry"]) < 64:
            self.later(3.4, asks.explain, self.store, content.ME, target, int(row["entry"]), words)
        return [(3.6, "I added an explanation below that question. Read it first and take your time.")], None

    def hero_done(self):
        self.move("pixel", "P5", "done", "done", "Both levels have the new hero")
        reports.add(self.store, self.cfg, content.ME, "pixel", "The new hero is in", "Both levels have it, and the jump was drawn again too.\nNext come the "
                                                                                     "sounds of the coins.", ["art/pixel-level2.jpg"], ["P5"])

    def new_project(self, row):
        self.later(3, self.project, row, "opening")
        self.later(8, self.project, row, "open")
        return [(1.5, "The name and the folder are fine. Setting it up now."), (4, "The folder and the task board are ready. Getting its controller started."),
                (9, f"**{row['title']}** is ready. Switch to it at the top left to talk to its controller.")], None

    def project(self, request, state):
        ident, now = request["id"], time.time()
        with self.store.db(True) as db:
            previous = "submitted" if state == "opening" else "opening"
            if not db.execute("""UPDATE projects SET state=?,opened=coalesce(opened,?),changed=?
                                 WHERE id=? AND at=? AND state=?""", (state, now, now, ident, request["at"], previous)).rowcount:
                return
            row = db.execute("SELECT * FROM projects WHERE id=?", (ident,)).fetchone()
            if state == "open" and row["initial_controller"] == "codex":
                number = shifts.begin(db, ident, "codex", "project", content.ME)
                db.execute("UPDATE shifts SET state='on',began=?,told=? WHERE id=?", (now, now, number))
                db.execute("UPDATE projects SET initial_shift=? WHERE id=?", (number, ident))
        path = self.story.home/row["folder"]/collaboration.BOARD
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(workspaces.starter(row, now))
        if state == "open" and ident not in self.busy:
            self.sit(ident)
            self.say(ident, f"Hello, I am the controller of this project. I have read what you wrote:\n\n{workspaces.quoted(row['purpose'])}\n\nShall "
                            "I start with a very small version that you can already see?")

    def duty(self):
        """Another AI takes over a chat after the owner's tap, or gives it back."""
        for space in ("weather", "journal", "pixel"):
            with self.store.db() as db:
                row = shifts.current(db, space)
            mark = (row["id"], row["state"])
            if row["state"] not in ("asked", "ending") or self.seen.get(space) == mark:
                continue
            self.seen[space] = mark
            self.later(3.5, self.take_over if row["state"] == "asked" else self.give_back, space, row)

    def take_over(self, space, row):
        with self.store.db(True) as db:
            if shifts.current(db, space)["id"] != row["id"]:
                return
            db.execute("UPDATE shifts SET state='on',began=?,told=? WHERE id=?", (time.time(), time.time(), row["id"]))
        if row["holder"] == "codex":
            self.say(space, stand_in.BEGUN, author="hub", ref=f"shift/{row['id']}/began")
            self.busy[space] = True
            self.later(2, self.say, space, "Reading the brief and the task board.", False)
            self.later(6, self.finish, space, "I’m Codex, the controller. I’ve read the brief and will continue the work on the board. Your decisions still stand.")
        else:
            self.busy[space] = True
            self.later(2, self.say, space, "I’m Claude, the controller. I’ll first review the changes Codex made.", False)
            self.later(6, self.finish, space, "I have checked it all. The changes from Codex are fine and are merged now. Going on from here.")

    def give_back(self, space, row):
        self.say(space, stand_in.ENDED, author="hub", ref=f"shift/{row['id']}/ended")
        with self.store.db(True) as db:
            if shifts.current(db, space)["id"] == row["id"]:
                shifts.begin(db, space, "claude", "owner", content.ME)

    # ---- what happens by itself, counted from the first look

    def end_helper(self, ident):
        with self.store.db(True) as db:
            db.execute("UPDATE helpers SET ended=? WHERE ident=?", (time.time(), ident))

    def week_done(self):
        """The answer that the weather chat was working on."""
        self.end_helper("checks01")
        self.say("weather", "The layout is ready. Checking it at three phone widths.", False)
        self.later(9, self.end_helper, "layout01")
        self.later(9, self.move, "weather", "W12", "review", "review", "One day per row, text enlarged to 18 px", "Ask Gemini to look it over")
        self.later(9, self.sum_up, "weather", "The 7-day forecast for phones is done, and the colors are being checked", "Finish the air quality card, then connect the chosen data")
        self.later(10, self.finish, "weather", """Done: one day per row, and the text went from 10 to 18 px.

![Before and after](art/weather-week.jpg)

“Apparent temperature” now has plainer words:

| Before | Now |
|---|---|
| Apparent temperature 14° | **Feels like 14°** |
| Humidity 82% | Folded away until you tap |

It fits even the narrowest phone. Gemini is checking whether the colors are clear enough.""")

    def brief_done(self):
        self.end_helper("morning1")
        todos.change(self.store, content.ME, "done", ["T1"])

    def scene_report(self):
        self.move("pixel", "P6", "review", "review", "The moon, the castle wall and the platforms are in place", "Ask Gemini to check the colors")
        self.end_helper("scenes01")
        reports.add(self.store, self.cfg, content.ME, "pixel", "The scene for level 2 is finished", "The moon, the castle wall and the glowing flowers are in place.\nThe "
                                                                                                    "hero with the little cape stands in for now, and the size is just "
                                                                                                    "right.", ["art/pixel-level2.jpg"], ["P6"])
        self.say("pixel", "The scene for level 2 is finished. There is a picture in the report.\n\n![Level 2](art/pixel-level2.jpg)")

    def cards_done(self):
        self.move("weather", "W11", "done", "done", "Added a plain sentence: good time to open a window")
