"""Sample cumulative counters, never treating a thread timestamp as its usage period."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import stat
import time

from . import prompting, providers
from .names import SLUG
from .store import Problem,dump,require
from .targets import HOST_LEDGER, LEDGER as NAMES, SETTINGS, shown

PROVIDERS = {**{row.maker:row.called for row in providers.PROVIDERS},"gemini":"Gemini / Antigravity","openai":"OpenAI API"}
# Accounts with a limit of their own. Two programs are called Grok: only the plan of the one from xAI (~/.grok-xai) is shown. Tokens of
# the other one (~/.grok) still count in the sums of Grok.
ACCOUNTS = {**PROVIDERS,"grok-xai":"Grok Build · this server"}
# A project that holds the key of DeepSeek writes only what is left on the account, and `balance` names its file. Without one,
# controller/deepseek.py writes it for the key that the owner gave to `bin/hub setup`. The server never sees either key.
PAID = SETTINGS["usage"]
BALANCE = Path.home()/(PAID["balance"] or f".local/share/{SLUG}-hub/deepseek-balance.json")
CURRENCIES = {"CNY":"¥","USD":"$"}
RENEWED = 65*60  # The project writes it every half hour and leaves the file alone when a request fails.
UNKNOWN = "No project"
WINDOWS = {"1h":3600, "24h":86400, "7d":604800}
MANUAL = ("claude", "gemini")
INTERVAL = 300
RETENTION = 32 * 86400


@dataclass(frozen=True)
class Counter:
    key: str
    project: str
    total: int
    created: float = 0


def stamp(raw, *, require_zone=False):
    """Provider time in seconds, milliseconds or ISO format. Keep cached seconds stable."""
    if isinstance(raw, str):
        try:
            instant = datetime.fromisoformat(raw)
            if require_zone and instant.tzinfo is None:
                return None
            raw = instant.timestamp()
        except (ValueError, OSError, OverflowError):
            return None
    if type(raw) in (int, float) and 1 <= raw <= 10**14:
        return int(raw / 1000 if raw > 10**11 else raw)
    return None


def valid(n):
    return type(n) is int and 0 <= n <= 10**15


def add(db, provider, at, source, previous):
    # Persist only a one-way local identifier. Session paths and payloads never enter the ledger.
    existing = {r["ref"]:(r["project"],r["total"]) for r in db.execute(
        "SELECT ref,project,total FROM usage_heads WHERE provider=?",(provider,))}
    totals,delta = defaultdict(int),defaultdict(int)
    changes=[]
    seen=set()
    for row in source["rows"]:
        if not valid(row.total) or not row.key:
            continue
        ref=hashlib.sha256(row.key.encode()).hexdigest()
        if ref in seen:
            continue
        seen.add(ref)
        if row.total or provider!="codex":
            totals[row.project]+=row.total
        old=existing.get(ref)
        # A prolonged outage must not become a spike in the last minute.
        if previous and 0<at-previous<=INTERVAL*2.5:
            if old and old[0]==row.project:
                delta[row.project]+=max(0,row.total-old[1])
            elif old is None and previous < row.created <= at+30:
                delta[row.project]+=row.total
        if old!=(row.project,row.total):
            changes.append((provider,ref,row.project,row.total))
    db.executemany("""INSERT OR REPLACE INTO usage_heads(provider,ref,project,total)
                      VALUES(?,?,?,?)""",changes)
    db.executemany("INSERT INTO usage_increments(at,provider,project,amount) VALUES(?,?,?,?)",
                   [(at,provider,k,v) for k,v in delta.items() if v])
    return {"at":at,"totals":dict(totals),"records":len(seen),"missing":source.get("missing",0)}


def window_key(row):
    # Before minutes and family were saved, the label was the only key.
    if "minutes" in row:
        return row.get("family"), row["minutes"]
    name, _, period = row["label"].rpartition(" · ")
    if period.startswith("Gemini "):
        name, period = period.split(" ", 1)
    family = {"Gemini":"gemini", "Claude":"claude", "Claude / GPT":"mixed"}.get(name, "other" if name else None)
    for minutes, labels in ((10080, ("7 days", "7 days")), (300, ("5 hours", "5 hours")), (1440, ("24 hours", "24 hours"))):
        if period in labels:
            return family, minutes
    if period in ("Current period", "Current period"):
        return family, None
    number = period.partition(" ")[0]
    if number.isascii() and number.isdigit() and len(number)<=16 and period in (f"{number} min", f"{number} min"):
        return family, int(number)
    return family, period


def track(windows, last, at):
    out=[]
    for row in windows:
        w=dict(row)
        w.pop("refill",None)  # Only the status line needs the previous percentage.
        match=next((v for v in last.get("windows",[]) if window_key(v)==window_key(w)
                    and v.get("reset")==w.get("reset") and w.get("reset")
                    and w["used"]>=v["used"] and v.get("baseAt",0)<=at and last.get("at",0)<=at),None)
        w["baseAt"]=match["baseAt"] if match else at
        w["baseUsed"]=match["baseUsed"] if match else w["used"]
        out.append(w)
    return {"at":at,"windows":out}


def newer_saved(saved, seen, now):
    # In older stores "at" was the poll time. Only compare times known to come from Claude.
    return (saved.get("observed") and not saved.get("unavailable") and
            (now is None or saved["at"]<=now+30) and
            (saved["at"]>seen or now is not None and seen>now+30))


def cached(db, live=True, now=None):
    row=db.execute("SELECT value FROM cache WHERE name='usage'").fetchone()
    data=json.loads(row[0]) if row else {"sources":{},"limits":{}}
    data["limits"].pop("grok",None)  # Its plan is no longer shown. An older version has saved one.
    if live:
        seen=db.execute("SELECT at,value FROM cache WHERE name='usage/claude'").fetchone()
        rows=json.loads(seen["value"]) if seen else None
        saved=data["limits"].get("claude",{})
        if rows and not newer_saved(saved,seen["at"],now):
            account=track(rows,saved,seen["at"])
            if saved.get("unavailable") and saved.get("at")==seen["at"]:
                account["unavailable"]=True
            data["limits"]["claude"]=account
        for account in data["limits"].values():
            # Older Claude readings may still carry milliseconds.
            for window in account["windows"]:
                window["reset"] = stamp(window.get("reset"))
            if now is not None and account.get("at",0)>now+30:
                account["unavailable"]=True
                account["future"]=True
    return data


def exhausted(window, account, now):
    """A full window lasts until reset. Without a reset time, only a fresh reading counts."""
    if window["used"] < 100:
        return False
    if window.get("reset"):
        return window["reset"] > now
    observed = window.get("observedAt", account["at"])
    return not account.get("unavailable") and -30 <= now-observed <= 1800


def save_sample(store, readings, limits, projects, at, grok_build=None, *, started=None):
    with store.db(True) as db:
        data=cached(db,False)
        # A manual refresh can finish while the background poll is still counting files.
        if started is not None and started<data.get("started",data.get("at",0))<=at:
            return
        if 0<=data.get("at",0)-at<=30:
            return
        if data.get("at",0)>at:
            db.execute("DELETE FROM usage_increments WHERE at>?",(at,))
        data.update(at=at,started=started or at,projects=sorted(set(projects)))
        for provider,source in readings.items():
            old=data["sources"].get(provider,{})
            if source is not None and not source["rows"] and (source.get("missing") or old.get("records")):
                source=None
            if source is None:
                old["unavailable"]=True
                if old.get("at",0)>at:
                    old["at"]=at
                    old["rebase"]=True  # No counter reading yet on this side of the clock change.
                if old.get("since",0)>at:
                    old["since"]=at
                data["sources"][provider]=old
                continue
            result=add(db,provider,at,source,None if old.get("rebase") else old.get("at"))
            result["since"]=min(old.get("since",at),at)
            result["samples"]=old.get("samples",0)+1
            result["gap"]=at if old.get("rebase") or (old.get("at") and not 0<at-old["at"]<=INTERVAL*2.5) else old.get("gap")
            data["sources"][provider]=result
        for provider,windows in limits.items():
            live=db.execute("SELECT at,value FROM cache WHERE name='usage/claude'").fetchone() if provider=="claude" else None
            seen=at
            if live:
                # A turn may have arrived or expired while the other accounts were read.
                seen,windows=live["at"],json.loads(live["value"])
                if seen>at+30:
                    db.execute("DELETE FROM cache WHERE name='usage/claude'")
                saved=data["limits"].get(provider,{})
                if newer_saved(saved,seen,at):
                    if at-saved["at"]>=1800:
                        saved["unavailable"]=True
                    continue
            if windows:
                previous=data["limits"].get(provider,{})
                if provider in ("codex","gemini") and previous.get("at",0)<=seen+30:
                    # A partial reading cannot reopen a spent window before its reset.
                    keys={window_key(w) for w in windows}
                    windows=list(windows)
                    for w in previous.get("windows",[]):
                        if window_key(w) not in keys and exhausted(w,previous,seen):
                            # A reading of another window cannot renew this one.
                            windows.append(dict(w,observedAt=w.get("observedAt",previous["at"])))
                data["limits"][provider]=track(windows,previous,seen)
                if live:
                    data["limits"][provider]["observed"]=True
            if (not windows or seen>at+30 or at-seen>=1800) and provider in data["limits"]:
                data["limits"][provider]["unavailable"]=True
            if provider in data["limits"]:
                record_pace(db, provider, data["limits"][provider], at)
        if grok_build is not None:
            save_slots(db,"grok",grok_build["rows"])
            db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES('usage/grok-build',?,?)",
                       (at,dump({"missing":grok_build.get("missing",0),"ok":True})))
        else:
            prev=db.execute("SELECT at,value FROM cache WHERE name='usage/grok-build'").fetchone()
            if prev and prev["at"]>at:
                db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES('usage/grok-build',?,?)",
                           (at,dump({**json.loads(prev["value"]),"ok":False})))
        db.execute("DELETE FROM usage_increments WHERE at<?",(at-RETENTION,))
        db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES('usage',?,?)",(at,dump(data)))


def increments(db, since, provider=None, until=None):
    result=defaultdict(dict)
    for row in db.execute("""SELECT provider,project,SUM(amount) AS amount FROM usage_increments
            WHERE at>? AND (? IS NULL OR at<=?) AND (? IS NULL OR provider=?) GROUP BY provider,project""",
            (since,until,until,provider,provider)):
        result[row["provider"]][row["project"]]=row["amount"]
    return result


# Two ledgers. usage_increments: what a cumulative counter grew by, in one sum (Codex, DeepSeek, OpenAI, Grok of Cursor).
# usage_slots: five minutes each at their true time, with context read again (cached) apart (Claude, Grok Build). Their
# columns do not overlap, output includes thinking, and calls is the number of answers, 0 when unknown.
CONTEXT="fresh+IFNULL(cached,0)+IFNULL(cache_write,0)"
PARTS=f"""SUM({CONTEXT}+output) AS amount,TOTAL(cached) AS again,SUM(calls) AS calls,
 SUM(CASE WHEN calls>0 THEN {CONTEXT} ELSE 0 END) AS context"""


def slots(db, since, size, until=None):
    """Per channel and project: [start of the slot, all Token, those read again, answers, the context of these answers].
    Only automatic counters describe the five minutes before the reading."""
    result={}
    marks = ",".join("?"*len(MANUAL))
    for row in db.execute(f"""WITH changes AS (
            SELECT provider,project,amount,CASE WHEN provider IN ({marks}) THEN at ELSE at-? END AS start
            FROM usage_increments WHERE at>=? AND (? IS NULL OR at<=?))
            SELECT provider,project,slot,SUM(amount) AS amount,SUM(again) AS again,SUM(calls) AS calls,SUM(context) AS context FROM (
            SELECT provider,project,CAST(start/? AS INTEGER)*? AS slot,SUM(amount) AS amount,0 AS again,0 AS calls,0 AS context
             FROM changes WHERE start>=?
               AND (provider!='claude' OR NOT EXISTS (SELECT 1 FROM usage_slots WHERE provider='claude')) GROUP BY 1,2,3
            UNION ALL SELECT provider,project,at/?*? AS slot,{PARTS} FROM usage_slots INDEXED BY slots_at WHERE at>=? AND (? IS NULL OR at<=?) GROUP BY 1,2,3)
            GROUP BY 1,2,3 ORDER BY 3""",(*MANUAL,INTERVAL,since,until,until,size,size,since,size,size,since,until,until)):
        result.setdefault(row["provider"],{}).setdefault(row["project"],[]).append(
            [row["slot"],row["amount"],int(row["again"]),row["calls"],row["context"]])
    return result


def models(db, since, size=3600, until=None):
    """Claude's models per slot: [start of the slot, all Token, those read again, answers]."""
    result={}
    for row in db.execute(f"SELECT model,at/?*? AS slot,{PARTS} FROM usage_slots INDEXED BY slots_at WHERE provider='claude' AND at>=? AND (? IS NULL OR at<=?) GROUP BY 1,2 ORDER BY 2",(size,size,since,until,until)):
        result.setdefault(row["model"],[]).append([row["slot"],row["amount"],int(row["again"]),row["calls"]])
    return result


