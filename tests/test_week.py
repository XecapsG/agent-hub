"""Offline week. PYTHONPATH=. python3 -B tests/test_week.py SEED STEPS WEEKS"""
import base64
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
from random import Random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from controller import bridge, english, seat
from hub import asks, helpers, reports, shifts, targets, todos, usage
from hub.server import STATIC
from hub.store import Store
from page_words import page_words

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
BASE = 1800000000
SPACES = ("alpha", "beta", "sealed", "quiet", "finish")


class Memory(Store):
    """Use a private copy of the store schema. Reopen from its bytes at restart."""
    def restart(self, image):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.deserialize(image)
        self.conn.execute("PRAGMA foreign_keys=ON")

    @contextmanager
    def db(self, write=False):
        if self.conn.in_transaction:
            assert not write
            yield self.conn
            return
        with self.conn:
            if write:
                self.conn.execute("BEGIN IMMEDIATE")
            yield self.conn


def part(file, start, stop):
    code = (STATIC/file).read_text()
    a = code.index(start)
    return code[a:code.index(stop, a)]


def page(root):
    for name in ("lang.js", "ui.js", "usage-sums.js"):
        shutil.copy(STATIC/name, root)
    page_words(root)
    (root/"package.json").write_text('{"type":"module"}')
    script = """
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
globalThis.document={documentElement:{lang:"en"}};
const {tr,say,roundPercent,formats}=await import("./lang.js");
const {isOld,holds,stale:old,source,when,esc}=await import("./ui.js");
const {span,forecast}=await import("./usage-sums.js");
let now,skew;
Date.now=()=>now+skew;
Object.defineProperty(globalThis,"performance",{value:{now:()=>0}});

const age=()=>"",renews=()=>"",date=at=>formats.date.format(at*1000);
function device(i){
  const chats=new Map();
  CLOCK
  function chat(){
    let high=0,finalAt=0;
    const seen=new Map();
    TRACK
    return turns=>{
      for(const t of turns)for(const m of t.messages){
        const value=JSON.stringify(m);
        if(seen.get(t.id)!==value)track(t.id,m);
        seen.set(t.id,value);
      }
      assert.equal(seen.size,turns.length);
      return cursor();
    };
  }
  OLD
  PLAN
  DATES
  LATE
  return s=>{
    skew=[3600000,-7200000,30000,0][i];
    syncClock({headers:{get:()=>new Date(now).toUTCString()}});
    const cursors=Object.entries(s.chats).map(([key,turns])=>{
      if(!chats.has(key))chats.set(key,chat());
      return chats.get(key)(turns);
    });
    const [label,,stale]=plan(s.q,"ready");
    assert.equal(stale,s.q.old);
    assert.equal(label,roundPercent(s.q.left)+"%");
    assert.equal(total(s.counts),s.unread);
    assert.deepEqual(s.open.map(late),s.late);
    return JSON.stringify([cursors,label,stale,s.dates.map(day),s.open.map(late),total(s.counts)]);
  };
}
let devices;
for await(const line of createInterface({input:process.stdin})){
  const s=JSON.parse(line);
  now=s.now*1000;
  if(s.step===1)devices=[0,1,2].map(device);
  if(s.reload!=null)devices[s.reload]=device(s.reload);
  try{
    const fresh=device(3)(s);
    for(const draw of devices)assert.equal(draw(s),fresh);
    skew=0;
    const serverNow=()=>now;
    READINGS
    const html=readings({now:s.now,limits:{claude:{windows:[s.w]}},hide:["grok","deepseek"],accounts:{claude:"Claude"}});
    assert.equal(Number(html.match(/<b>([0-9.]+)%/)[1]),s.q.left);
    assert.equal(html.includes('data-tone="old"'),s.q.old);
  }catch(e){console.error(s.seed,s.step,s.event);throw e;}
}
"""
    for name, source in {
        "CLOCK": (STATIC/"clock.js").read_text().replace("export ", ""),
        "TRACK": part("chat.js", "const unsettled=", "function resetFeed"),
        "OLD": part("ui.js","const isOld=","\n"),
        "PLAN": part("ultra.js", "const plan=(q,login)", "const grokPlan"),
        "DATES": part("reports.js", "const total=counts", "const go="),
        "LATE": part("asks.js", "const waited=", "\n"),
        "READINGS": part("usage.js", "function pace(", "function prompts(")
                    +part("usage.js", "const quotaLeft=", "function shareForm(")
                    +part("usage.js", "const bar=", "function bars("),
    }.items():
        script = script.replace(name, source)
    (root/"page.js").write_text(script)


