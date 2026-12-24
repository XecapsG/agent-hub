"""Sample cumulative counters, never treating a thread timestamp as its usage period."""
from collections import defaultdict
from dataclasses import dataclass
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
ACCOUNTS = {**PROVIDERS,"gemini":providers.BY_ID["neon"].bar,"grok-xai":"Grok Build · this server"}
# A project that holds the key of DeepSeek writes only what is left on the account, and `balance` names its file. Without one,
# controller/deepseek.py writes it for the key that the owner gave to `bin/hub setup`. The server never sees either key.
PAID = SETTINGS["usage"]
BALANCE = Path.home()/(PAID["balance"] or f".local/share/{SLUG}-hub/deepseek-balance.json")
CURRENCIES = {"CNY":"¥","USD":"$"}
RENEWED = 65*60  # The project writes it every half hour and leaves the file alone when a request fails.
UNKNOWN = "No project"
WINDOWS = {"1h":3600, "24h":86400, "7d":604800}
INTERVAL = 300
RETENTION = 32 * 86400


@dataclass(frozen=True)
class Counter:
    key: str
    project: str
    total: int
    created: float = 0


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
        if previous and at-previous<=INTERVAL*2.5:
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


def cached(db):
    row=db.execute("SELECT value FROM cache WHERE name='usage'").fetchone()
    data=json.loads(row[0]) if row else {"sources":{},"limits":{}}
    data["limits"].pop("grok",None)  # Its plan is no longer shown. An older version has saved one.
    return data


def save_sample(store, readings, limits, projects, at):
    with store.db(True) as db:
        data=cached(db)
        if data.get("at",0)>=at:
            return
        data.update(at=at,projects=sorted(set(projects)))
        for provider,source in readings.items():
            old=data["sources"].get(provider,{})
            if source is not None and not source["rows"] and (source.get("missing") or old.get("records")):
                source=None
            if source is None:
                old["unavailable"]=True
                data["sources"][provider]=old
                continue
            result=add(db,provider,at,source,old.get("at"))
            result["since"]=old.get("since",at)
            result["samples"]=old.get("samples",0)+1
            result["gap"]=at if old.get("at") and at-old["at"]>INTERVAL*2.5 else old.get("gap")
            data["sources"][provider]=result
        for provider,windows in limits.items():
            if not windows:
                if provider in data["limits"]:
                    data["limits"][provider]["unavailable"]=True
                continue
            last=data["limits"].get(provider,{})
            for w in windows:
                match=next((v for v in last.get("windows",[]) if v["label"]==w["label"]
                            and v.get("reset")==w.get("reset") and w.get("reset")
                            and w["used"]>=v["used"]),None)
                w["baseAt"]=match["baseAt"] if match else at
                w["baseUsed"]=match["baseUsed"] if match else w["used"]
            data["limits"][provider]={"at":at,"windows":windows}
        db.execute("DELETE FROM usage_increments WHERE at<?",(at-RETENTION,))
        db.execute("INSERT OR REPLACE INTO cache(name,at,value) VALUES('usage',?,?)",(at,dump(data)))


def increments(db, since, provider=None):
    result=defaultdict(dict)
    for row in db.execute("""SELECT provider,project,SUM(amount) AS amount FROM usage_increments
            WHERE at>? AND (? IS NULL OR provider=?) GROUP BY provider,project""",(since,provider,provider)):
        result[row["provider"]][row["project"]]=row["amount"]
    return result


# Two ledgers. usage_increments: what a cumulative counter grew by, in one sum (Codex, DeepSeek, OpenAI, Grok of Cursor).
# usage_slots: five minutes each at their true time, with context read again (cached) apart (Claude, Grok Build). Their
# columns do not overlap, output includes thinking, and calls is the number of answers, 0 when unknown.
CONTEXT="fresh+IFNULL(cached,0)+IFNULL(cache_write,0)"
PARTS=f"""SUM({CONTEXT}+output) AS amount,TOTAL(cached) AS again,SUM(calls) AS calls,
 SUM(CASE WHEN calls>0 THEN {CONTEXT} ELSE 0 END) AS context"""


def slots(db, since, size):
    """Per channel and project: [start of the slot, all Token, those read again, answers, the context of these answers].
    A sample of a counter stands for the five minutes before it."""
    result={}
    for row in db.execute(f"""SELECT provider,project,slot,SUM(amount) AS amount,SUM(again) AS again,SUM(calls) AS calls,SUM(context) AS context FROM (
            SELECT provider,project,CAST((at-?)/? AS INTEGER)*? AS slot,SUM(amount) AS amount,0 AS again,0 AS calls,0 AS context
             FROM usage_increments WHERE at-?>=? GROUP BY 1,2,3
            UNION ALL SELECT provider,project,at/?*? AS slot,{PARTS} FROM usage_slots WHERE at>=? GROUP BY 1,2,3)
            GROUP BY 1,2,3 ORDER BY 3""",(INTERVAL,size,size,INTERVAL,since,size,size,since)):
        result.setdefault(row["provider"],{}).setdefault(row["project"],[]).append(
            [row["slot"],row["amount"],int(row["again"]),row["calls"],row["context"]])
    return result


