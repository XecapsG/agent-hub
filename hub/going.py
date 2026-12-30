"""Keep a project going by itself: when nobody works and work is left, one short Hub message wakes its controller.

A controller ends its turn with "next I will ...", and nothing starts the next turn. After QUIET seconds the Hub does. Its message is
an ordinary [HUB] note in the chat: information, never the owner's word, and it approves nothing. The owner switches this on or off
for each project in Tasks. Without a choice a project stays off, unless its private code says otherwise (keeps_going in hub/extras.py).
The same switch lets the Hub tell a controller once in a while that it does everything itself although helpers are free, see alone(), or that only
some of its places are used while tasks wait, see few().

Everything here is decided by fixed rules on the Hub's own rows: facts() reads them, decide() says why nobody is woken, or "speak".
No model reads a chat for this. Of an answer only a few fixed words count, and the one line that says what the controller waits for.

The cache holds the owner's choice (going/on/), the line for the page (going/now/), what each message said (going/said/) and when
the owner last wrote into a chat (going/typing/). The messages themselves are the count: nothing else has to be kept in step.

A message also names what hub/asked.py would remind of: owner messages that nobody has sorted, and rough times that are over. So a controller
gets one message, not two. That reminder waits while this one is about to speak, see soon().
"""
from datetime import datetime
import json
import re
import time
import uuid
from zoneinfo import ZoneInfo

from . import asked, contexts, people as crews, shifts
from .extras import extra, owner_pages
from .names import SETTINGS, room
from .notes import UNDER_WAY, UNSURE
from .store import OWNED, dump, require
from .targets import HUB, TARGETS, folders, workspace, workspaces

EVERY = 20
WORDS = "CASE WHEN author='owner' THEN said ELSE text END"  # Of a message from another chat only what the owner said, not the lines around it.
QUIET, GAP, DAY = 120, 600, 86400  # Seconds nobody works before a message, between two messages, and in which MOST counts.
MOST, TWICE, LOW = 12, 2, 5  # Messages without a word of the owner, answers without work, and percent of quota that is too little.
OWN = 1800  # A command that the controller left running counts as work for so long.
TYPING, LONG, STEPS = 60, 120, 3  # The owner wrote this recently. A turn this long, or with so many notes on the way, was work.
ALONE, AGAIN, TWICE = 600, 1800, 2  # A controller has worked by itself for so long, the time between two notes about that, and how many one turn gets.
ON, NOW, SAID, TYPES, REF, LONE = "going/on/", "going/now/", "going/said/", "going/typing/", "note/going/", "note/going-alone/"
NAMES = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini", "grok": "Grok", "deepseek": "DeepSeek"}

# What an answer says about what comes, sentence by sentence. A step that begins when the owner has spoken is no next step.
# Each knows the same words in English and in Chinese.
NEXT = re.compile(r"\bnext\b(?! (?:week|month|time|year))|\bI(?:['’]ll| will|['’]m going to| am going to)\b|\bstill (?:open|to do|missing|left)\b|"
                  r"\bcontinu(?:e|ing)\b|"
                  r"\u4e0b\u4e00\u6b65|\u63a5\u4e0b\u6765|\u63a5\u7740|\u968f\u540e|\u6211\u4f1a|\u6211\u5c06|\u7ee7\u7eed|\u8fd8\u8981|\u8fd8\u9700|\u8fd8\u5dee|\u5269\u4e0b", re.I)
OWNER = re.compile(r"\b(?:wait(?:s|ing)? (?:for|on)|needs?|until) (?:your|the owner(?:['’]s)?)\b|"
                   r"(?:\u7b49|\u5f85|\u9700\u8981)(?:\u4f60|\u60a8|\u7ad9\u4e3b)(?:\u6765|\u7684)?"
                   r"(?:\u51b3\u5b9a|\u56de\u7b54|\u56de\u590d|\u7b54\u590d|\u786e\u8ba4|\u9009\u62e9|\u6279\u51c6|\u62cd\u677f)", re.I)
LATER = re.compile(r"\b(?:once|after|when|if|as soon as) (?:you|your|the owner)\b|"
                   r"(?:\u4f60|\u60a8|\u7ad9\u4e3b)[^\uff0c,]{0,16}(?:\u4e4b\u540e|\u4ee5\u540e|\u540e|\u518d)", re.I)