def schedule(rng):
    for day in range(7):
        first = ["send", "report", "ask", "work", "send", "reload"]
        rng.shuffle(first)
        middle = ["empty", "away", "decide", "send", "renew", "late", "back"]
        if rng.randrange(2):
            middle.insert(-1, "deliver")
        middle.insert(rng.randrange(1, 7), "restart" if day == 3 else "reload")
        if day == 4:
            middle.insert(3, "close")
        if "deliver" not in middle:
            middle.append("deliver")
        for op in ["read", *first, *middle, "seen", "night"]:
            yield day, op


def play(seed, steps, store, root, out, counts):
    rng = Random(seed)
    cfg = {"project_root": str(root)}
    pending, delivered, questions, items = [], [], {}, {}
    logs = {name: seat.Log(store, name) for name in ("alpha", "sealed", "guest")}
    active = False
    holder, closed, unread, finished = "claude", False, 0, 0
    with store.db(True) as db:
        db.executemany("INSERT INTO helpers(seat,ident,kind,title,started) VALUES('host',?,'task',?,?)",
                       [(str(i), f"Worker {i}", BASE) for i in range(60)])
    for step,(day,event) in enumerate(schedule(rng),1):
        if step > steps:
            break
        device = rng.randrange(3)
        now = BASE+day*86400+step*60
        if event == "night":
            now += 12*3600
        with patch.object(time, "time", lambda: now):
            if event == "read":
                end = now+2*86400
                used = rng.choice([87.75, 95, 90, 99.75]) if day else 87.75
                usage.observe_claude(store, {"seven_day": (used, end)})
                at = now
            elif event in ("empty","renew","late"):
                if event == "empty":
                    used, at = 100, now
                elif event == "renew":
                    used, at, end = rng.randint(1,5), now, end+43200
                pair = (100,end-43200) if event == "late" else (used,end)
                usage.observe_claude(store, {"seven_day": pair})
            elif event == "send":
                target = rng.choice(list(logs))
                log = logs[target]
                key = f"{seed}-{step}"
                text = f"{target} note {key} from device {device}"
                number = log.add("owner",text,ref="send/"+key,said="Original "+key,new_only=True)
                assert log.repeated(key,text,said="Original "+key)["turn"] == "m"+str(number)
                pending.append((target,number,text))
                counts["send/"+target] += 1
            elif event == "ask":
                target = rng.choice(list(logs))
                until = time.strftime("%Y-%m-%d %H:%M",time.localtime(now+120))
                question = f"Which colour for day {day}?"
                ident = asks.add(store,cfg,"test",target,question,["Blue","Red"],until=until)["id"]
                questions[ident] = target
            elif event == "decide":
                body = {"answers":[{"id":ident,"choice":1,"words":""}]}
                assert asks.decide(store,cfg,"owner",body)["saved"] == [ident]
                assert not asks.decide(store,cfg,"owner",body)["saved"]
                asks.release(store)
                assert not store.conn.execute("SELECT message FROM asks WHERE id=?",(ident,)).fetchone()[0]
                questions.pop(ident)
            elif event == "work":
                active = True
                task = todos.add(store,"test",[f"Sheet {day}"],who=f"Worker {day}")[0]["id"]
                todos.change(store,"test","start",[task])
            elif event == "report":
                space = "finish" if not closed else "beta"
                rid = reports.add(store,cfg,"test",space,f"Sheet {day}","Ready",["art/view.png"])["id"]
                items[rid] = space
                unread += 1
            elif event == "seen":
                reports.seen(store,rid)
                unread -= 1
                todos.change(store,"test","done",[task])
                active = False
                finished += 1
                with store.db(True) as db:
                    db.execute("UPDATE helpers SET ended=? WHERE ident=?",(now,str(day)))
            elif event in ("away","back"):
                holder = "codex" if event == "away" else "claude"
                with store.db(True) as db:
                    shifts.begin(db,"alpha",holder,"owner","test")
            elif event == "close":
                targets.BUILT_IN.pop("finish")
                closed = True
            elif event == "restart":
                # Start the current Store on a fixture from before the origin index.
                with sqlite3.connect(store.path) as disk:
                    store.conn.backup(disk)
                disk.close()
                with Store(store.path).db() as disk:
                    assert disk.execute("SELECT 1 FROM sqlite_master WHERE name='origin_unlinked'").fetchone()
                    image = disk.serialize()
                store.conn.close()
                store.restart(image)
                logs = {name: seat.Log(store,name) for name in logs}
            elif event == "deliver":
                asks.release(store,time.time())
                asks.release(store,time.time())
                row = store.conn.execute("SELECT seat,message FROM asks WHERE id=?",(ident,)).fetchone()
                pending.append((*row,question))
                for name,number,words in pending:
                    item = logs[name].claim()
                    assert item["id"] == number and words in item["text"] and not item["again"]
                    ai = {"alpha":holder,"sealed":"claude","guest":"gemini"}[name]
                    counts["received/"+ai] += 1
                    reply = logs[name].add("agent",f"Reply {number}",answers=number)
                    if ai == "codex":
                        with store.db(True) as db:
                            db.execute("UPDATE seat_messages SET author='codex' WHERE id=?", (reply,))
                    delivered.append((name,number))
                pending.clear()
                assert all(log.claim() is None for log in logs.values())

            db = store.conn
            assert shifts.current(db,"alpha")["holder"] == holder
            assert not shifts.offered("sealed") and english.alone("sealed")
            assert set(targets.workspaces()) == set(SPACES)-({"finish"} if closed else set())
            assert helpers.rows(store,"host",now)[1] == 60-finished
            work = todos.listing(store)
            assert work["closed"] == finished and len(work["agents"]) == 60-finished
            assert len(work["tasks"]) == int(active)
            page_data = asks.overview(store,cfg)
            opened = page_data["asked"]
            assert {r["id"]:r["seat"] for r in opened} == questions
            assert asks.waiting(store,cfg) == len(questions)
            report = reports.listing(store)
            assert {r["id"]:r["space"] for r in report["items"]} == items
            assert sum(r["fresh"] for r in report["items"]) == unread
            for r in report["items"]:
                assert len(r["pictures"]) == 1
                assert reports.image(store,"report_pictures",r["id"],0,False)[1] == PNG
            chats = {k:v.page(size=100)["turns"] for k,v in logs.items()}
            for k,turns in chats.items():
                msgs = [t["messages"][0] for t in turns]
                assert [int(m["id"]) for m in msgs if m.get("step") == "seen"] == [n for name,n in delivered if name == k]
                assert [m["text"] for m in msgs if m["role"] == "agent"] == [f"Reply {n}" for name,n in delivered if name == k]
                assert [(int(m["id"]),m["text"]) for m in msgs if m.get("step") == "stored"] == [(n,t) for name,n,t in pending if name == k]
            q = usage.quota(store)["claude"]
            w = usage.report(store,now,short=True)["limits"]["claude"]["windows"][0]
            assert (w["used"],q["at"],q["reset"],q["old"]) == (used,at,end,now-at>=1800)
            assert shifts.quota(store,"claude",now)["left"] == q["left"]
            assert ("claude" in usage.spent(store)) == (used == 100)
            counts[event] += 1
            counts["steps"] += 1
            counts["restart in shift"] += int(event=="restart" and holder=="codex")
            counts["reload with unread"] += int(event=="reload" and unread>0)
            counts["late questions"] += sum(r["until"]<now for r in opened)
            counts["queue with stand-in"] += bool(pending and holder=="codex")
            counts["queue on restart"] += bool(pending and event=="restart")
            out.write(json.dumps(dict(seed=seed,step=step,event=event,now=now,q=q,w=w,chats=chats,
                                      dates=[r["at"] for r in report["items"]],counts=report["unread"],unread=unread,
                                      open=opened,late=[r["until"]<now for r in opened],
                                      reload=device if event=="reload" else None))+"\n")


