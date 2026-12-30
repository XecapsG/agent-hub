"""Which notes of a running turn stand open in a chat, and which messages of the owner a text answers.

A long turn can take hours, and the owner reads along. So a note stands open when it holds something to read: a table, a heading, a list, or
many words. So do the first real words after a message of the owner, and the first words of any length after one that came into running work.
"I am looking into it" stays in the fold. That is layout alone, and it may look at length and form.

Which message a text answers is another matter, see tied(). Only that takes the waiting mark from a message, and never the length or the time.
A note that answers a message always stands open. One rule for the page, the small window, the search in a chat and the news of an answer. It
holds for older messages too. The dashboard reads no text and goes on with the last end of a turn."""
from functools import lru_cache
import json
import re
import time

from .store import OWNED

HAN = re.compile(r"[\u3400-\u9fff]")
HEADING, ITEM, FENCE = re.compile(r"#{1,6} \S"), re.compile(r"(?:[-*•]|\d{1,2}[.)\u3001]) ?\S"), ("```", "~~~")
# In letters. A Chinese sign says about as much as two. Shorter ones are the usual three sentences of progress, up to seventeen in an hour.
LONG, REAL, ITEMS = 400, 120, 3
SINCE = "coalesce(handed,delivered)"
TURNS = "AND coalesce(ref,'') NOT LIKE 'shift/%'"  # A change of duty ends no turn.
BEGAN = "answers/since"
# A quote: how many pairs of words it has at least, unless it is the whole message, what part of them stands in the message, and how far the next one is.
PAIRS, ALIKE, APART = 2, .7, .25


def width(text):
    return len(text)+len(HAN.findall(text))


@lru_cache(4096)
def substance(text):
    """A table (also rows with | without a line of dashes), a heading, a list of three, or a long text."""
    if width(text) > LONG:
        return True
    items = before = run = 0
    fenced = False
    for line in map(str.strip, text.splitlines()):
        if line.startswith(FENCE):
            fenced = not fenced
        # The same rows that the page draws as a table, see tableAt in hub/static/media.js.
        cells = 0 if fenced or "|" not in line else line.strip("|").count("|")+1
        run = run+1 if cells > 1 and cells == before else 1
        if run > 1 and (cells > 2 or run > 2 or line[0] == "|") or not fenced and HEADING.match(line):
            return True
        before = cells
        items += not fenced and bool(ITEM.match(line))
    return items >= ITEMS


def first(db, row):
    """Whether this note is the first with real words after the newest message that the session knew, or the first of any length when that
    message came into running work. The answer to a short question is often short. An answered question card needs none."""
    late = db.execute(f"SELECT id,{SINCE} AS since FROM seat_messages INDEXED BY seat_voice WHERE seat=? AND id<? AND role='owner' AND {OWNED} "
                      "AND stopped IS NULL ORDER BY id DESC LIMIT 10", (row["seat"], row["id"])).fetchall()
    late = sorted((r for r in late if r["since"] and r["since"] <= row["at"]), key=lambda r: -r["since"])
    asked = next((r for r in late if not db.execute("SELECT 1 FROM asks WHERE message=?", (r["id"],)).fetchone()), None)
    if not asked:
        return False
    before = db.execute("SELECT text,final FROM seat_messages WHERE seat=? AND id>? AND id<? AND role='agent' AND at>=? "
                        "AND (author IS NULL OR author!='hub') ORDER BY id", (row["seat"], asked["id"], row["id"], asked["since"])).fetchall()
    if width(row["text"]) < REAL and not substance(row["text"]):
        if before:
            return False
        above = db.execute(f"SELECT final FROM seat_messages WHERE seat=? AND id<? AND role='agent' AND at<? {TURNS} ORDER BY id DESC LIMIT 1",
                           (row["seat"], row["id"], asked["since"])).fetchone()
        return bool(above and not above["final"])
    return not any(other["final"] or width(other["text"]) >= REAL or substance(other["text"]) for other in before)