PAUSED = re.compile(r"\b(?:is|are|stays?|remains?|now) (?:paused|on hold)\b|\u5df2(?:\u7ecf)?\u6682\u505c|\u4fdd\u6301\u6682\u505c|\u5148\u6682\u505c", re.I)
FINISHED = re.compile(r"\b(?:everything|all (?:open )?(?:work|tasks|steps)) (?:is|are) (?:now )?(?:done|finished|completed?)\b|"
                      r"\bnothing (?:is |else (?:is )?)?(?:left|open|remains|to do)\b|\bno (?:open|remaining|further|other) (?:work|tasks?|steps?)\b|"
                      r"\u5168\u90e8(?:\u4efb\u52a1|\u5de5\u4f5c|\u4e8b\u60c5)?\u90fd?\u5df2?\u7ecf?(?:\u5b8c\u6210|\u505a\u5b8c)|"
                      r"(?:\u4efb\u52a1|\u5de5\u4f5c|\u4e8b\u60c5)\u90fd\u5df2?\u7ecf?(?:\u5b8c\u6210|\u505a\u5b8c)|"
                      r"\u6ca1\u6709(?:\u5269\u4f59|\u672a\u5b8c\u6210|\u5f85\u529e|\u5176\u4ed6|\u522b\u7684|\u5269\u4e0b)\u7684?(?:\u4efb\u52a1|\u5de5\u4f5c|\u4e8b|\u6b65\u9aa4)", re.I)
WAITS = re.compile(r"^[\W_]*(?:waiting|waits?) for\b[\W_]*(.+)$|^[\W_]*(?:\u5728\u7b49|\u7b49\u5f85|\u7b49)\s*[*_]*[\uff1a:]\s*(.+)$", re.I | re.M)
WAITING = re.compile(r"[^.!?\u3002\uff01\uff1f\n]*(?:\bwait(?:s|ing)? (?:for|until|on)\b|\bblocked (?:by|on|until)\b|"
                     r"\u7b49\u5f85|\u5728\u7b49|\u53d7\u963b|\u7b49[^\u7ea7\u4e8e\u7b49\uff0c,]{0,24}(?:\u7ed3\u679c|\u5b8c\u6210|\u56de\u590d|\u51b3\u5b9a|\u7ed3\u675f|\u786e\u8ba4))"
                     r"[^.!?\u3002\uff01\uff1f\n]*", re.I)
# The owner wants the controller itself to do it, and a release or a check that it has just begun.
SELF = re.compile(r"\b(?:do|fix|write|make|handle|finish) (?:it|this|that|them|these) (?:all )?yourself\b|\bby yourself\b|\b(?:no|without(?: any| a)?) (?:helpers?|agents?|subagents?)\b|"
                  r"\u4f60(?:\u81ea\u5df1|\u4eb2\u81ea)(?:\u6765|\u505a|\u5e72|\u6539|\u5199|\u5904\u7406|\u5b8c\u6210)|"
                  r"(?:\u4e0d\u8981|\u522b|\u4e0d\u7528)(?:\u518d)?(?:\u6d3e|\u53eb|\u627e|\u7528)(?:\u4eba|\u52a9\u624b|agent)", re.I)
RELEASE = re.compile(r"\breleas(?:e|es|ing)\b|\bdeploy|\bpublish|\b(?:go|goes|going) live\b|\brunning (?:the |all |every )?[\w ]{0,20}(?:tests?|checks?|suite)\b|"
                     r"\u53d1\u5e03|\u4e0a\u7ebf|\u90e8\u7f72|(?:\u8dd1|\u8fd0\u884c|\u6b63\u5728)[^\uff0c\u3002]{0,8}(?:\u6d4b\u8bd5|\u68c0\u67e5)", re.I)
