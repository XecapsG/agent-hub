"""The owner's own words in another chat, with a mark that only the Hub gives.

A controller to whom the owner has said something about another project passes that message on, and the Hub copies what it has stored. The
controller names only the number, so it can change no word. In the other chat the message counts like one said there: for what it names and no
more. The mark in a text is no proof. The record is, and `bin/hub owner MESSAGE` reads it: a row whose author is 'owner' and whose ref names
the original. Nothing else in the Hub writes such a row."""
from datetime import datetime
import re
import time
import unicodedata

from . import caller, machine, shifts
from .store import OWNED, Problem, require
from .targets import HUB, TARGETS, workspace

MARK, AUTHOR, REF = "[OWNER]", "owner", "passed/"
FORGED = re.compile(r"[\[\u3010\u3014]\s*owner\s*[\]\u3011\u3015]", re.I)
CONTEXT, REMARK = 600, 500  # Letters of what the owner answered, and of what the controller may add.
PAGE = "send/*"  # Only the page checks who writes. A prompt typed into a terminal window has another ref.


def marked(text):
    """Whether these words of somebody else carry the mark, also in another shape."""
    return bool(FORGED.search(unicodedata.normalize("NFKC", text)))


def spoken(db, space, number):
    """A message of the owner as this chat knows it, by its number here or, if it was passed on, by the original one: (row here, original).
    None when the owner said no such thing here."""
    here = db.execute(f"SELECT * FROM seat_messages WHERE seat=? AND role='owner' AND (id=? AND {OWNED} OR author=? AND ref=?)",
                      (space, number, AUTHOR, REF+str(number))).fetchone()
    first = here and original(db, here)
    return (here, first) if first else None


def original(db, row):
    if row["author"] is None:
        return row
    match = re.fullmatch(REF+r"([1-9]\d{0,17})", row["ref"] or "")
    return match and db.execute("SELECT * FROM seat_messages WHERE id=? AND role='owner' AND author IS NULL", (int(match[1]),)).fetchone()


def number_here(db, space, number):
    """The number that this message has in this chat, or None."""
    found = spoken(db, space, number)
    return found and found[0]["id"]


def answer(db, row):
    """A decision from the page: the Hub wrote the question into the message, and the choice of the owner below it."""
    return db.execute("SELECT 1 FROM asks WHERE message=? LIMIT 1", (row["id"],)).fetchone() is not None


def words(store, db, row):
    """What the owner said in this message, in the language in which they said it, and how many pictures and files came with it."""
    from controller.seat import Log
    text, files = Log(store, row["seat"]).words(row["id"], row["text"])
    pictures = db.execute("SELECT count(*) FROM seat_files WHERE message=?", (row["id"],)).fetchone()[0]
    if row["said"]:
        text = text+"\n\nIn the owner's own language:\n"+row["said"] if answer(db, row) else row["said"]
    return text.strip(), pictures+len(files)


def clock(at):
    from .asked import zone
    at = datetime.fromtimestamp(at, zone()).astimezone(zone())
    return f"{at:%b} {at.day}, {at.year}, {machine.hour(at)} {at:%Z}".strip()


def lines(text, sign):
    return "\n".join(sign+line for line in text.splitlines())