def save_slots(db, provider, rows):
    """rows: {(project, start of the slot, model): [fresh, cached, cache_write, output, calls]}, always the whole slot. A slot
    can still grow. It never shrinks when a program deletes old records: what was counted stays counted."""
    db.executemany(f"""INSERT INTO usage_slots(provider,project,at,model,fresh,cached,cache_write,output,calls) VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT(provider,project,at,model) DO UPDATE SET fresh=excluded.fresh,cached=excluded.cached,cache_write=excluded.cache_write,
        output=excluded.output,calls=excluded.calls WHERE excluded.fresh+IFNULL(excluded.cached,0)+IFNULL(excluded.cache_write,0)+excluded.output>=
        usage_slots.fresh+IFNULL(usage_slots.cached,0)+IFNULL(usage_slots.cache_write,0)+usage_slots.output""",
        [(provider,*key,*values) for key,values in rows.items()])


# The short report needs each project's name and first time, even for a quiet project.
# Seek to the next project or provider in primary key order, all on one snapshot.
FIRST_SLOTS = """WITH RECURSIVE firsts(provider,project,first) AS (
    SELECT provider,project,at FROM usage_slots WHERE rowid=(
        SELECT rowid FROM usage_slots ORDER BY provider,project,at LIMIT 1)
    UNION ALL
    SELECT s.provider,s.project,s.at FROM firsts f JOIN usage_slots s ON s.rowid=coalesce(
        (SELECT rowid FROM usage_slots WHERE provider=f.provider AND project>f.project ORDER BY project,at LIMIT 1),
        (SELECT rowid FROM usage_slots WHERE provider>f.provider ORDER BY provider,project,at LIMIT 1)))
    SELECT * FROM firsts"""