# Hub rows that tell nothing new: these notes themselves, the reminder of what is not sorted, new instructions, and the helper limits, which the Hub repeats when a quota moves.
OLD = f"coalesce(ref,'') NOT GLOB 'note/going*' AND coalesce(ref,'') NOT GLOB 'note/staff/*' AND coalesce(ref,'') NOT GLOB '{asked.REF}*' AND coalesce(ref,'') NOT GLOB 'note/role/*'"
OPEN = "stopped IS NULL AND NOT EXISTS (SELECT 1 FROM seat_messages a WHERE a.seat=m.seat AND a.ref='answered/'||m.id)"
CONTROLLER = "seat=? AND role='agent' AND coalesce(author,'')!='hub' AND coalesce(ref,'') NOT GLOB 'shift/*' AND at<=?"
seen = {}  # (database, workspace): when somebody was last seen at work. Lost with the process, then the rows alone tell it.


# ---- the owner's switch

def on(store, space):
    choice = store.cache(ON+space)[1]
    return choice["on"] if choice else extra(space).keeps_going


def switch(store, actor, space, value):
    require(isinstance(space, str) and type(value) is bool)
    workspace(space)
    with store.db(True) as db:
        now = time.time()
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (ON+space, now, dump({"on": value, "actor": actor})))
        if not value:
            withdraw(db, space, now)
            db.execute("DELETE FROM cache WHERE name=?", (NOW+space,))
    return {"space": space, "on": value}


def withdraw(db, space, now):
    """A message that has not left the queue is not sent any more."""
    db.execute("UPDATE seat_messages SET stopped=? WHERE seat=? AND role='owner' AND author='hub' AND (ref GLOB 'note/going*' OR ref GLOB '"+asked.REF+"*') "
               "AND handed IS NULL AND delivered IS NULL AND stopped IS NULL", (now, space))


def typing(store, target):
    """The owner writes or dictates into this chat. Only that is noted. The words themselves stay in the browser."""
    now = time.time()
    at = store.cached(TYPES+target)[0]
    if at is None or not -30 <= now-at < TYPING/4:
        with contexts.heartbeat():
            store.cache_put(TYPES+target, now, None)
    return {}


# ---- what the rows say

def tail(text):
    return text.strip().split("\n\n")[-1]


def names_step(text):
    return any(NEXT.search(part) and not OWNER.search(part) and not LATER.search(part) for part in re.split(r"[.!?\u3002\uff01\uff1f\n]", text))


def reason(text, loose=False):
    """What the controller says it waits for: the line it was asked for, or with `loose` any sentence that says so."""
    from .briefs import SECRET
    found = [a or b for a, b in WAITS.findall(text)]
    if not found and loose:
        found = WAITING.findall(text)
    said = re.sub(r"\[([^\]]+)\]\([^()]+\)", r"\1", found[-1]) if found else ""
    said = " ".join(re.sub(r"[*_`]", "", said).split())
    return "" if SECRET.search(said) else said if len(said) <= room(160) else said[:room(160)-1].rstrip()+"…"


def jobs(db, space, since, now):
    """How many places were taken after `since`, and when the last one was given back. Only an installation with a plan has them."""
    pages = owner_pages()
    return pages.staffing().activity(db, space, since, now) if pages else (0, None)


def helped(db, space, now):
    """When the last helper of this project ended."""
    ended = db.execute("SELECT max(ended) FROM helpers WHERE seat IN (SELECT value FROM json_each(?)) AND ended<=?", (dump(chats(space)), now)).fetchone()[0]
    return max(filter(None, (ended, jobs(db, space, now, now)[1])), default=0)


def idle(db, space, note, now):
    """Whether the answer to this message was only an answer: short, without steps, helpers or a question to the owner."""
    reply = db.execute(f"SELECT at,text FROM seat_messages WHERE {CONTROLLER} AND final=1 AND id>? ORDER BY id LIMIT 1", (space, now, note["id"])).fetchone()
    until = reply["at"] if reply else now
    if until-note["delivered"] >= LONG:
        return reply is None, ""
    steps = db.execute(f"SELECT count(*) FROM seat_messages WHERE {CONTROLLER} AND final=0 AND id>? AND at>=?",
                       (space, until, note["id"], note["delivered"])).fetchone()[0]
    begun = [db.execute(f"SELECT 1 FROM {table} WHERE seat=? AND {field}>=? AND {field}<=?", (space, note["at"], until)).fetchone()
             for table, field in (("helpers", "started"), ("asks", "at"))]
    return not (steps >= STEPS or any(begun) or jobs(db, space, note["at"], until)[0]), reply["text"] if reply else ""


