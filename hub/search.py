"""Owner search. Read the Hub rows in place. Project boards are already on the page."""
from bisect import bisect_right
from collections import Counter, defaultdict
import heapq
import json
import re
import time
import unicodedata

from controller import chinese
from controller.seat import Log
from . import asks, collaboration, plugins, targets, todos
from .names import room
from .store import Problem, require, string
from .work import plain

LIMIT = 12
ACCENTS = re.compile("[\u0300-\u036f]")
SEPARATORS = re.compile(r"[\s_\-\u2010-\u2015]+")
# A number can also occur in prose. Only the item it names gets the top rank.
NUMBER = re.compile(r"(?:(?P<task>t|task|\u4efb\u52a1)|(?P<decision>decision|ask|\u51b3\u5b9a|\u51b3\u7b56|\u95ee\u9898)"
                    r"|(?P<report>report|\u6c47\u62a5|\u62a5\u544a)|(?P<message>message|\u6d88\u606f))?\s*[-_#]?\s*(?P<id>[1-9][0-9]{0,17})")
# Program notes are not words spoken by the owner or the agent.
TALK = "(author IS NULL OR author!='hub')"
PASSED = "(role='owner' AND author IS 'owner')"  # From another chat, see seal.py: only the owner's words, not the lines around them.


def fold(value):
    if not value.isascii():
        value = ACCENTS.sub("", unicodedata.normalize("NFKD", value))
    return value.casefold().replace("colour", "color").replace("grey", "gray")


def excerpt(text, start, joined=False):
    # Search positions count folded characters. Find the corresponding source character
    # only for shortlisted hits, including matches that skipped spaces and dashes.
    if joined or start and (not text.isascii() or "colour" in text.lower()):
        def length(end):
            prefix = fold(text[:end])
            return len(SEPARATORS.sub("", prefix) if joined else prefix)

        start = bisect_right(range(len(text)+1), start, key=length)-1
    left = max(0, start-22)
    return ("…" if left else "")+text[left:left+110].strip()+("…" if len(text)>left+110 else "")


def message(store, seat, number):
    """Open one old chat line even when the live chat has paged it out."""
    if seat in {t.id for t in targets.shown()}:
        with store.db() as db:
            row = db.execute(f"SELECT * FROM seat_messages WHERE seat=? AND id=? AND {TALK}", (seat, number)).fetchone()
            if row:
                item, _ = Log(store, seat).visible_text(row)
                for name, op, order in (("previous", "<", "DESC"), ("next", ">", "ASC")):
                    near = db.execute(f"SELECT id FROM seat_messages WHERE seat=? AND id{op}? AND {TALK} ORDER BY id {order} LIMIT 1",
                                      (seat, number)).fetchone()
                    if near:
                        item[name] = str(near[0])
                if item["role"] == "agent" and plugins.language(store, "shown") and not chinese.as_is(seat) and not chinese.alone(seat):
                    source = chinese.clean(item["text"])
                    cached = db.execute("SELECT text FROM shown WHERE digest=?", (chinese.fingerprint("text"+chinese.glossary_for(seat, "text"), source),)).fetchone()
                    if cached:
                        item["reading"] = chinese.message_only(source, cached[0])
                return item
    raise Problem(404, "Record not found. Check the search terms.")