def recorded(db, sources, at, short=False):
    """Add the ledger of slots to what the counters say per channel."""
    seen,fixed=set(),set()
    query=FIRST_SLOTS if short else f"SELECT provider,project,MIN(at) AS first,{PARTS} FROM usage_slots GROUP BY 1,2"
    for row in db.execute(query).fetchall():
        provider=row["provider"]
        source=sources.get(provider)
        if provider not in seen:
            seen.add(provider)
            if provider=="claude" and not (source and source.get("slots")):
                read=db.execute("SELECT at,value FROM cache WHERE name='usage/claude-files'").fetchone()
                state=json.loads(read["value"]) if read else {}
                if state.get("since"):
                    fixed.add(provider)
                # The automatic numbers take the place of any typed in before.
                source=sources["claude"]={"at":read["at"] if read else at or row["first"],"since":state.get("since") or row["first"],"samples":2,
                                          "missing":state.get("bad",0),"filling":not state.get("complete"),"totals":{},"slots":True}
            else:
                read=db.execute("SELECT at,value FROM cache WHERE name='usage/grok-build'").fetchone() if provider=="grok" else None
                state=json.loads(read["value"]) if read else {}
                live=bool(read) and state.get("ok",True) and (not at or read["at"]==at)
                if not source or "totals" not in source:
                    seen_at=read["at"] if read and (not at or read["at"]<=at) else at or row["first"]
                    source=sources[provider]={"at":seen_at,"since":row["first"],"samples":2,"missing":0,"totals":{},
                                              **({"unavailable":True} if read and not live else {})}
                if read:
                    if live or (not at or read["at"]<=at) and (read["at"]>source.get("at",0) or source.get("unavailable") and at and source.get("at",0)>at):
                        source["at"]=read["at"]
                    source["samples"]=max(source.get("samples",0),2)
                    source["missing"]=source.get("missing",0)+state.get("missing",0)
                    if live:
                        source.pop("unavailable",None)
        if provider not in fixed:
            source["since"]=min(source.get("since") or row["first"],row["first"])
        if short:
            source["totals"].setdefault(row["project"],0)
            continue
        source["totals"][row["project"]]=source["totals"].get(row["project"],0)+row["amount"]
        # "again" is there only for a channel that records it apart.
        for name in ("again","calls","context"):
            source.setdefault(name,{})[row["project"]]=int(row[name])