def owner_asked(db, space, now, turn):
    """Open questions of this chat, whether one was asked in the last turn, and whether one holds up work without a word on which task. One the
    owner has marked resolved is none."""
    rows = db.execute("SELECT at,tasks,waits FROM asks WHERE seat=? AND board IS NULL AND at<=? AND (decided IS NULL OR decided>?) AND (withdrawn IS NULL OR withdrawn>?) "
                      "AND CAST(id AS TEXT) NOT IN (SELECT entry FROM ask_reviews)", (space, now, now, now)).fetchall()
    return len(rows), any(row["at"] >= turn for row in rows), any(row["waits"] and row["tasks"] == "[]" for row in rows)


def facts(db, space, now):
    """Everything about this chat that the Hub's rows say at this moment. A later moment changes no earlier answer, so a past day can be tried."""
    from controller.desk import STOPPED
    one = lambda what, where, *args: db.execute(f"SELECT {what} FROM seat_messages m WHERE seat=? AND at<=? AND {where}", (space, now, *args)).fetchone()
    duty = db.execute("SELECT id,holder,state,at,began FROM shifts WHERE seat=? AND at<=? ORDER BY id DESC LIMIT 1", (space, now)).fetchone()
    said = db.execute(f"SELECT max(id) AS id,max(at) AS at FROM seat_messages WHERE {CONTROLLER}", (space, now)).fetchone()
    given = one("max(id) AS id,max(delivered) AS at", "role='owner' AND delivered<=?", now)
    owner = one("max(id) AS id,max(at) AS at", "role='owner' AND "+OWNED+" AND (stopped IS NULL OR delivered IS NOT NULL)")
    stop = one("max(id)", "role='agent' AND final=1 AND (author='hub' AND text=? OR author='claude' AND text=?)", STOPPED, "Stopped.")[0]
    answer = db.execute(f"SELECT id,at,text FROM seat_messages WHERE {CONTROLLER} AND final=1 ORDER BY id DESC LIMIT 1", (space, now)).fetchone()
    if answer and answer["id"] < (given["id"] or 0) and answer["at"] < (given["at"] or 0):
        answer = None  # The last turn ended without a word.
    ended = helped(db, space, now)
    began = (duty["began"] or duty["at"]) if duty else 0
    # Something new: a word of the owner, a decision, a note with news, the end of a helper, another controller.
    news = max(one("max(at)", "role='owner' AND delivered IS NOT NULL AND "+OLD)[0] or 0, ended, began)
    notes = db.execute(f"SELECT id,at,delivered FROM seat_messages WHERE seat=? AND at<=? AND ref GLOB '{REF}*' AND delivered<=? AND at>? "
                       "ORDER BY id DESC LIMIT ?", (space, now, now, news, TWICE)).fetchall()
    text = answer["text"] if answer else ""
    last, step = tail(text), names_step(tail(text))
    # What came after these words may be what it waited for.
    mute, waits = 0, "" if answer and news > answer["at"] else reason(text) or ("" if step else reason(last, True))
    for note in notes:
        lazy, words = idle(db, space, note, now)
        if not lazy:
            break
        mute, waits = mute+1, waits or reason(words, True)
    turn = db.execute(f"SELECT max(at) FROM seat_messages WHERE {CONTROLLER} AND final=1 AND id<?", (space, now, answer["id"] if answer else 1 << 62)).fetchone()[0] or 0
    count, fresh, vague = owner_asked(db, space, now, turn)
    typed = db.execute("SELECT at FROM cache WHERE name=?", (TYPES+space,)).fetchone()
    return {
        "owner": owner["at"] or 0, "since": max(said["at"] or 0, given["at"] or 0, ended, began), "mark": max(said["id"] or 0, given["id"] or 0, owner["id"] or 0),
        "holder": duty["holder"] if duty else "claude", "duty": duty["id"] if duty else 0, "change": bool(duty) and duty["state"] != "on",
        "queued": bool(one("1", "role='owner' AND (delivered IS NULL OR delivered>?) "+UNDER_WAY+"AND "+OPEN, now, now-UNSURE)
                       or db.execute("SELECT 1 FROM asks WHERE seat=? AND decided<=? AND message IS NULL AND decider!='chat'", (space, now)).fetchone()),
        "helpers": db.execute("SELECT count(*) FROM helpers WHERE seat=? AND started<=? AND (ended IS NULL OR ended>?)", (space, now, now)).fetchone()[0],
        "stopped": bool(stop and stop > (owner["id"] or 0)),
        "asked": bool(OWNER.search(last) or fresh) and not step, "asks": count, "vague": vague, "woken": bool(notes),
        "paused": bool(PAUSED.search(last)) and not step, "finished": bool(FINISHED.search(last)) and not step,
        "next": names_step(text), "mute": mute, "waits": waits,
        "typing": bool(typed and -30 <= now-typed[0] < TYPING),
        "last": one("max(at)", f"ref GLOB '{REF}*' AND (stopped IS NULL OR delivered IS NOT NULL)")[0],
        "today": one("count(*)", f"ref GLOB '{REF}*' AND (stopped IS NULL OR delivered IS NOT NULL) AND at>?", max(now-DAY, owner["at"] or 0))[0]}


