"""What the English prompts cost: numbers only, one row for each call of controller/english.py. Asked for by the owner on 2026-12-23.

`english` turns Chinese into English, `polish` smooths English that was dictated, `shown` puts what the AIs wrote into Chinese for the page. Speech becomes text on this server, by its own graphics card, so
that costs no tokens. A row holds the time, the kind, who answered and how many tokens. Never a word, and not in which chat it was.
"""
import time

from . import machine

KINDS, MAKERS = ("english", "polish", "shown"), {"DeepSeek Pro": "deepseek-pro", "DeepSeek": "deepseek", "Claude": "claude"}
# Dollars for a million tokens on workdays 01-04 and 06-10 UTC, half of it at other times: read from its cache, new, written.
# From DeepSeek's price page on 2026-12-23: deepseek-v4-pro and deepseek-flash. What Claude answers is part of the subscription.
PRICE = {"deepseek-pro": (.044, 1.32, 3.96), "deepseek": (.006, .3, 1.2)}
DAY = 86400


def dollars(at, cached, fresh, written, ai="deepseek"):
    now = time.gmtime(at)
    dear = now.tm_wday < 5 and (1 <= now.tm_hour < 4 or 6 <= now.tm_hour < 10)
    return (1 if dear else .5)*sum(n*price for n, price in zip((cached, fresh, written), PRICE[ai]))/1e6


def add(store, kind, who, cached, fresh, written, now=None):
    now = now or time.time()
    if kind not in KINDS or who not in MAKERS or not all(type(n) is int and 0 <= n < 10**7 for n in (cached, fresh, written)):
        return
    with store.db(True) as db:
        db.execute("INSERT INTO prompt_calls(at,kind,ai,cached,fresh,written) VALUES(?,?,?,?,?,?)", (now, kind, MAKERS[who], cached, fresh, written))


def summed(db, since):
    kinds = {k: {"calls": 0, "tokens": 0} for k in KINDS}
    total = {"tokens": 0, "dollars": 0., "claude": 0}
    for r in db.execute("SELECT at,kind,ai,cached,fresh,written FROM prompt_calls WHERE at>?", (since,)):
        tokens = r["cached"]+r["fresh"]+r["written"]
        kinds[r["kind"]]["calls"] += 1
        kinds[r["kind"]]["tokens"] += tokens
        total["tokens"] += tokens
        if r["ai"] in PRICE:
            total["dollars"] += dollars(r["at"], r["cached"], r["fresh"], r["written"], r["ai"])
        else:
            total["claude"] += tokens
    return {**total, "dollars": round(total["dollars"], 5), **kinds}


def view(store, now=None):
    """The last day, the last week and everything since the first call. None where nobody uses it."""
    now = now or time.time()
    with store.db() as db:
        first = db.execute("SELECT min(at) FROM prompt_calls").fetchone()[0]
        return first and {"since": first, "speech": "speech" not in machine.LACKS, "day": summed(db, now-DAY), "week": summed(db, now-7*DAY), "all": summed(db, 0)}
