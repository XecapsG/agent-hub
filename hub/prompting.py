"""What the English prompts cost: numbers only, one row for each call of controller/english.py.

`english` turns Chinese into English, `polish` smooths English that was dictated, `shown` puts what the AIs wrote into Chinese for the page. Speech becomes text on this server, by its own graphics card, so
that costs no tokens. A row holds the time, the kind, who answered and how many tokens. Never a word, and not in which chat it was.
"""
from functools import lru_cache
import time

from . import machine

KINDS, MAKERS = ("english", "polish", "shown"), {"DeepSeek Pro": "deepseek-pro", "DeepSeek": "deepseek", "Claude": "claude", "Gemini": "gemini"}
# Dollars for a million tokens on workdays 01-04 and 06-10 UTC, half of it at other times: read from its cache, new, written.
# From DeepSeek's price page in December 2026: deepseek-v4-pro and deepseek-flash. What Claude answers is part of the subscription.
PRICE = {"deepseek-pro": (.044, 1.32, 3.96), "deepseek": (.006, .3, 1.2)}
DAY = 86400


@lru_cache(maxsize=48)
def multiplier(hour):
    """All calls in one UTC hour share the same price window."""
    now = time.gmtime(hour*3600)
    return 1 if now.tm_wday < 5 and (1 <= now.tm_hour < 4 or 6 <= now.tm_hour < 10) else .5


def dollars(at, cached, fresh, written, ai="deepseek"):
    read, new, write = PRICE[ai]
    return multiplier(at//3600)*sum((cached*read, fresh*new, written*write))/1e6


def add(store, kind, who, cached, fresh, written, now=None):
    now = now or time.time()
    if kind not in KINDS or who not in MAKERS or not all(type(n) is int and 0 <= n < 10**7 for n in (cached, fresh, written)):
        return
    with store.db(True) as db:
        db.execute("INSERT INTO prompt_calls(at,kind,ai,cached,fresh,written) VALUES(?,?,?,?,?,?)", (now, kind, MAKERS[who], cached, fresh, written))


def empty():
    return {"tokens": 0, "dollars": 0., "claude": 0, **{k: {"calls": 0, "tokens": 0} for k in KINDS}}


def tally(box, kind, tokens, cost, maker=None):
    box[kind]["calls"] += 1
    box[kind]["tokens"] += tokens
    box["tokens"] += tokens
    if cost is None:
        key = "gemini" if maker == "gemini" else "claude"
        box[key] = box.get(key, 0)+tokens
    else:
        box["dollars"] += cost


def finish(box):
    return {**box, "dollars": round(box["dollars"], 5)}


def summed(db, since, until):
    box = empty()
    for r in db.execute("SELECT at,kind,ai,cached,fresh,written FROM prompt_calls WHERE at>? AND at<=?", (since, until)):
        tokens = r["cached"]+r["fresh"]+r["written"]
        tally(box, r["kind"], tokens, dollars(r["at"], r["cached"], r["fresh"], r["written"], r["ai"]) if r["ai"] in PRICE else None, r["ai"])
    return finish(box)


def day(store, now=None):
    """Since when it has been counted and the last 24 hours. None where nobody uses it."""
    now = now or time.time()
    with store.db() as db:
        first = db.execute("SELECT min(at) FROM prompt_calls WHERE at<=?", (now+30,)).fetchone()[0]
        return first and {"since": first, **summed(db, now-DAY, now+30)}


def view(store, now=None):
    """The last day, the last week and everything since the first call. None where nobody uses it."""
    now = now or time.time()
    cut_day, cut_week, first = now-DAY, now-7*DAY, None
    boxes = {"day": empty(), "week": empty(), "all": empty()}
    with store.db() as db:
        for at, kind, ai, cached, fresh, written in db.execute(
                "SELECT at,kind,ai,cached,fresh,written FROM prompt_calls WHERE at<=?", (now+30,)):
            if first is None or at < first:
                first = at
            if at <= 0:
                continue
            tokens = cached+fresh+written
            cost = dollars(at, cached, fresh, written, ai) if ai in PRICE else None
            tally(boxes["all"], kind, tokens, cost, ai)
            if at > cut_week:
                tally(boxes["week"], kind, tokens, cost, ai)
            if at > cut_day:
                tally(boxes["day"], kind, tokens, cost, ai)
    return first and {"since": first, "speech": "speech" not in machine.LACKS, **{k: finish(v) for k, v in boxes.items()}}