def models(db, since):
    """Claude's models per hour: [hour, all Token, those read again, answers]."""
    result={}
    for row in db.execute(f"SELECT model,at/3600*3600 AS slot,{PARTS} FROM usage_slots WHERE provider='claude' AND at>=? GROUP BY 1,2 ORDER BY 2",(since,)):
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


def recorded(db, sources, at):
    """Add the ledger of slots to what the counters say per channel."""
    for row in db.execute(f"SELECT provider,project,MIN(at) AS first,{PARTS} FROM usage_slots GROUP BY 1,2").fetchall():
        source=sources.get(row["provider"])
        if row["provider"]=="claude" and not (source and source.get("slots")):
            read=db.execute("SELECT at,value FROM cache WHERE name='usage/claude-files'").fetchone()
            state=json.loads(read["value"]) if read else {}
            # The automatic numbers take the place of any typed in before.
            source=sources["claude"]={"at":read["at"] if read else at or row["first"],"since":state.get("since") or row["first"],"samples":2,
                                      "missing":state.get("bad",0),"filling":not state.get("complete"),"totals":{},"slots":True}
        if not source or "totals" not in source:
            source=sources[row["provider"]]={"at":at or row["first"],"since":row["first"],"samples":2,"missing":0,"totals":{}}
        source["totals"][row["project"]]=source["totals"].get(row["project"],0)+row["amount"]
        # "again" is there only for a channel that records it apart.
        for name in ("again","calls","context"):
            source.setdefault(name,{})[row["project"]]=int(row[name])


def spaces():
    """Which workspace a project of the ledger belongs to. It has the colour and the name that the page shows."""
    return {HOST_LEDGER if t.id=="host" else NAMES.get(t.folder.name,t.folder.name):{"id":t.id,"title":t.title}
            for t in shown() if t.kind=="controller"}


def report(store,now=None):
    now=now if now is not None else time.time()
    with store.db() as db:
        data=cached(db)
        sources=data["sources"]
        recorded(db,sources,data.get("at"))
        names=set(data.get("projects",[]))
        for key,source in sources.items():
            names.update(source.get("totals",{}))
        periods={}
        for code,seconds in WINDOWS.items():
            changes={provider:{project:sum(row[1] for row in rows) for project,rows in found.items()}
                     for provider,found in slots(db,now-seconds,INTERVAL).items()}
            rows={}
            for key,src in sources.items():
                if src.get("samples",0)<2 or src.get("at",0)<=now-seconds:
                    continue
                if src.get("manual"):
                    rows[key]=dict(changes.get(key,{}))
                    continue
                rows[key]={project:0 for project in src["totals"]}
                rows[key].update(changes.get(key,{}))
                names.update(rows[key])
            periods[code]=rows
        # A provider percentage is an account observation, never a token conversion.
        # Estimate only the increase seen between two matching reset boundaries.
        for key,account in data["limits"].items():
            for w in account["windows"]:
                w["until"]=lasts(key,account,w)
                start=w["baseAt"]
                pct=w["used"]-w["baseUsed"]
                src=sources.get(key,{})
                if (key!="codex" or not w.get("reset") or w["reset"]<=now or start<now-RETENTION
                        or src.get("at")!=account["at"] or src.get("since",now)>start
                        or account.get("unavailable") or now-account["at"]>600
                        or (src.get("gap") or 0)>start or pct<=0):
                    continue
                by_project=increments(db,start,key).get(key,{})
                total=sum(by_project.values())
                if total:
                    w["estimated"]={k:round(pct*v/total,3) for k,v in by_project.items()}
        return {**data,"projects":sorted(names),"periods":periods,"providers":PROVIDERS,"accounts":ACCOUNTS,"balance":balance(now=now),"prompts":prompting.view(store,now),
                "interval":INTERVAL,"now":now,"spaces":spaces(),"notes":PAID["notes"],"hide":PAID["hide"],
                "hours":slots(db,now-RETENTION,3600),"minutes":slots(db,now-2.5*3600,INTERVAL),"models":models(db,now-RETENTION)}


