"""Is it moving? What the owner sees of a task: one of five plain words, and for one that stands still the reason.

now     somebody is seen at work on it, or a program that runs by itself still gets further
yours   an open question that the owner can tap
next    nobody is on it at this moment
parked  its controller or the owner put it aside, or nobody has touched it for STILL
done    finished, or no longer needed

Only the page uses these words, see place(). The states of the boards stay as they are for the controllers and for bin/hub (overview.GROUPS).
What the page cannot say by itself, the controller hears once, in the notes of hub/asked.py: a task that waits for the owner without a question,
and two tasks that look like the same one.
"""
from collections import Counter
from functools import lru_cache
import re

from .extras import owner_pages
from .store import require

LANES = ("now", "yours", "next", "parked", "done")
# Seconds until a program without news no longer runs, until a busy controller is no longer thought to be at the task it moved on last, and until a
# task that nobody touches is put aside.
FRESH, LATELY, STILL = 600, 3*3600, 2*86400
OWNERS = {"owner", "the owner", "you"}
# Boards rarely fill in a question. A step such as "Owner chooses" or "after your review" says the same.
OWNER = re.compile(
    r"\b(?:your|the owner['’]s|owner['’]?s?)\s+(?:[a-z]+\s+)?(?:approval|decision|review|answer|choice|sign-?off|go-ahead|confirmation|ok(?:ay)?|verdict)\b|"
    r"\b(?:owner|you)\s+(?:chooses?|decides?|approves?|picks?|confirms?|selects?|(?:(?:has|have|needs?)\s+)?to\s+(?:choose|decide|approve|pick|confirm|select))\b|"
    r"\b(?:wait(?:s|ing)?\s+(?:for|on)|ask)\s+(?:you|the\s+owner)\b", re.I)


# ---- programs that run by themselves

def programs():
    """By name: what this installation can read of a long job that nobody has to watch. Each says {at, done, total, unit, over}, or None when
    it cannot be read. Only these names count, so a task can never point the Hub at a file or a command."""
    read = getattr(owner_pages(), "programs", None)
    return read() if read else {}


def known(name):
    names = sorted(programs())
    require(not name or name in names, "There is no such program to follow."+(" Known: "+", ".join(names)+"." if names else ""))
    return name


def program(name, now):
    found = programs()[name]() if name in programs() else None
    if not found:
        return None
    moves = not found["over"] and -30 <= now-found["at"] < FRESH
    # Its time only once it stands still: a list with a new time every minute would be sent again every minute.
    return {"done": found["done"], "total": found["total"], "unit": found["unit"], "moves": moves, **({} if moves else {"at": found["at"]})}


# ---- the five words

def wants_owner(row, plan):
    """Whether the text of a task, or the step it is at, says that the owner has to decide something."""
    plan = plan or {"steps": [], "step": 0, "starts": None, "ends": None}
    at, steps = plan["step"], plan["steps"]
    one = steps[max(0, at-1)] if steps else {"text": "", "who": ""}
    said = [one["text"], (plan["ends" if at else "starts"] or {}).get("words", ""), "" if at else row["step"]]
    if one["who"].lower() in OWNERS or any(map(OWNER.search, said)):
        return True
    # A title describes the task, also with words such as "waiting for you". Without a plan it counts when it ends with them.
    title = re.sub(r"\W+$", "", row["title"])
    return not steps and row["state"] != "queued" and any(m.end() == len(title) for m in OWNER.finditer(title))


def place(row, kind, plan, waits, asked, runs, leaving, now):
    """The word for a task, and why it stands still. `kind`: its group in overview.py. `asked`: a question is open."""
    if kind in ("done", "dropped"):
        return "done", ""
    if leaving:
        return "parked", "needless"
    if asked:
        return "yours", ""
    if kind == "working" or runs and runs["moves"]:
        return "now", ""
    if waits == "later":
        return "parked", "later"
    if kind == "paused":
        return "parked", "held"
    if waits in ("answered", "resolved"):
        return "next", "answered"
    if waits or wants_owner(row, plan):
        return "next", "ask"
    if row["state"] != "queued" and now-max(row["at"], row["sign"] or 0) >= STILL:
        return "parked", "still"
    return "next", "stopped" if runs else {"blocked": "after", "review": "check", "quiet": "begun"}.get(kind, "")


def likely(tasks, now):
    """The controller is busy and nobody can see with what. Then it is most likely the task that it moved on last, and the page says so."""
    if any(t["lane"] == "now" for t in tasks):
        return
    begun = [t for t in tasks if t.get("why") == "begun" and not t.get("board") and now-t.get("seen", t["at"]) < LATELY]
    if begun:
        # One of its own comes before one that it gave to somebody.
        last = max(begun, key=lambda t: (t.get("owner") == "host", t.get("seen", t["at"]), t["id"]))
        last.update(lane="now", why="likely")


# ---- the same thing twice

SMALL = {"a", "an", "and", "the", "of", "for", "to", "in", "on", "with", "it", "its", "is", "s"}


def words(title):
    """What a title is about: its words without their endings, and Chinese in pairs of signs."""
    found = Counter(re.sub(r"(?:ing|ed|es|s)$", "", w) if len(w) > 4 else w for w in re.findall(r"[a-z]+", title.lower()) if w not in SMALL)
    for part in re.findall(r"[\u3400-\u9fff]+", title):
        found.update(part[n:n+2] for n in range(max(1, len(part)-1)))
    return found


@lru_cache(16)
def twice(rows):
    """Pairs of open tasks that look like one: [id, title, id, title]. `rows`: (id, title, message of the owner). One of the two has to come
    from the owner. Numbers tell apart what else is named alike."""
    rows = [(*row, words(row[1]), sorted(re.findall(r"\d+", row[1]))) for row in rows]
    found = []
    for n, (a, title, one, mine, first) in enumerate(rows):
        for b, again, other, theirs, second in rows[n+1:]:
            if not (one or other) or first != second or min(len(mine), len(theirs)) < 2:
                continue
            alike = 2*sum((mine & theirs).values())/(sum(mine.values())+sum(theirs.values()))
            if alike >= .8:
                found.append([a, title, b, again])
    return found
