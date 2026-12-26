"""Revisioned, owner-maintained policy notes in the existing Hub database."""
import json
import re
import time
from .config import ROOT
from .names import SETTINGS
from .store import Problem, create_once, require, string

# A new installation begins with these. The file that `rules` in config/hub.json names has its own instead, with links to longer guides.
USUAL = [
    ("People and work", "Each project’s controller chooses who does the work", "Confirmed", "Pick a suitable AI for the difficulty and the quota left. The one who "
                                                                                            "builds is never the one who checks, and a checker never changes what "
                                                                                            "it checks.", "Owner"),
    ("Cost and permissions", "Ask me first about these four", "Confirmed", "Going public, deleting finished work, spending money, or anything that "
                                                                           "needs the administrator password: stop and ask first. Everything else "
                                                                           "follows the plan, without asking at every step.", "Owner"),
    ("Handover", "When a quota runs out, someone else takes over", "Confirmed", "The controller keeps the goal, progress and next steps in its brief. "
                                                                                "Another AI reads the brief first, then goes on from there instead of "
                                                                                "starting over.", "Owner"),
    ("Context", "Give a worker only what the task needs", "On trial", "Write down the goal, the limits and what counts as done. Start with the files "
                                                                      "that matter, and add more when something is missing.", "Suggested by the controller"),
    ("Working together", "Write reports in plain words, with pictures", "Confirmed", "One report for each big thing that is done: what works now, what it "
                                                                                     "looks like, and what comes next. If it can be seen, show it.", "Owner"),
]
OWN = json.loads((ROOT/SETTINGS["rules"]).read_text()) if SETTINGS["rules"] else {}
DEFAULTS = [tuple(item) for item in OWN.get("items", USUAL)]
ROUTING, REVIEW_SOURCE = OWN.get("guide", ""), OWN.get("review", "")
FIELDS = ("category","title","status","body","source","note")


def seed(db):
    if not db.execute("SELECT 1 FROM general_rules LIMIT 1").fetchone():
        db.executemany("INSERT OR IGNORE INTO general_rules VALUES(?,1,?,?,?,?,?,?,?,?)",
                       [(i,*item,"First entry",time.time(),"hub") for i,item in enumerate(DEFAULTS,1)])


PROFILE = {
    "scope": OWN.get("scope", ["All projects"]),
    "mode": ["Controller decides","Checked by script","Regular work","Hard debugging","Independent review","Final acceptance"],
    "provider": ["Controller’s choice","Codex","Claude Code","Gemini · Antigravity","Grok Build","DeepSeek"],
    "effort": ["Default","Thinking off","low","medium","high","xhigh","max"],
    "context": ["As needed","Smallest excerpt","Related files and tests","Evidence across modules","Material for an independent review"],
}


def validate_profile(v):
    require(isinstance(v,dict) and set(v)==set(PROFILE)|{"model","stop"}, "Please complete the assignment settings")
    for key,options in PROFILE.items():
        require(v[key] in options, "Unknown assignment option")
    model=string(v["model"],64).strip()
    stop=string(v["stop"],350).strip()
    require(not model or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._ /:+-]{0,63}",model),"Please enter a model name, not a link or a key")
    require(not re.search(r"(?i)^(?:sk-|xai-|AIza|ghp_)|://|[A-Za-z0-9]{30,}",model),"Please do not enter credentials")
    if v["mode"]=="Checked by script":
        require(not model and v["provider"]=="Controller’s choice" and v["effort"]=="Default","A check by script has no model or effort")
    if v["effort"] in ("xhigh","max"):
        require(bool(stop),"Please say when to stop the highest effort or return to normal")
    return {**v,"model":model,"stop":stop}


def listing(store, key=None):
    with store.db() as db:
        if key is not None:
            rows=db.execute("SELECT r.*,p.profile FROM general_rules r LEFT JOIN rule_profiles p USING(id,version) WHERE r.id=? ORDER BY r.version DESC",(key,))
        else:
            rows=db.execute("""SELECT r.*,p.profile FROM general_rules r LEFT JOIN rule_profiles p USING(id,version) JOIN
                (SELECT id,MAX(version) v FROM general_rules GROUP BY id) latest
                ON latest.id=r.id AND latest.v=r.version ORDER BY r.id""")
        return [{k:(json.loads(v) if k=="profile" and v else v)
                 for k,v in dict(r).items() if k!="actor"} for r in rows]


def save(store, actor, payload, key=None):
    payload=dict(payload)
    request = payload.pop("key", None) if key is None else None
    explicit="profile" in payload
    profile=payload.pop("profile",None)
    if profile is not None:
        profile=validate_profile(profile)
    require(set(payload) == set(FIELDS) | ({"version"} if key else set()))
    values=[string(payload[f],limit,True).strip() for f,limit in zip(FIELDS,(40,140,20,6000,300,500))]
    require(values[2] in ("Confirmed","On trial","To be confirmed","Exception","Archived"))
    with store.db(True) as db:
        if key:
            current=db.execute("SELECT MAX(version) FROM general_rules WHERE id=?",(key,)).fetchone()[0]
            if not current:
                raise Problem(404,"There is no such rule")
            if type(payload["version"]) is not int or payload["version"]!=current:
                raise Problem(409,"The rule was changed somewhere else. Copy your changes, then refresh and compare.")
            if not explicit:
                old=db.execute("SELECT profile FROM rule_profiles WHERE id=? AND version=?",(key,current)).fetchone()
                if old:
                    profile=json.loads(old["profile"])
            version=current+1
        else:
            version=1

        def insert():
            number = key or db.execute("SELECT COALESCE(MAX(id),0)+1 FROM general_rules").fetchone()[0]
            db.execute("INSERT INTO general_rules VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (number,version,*values,time.time(),actor))
            if profile is not None:
                db.execute("INSERT INTO rule_profiles VALUES(?,?,?)",(number,version,json.dumps(profile,ensure_ascii=False)))
            return number

        key = create_once(db, actor, "rules", request, [values, profile], insert)
    return {"id":key,"version":version}