def manual(store, body, at=None):
    """An owner's cumulative reading, never an automatic top-up or quota override."""
    require(set(body)=={"project","provider","total","previous"})
    project,key,total,previous=(body[k] for k in ("project","provider","total","previous"))
    require(isinstance(project,str) and key in ("claude","gemini") and valid(total))
    require(previous is None or valid(previous))
    at=time.time() if at is None else at
    with store.db(True) as db:
        data=cached(db)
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
        data=cached(db)
        # Known only for that moment: the page shows its age beside it.
        data["limits"]["grok-xai"]={"at":at,"manual":True,"unavailable":True,"windows":[
            {"label":"7 days","used":round(used,2),"reset":reset,"baseAt":at,"baseUsed":round(used,2)}]}
        db.execute("INSERT INTO cache(name,at,value) VALUES('usage',?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(at,dump(data)))
    return {"saved":True}


def lasts(key, account, window):
    """Until when a reading of an account counts. The page compares this with the clock, so a number also gets old on a page left open."""
    # Nobody can ask Grok for its plan, so its last number stands until the plan starts anew. Then it says nothing.
    if key == "grok-xai" and window.get("reset"):
        return window["reset"]
    return 0 if account.get("unavailable") else min(account["at"]+1800, window.get("reset") or float("inf"))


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
    labels = {"seven_day": "7 days", "five_hour": "5 hours"}
    rows = [{"label": labels[k], "used": round(float(used), 2), "reset": reset if valid(reset) else None}
            for k, (used, reset) in windows.items() if k in labels and type(used) in (int, float) and 0 <= used <= 100]
    now = now or time.time()
    at, saved = store.cache("usage/claude")
    # Within one window the share only grows. A lower one is the last answer of a session that has been idle since,
    # so it does not replace a reading of the last half hour.
    before = {r["label"]: r for r in saved or ()}
    if saved and 0 <= now-at < 1800 and any(r["reset"] and r["reset"] == before.get(r["label"], {}).get("reset") and r["used"] < before[r["label"]]["used"] for r in rows):
        return
    # A status line reports several times a minute, mostly with the same numbers. Write those once in five minutes.
    if rows and (rows != saved or not 0 <= now-at < INTERVAL):
        store.cache_put("usage/claude", now, rows)


def claude_limits(store, now=None):
    at, rows = store.cache("usage/claude")
    return rows if rows and (now or time.time())-at < 1800 else None


def spent(store, now=None):
    """The AIs whose account has nothing left right now, with the time when it renews: {"claude": 1790000000}. None: nobody knows when."""
    now, found = now or time.time(), {}
    with store.db() as db:
        limits = cached(db)["limits"]
    at, rows = store.cache("usage/claude")
    if rows:
        limits["claude"] = {"at": at, "windows": rows}
    for row in providers.PROVIDERS:
        account = limits.get(row.reading) or {"windows": ()}
        # A full window stays full until it renews. Without that time only a fresh reading counts.
        full = [w["reset"] for w in account["windows"] if w["used"] >= 100 and (row.maker != "gemini" or w["label"].startswith("Gemini"))
                and (w["reset"] > now if w.get("reset") else now-account["at"] <= 1800)]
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


def quota(store, now=None):
    """One line per account for the top bar: what is left of the longest window and when it renews."""
    now = now or time.time()
    with store.db() as db:
        data = cached(db)
        day = increments(db, now-86400, "deepseek").get("deepseek", {})
    result = {}
    # The sampler looks every five minutes and drops an answer after half an hour. The answer itself has the true time.
    at, rows = store.cache("usage/claude")
    if rows:
        data["limits"]["claude"] = {"at": at, "windows": rows}
    total = sum(data["sources"].get("deepseek", {}).get("totals", {}).values())
    money = balance(now=now)
    if (total or money) and "deepseek" not in PAID["hide"]:
        # Paid per use, so there is no share to show but the money that is left. Recent receipts prove that the connection works.
        result["deepseek"] = {"tokens": total, "day": sum(day.values()), "at": data["sources"].get("deepseek", {}).get("at"), "balance": money}
    if prompts := prompting.view(store, now):
        result["prompts"] = {"since": prompts["since"], "speech": prompts["speech"], **prompts["day"]}
    for key, account in data["limits"].items():
        if ("grok" if key == "grok-xai" else key) in PAID["hide"]:
            continue
        rows = [w for w in account["windows"] if key != "gemini" or w["label"].startswith("Gemini")]
        week = next((w for w in rows if "7 days" in w["label"]), rows[0] if rows else None)
        if week:
            until = lasts(key, account, week)
            result["grok" if key == "grok-xai" else key] = {"left": round(100-week["used"], 1), "reset": week["reset"], "at": account["at"], "old": until <= now, "until": until,
                                                            **({"manual": True} if account.get("manual") else {})}
    return result