def run(seed, steps, weeks):
    counts = Counter()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        page(root)
        original = Store(root/"fixture.db")
        with original.db() as db:
            db.execute("DROP INDEX origin_unlinked")
            image = db.serialize()
        store = Memory.__new__(Memory)
        store.path = original.path
        chats = {s:targets.Target(s,"controller",s,s,root/s) for s in SPACES}
        chats["guest"] = targets.Target("guest","agent","guest","guest",root/"beta","beta",ai="gemini")
        for s in SPACES:
            (root/s/"art").mkdir(parents=True)
            (root/s/"art/view.png").write_bytes(PNG)
        with (patch.dict(targets.SETTINGS,claude_only=["sealed"]),patch.object(shifts,"KEPT",{"sealed"}),
              patch.dict(usage.PAID,hide=[]),patch.object(usage,"balance",lambda **kw:None),
              patch.object(asks,"pending",lambda *args:[]),patch.object(bridge,"there",lambda *args:True),
              patch("hub.thumbnails.encode",lambda data:None),
              subprocess.Popen(["node","page.js"],cwd=root,stdin=subprocess.PIPE,text=True) as proc):
            for n in range(seed,seed+weeks):
                store.restart(image)
                try:
                    with patch.dict(targets.BUILT_IN,chats,clear=True):
                        play(n,steps,store,root,proc.stdin,counts)
                finally:
                    store.conn.close()
            proc.stdin.close()
            assert proc.wait(timeout=20) == 0
    return counts