def spaces():
    """Which workspace a project of the ledger belongs to. It has the colour and the name that the page shows."""
    return {HOST_LEDGER if t.id=="host" else NAMES.get(t.folder.name,t.folder.name):{"id":t.id,"title":t.title}
            for t in shown() if t.kind=="controller"}


def longest(key, account):
    rows = [w for w in account["windows"] if key != "gemini" or window_key(w)[0] == "gemini"]
    return max(rows, key=lambda w: minutes if isinstance(minutes := window_key(w)[1], int) else 0, default=None)


def pace_state(db, key):
    row = db.execute("SELECT value FROM cache WHERE name=?", ("pace/"+key,)).fetchone()
    return json.loads(row[0]) if row else {}


def utc(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%a %Y-%m-%d %H:%M UTC")


def wish_view(state, key, account, now):
    end = state.get("deadline", 0)
    if now >= end or now < state.get("version", 0)-30:
        return None
    reserve = state["reserve"]
    result = dict(deadline=end, reserve=reserve, by=utc(end), status="old", sentence="Waiting for a fresh reading")
    w = longest(key, account)
    if not w or window_key(w)[1] != state["minutes"] or not w.get("reset"):
        return result
    at = w.get("observedAt", account["at"])
    until = min(lasts(key, account, w), at+1800)
    if not at-30 <= now < until or [at, w["used"]] != state["points"][-1]:
        return result

    def change(hours):
        start = at-hours*3600
        near, used = min(state["points"], key=lambda p: abs(p[0]-start))
        if state["points"][0][0] <= start and abs(near-start) <= INTERVAL:
            return round(w["used"]-used, 4)

    left = 100-w["used"]
    need = max(0, left-reserve)*3600/(end-now)
    recent = change(3)
    result.update(points3=recent, points24=change(24), needed=round(need, 4), until=until)
    status, sentence = "pace", "On pace"
    if not need:
        status, sentence = "done", "Reserve reached"
    elif recent is None:
        status, sentence = "waiting", "Waiting for 3 hours of readings"
    elif recent/3 < need*.8:
        status, sentence = "slow", f"Too slow: {recent/3:.3g} an hour, need {need:.3g}"
    elif recent/3 > need*1.2:
        empty = int(now+left*10800/recent)
        result["reach"] = int(now+(left-reserve)*10800/recent)
        status, sentence = "fast", "Too fast: reserve at "+utc(result["reach"])
        if now < empty < end:
            result["empty"] = empty
            sentence = "Too fast: empty at "+utc(empty)
    return dict(result, status=status, sentence=sentence)


def record_pace(db, key, account, now):
    """Keep one day of five-minute percentage readings, separate from token counts."""
    state = pace_state(db, key)
    w = longest(key, account)
    reset = stamp(w.get("reset")) if w else None
    at = w.get("observedAt", account["at"]) if w else 0
    minutes = window_key(w)[1] if w else None
    changed = state and state["reset"] > now and state["minutes"] != minutes
    shorter = changed and (not isinstance(minutes, int) or
                           isinstance(state["minutes"], int) and minutes < state["minutes"])
    if (shorter or not reset or reset <= now or not now-1800 < at <= now+30 or
            account.get("unavailable") and not account.get("manual")):
        if state.pop("off", None):
            db.execute("UPDATE cache SET value=? WHERE name=?", (dump(state), "pace/"+key))
        return
    if changed:
        state = {}
    if state:
        last, used = state["points"][-1]
        if at < last <= now+30:
            return
        drift = 120 if key == "claude" and minutes == 10080 else 0
        if state["reset"] <= now or at < last or abs(reset-state["reset"]) > drift or w["used"] < used:
            state = {}
    if not state:
        state = dict(reset=reset, minutes=minutes, points=[])
    points = state["points"]
    if points and at-points[-1][0] >= 1800:
        state.pop("off", None)
    if points and at == points[-1][0] and w["used"] == points[-1][1]:
        return
    if points and points[-1][0]//INTERVAL == at//INTERVAL:
        points.pop()
    points.append([at, w["used"]])
    # Keep the last poll before the day boundary to prove a full day elapsed,
    # even when the nearest poll fell just after it.
    while len(points) > 1 and points[1][0] <= at-86400:
        points.pop(0)
    goal = wish_view(state, key, account, now)
    if goal and goal["status"] in ("slow", "fast") and not state.get("sent"):
        if state.get("off") != goal["status"]:
            state.update(off=goal["status"], since=max(at, state["version"]))
        if at-state["since"] >= 21600:
            digest = f"pace/{key}/{state['reset']}/{goal['deadline']}/{goal['reserve']}"
            db.execute("INSERT OR IGNORE INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES(?,?,?,?,?,?,?,?)",
                       ("host", key+" quota", goal["sentence"]+". Target: "+goal["by"]+".", "[]", "usage", now, "hub", digest))
            state["sent"] = True
    else:
        state.pop("off", None)
    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", ("pace/"+key, at, dump(state)))


def use_by(store, body):
    key, end, reserve = body["useBy"], body.get("deadline"), body.get("reserve", 10)
    require(set(body) <= {"useBy", "deadline", "reserve", "reset", "seen"} and
            key in ("codex", "claude", "gemini", "grok-xai") and valid(end) and end < 253402300800 and valid(reserve) and reserve <= 100)
    with store.db(True) as db:
        now = time.time()
        account = cached(db, now=now)["limits"].get(key)
        w = account and longest(key, account)
        require(w and w.get("reset") and now < end <= w["reset"] and
                now < lasts(key, account, w) and now-w.get("observedAt", account["at"]) < 1800,
                "Choose a future time by the next reset with a fresh reading.")
        record_pace(db, key, account, now)
        state = pace_state(db, key)
        require(state and state["minutes"] == window_key(w)[1] and body.get("reset", w["reset"]) == w["reset"]
                and ("seen" not in body or body["seen"] == state.get("version")), "Quota changed. Reload the page.")
        if (end, reserve) != (state.get("deadline"), state.get("reserve")):
            state.pop("off", None)
            state.update(deadline=end, reserve=reserve, sent=False, version=now)
            db.execute("UPDATE cache SET value=? WHERE name=?", (dump(state), "pace/"+key))
    return {"saved": True}


def wishes(db, data, now, page=False):
    for key, account in data["limits"].items():
        state = pace_state(db, key)
        if goal := wish_view(state, key, account, now):
            account["wish"] = goal
        if page and (w := longest(key, account)) and w.get("reset") and key in ("codex","claude","gemini","grok-xai"):
            if not state or state["reset"] <= now or state["minutes"] == window_key(w)[1]:
                w["editUntil"] = min(lasts(key, account, w), w.get("observedAt", account["at"])+1800)
                w["seen"] = state.get("version")


def weekly(key, w, now):
    family, minutes = window_key(w)
    return (minutes == 10080 and now < (w.get("reset") or 0) <= now+604800
            and (key != "gemini" or family == "gemini")
            and ("grok" if key == "grok-xai" else key) not in PAID["hide"])


def share_name(db, key, end):
    # Claude rounds the same weekly reset differently across readings. Keep edits on one record.
    if key == "claude":
        row = db.execute("""SELECT name FROM cache WHERE name GLOB 'shares/claude/*'
            AND abs(CAST(substr(name,15) AS INTEGER)-?)<=120 ORDER BY at DESC LIMIT 1""", (end,)).fetchone()
        if row:
            return row[0]
    return f"shares/{key}/{end}"


def shares(db, key, end):
    row = db.execute("SELECT value FROM cache WHERE name=?", (share_name(db, key, end),)).fetchone()
    return json.loads(row[0]) if row else {}


def set_share(store, body, *, cli=False):
    fields = {"provider", "project", "share"}
    require(set(body) == (fields if cli else fields | {"reset", "previous"}))
    key, project, value = body["provider"], body["project"], body["share"]
    require(isinstance(key, str) and (value is None or valid(value) and value <= 100))
    with store.db(True) as db:
        now = time.time()
        data = cached(db, now=now)
        require(project in data.get("projects", []) and project != UNKNOWN, "Please choose an existing project")
        windows = data["limits"].get(key, {}).get("windows", [])
        end = next((w["reset"] for w in windows if weekly(key, w, now)), None)
        require(end, "No quota reading for this week.")
        current = shares(db, key, end)
        if not cli and (body["reset"] != end or body["previous"] != current.get(project)):
            raise Problem(409, "The share changed. Refresh and check it.")
        if value is None:
            current.pop(project, None)
        else:
            current[project] = value
        db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (share_name(db, key, end), now, dump(current)))
    return {"saved": True}