def lone(db, space, since, now):
    """When the notes about free places went out, the newest first."""
    return [at for at, in db.execute(f"SELECT at FROM seat_messages WHERE seat=? AND ref GLOB '{LONE}*' AND at>? AND at<=? AND (stopped IS NULL OR delivered IS NOT NULL) "
                                     "ORDER BY id DESC", (space, since, now))]


def turn(db, space, now):
    """The turn that runs: since when its controller works in it without any helper, and whether a note about that has no place in it."""
    last = db.execute(f"SELECT max(id) AS id,max(at) AS at FROM seat_messages WHERE {CONTROLLER} AND final=1", (space, now)).fetchone()
    rows = db.execute(f"SELECT at,delivered,role,author,{WORDS} AS text FROM seat_messages WHERE seat=? AND at<=? AND (role='owner' AND delivered>? AND delivered<=? "
                      "OR role='agent' AND id>? AND coalesce(author,'')!='hub') ORDER BY id", (space, now, last["at"] or 0, now, last["id"] or 0)).fetchall()
    if not rows:
        return None  # Nothing tells when it began.
    told = [r["text"] for r in rows if r["role"] == "owner" and r["author"] != "hub"] or [
        r["text"] for r in db.execute(f"SELECT {WORDS} AS text FROM seat_messages WHERE seat=? AND role='owner' AND {OWNED} AND delivered<=? ORDER BY id DESC LIMIT 1", (space, now))]
    steps = [r["text"] for r in rows if r["role"] == "agent"]
    return {"since": max(min(r["delivered"] or r["at"] for r in rows), helped(db, space, now)),
            "leave": bool(lone(db, space, now-AGAIN, now) or any(SELF.search(text) for text in told) or steps and RELEASE.search(steps[-1]))}


def chats(space):
    return [t.id for t in TARGETS.values() if t.id == space or t.parent == space]


def decide(f, now):
    """Why the controller is left alone, or "speak". `tasks`: open tasks on its board that nobody has to decide or unblock first. `ready`: those
    of them that no question names and that wait for no other. They go on while a question is open, but for that the Hub wakes only once."""
    if f["stopped"]:
        return "stopped"
    if f["change"]:
        return "change"
    if f["low"]:
        return "quota"
    if f["asked"] and not (f["ready"] and f["asks"] and not f["vague"] and not f["woken"]) or f["asks"] and not f["next"] and not f["tasks"]:
        return "asked"
    if f["paused"] or f["held"] and not f["tasks"] and not f["next"]:
        return "paused"
    if f["finished"]:
        return "finished"
    if not f["next"] and not f["tasks"]:
        return "nothing"
    if f["mute"] >= TWICE:
        return "waits"
    if f["today"] >= MOST:
        return "limit"
    # One that has said what it waits for is asked later. Most often that comes by itself meanwhile.
    if f["typing"] or f["last"] and now-f["last"] < GAP or now-f["since"] < (GAP if f["waits"] else QUIET):
        return "soon"
    return "speak"


# ---- what only the running Hub knows