@unittest.skipUnless(shutil.which("node"),"needs node")
class Week(unittest.TestCase):
    def test_grok_preview_matches_saved_bar(self):
        values = [0, 0.01, 1, 14.46, 39.49, 99.95, 100]
        saved = [usage.remaining(usage.percentage(100-v)) for v in values]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page(root)
            script = 'import assert from "node:assert/strict";globalThis.document={documentElement:{lang:"en"}};const {tr,roundPercent}=await import("./lang.js");\n'
            script += part("usage.js", "const quotaLeft=", "function readings(")
            script += part("usage.js", "function grokForm(", "\n}")+"\n}\n"
            script += """
const left={validity:{valid:true}},output={};
const form={elements:{left},querySelector:()=>output};
document.createElement=()=>({querySelector:()=>form,showModal(){}});
document.body={append(){}};
grokForm();
const preview=values.map(value=>{
  left.value=String(value);
  left.oninput();
  return output.textContent.match(/[0-9.]+%/)[0];
});
assert.deepEqual(preview,saved.map(n=>roundPercent(n)+"%"));
"""
            script = f"const values={values},saved={saved};\n"+script
            subprocess.run(["node", "--input-type=module"], input=script, cwd=root, text=True, check=True)

    def test_week(self):
        self.assertEqual(run(1,200,1)["night"],7)


if __name__ == "__main__":
    print(run(*map(int,sys.argv[1:])))