def points(db, key, w, src, at, now):
    # Split only a current account reading. Include unassigned use in the denominator.
    end = w["reset"]
    if at > now+30 or w["until"] <= now or src.get("missing") or src.get("filling") or src.get("unavailable"):
        return {}
    if at-src.get("at", at) >= 1800:
        return {}
    if key in ("claude", "grok-xai"):
        # Slots are stamped at the start and can grow after the account reading.
        rows = db.execute("""SELECT project, SUM(fresh+IFNULL(cache_write,0)+output)
            FROM usage_slots WHERE provider=? AND at>=? AND at<=? GROUP BY project""",
            ("grok" if key == "grok-xai" else key, end-604800, at-INTERVAL))
        totals = dict(rows)
    else:
        totals = increments(db, end-604800, key, at).get(key, {})
    total = sum(totals.values())
    return {p: round(w["used"]*totals[p]/total, 2) for p in w["shares"] if total and p in totals}


def report(store,now=None,*,short=False,quarters=False):
    now=now if now is not None else time.time()
    with store.db() as db:
        data=cached(db,now=now)
        wishes(db, data, now, not short)
        sources=data["sources"]
        recorded(db,sources,data.get("at"),short)
        periods={}
        for code,seconds in WINDOWS.items():
            if short and code!="24h":
                continue
            changes={provider:{project:sum(row[1] for row in rows) for project,rows in found.items()}
                     for provider,found in slots(db,now-seconds,INTERVAL,now+30).items()}
            rows={}
            for key,src in sources.items():
                if src.get("samples",0)<2 or src.get("at",0)<=now-seconds:
                    continue
                if src.get("manual"):
                    rows[key]=dict(changes.get(key,{}))
                    continue
                rows[key]={project:0 for project in src["totals"]}
                rows[key].update(changes.get(key,{}))
            periods[code]=rows
        # A provider percentage is an account observation, never a token conversion.
        # Estimate only the increase seen between two matching reset boundaries.
        for key,account in data["limits"].items():
            for w in account["windows"]:
                family, minutes = window_key(w)
                if isinstance(minutes, int):
                    w["minutes"] = minutes
                if family:
                    w["family"] = family
                w["until"]=lasts(key,account,w)
                if weekly(key, w, now):
                    allocated = shares(db, key, w["reset"])
                    if allocated or not short:
                        w["shares"] = allocated
                    if allocated and not short:
                        src = sources.get("grok" if key == "grok-xai" else key, {})
                        if estimate := points(db, key, w, src, w.get("observedAt", account["at"]), now):
                            w["points"] = estimate
                if short:
                    w.pop("baseAt",None)
                    w.pop("baseUsed",None)
                    continue
                start=w["baseAt"]
                pct=w["used"]-w["baseUsed"]
                src=sources.get(key,{})
                if (key!="codex" or "observedAt" in w or not w.get("reset") or w["reset"]<=now or start<now-RETENTION
                        or src.get("at")!=account["at"] or src.get("since",now)>start
                        or account.get("unavailable") or now-account["at"]>600
                        or (src.get("gap") or 0)>start or pct<=0):
                    continue
                by_project=increments(db,start,key,now+30).get(key,{})
                total=sum(by_project.values())
                if total:
                    # Round running totals so the shares spend exactly the measured change.
                    w["estimated"]={}
                    tokens=assigned=0
                    for project,amount in by_project.items():
                        tokens+=amount
                        share=round(pct*1000*tokens/total)
                        w["estimated"][project]=(share-assigned)/1000
                        assigned=share
        if short:
            # Keep the age and warnings for incomplete counts, even without a quota.
            status={k:{field:v for field,v in src.items() if field in
                       ("at","since","manual","unavailable","rebase","filling","gap","missing") and v}
                    for k,src in sources.items()}
            result={**{k:data[k] for k in ("at","limits") if k in data},"now":now,"periods":periods,
                    "sources":status,"balance":balance(now=now)}
            # Whole seconds for the CLI only, after all freshness and quota checks.
            accounts=data["limits"].values()
            windows=[w for account in accounts for w in account["windows"]]
            for row in (result, *status.values(), *accounts, *windows, result["balance"] or {}):
                for key in ("now","at","since","gap","observedAt","until"):
                    if isinstance(row.get(key), float):
                        row[key]=int(row[key])
            return result
        # Keep quarter hours until the page knows where local hours and days start.
        chart = 15*60 if quarters else 3600
        # The entry form must offer only projects that manual() will accept.
        return {**data,"projects":[p for p in data.get("projects",[]) if p!=UNKNOWN],"payer":PAID["payer"],
                "periods":periods,"providers":PROVIDERS,"accounts":ACCOUNTS,"balance":balance(now=now),"prompts":prompting.view(store,now),
                "interval":INTERVAL,"now":now,"spaces":spaces(),"notes":PAID["notes"],"hide":PAID["hide"],
                "hours":slots(db,now-RETENTION,chart,now+30),"minutes":slots(db,now-2.5*3600,INTERVAL,now+30),
                "models":models(db,now-RETENTION,chart,now+30),"modelMinutes":models(db,now-2.5*3600,INTERVAL,now+30)}