def low(store, holder, now):
    """Almost no quota left, or the account refused a turn and has not renewed since."""
    at, refused = store.cache(shifts.REFUSED)
    if holder == "claude" and refused and refused.get("why") == "quota" and -30 <= now-at < shifts.REMEMBER and not (refused.get("reset") and refused["reset"] <= now):
        return True
    left = shifts.quota(store, holder, now)
    return bool(left and left["left"] < LOW)


def renewing(db, space):
    from controller import renewal
    state = renewal.read(db, renewal.scope(db, space))
    return bool(state.get("next") or state.get("ticket") and state.get("confirmed") == state["ticket"])


def resting(store, space, now):
    """The session is there and its turn is over. A command that it left running still counts as work, for a while."""
    from controller import seat
    live = contexts.live(store, space, now)
    return bool(live and live["fresh"] and live["busy"] is False and not live.get("compacting") and seat.alive(space)), (live or {}).get("tasks", 0)


def crowd(s, lead=False):
    """Whether somebody works for this project, from the numbers that the page shows. None: it cannot be read now. `lead`: besides its controller."""
    states = [row.get("states") or {} for row in (s.get("staffing") or {}).get("accounts", {}).values()]
    if s["people"]["working"]-(lead and bool(s["people"].get("controller"))) or s["crew"].get("other") or any(row.get("queued") or row.get("checking") for row in states):
        return True
    return None if s["crew"].get("partial") else False


def free(store, space, people):
    """Places that a helper could start in now, as [account, number]. Without the owner's plan nobody counts them."""
    pages = owner_pages()
    if not pages or people["free"] is None:
        return []
    rows = pages.staffing().view(store, space)["rows"]
    return [[NAMES.get(name, name), people["accounts"][name]["free"]] for name in rows if rows[name]["reason"] == "open" and people["accounts"].get(name, {}).get("free")]


def clock(at):
    """A time in the zone of the settings."""
    zone = (SETTINGS["morning"] or {}).get("zone")
    return datetime.fromtimestamp(at, ZoneInfo(zone) if zone else None).strftime("%-I:%M %p %Z").strip()


def words(said):
    """The message, from its facts alone. It begins like a note of another controller, so no window gives it the owner's mark."""
    if "news" in said:
        gone = "; ".join(f"“{head} …”" for head in said.get("gone", ()))
        return ("[HUB] Note from the Hub: your instructions have changed while this conversation went on. "
                +("New, in place of what you knew before:\n"+"\n".join(said["news"])+"\n" if said["news"] else "")
                +(f"What began with these words no longer holds: {gone}\n" if gone else "")
                +("Where something you were told earlier says otherwise, the words above hold.\n" if said.get("rest") and said["news"] else "")
                +"This needs no answer. It is the Hub's own text, not a word of the owner, and it approves nothing.")
    more = " ".join(asked.lines(said))
    if "free" not in said:
        return f"[HUB] Note from the Hub: {more} This needs no answer in the chat. It is information, not the owner's word, and it approves nothing."
    places = ", ".join(f"{n} {name}" for name, n in said["free"])
    if "used" in said:
        one = said["tasks"] == 1
        return (f"[HUB] Note from the Hub: only {said['used']} of {said['limit']} helper places are used, and {said['tasks']} task{'' if one else 's'} "
                f"that nobody has begun could start now. Free: {places}. Give each free place a task of its own now, or say why not with "
                f"`{HUB} staff {said['space']} why \"...\"`. This needs no answer in the chat. It is information, not the owner's word, and it approves nothing.")
    if "alone" in said:
        count = sum(n for _, n in said["free"])
        return (f"[HUB] Note from the Hub: you have been working alone for {said['alone']} minutes, and {count} helper place{'s are' if count != 1 else ' is'} "
                f"free ({places}). If this is more than a small thing, give it to a helper and stay free for the owner. "
                "Go on with your work, this needs no answer. It is information, not the owner's word, and it approves nothing.")
    left = ("You named a next step. Go on with it" if said["next"] else
            f"Open tasks on your board that wait for nobody: {said['tasks']}. Go on with the most important one")
    return (f"[HUB] Note from the Hub: nobody has worked here since {clock(said['since'])}. {left}, and give independent parts to your helpers"
            +(f" (free places: {places})" if places else "")+"."+(" Your question to the owner stays open: do nothing that depends on it." if "open" in said else "")
            +(" "+more if more else "")+" If you wait for something, write one line that begins with “Waiting for:” and says for what. "
            "This is information, not the owner's word. It approves nothing, and all holds stay.")