# ---- which messages a text answers

def tokens(text):
    """Chinese by its signs, other languages by their words. Marks and capitals do not count."""
    return re.findall(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+", text.lower())


def quoted(line, rows, given):
    """The one message that these words were taken from. Speech is often put right in a quote, so most of the words are enough. Words that fit
    several messages count only when one of these came with this turn."""
    parts = [found for part in re.split(r"\u2026+|\.{3,}", line) if (found := tokens(part))]
    pairs = [pair for part in parts for pair in zip(part, part[1:])]
    fits = {}
    for number, texts in rows.items():
        # The whole message fits better than a part of a longer one.
        fits[number] = max((2 if [text] == parts else sum(pair in known for pair in pairs)/len(pairs) if len(pairs) >= PAIRS else 0 for text, known in texts), default=0)
    best = max(fits.values(), default=0)
    close = [number for number, share in fits.items() if best >= ALIKE and share > best-APART]
    if len(close) > 1:
        close = [number for number in close if number in given]
    return close if len(close) == 1 else []


def turn(db, row):
    """What the session was given for the turn of this text, those of the Hub too, and whether it was at work before the first of it came."""
    end = db.execute(f"SELECT ifnull(max(id),0) FROM seat_messages INDEXED BY seat_final WHERE seat=? AND role='agent' AND final=1 AND id<? {TURNS}",
                     (row["seat"], row["id"])).fetchone()[0]
    # Handed over after the end before this one, or on the way still: a receipt can come later than the answer.
    given = db.execute(f"""SELECT id,author,{SINCE} AS since FROM seat_messages INDEXED BY seat_turn WHERE seat=? AND role='owner' AND delivered IS NOT NULL
                           AND stopped IS NULL AND max(id,ifnull(after_id,0))>=? AND max(id,ifnull(after_id,0))<?
                           UNION ALL SELECT id,author,handed FROM seat_messages INDEXED BY seat_waiting WHERE seat=? AND role='owner' AND delivered IS NULL
                           AND stopped IS NULL AND id>? AND id<?""", (row["seat"], end, row["id"], row["seat"], end, row["id"])).fetchall()
    given = [r for r in given if r["since"] and r["since"] <= row["at"]]
    worked = given and db.execute("SELECT 1 FROM seat_messages WHERE seat=? AND id>? AND id<? AND role='agent' AND at<? AND (author IS NULL OR author!='hub') LIMIT 1",
                                  (row["seat"], end, row["id"], min(r["since"] for r in given))).fetchone()
    return given, bool(worked)


def told(db, row):
    """Messages of which this text names every task, when all of them are over."""
    from . import alignment, todos
    space = row["seat"]
    named = {word for word in re.findall(r"(?<![\w-])[TH][1-9]\d{0,14}(?![\w-])", row["text"]) if todos.own(space, word)}
    asked = [r[0] for r in db.execute("SELECT DISTINCT message FROM task_origins WHERE space=? AND message<? AND task IN (SELECT value FROM json_each(?))",
                                      (space, row["id"], json.dumps(sorted(named))))]
    tasks = alignment.references(db, space, asked)
    over = {todos.name(r["id"], space) for r in db.execute("SELECT id FROM todos WHERE space=? AND state IN ('done','dropped') AND id IN (SELECT value FROM json_each(?))",
                                                           (space, json.dumps([todos.own(space, word) for word in named])))}
    return [number for number in asked if set(tasks[number]) <= named & over]


def tied(db, row):
    """The messages of the owner that this text answers, by their numbers. Nothing here guesses. The signs, the clearest first: the session
    named the message (`say --to`), it quotes its words in a line that begins with ">", it ends a turn that began with this message and was
    given nothing else, or it names all tasks of a message and they are over. None of them: nobody knows, and the messages go on waiting."""
    if row["final"] and row["answers"]:
        return [row["answers"]]
    if match := re.fullmatch(r"answered/(\d{1,18})", row["ref"] or ""):
        return [int(match[1])]
    if row["author"] == "hub":
        return []
    lines = [line for line in re.findall(r"(?m)^ {0,3}>[> \t]*(\S.*)$", row["text"])][:20]
    if not lines and not row["final"]:
        return []
    given, worked = turn(db, row)
    mine = [r["id"] for r in given if r["author"] != "hub"]
    if lines:
        rows = db.execute(f"SELECT id,CASE WHEN author IS NULL THEN text END AS text,said,stopped,{SINCE} AS since FROM seat_messages WHERE seat=? AND id<? AND role='owner' AND {OWNED} "
                          "ORDER BY id DESC LIMIT 40", (row["seat"], row["id"])).fetchall()
        texts = {r["id"]: [(found, set(zip(found, found[1:]))) for text in (r["text"], r["said"]) if (found := tokens(text or ""))]
                 for r in rows if r["stopped"] is None and r["since"] and r["since"] <= row["at"]}
        if found := sorted({number for line in lines for number in quoted(line, texts, mine)}):
            return found
    if not row["final"]:
        return []
    alone = mine if len(given) == 1 and not worked else []
    return sorted({*alone, *told(db, row)})


def begin(store):
    """Controllers quote what they answer since this day. For an older answer nobody could tell, so it keeps every message of its turn."""
    if store.cache(BEGAN)[1] is None:
        store.cache_put(BEGAN, time.time(), time.time())


def answers(store, db, row):
    """tied() for one text, kept for the next page that asks. A receipt can come later than the answer, so without all of them it is read again."""
    seen = kept(store)
    if "since" not in seen:
        known = db.execute("SELECT value FROM cache WHERE name=?", (BEGAN,)).fetchone()
        seen["since"] = json.loads(known[0]) if known else 0
    key = "answers", row["id"], bool(row["final"])
    if key in seen:
        return seen[key]
    found = tied(db, row)
    if not found and row["final"] and row["at"] < seen["since"]:
        found = sorted(r["id"] for r in turn(db, row)[0] if r["author"] != "hub")
    if found or not row["final"] or not db.execute("SELECT 1 FROM seat_messages INDEXED BY seat_waiting WHERE seat=? AND role='owner' AND delivered IS NULL "
                                                   f"AND stopped IS NULL AND {OWNED} AND id<? LIMIT 1", (row["seat"], row["id"])).fetchone():
        seen[key] = found
    return found


def kept(store):
    seen = getattr(store, "_standing", None)
    if seen is None or len(seen) > 8192:
        seen = store._standing = {}
    return seen


def mark(store, db, row):
    """What the page needs to know about a text of the agent: "answers", the numbers of the messages that it answers, and for a note "open"."""
    if row["role"] != "agent":
        return {}
    found = answers(store, db, row)
    if row["final"]:
        return {"answers": found}
    if row["author"] == "hub":
        return {}
    seen = kept(store)
    if row["id"] not in seen:
        seen[row["id"]] = bool(found) or substance(row["text"]) or first(db, row)
    return {"open": True, **({"answers": found} if found else {})} if seen[row["id"]] else {}


def last(store, db, seat):
    """The newest answer in a chat, or a note that stands open after it: its id and time. None without any. Every open page asks once a second."""
    final = db.execute("SELECT id,at FROM seat_messages INDEXED BY seat_final WHERE seat=? AND role='agent' AND final=1 ORDER BY id DESC LIMIT 1", (seat,)).fetchone()
    for row in db.execute("SELECT id,seat,role,final,author,at,text,ref FROM seat_messages WHERE seat=? AND id>? AND role='agent' AND final=0 "
                          "AND (author IS NULL OR author!='hub') ORDER BY id DESC LIMIT 60", (seat, final["id"] if final else 0)):
        if mark(store, db, row):
            return row
    return final