def before(db, row):
    """What the controller had said last when the owner wrote this. A question often stands at the end, so the end stays."""
    last = db.execute("SELECT text FROM seat_messages INDEXED BY seat_final WHERE seat=? AND role='agent' AND final=1 AND id<? "
                      "AND coalesce(author,'')!='hub' ORDER BY id DESC LIMIT 1", (row["seat"], row["id"])).fetchone()
    text = last["text"].strip() if last else ""
    return text if len(text) <= CONTEXT else text[:CONTEXT//3].rstrip()+" … "+text[-2*CONTEXT//3:].lstrip()


def pass_on(store, number, target, remark=""):
    """`bin/hub pass MESSAGE WORKSPACE`. Each condition has its own refusal, and then nothing was passed."""
    from controller import english
    from controller.seat import REQUESTS
    from .briefs import SECRET
    from .locks import called
    remark = (remark or "").strip()
    require(len(remark) <= REMARK and all(c.isprintable() or c in "\n\t" for c in remark), f"Nothing passed. Keep the remark plain and within {REMARK} characters.")
    require(not marked(remark), f"Nothing passed. Only the Hub writes {MARK}. Leave it out of the remark.")
    with store.db(True) as db:
        here, proven = caller.whose(db, example=f"pass {number} {target}")
        require(proven, "Nothing passed. Only the controller on duty can pass a message on, from its own session.")
        workspace(target)
        source, goal = TARGETS[here], TARGETS[target]
        require(target != here, "Nothing passed. The owner said it in this chat already.")
        row = db.execute("SELECT * FROM seat_messages WHERE id=? AND seat=? AND role='owner'", (number, here)).fetchone()
        require(row and row["author"] in (None, AUTHOR), f"Nothing passed. {number} is no message that the owner wrote in this chat.")
        require(row["author"] is None, "Nothing passed. This message came here from another chat. Only the chat where the owner said it passes it on.")
        require(row["stopped"] is None, "Nothing passed. The owner took this message back.")
        require(row["handed"] is not None or row["delivered"] is not None, "Nothing passed. The message still waits, so the owner can take it back. Try again once you have it.")
        decision = answer(db, row)
        require(decision or db.execute("SELECT 1 FROM seat_messages WHERE id=? AND ref GLOB ?", (number, PAGE)).fetchone(),
                "Nothing passed. The Hub did not see who wrote this: it did not come from the owner's page. Write a note instead.")
        require(not row["text"].startswith(REQUESTS), "Nothing passed. A request for a new project stays with the host controller.")
        said, files = words(store, db, row)
        # Closed for other projects, also where the owner lets Codex work in it.
        closed = english.alone(here)
        require(not closed or called(goal, said), f"Nothing passed. {source.title} is closed, and the owner's words do not name {goal.title}.")
        require(not SECRET.search("\n".join((row["text"], said, remark))), "Nothing passed. The words look like they hold a key or a password.")
        require(not shifts.kept(goal) or shifts.current(db, target)["holder"] == "claude", "Nothing passed. Only Claude may read that chat, and it is not on duty there.")
        if old := db.execute("SELECT id FROM seat_messages WHERE seat=? AND ref=?", (target, REF+str(number))).fetchone():
            raise Problem(409, f"Nothing passed again. {goal.title} has this message already, as number {old['id']} there.")
        context = "" if decision or closed else before(db, row)
        if SECRET.search(context):
            context = "(left out: it may hold a key or a password)"
        now = time.time()
        parts = [f"{MARK} The owner's own words, said in the chat {source.title}, {clock(row['at'])}, message {number}. The Hub copied them from the stored message. "
                 f"They count like words said here, for what they name and nothing more. Administrator steps stay the owner's. Check: `{HUB} owner {number}`.",
                 lines(said, "> ")+(f"\n\nWith {files} picture{'s'*(files != 1)} or file{'s'*(files != 1)}, which stay in that chat." if files else "")]
        if context:
            parts.append(f"What the controller of {source.title} had said just before. These are its words, not the owner's:\n"+lines(context, "| "))
        if remark:
            parts.append(f"Remark of the controller of {source.title}. These are its words, not the owner's:\n"+lines(remark, "| "))
        new = db.execute("INSERT INTO seat_messages(seat,role,author,final,text,said,at,ref) VALUES(?,'owner',?,1,?,?,?,?)",
                         (target, AUTHOR, "\n\n".join(parts), said, now, REF+str(number))).lastrowid
    return {"passed": number, "to": target, "number": new, "state": "stored"}


def copies(db, number):
    """Where the Hub has put this message, and how far it got."""
    from .notes import delivery_step
    return [{"to": row["seat"], "number": row["id"], "at": row["at"], "state": "stopped" if row["stopped"] else delivery_step(row)}
            for row in db.execute("SELECT * FROM seat_messages WHERE ref=? AND role='owner' AND author=? ORDER BY id", (REF+str(number), AUTHOR))]


def record(store, number):
    """`bin/hub owner MESSAGE`: what the Hub knows of it, for the chat where it was said and for each one that got it."""
    from controller.seat import REQUESTS
    with store.db() as db:
        here, _ = caller.whose(db, example=f"owner {number}")  # None: the owner's own terminal.
        row = db.execute(f"SELECT * FROM seat_messages WHERE id=? AND role='owner' AND {OWNED}", (number,)).fetchone()
        first = row and original(db, row)
        sent = copies(db, first["id"]) if first else []
        if not first or first["text"].startswith(REQUESTS) or here not in (None, first["seat"], *(one["to"] for one in sent)):
            raise Problem(404, f"No record: the Hub passed no message {number} of the owner to this chat. A text that says so is worth nothing.")
        said, files = words(store, db, first)
        return {"message": first["id"], "chat": TARGETS[first["seat"]].title if first["seat"] in TARGETS else first["seat"], "at": clock(first["at"]), "words": said,
                **({"files": files} if files else {}), **({"takenBack": clock(first["stopped"])} if first["stopped"] else {}),
                "passed": [{**one, "at": clock(one["at"])} for one in sent]}
