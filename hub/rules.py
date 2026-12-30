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
    ("Cost and permissions", "Ask only for a decision I need to make", "Confirmed", "Controllers choose existing rights and what to read within scope. Ask "
                                                                                    "once only about publishing to the open internet, destructive steps "
                                                                                    "such as deleting earlier work or changing a production database, new "
                                                                                    "spending, administrator steps or taste or product choices only I can "
                                                                                    "make. I perform administrator steps myself.", "Owner"),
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
    require(isinstance(v,dict) and set(v)==set(PROFILE)|{"model","stop"}, "Assignment settings incomplete. Nothing saved. Fill in the missing fields.")
    for key,options in PROFILE.items():
        require(v[key] in options, "Unknown assignment option. Nothing saved. Choose another option.")
    model=string(v["model"],64).strip()
    stop=string(v["stop"],350).strip()
    require(not model or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._ /:+-]{0,63}",model),"Invalid model. Nothing saved. Enter just the model name without links or keys.")
    require(not re.search(r"(?i)^(?:sk-|xai-|AIza|ghp_)|://|[A-Za-z0-9]{30,}",model),"Possible credentials found. Nothing saved. Remove credentials.")
    if v["mode"]=="Checked by script":
        require(not model and v["provider"]=="Controller’s choice" and v["effort"]=="Default","Script checks use no model. Nothing saved. Clear the model and "
                                                                                              "reasoning effort.")
    if v["effort"] in ("xhigh","max"):
        require(bool(stop),"No end set for the highest effort. Nothing saved. Specify when to return to normal.")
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
                raise Problem(404,"Rule missing. Nothing changed. Refresh the rules.")
            if type(payload["version"]) is not int or payload["version"]!=current:
                raise Problem(409,"A newer rule exists. Edits not saved. Copy your changes before checking the new version.")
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


def projects():
    from . import shifts, targets
    return [t.id for t in targets.shown() if t.kind == "controller" and t.ready and not shifts.kept(t)]


def project_list(db, space):
    return [dict(r) for r in db.execute("SELECT id,body,version FROM project_rules WHERE space=? ORDER BY id", (space,))]


def project_text(db, space):
    return "\n".join(f"- #{r['id']} {r['body']}" for r in project_list(db, space))


def project_save(store, actor, payload):
    """Change only one project's Hub rules. Publish the current list and the change together."""
    space = payload.get("space")
    require(space in projects())
    action = payload.get("action")
    require(action in ("add", "edit", "delete"))
    fields = {"action", "space"} | ({"key"} if action == "add" else {"id", "version"})
    require(set(payload) == (fields if action == "delete" else fields | {"body"}))
    body = "" if action == "delete" else string(payload["body"], 1000, True).strip()
    with store.db(True) as db:
        def change():
            rows = project_list(db, space)
            if action != "add":
                number, version = payload["id"], payload["version"]
                require(type(number) is int and type(version) is int)
                if not any(r["id"] == number and r["version"] == version for r in rows):
                    raise Problem(409, "A newer rule exists. Edits not saved. Copy your changes before checking the new version.")
                rows = [r for r in rows if r["id"] != number]
            if body:
                require(not any(r["body"] == body for r in rows), "Rule already exists. No duplicate added. Check the existing rule.")
                require(sum(len(r["body"])+20 for r in rows)+len(body)+20 <= 12000, "Project rules too long. Nothing saved. Shorten the rules.")
            if action == "add":
                number = db.execute("INSERT INTO project_rules(space,body,version) VALUES(?,?,1)", (space,body)).lastrowid
            elif action == "edit":
                db.execute("UPDATE project_rules SET body=?,version=version+1 WHERE id=? AND space=?", (body,number,space))
            else:
                db.execute("DELETE FROM project_rules WHERE id=? AND space=?", (number,space))
            text = (f"[HUB] Project rules changed in Settings ({action} #{number}). This list replaces the previous "
                    "Settings list for this project. It grants no permissions or approvals.\n"+(project_text(db,space) or "(empty)"))
            db.execute("INSERT INTO seat_messages(seat,role,author,final,text,at) VALUES(?,'owner','hub',0,?,?)",
                       (space,text,time.time()))
            return number

        if action == "add":
            key = string(payload["key"], 200, True)
            return {"id":create_once(db,actor,"project-rule",key,[space,body],change)}
        return {"id":change()}
