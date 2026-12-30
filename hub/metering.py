"""Read numeric accounting fields only. No session logs, provider secrets or message content."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import os
import re
import sqlite3
import stat
import subprocess
import time
from urllib.parse import unquote

from .extras import coded
from .providers import place
from .readonly import read_rows
from .system import discover, sensitive
from .targets import BUILT_IN, HOST_LEDGER
from .usage import Counter, INTERVAL, NAMES, PAID, UNKNOWN, claude_limits, percentage, valid, save_sample, spaces, stamp

ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError,
          OverflowError, subprocess.SubprocessError)


def studio(cwd,home,projects,copies=None):
    from .shifts import ACTING
    if not isinstance(cwd,str):
        return UNKNOWN
    path=Path(cwd)
    if ".." in path.parts:
        return UNKNOWN
    if path.is_relative_to(ACTING):
        parts=path.relative_to(ACTING).parts
        return (copies or {}).get(parts[0],UNKNOWN) if len(parts)>=2 and parts[1]=="files" else UNKNOWN
    if path.is_relative_to(BUILT_IN["host"].folder):
        return HOST_LEDGER
    if not path.is_relative_to(home):
        return UNKNOWN
    parts=path.relative_to(home).parts
    if not parts or parts[0] not in projects:
        return UNKNOWN
    return projects[parts[0]]


def codex(home,projects,root=None,copies=None):
    rows=read_rows(home/".codex/state_5.sqlite",
                   "SELECT id,cwd,tokens_used,created_at FROM threads WHERE model_provider='openai'")
    data=[Counter(i,studio(cwd,root or home,projects,copies),total,created or 0)
          for i,cwd,total,created in rows if valid(total)]
    return {"rows":data,"missing":len(rows)-len(data)+sum(r.total==0 for r in data)}


def document(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size>4*1024*1024 or path.resolve()!=path:
        raise ValueError("not a usage record")
    return json.loads(path.read_bytes())


def grok(home,projects,root=None):
    folder=home/".grok/agent-host/sessions"
    if not folder.is_dir() or folder.resolve()!=folder:
        return None
    data=[]
    missing=0
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            counters=document(path/"usage.json")
            if counters["sessionId"]!=path.name:
                raise ValueError()
            meta=document(path/"meta.json")
            if meta.get("sessionId")!=path.name:
                raise ValueError()
            roots={studio(p,root or home,projects) for p in meta.get("workspacePaths",[])}
            project=roots.pop() if len(roots)==1 else UNKNOWN
            total=counters["session"]["totalTokens"]
            if not valid(total):
                raise ValueError()
            data.append(Counter(path.name,project,total,(meta.get("createdAtMs") or 0)/1000))
        except ERRORS:
            missing+=1
    return {"rows":data,"missing":missing}


def grok_build(home,projects,root=None):
    """The xAI build keeps numbers per turn, with their time and with cached input apart. Its session folder lies in one named
    after the working directory. Gives whole five-minute slots, see usage.save_slots."""
    folder=next((f for f in (home/".grok-xai/sessions",home/".grok/sessions") if f.is_dir()),home)
    if folder==home or not folder.is_dir() or folder.resolve()!=folder:
        return None
    rows,missing={},0
    for path in folder.glob("*/*/usage.json"):
        try:
            if path.parent.is_symlink() or path.parent.parent.is_symlink():
                continue
            record=document(path)
            if record["sessionId"]!=path.parent.name:
                raise ValueError()
            project=studio(unquote(path.parent.parent.name),root or home,projects)
            found=[]
            for turn in record["turns"]:
                read,cached,write,output=(turn[k] for k in ("inputTokens","cachedReadTokens","cacheCreationTokens","outputTokens"))
                calls,at,model=turn["modelCalls"],stamp(turn["endedAt"]),turn.get("primaryModelId") or ""
                if not all(valid(n) for n in (read,cached,write,output,calls)) or cached+write>read or not at or not re.fullmatch(r"[a-z0-9.-]{0,60}",model):
                    raise ValueError()
                if read+output:
                    found.append(((project,at//INTERVAL*INTERVAL,model),(read-cached-write,cached,write,output,calls)))
            for key,values in found:
                rows[key]=[a+b for a,b in zip(rows.get(key,(0,)*5),values)]
        except ERRORS:
            missing+=1
    return {"rows":rows,"missing":missing}


def window(label,used,reset,**facts):
    if type(used) not in (float,int) or not 0<=used<=100:
        raise ValueError("invalid usage fraction")
    return {"label":label,"used":percentage(used),"reset":stamp(reset),**facts}


def codex_limits():
    from controller.transport import connect
    with connect() as client:
        return parse_codex(client.call("account/rateLimits/read",{}))


def parse_codex(data):
    limits=data["rateLimits"]
    windows=[]
    for k in ("primary","secondary"):
        item=limits.get(k)
        if not isinstance(item,dict):
            continue
        minutes=item.get("windowDurationMins")
        if not valid(minutes):
            minutes=None
        label={10080:"7 days",300:"5 hours",1440:"24 hours"}.get(minutes)
        if not label:
            label=f"{minutes} min" if minutes else "Current period"
        try:
            windows.append(window(label,item.get("usedPercent"),item.get("resetsAt"),minutes=minutes))
        except ValueError:
            continue
    return windows or None


def parse_gemini(data):
    windows=[]
    for group in data["command"]["data"]["groups"]:
        # Groups in this account can cover more than one underlying model.
        if not isinstance(group,dict) or not isinstance(group.get("buckets"),list):
            continue
        name=group.get("name","")
        name=name.lower() if isinstance(name,str) else ""
        family=("gemini" if "gemini" in name else "mixed" if "claude" in name and "gpt" in name
                else "claude" if "claude" in name else "other")
        model={"gemini":"Gemini", "mixed":"Claude / GPT", "claude":"Claude", "other":"Other models"}[family]
        for b in group["buckets"]:
            if not isinstance(b,dict) or not isinstance(b.get("window"),(str,type(None))):
                continue
            remaining=b.get("remaining_fraction")
            if type(remaining) not in (int,float) or not 0<=remaining<=1:
                continue
            minutes={"weekly":10080,"5h":300,"daily":1440}.get(b.get("window"))
            period={10080:"7 days",300:"5 hours",1440:"24 hours"}.get(minutes,"Current period")
            windows.append(window(model+" · "+period,(1-remaining)*100,b.get("reset_time"),minutes=minutes,family=family))
    return windows or None


def parse_grok(data):
    return [window("Current period",data["usedPercent"],data.get("resetsAt"))]


def cli_limits(home,provider):
    binary=place({"gemini":"neon","grok-xai":"grok"}[provider],home)
    from controller.accounts import FILE_SIGN_IN
    result=subprocess.run([str(binary),"usage","--json"],cwd=home,timeout=12,check=True,env={**os.environ,**FILE_SIGN_IN},
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    return (parse_gemini if provider=="gemini" else parse_grok)(json.loads(result.stdout))


def attempt(fn,*args):
    try:
        return fn(*args)
    except ERRORS:
        return None


def xai_limits(store,home):
    """The xAI build answers that it cannot show its plan here, without reading the account. A newer one
    may, so it is asked a few times a day until it does. Nothing else is tried in its place."""
    at,works=store.cache("usage/grok-xai")
    if works is False and 0<=time.time()-at<6*3600:
        return None
    windows=attempt(cli_limits,home,"grok-xai")
    if bool(windows)!=works or not works:
        store.cache_put("usage/grok-xai",time.time(),bool(windows))
    return windows


def collect(store,cfg):
    from .health import codex_duties
    root=Path(cfg["project_root"])
    home=Path(cfg.get("home") or root)
    projects={p["name"]:NAMES.get(p["name"],p["name"]) for p in discover(cfg)
              if not sensitive(p["name"]) and p["name"] not in PAID["skip"]}
    started=time.time()
    with store.db() as db:
        _, registered=codex_duties(db)
        names={v["id"]:k for k,v in spaces().items()}
        copies={folder:names[seat] for folder,seat in registered.items() if seat in names}
    with ThreadPoolExecutor(max_workers=3) as pool:
        waiting={"codex":pool.submit(attempt,codex_limits),
                 "gemini":pool.submit(attempt,cli_limits,home,"gemini"),
                 "claude":pool.submit(attempt,claude_limits,store),
                 "grok-xai":pool.submit(attempt,xai_limits,store,home)}
        receipts={}
        for project in coded().values():
            receipts.update(attempt(project.receipts,root) or {})
        readings={"codex":attempt(codex,home,projects,root,copies),"grok":attempt(grok,home,projects,root),
                  "openai":receipts.get("openai"),"deepseek":receipts.get("deepseek")}
        limits={k:f.result() for k,f in waiting.items()}
    from controller import deepseek
    attempt(deepseek.renew)
    build=attempt(grok_build,home,projects,root)
    save_sample(store,readings,limits,projects.values(),time.time(),build,started=started)