def manual(store, body, at=None):
    """An owner's cumulative reading, never an automatic top-up or quota override."""
    require(set(body)=={"project","provider","total","previous"})
    project,key,total,previous=(body[k] for k in ("project","provider","total","previous"))
    require(isinstance(project,str) and key in MANUAL and valid(total))
    require(previous is None or valid(previous))
    at=time.time() if at is None else at
    with store.db(True) as db:
        data=cached(db,False)
        require(project in data.get("projects",[]) and project!=UNKNOWN,"Please choose an existing project")
        require(not db.execute("SELECT 1 FROM usage_slots WHERE provider=? LIMIT 1",(key,)).fetchone(),"This is counted automatically and cannot be overwritten by hand")
        source=data["sources"].setdefault(key,{"since":at,"totals":{},"dates":{},"manual":True})
        require(source.get("manual"),"This is counted automatically and cannot be overwritten by hand")
        old=source["totals"].get(project)
        if previous!=old:
            raise Problem(409,"The total has changed. Please refresh and check.")
        if old is not None and total>old:
            db.execute("INSERT INTO usage_increments VALUES(?,?,?,?)",(at,key,project,total-old))
        source["totals"][project]=total
        source["dates"][project]=at
        source["records"]=len(source["totals"])
        source["at"]=at
        source["samples"]=source.get("samples",0)+1
        db.execute("UPDATE cache SET value=?,at=? WHERE name='usage'",(dump(data),at))
    return {"saved":True}


def percentage(used):
    # Only a reading of 100 can mark an account spent.
    rounded = round(used, 2)
    return used if 0 < used < 100 and rounded in (0, 100) else rounded