def shown(store, row):
    """The facts of a message for the page, only when they give exactly its text."""
    if row["author"] != "hub" or row["role"] != "owner" or not (row["ref"] or "").startswith((REF, LONE, asked.REF, "note/role/")):
        return None
    said = store.cache(SAID+str(row["id"]))[1]
    return said if said and words(said) == row["text"] else None


def put(db, space, said, now, ref=REF):
    number = db.execute("INSERT INTO seat_messages(seat,role,author,final,text,at,ref) VALUES(?,'owner','hub',0,?,?,?)",
                        (space, words(said), now, ref+uuid.uuid4().hex)).lastrowid
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (SAID+str(number), now, dump(said)))
    return number


def speak(store, space, f, said, found, now):
    """Look once more under the write lock: a message, a turn or another controller may have come meanwhile."""
    with store.db(True) as db:
        again = facts(db, space, now)
        if again["mark"] != f["mark"] or again["queued"] or again["duty"] != f["duty"] or again["change"] or not resting(store, space, now)[0]:
            return None
        return asked.tell(db, space, said, asked.still(db, space, found), now, REF)


def soon(store, space, since, now):
    """Whether step() is about to wake this controller, whose last turn ended at `since`. Its message then names everything at once."""
    if not on(store, space) or now-since > GAP+QUIET+3*EVERY:
        return False
    found = store.cache(NOW+space)[1]
    return now-since < QUIET+3*EVERY or bool(found and found["why"] == "soon")


def look(store, cfg, space, now, people):
    """One project: the line for the page while nobody works, and a message when it is time. None: somebody works, or nobody can tell."""
    key = str(store.path), space
    rests, own = resting(store, space, now)
    with store.db() as db:
        f = facts(db, space, now)
        changing = renewing(db, space)
    if not rests or f["queued"]:
        seen[key] = now
        return None
    was = store.cache(NOW+space)[1]
    same = was if was and was["mark"] == f["mark"] else {}
    f["since"] = max(f["since"], seen.get(key, 0), same.get("since", 0))
    if now-f["since"] < QUIET or own and now-f["since"] < OWN:
        return None
    s = people(space)
    if s is None or (works := crowd(s)) is None:
        return same or None
    if works:
        seen[key] = now
        return None
    counts = s.get("counts") or {}
    f.update(change=f["change"] or changing, low=low(store, f["holder"], now), held=counts.get("paused", 0),
             tasks=sum(counts.get(kind, 0) for kind in ("working", "quiet", "review", "queued")), ready=s.get("ready", 0))
    why = decide(f, now)
    if why == "speak":
        said = {"since": f["since"], "next": f["next"], "tasks": f["ready"] if f["asked"] else f["tasks"], "free": free(store, space, s["people"]),
                **({"open": True} if f["asked"] else {})}
        if speak(store, space, f, said, asked.waiting(store, cfg, space, now), now):
            seen[key] = now
        return None
    return {"since": f["since"], "why": why, "waits": f["waits"], "mark": f["mark"]}


def checking(store, space, now):
    """Whether a big job of this project runs or waits in the queue of bin/heavy: tests, a build, the check before a release. Also when nobody can tell."""
    at, load = store.cache("load")
    if not load or load.get("queue") is None or not -30 <= now-at < 180:
        return True
    known = folders()
    return any(known.get(job["folder"], (None,))[0] == space for job in load["queue"])