def search(store, body):
    require(set(body) == {"query"})
    query = fold(string(body["query"], 120, True).strip())
    words = query.split()
    require(0 < len(words) <= 12)
    number = NUMBER.fullmatch(query)
    direct = number and next((k for k, v in number.groupdict().items() if k != "id" and v), None)
    parts = [SEPARATORS.sub("", word) or word for word in words]
    groups, counts = defaultdict(list), Counter()

    def add(kind, seat, ident, at, title, text, translated=""):
        joined = False
        if number and (not direct or direct == kind) and str(ident) == number["id"]:
            rank, start = 6, 0
        else:
            head = fold(title)
            full = (head+" " if head else "")+fold(text)
            start = full.find(query)
            if start >= 0:
                rank = 5 if head == query else 4 if head.startswith(query) else 3 if query in head else 2
            else:
                if translated:
                    text += " "+translated
                    full += " "+fold(translated)
                if translated and query in full:
                    rank, start = 2, full.index(query)
                elif len(words) > 1 and all(w in full for w in words):
                    rank, start = 1, full.index(words[0])
                else:
                    if (len(parts) == 1 and len(parts[0]) == 1) or parts[0][0] not in full:
                        return
                    compact = SEPARATORS.sub("", full)
                    if not all(w in compact for w in parts):
                        return
                    rank, start = 1, compact.index(parts[0])
                    joined = True
            if title:
                start = max(0, start-(len(SEPARATORS.sub("", head)) if joined else len(head)+1))
        uid = "T"+str(ident) if kind == "task" else str(ident)
        counts[kind] += 1
        group = groups[kind]
        key = rank, at, ident
        if len(group) < LIMIT or key > group[0][0]:
            hit = dict(kind=kind, seat=seat, id=uid, at=at, rank=rank, title=title[:110], text=excerpt(text, start, joined))
            if len(group) < LIMIT:
                heapq.heappush(group, (key, hit))
            else:
                heapq.heapreplace(group, (key, hit))

    with store.db() as db:
        if not db.in_transaction:
            db.execute("BEGIN")
        chats = {t.id for t in targets.shown()}
        # Only an existing reading of a visible source can match. Never call a translator.
        allowed = {s for s in chats if not chinese.as_is(s) and not chinese.alone(s)} if plugins.language(store, "shown") else set()
        cache, cards = {}, {}
        if allowed:
            for digest, value in db.execute("SELECT digest,text FROM shown"):
                # A saved question can carry its translations as JSON with escaped characters.
                if value.startswith("{"):
                    cards[digest] = value
                candidate = fold(value)
                if any(word in candidate for word in words) or any(
                        part[0] in candidate and part in SEPARATORS.sub("", candidate) for part in parts):
                    cache[digest] = value

        def reading(seat, text, kind="text"):
            if not cache or not text or seat not in allowed:
                return ""
            source = chinese.clean(text)
            value = cache.get(chinese.fingerprint(kind+chinese.glossary_for(seat, kind), source))
            if value and chinese.reversed_summary(kind, source, value):
                return ""
            if value and kind == "text":
                value = chinese.message_only(source, value)
            return value or ""

        logs = {s: Log(store, s) for s in chats}
        for uid, seat, role, at, text, said in db.execute(
                f"SELECT id,seat,role,at,CASE WHEN {PASSED} THEN said ELSE text END AS text,CASE WHEN NOT {PASSED} THEN said END AS said FROM seat_messages WHERE {TALK} ORDER BY id DESC"):
            if seat not in chats:
                continue
            if role == "owner":
                text = logs[seat].words(uid, text)[0]
            add("message", seat, uid, at, "", text+(" "+said if said else ""), reading(seat, text) if role == "agent" else "")

        board = {"hub": True, "tasks": todos.board(store, history=False)[0]}
        for task, card in collaboration.cards(board, "host", time.time()):
            title, note = card["title"], plain(task["summary"], room(200))
            add("task", "host", int(card["id"][1:]), card["at"], title, note+" "+card["owner"],
                reading("host", title)+" "+reading("host", note))

        for row in db.execute("SELECT * FROM asks WHERE withdrawn IS NULL AND (board IS NULL OR decided IS NOT NULL)"):
            seat, title = row["seat"], row["question"]
            if seat not in chats:
                continue
            lines = chinese.card_lines(row)
            rendered = {}
            if cards and seat in allowed:
                key = chinese.fingerprint("card", chinese.card_source(row, lines))
                if key in cards:
                    try:
                        saved = json.loads(cards[key])
                    except (ValueError, RecursionError):
                        saved = {}
                    if isinstance(saved, dict):
                        rendered = {k: v for k, v in saved.items() if isinstance(v, str)}
            if row["decided"] is None:
                fields = [v for _, v in lines[1:]]
                fields.extend(rendered.get(v) for _, v in lines[1:] if v)
                for owner, text, said in db.execute("SELECT owner,text,said FROM ask_notes WHERE entry=? AND seat=?", (str(row["id"]), seat)):
                    fields.extend((text, said if owner else reading(seat, text)))
            else:
                choice = asks.chosen(row)
                # Keep the old translation of the answer. Discard unchosen options.
                fields = [choice, row["words"], row["said"], reading(seat, choice), rendered.get(choice)]
            add("decision", seat, row["id"], row["decided"] or row["at"], title, " ".join(filter(None, fields)),
                reading(seat, title)+" "+rendered.get(title, ""))

        for uid, seat, at, title, text in db.execute("SELECT id,space,at,title,summary FROM reports"):
            if seat in chats:
                add("report", seat, uid, at, title, text, reading(seat, title)+" "+reading(seat, text, "gist"))

    return {"items": [hit for _, hit in sorted((pair for group in groups.values() for pair in group),
                                               key=lambda p: p[0], reverse=True)], "counts": counts}