def remaining(used):
    left = 100 - used
    # Match the usage card (Number.toFixed rounds exact ties up).
    rounded = float(Decimal(left).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    if 0 < used < 100 and rounded in (0, 100):
        # Avoid subtraction noise for readings such as 99.999.
        precise = round(left, 10)
        return precise if 0 < precise < 100 else left
    return rounded


def limit_by_hand(store, body, at=None, now=None):
    """What the xAI build of Grok shows in its own window. It cannot print it for a program, so somebody types it in."""
    require(set(body)=={"account","used","reset"} and body["account"]=="grok-xai")
    used,reset=body["used"],body["reset"]
    now=now or time.time()
    at=at or now
    require(type(used) in (int,float) and 0<=used<=100,"The percentage used is between 0 and 100")
    require(valid(reset) and now<reset<=now+8*86400,"The reset time must be within the next 8 days")
    require(now-8*86400<at<=now+30,"The time of the reading is wrong")
    with store.db(True) as db:
        data=cached(db,False)
        previous=data["limits"].get("grok-xai",{}).get("at",0)
        require(not at<previous<=now+30,"The time of the reading is wrong")
        # Known only for that moment: the page shows its age beside it.
        data["limits"]["grok-xai"]={"at":at,"manual":True,"unavailable":True,"windows":[
            {"label":"7 days","minutes":10080,"used":percentage(used),"reset":reset,"baseAt":at,"baseUsed":percentage(used)}]}
        record_pace(db, "grok-xai", data["limits"]["grok-xai"], now)
        db.execute("INSERT INTO cache(name,at,value) VALUES('usage',?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(at,dump(data)))
    return {"saved":True}


def lasts(key, account, window):
    """Until when a reading of an account counts. The page compares this with the clock, so a number also gets old on a page left open."""
    # Nobody can ask Grok for its plan, so its last number stands until the plan starts anew. Then it says nothing.
    if key == "grok-xai" and window.get("reset") and not account.get("future"):
        return window["reset"]
    return 0 if account.get("unavailable") else min(window.get("observedAt",account["at"])+1800, window.get("reset") or float("inf"))


def balance(path=None, now=None):
    """What is left on the DeepSeek account: numbers only, or None while there is no usable file."""
    path=path or BALANCE
    now=now or time.time()
    try:
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size>4096:
            return None
        value=json.loads(path.read_bytes())
        at,currency,total=value["at"],value["currency"],value["total"]
    except (OSError,ValueError,KeyError,TypeError,RecursionError):
        return None
    if (type(at) not in (int,float) or not now-366*86400<at<=now+30 or not isinstance(currency,str) or currency not in CURRENCIES
            or type(total) not in (int,float) or not -1e7<total<1e7):
        return None
    result={"at":at,"total":round(total,2),"sign":CURRENCIES[currency],"old":now-at>RENEWED,"until":at+RENEWED}
    # An account can hold money in both currencies. A rest of less than one is left out.
    others=value.get("others")
    more=[{"sign":CURRENCIES[o["currency"]],"total":round(o["total"],2)} for o in (others if isinstance(others,list) else [])[:4]
          if isinstance(o,dict) and o.get("currency") in ("CNY","USD") and type(o.get("total")) in (int,float) and 1<=o["total"]<1e7]
    return {**result,"others":more} if more else result


def observe_claude(store, windows, now=None):
    """Percentages Claude Code reports to its own session: {"seven_day": (used, reset)}. Numbers only."""
    labels = {"seven_day": ("7 days", 10080), "five_hour": ("5 hours", 300)}
    rows = [{"label": labels[k][0], "minutes": labels[k][1], "used": percentage(float(used)), "reset": stamp(reset)}
            for k, (used, reset) in windows.items() if k in labels and type(used) in (int, float) and 0 <= used <= 100]
    now = now or time.time()
    expired = {r["minutes"] for r in rows if r["reset"] and r["reset"] <= now}
    rows = [r for r in rows if r["minutes"] not in expired]
    if not rows:
        return

    def recent(row, prior):
        """Merge one window with its last half hour. None means a late status line."""
        end, previous = row["reset"], prior["reset"]
        if end and previous:
            tolerance = 120 if row["minutes"] == 10080 else 0
            if abs(end-previous) > tolerance:
                return row if end > previous else None
        # The percentage can fall before the end changes. An idle session may
        # repeat the old warning. A confirmed stop always takes precedence.
        if 90 <= prior["used"] < 100 and row["used"] <= 5:
            return dict(row, refill=[now, prior["used"]])
        if end and previous and row["used"] < prior["used"]:
            return None
        refill = prior.get("refill")
        if refill and now-refill[0] < 1800 and row["used"] < 100:
            return None if row["used"] == refill[1] else dict(row, refill=refill)
        return row

    def write(at, saved):
        if saved:
            saved = [dict(r, reset=stamp(r.get("reset"))) for r in saved]
        # A late snapshot can also carry a second, still open window.
        if any(window_key(r)[1] in expired and (r["reset"] or 0) > now for r in saved or ()):
            return False
        # The lock order need not be the observation order.
        if saved and now < at <= now+30:
            return False
        before = {window_key(r)[1]: r for r in saved or ()}
        updated = rows
        if saved and at <= now+30:
            # After an early renewal the previous week can still have a future reset, and an idle session still reports it.
            # Not for longer than six hours: another account may have a week that really ends earlier.
            week = 10080
            old = before.get(week, {}).get("reset")
            new = next((r["reset"] for r in rows if r["minutes"] == week), None)
            if old and new and new < old-120 and now-before[week].get("observedAt", at) < 21600:
                return False
            updated = []
            for row in rows:
                key = row["minutes"]
                prior = before.get(key)
                # A missing reset cannot lift a known stop, even after the reading grows old.
                if prior and not row["reset"] and prior["used"] == 100 and (prior["reset"] or 0) > now:
                    continue
                if prior and now-prior.get("observedAt", at) < 1800:
                    row = recent(row, prior)
                if row is not None:
                    updated.append(row)
                    before.pop(key, None)
            if not updated:
                return False
            # Keep a missing or late window for comparison without refreshing it.
            for key, prior in before.items():
                end = prior["reset"]
                seen = prior.get("observedAt", at)
                keep = 21600 if key == week and end else 1800
                if (not end or end > now) and (now-seen < keep or exhausted(prior, {"at": at}, now)):
                    updated.append(dict(prior, observedAt=seen))
        # Write repeated numbers only once in five minutes.
        if updated != saved or not 0 <= now-at < INTERVAL:
            return updated

    if not write(*store.cache("usage/claude")):
        return
    with store.db(True) as db:
        row = db.execute("SELECT at,value FROM cache WHERE name='usage/claude'").fetchone()
        updated = write(row["at"], json.loads(row["value"])) if row else rows
        if updated:
            record_pace(db, "claude", {"windows": updated, "at": now}, now)
            # Keep the start of an unbroken run and the previous sample time. A busy account may report every few seconds.
            before, run = store.cache("usage/claude-open")
            opened = None
            if {w.get("minutes") for w in updated} == {300, 10080} and all(
                    "observedAt" not in w and w["used"] < 100 and (w.get("reset") or 0) > now for w in updated):
                if run and row and before == row["at"] and 0 < now-before < 600:
                    opened = [run[0], before]
                else:
                    opened = [now, now]
            db.execute("INSERT OR REPLACE INTO cache VALUES('usage/claude-open',?,?)", (now, dump(opened)))
            db.execute("INSERT OR REPLACE INTO cache VALUES('usage/claude',?,?)", (now, dump(updated)))


def claude_back(store, since, now):
    """Two fresh readings after the refusal and at least half a minute of open quota."""
    from .shifts import until
    refused, why = store.cache("claude/refused")
    if why:
        if why.get("why") != "quota":
            return False
        since = max(since, refused, until(why.get("reset")) or 0)
    at, run = store.cache("usage/claude-open")
    if not run or not since < run[1] < at <= now or now-run[1] >= 600 or at-max(run[0], since) < 30:
        return False
    with store.db() as db:
        account = cached(db, now=now)["limits"].get("claude", {})
    return (account.get("at") == at and not account.get("manual") and not account.get("unavailable")
            and len(account["windows"]) == 2 and all((w["reset"] or 0) > now and w["used"] < 100 for w in account["windows"]))


def claude_limits(store, now=None):
    at, rows = store.cache("usage/claude")
    return rows if rows and 0 <= (now or time.time())-at < 1800 else None


def spent(store, now=None):
    """The AIs whose account has nothing left right now, with the time when it renews: {"claude": 1790000000}. None: nobody knows when."""
    now, found = now or time.time(), {}
    with store.db() as db:
        limits = cached(db, now=now)["limits"]
    for row in providers.PROVIDERS:
        account = limits.get(row.reading) or {"windows": ()}
        if account.get("future"):
            continue
        full = [w["reset"] for w in account["windows"] if exhausted(w, account, now)
                and (row.maker != "gemini" or window_key(w)[0] == "gemini")]
        if full:
            found[row.maker] = max(full, key=lambda reset: reset or float("inf"))
    # What Claude Code was told when it asked, whatever the figures say.
    from .shifts import suggestion
    note = suggestion(store, now)
    if note and note["kind"] == "quota":
        found["claude"] = note["reset"]
    money = balance(now=now)
    if money and not money["old"] and money["total"] <= 0 and not money.get("others"):
        found["deepseek"] = None
    return found


def quota(store, now=None, space=None):
    """One line per account for the top bar: what is left of the longest window and when it renews."""
    now = now or time.time()
    with store.db() as db:
        data = cached(db, now=now)
        wishes(db, data, now)
        if space:
            project = next((p for p, v in spaces().items() if v["id"] == space), None)
            for key, account in data["limits"].items():
                for w in account["windows"]:
                    if weekly(key, w, now):
                        w["share"] = shares(db, key, w["reset"]).get(project)
        day = increments(db, now-86400, "deepseek", now+30).get("deepseek", {})
    result = {}
    total = sum(data["sources"].get("deepseek", {}).get("totals", {}).values())
    money = balance(now=now)
    if (total or money) and "deepseek" not in PAID["hide"]:
        # Paid per use, so there is no share to show but the money that is left. Recent receipts prove that the connection works.
        result["deepseek"] = {"tokens": total, "day": sum(day.values()), "at": data["sources"].get("deepseek", {}).get("at"), "balance": money}
    if prompts := prompting.day(store, now):
        result["prompts"] = prompts
    for key, account in data["limits"].items():
        if ("grok" if key == "grok-xai" else key) in PAID["hide"]:
            continue
        week = longest(key, account)
        if week:
            until = lasts(key, account, week)
            result["grok" if key == "grok-xai" else key] = {"left": remaining(week["used"]), "reset": week["reset"], "at": week.get("observedAt", account["at"]), "old": until <= now, "until": until,
                                                            **({"wish": account["wish"]} if "wish" in account else {}),
                                                            **({"share": week["share"]} if week.get("share") is not None else {}),
                                                            **({"manual": True} if account.get("manual") else {})}
    return result