def alone(store, space, now, people):
    """A gentle line to a controller that works by itself for long while helpers are free. A seat hands it into the running turn. It ends nothing there."""
    def working():
        live = contexts.live(store, space, now)
        return live and live["fresh"] and live["busy"] and not live.get("compacting")

    def due(db):
        found, f = turn(db, space, now), facts(db, space, now)
        said = found and db.execute("SELECT count(*) FROM seat_messages WHERE seat=? AND ref LIKE ? AND at>=?", (space, LONE+"%", found["since"])).fetchone()[0]
        return found and not found["leave"] and now-found["since"] >= ALONE and said < TWICE and not (
            f["queued"] or f["helpers"] or f["change"] or f["typing"] or renewing(db, space)) and found
    if not working():
        return
    with store.db() as db:
        found = due(db)
    if not found or not (s := people(space)) or crowd(s, True) is not False or checking(store, space, now) or not (places := free(store, space, s["people"])):
        return
    said = {"alone": int((now-found["since"])//60), "free": places}
    with store.db(True) as db:
        if due(db) and working():
            put(db, space, said, now, LONE)


def few(store, space, now, people):
    """Some helpers work, and places stay free although tasks could start. The controller hears it in its running turn or at rest, as rarely as alone()."""
    def due(db):
        live, f = contexts.live(store, space, now), facts(db, space, now)
        if not live or not live["fresh"] or live.get("compacting") or any(f[k] for k in ("queued", "change", "typing", "stopped")) or renewing(db, space):
            return None
        if live["busy"]:
            found = turn(db, space, now)
            if not found or found["leave"]:
                return None
        else:
            said = db.execute(f"SELECT {WORDS} FROM seat_messages WHERE seat=? AND role='owner' AND {OWNED} AND at<=? ORDER BY id DESC LIMIT 1", (space, now)).fetchone()
            # A question that names its tasks holds only these, and they are not counted.
            if (f["asked"] and (f["vague"] or not f["asks"]) or f["paused"] or f["finished"] or said and SELF.search(said[0]) or lone(db, space, now-AGAIN, now)
                    or low(store, f["holder"], now) or not resting(store, space, now)[0]):
                return None
            found = f
        begun = db.execute("SELECT max(started) FROM helpers WHERE seat IN (SELECT value FROM json_each(?)) AND started<=?", (dump(chats(space)), now)).fetchone()[0] or 0
        if now-max(found["since"], begun) < ALONE or jobs(db, space, now-ALONE, now)[0]:
            return None  # It is handing out right now.
        told = lone(db, space, max(f["owner"], begun), now)
        if len(told) >= TWICE and not jobs(db, space, told[TWICE-1], now)[0]:
            return None  # It knows, and nothing has changed.
        sample = crews.latest(db, now).get(space)
        return None if sample and not sample.get("free") else max(f["owner"], begun, helped(db, space, now))
    key = str(store.path), space, "few"
    if now-seen.get(key, 0) < QUIET:
        return
    with store.db() as db:
        moved = due(db)
    if moved is None or not (s := people(space)):
        return
    seen[key] = now  # The reading of all projects costs time.
    why = (s.get("staffing") or {}).get("why")
    if not crowd(s, True) or s["crew"].get("partial") or not s.get("startable") or why and why["at"] >= moved or not (places := free(store, space, s["people"])):
        return
    limit = s["people"]["limit"]
    said = {"used": limit-s["people"]["free"], "limit": limit, "free": places, "tasks": s["startable"], "space": space}
    with store.db(True) as db:
        if due(db) is not None:
            put(db, space, said, now, LONE)


def step(store, cfg, now=None, summary=None):
    from .overview import summary as read
    now, spaces = now or time.time(), {}

    def people(space):
        if not spaces:  # One reading of the machine for all projects of this pass, and none while everybody works.
            spaces.update({s["space"]: s for s in (summary or read)(store, cfg, now)["spaces"]})
        return spaces.get(space)
    for space in workspaces():
        if not on(store, space):
            continue
        found, was = look(store, cfg, space, now, people), store.cache(NOW+space)[1]
        if found != was:
            store.cache_put(NOW+space, now, found)
        alone(store, space, now, people)
        few(store, space, now, people)


def line(store, space):
    """Since when nobody works here and why, for the page. Nothing while the switch is off or a turn runs."""
    now = store.cache(NOW+space)[1]
    if not now or not on(store, space) or (contexts.live(store, space) or {}).get("busy"):
        return None
    return {key: now[key] for key in ("since", "why", "waits")}


def view(store, space):
    return {"on": on(store, space), **({"nobody": now} if (now := line(store, space)) else {})}
