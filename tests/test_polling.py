"""Regression tests for lazy chat watches, idle heartbeats, hidden timers, overview and short dashboard polling."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from controller import gateway, hook, seat
from hub import alignment, asks, crew, dashboard, machine, helpers, overview, plugins, prompting, reports, server, targets, todos, usage
from hub.config import load_config
from hub.store import Problem, Store
from page_words import page_words

STATIC = Path(server.__file__).parent/"static"
NODE = shutil.which("node")
NOW = 1797923000


class MemorySocket:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def settimeout(self, value):
        pass

    def makefile(self, mode, size):
        return self.request

    def sendall(self, value):
        self.response.extend(value)


class TracedStore(Store):
    def __init__(self, path):
        self.sql = []
        super().__init__(path)

    @contextmanager
    def db(self, write=False):
        with super().db(write) as conn:
            conn.set_trace_callback(self.sql.append)
            yield conn


def run_node(files, entry):
    """Run an ES module test in an isolated temporary directory."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"package.json").write_text('{"type":"module"}')
        for name, content in files.items():
            path = root/name
            if isinstance(content, Path):
                shutil.copy(content, path)
            else:
                path.write_text(content)
        # The day-change test supplies its own date formats.
        if "lang.js" in files and not ("timeline.js" in files and "pieces.js" not in files):
            page_words(root)
        (root/"run.mjs").write_text(entry)
        done = subprocess.run([NODE, "run.mjs"], cwd=root, capture_output=True, text=True, timeout=30)
        if done.returncode != 0:
            raise AssertionError(done.stderr or done.stdout)
        return json.loads(done.stdout.splitlines()[-1])


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = TracedStore(self.root/"data/test.sqlite")
        self.log = seat.Log(self.store, "host")

    def test_stopped_owner_message_is_settled_in_history_and_watch(self):
        key = self.log.add("owner", "Wait here")
        self.assertTrue(self.log.cancel(key))
        self.assertEqual(self.log.reached()[key], {"step": "stopped"})
        self.assertEqual(self.log.page()["turns"][0]["messages"][0]["step"], "stopped")

    def test_gateway_validates_and_forwards_since_alongside_mode(self):
        seen = []

        def fake(payload):
            seen.append(payload)
            if not payload:
                yield {"thread": "t1", "state": "idle"}
            else:
                yield {"state": "idle", "background": payload.get("mode") == "background"}

        gate = gateway.Gateway(fake)
        ticket = gate.status("owner")["ticket"]
        list(gate.stream("owner", "watch", {"ticket": ticket, "mode": "background"}))
        self.assertEqual(seen[-1], {"action": "watch", "thread": "t1", "mode": "background"})
        list(gate.stream("owner", "watch", {"ticket": ticket, "mode": "visible", "since": "42"}))
        self.assertEqual(seen[-1], {"action": "watch", "thread": "t1", "mode": "visible", "since": 42})
        for bad in ({"since": "0"}, {"since": "-1"}, {"since": "abc"}, {"since": 42}, {"since": "1"*19}, {"mode": "visible", "since": "1", "extra": "x"}):
            with self.subTest(bad), self.assertRaises(Problem):
                next(gate.stream("owner", "watch", {"ticket": ticket, **bad}))

    def test_background_watch_skips_page_and_suppresses_turns(self):
        for n in range(5):
            mid = self.log.add("owner", f"msg {n}")
            self.log.arrived(mid)
            self.log.add("agent", f"reply {n}", final=True)
        clock = [0.0]
        ticks = [0]

        def sleep(_):
            ticks[0] += 1
            clock[0] += 1.0
            if ticks[0] == 1:
                self.log.add("agent", "while background", final=True)
            else:
                clock[0] = 700.0

        with (patch.object(self.log, "holds", return_value=True),
              patch.object(self.log, "page", wraps=self.log.page) as page,
              patch.object(self.log, "view", wraps=self.log.view) as view,
              patch.object(seat.time, "monotonic", side_effect=lambda: clock[0]),
              patch.object(seat.time, "sleep", side_effect=sleep)):
            events = list(seat.serve(self.log, "seat-1", {"action": "watch", "mode": "background"}, {}))
        self.assertTrue(events[0].get("background"))
        self.assertNotIn("turns", events[0])
        self.assertFalse(any("turn" in ev for ev in events))
        page.assert_not_called()
        view.assert_not_called()

    def test_reconnect_with_since_streams_only_delta_and_falls_back_at_100(self):
        m1 = self.log.add("owner", "first")
        self.log.arrived(m1)
        self.log.add("agent", "old note", final=False)
        m3 = self.log.add("agent", "done 1", final=True)
        m4 = self.log.add("owner", "second")
        self.log.arrived(m4)
        m5 = self.log.add("agent", "done 2", final=True)

        def watch(since):
            with (patch.object(self.log, "holds", return_value=True),
                  patch.object(self.log, "page", wraps=self.log.page) as page,
                  patch.object(self.log, "view", wraps=self.log.view) as view):
                events = list(seat.follow(self.log, "seat-1", poll=0, lifetime=0, mode="visible", since=since))
                return events, page.call_count, view.call_count

        # Idle reconnect: zero pages and zero views.
        events, pages, views = watch(m5)
        self.assertEqual((pages, views, len(events)), (0, 0, 1))
        self.assertNotIn("turns", events[0])

        # Still-mutable owner delivery and trailing note are emitted without re-sending settled rows.
        m6 = self.log.add("owner", "waiting")
        m7 = self.log.add("agent", "working", final=False)
        events, pages, _ = watch(m7)
        self.assertEqual(pages, 0)
        self.assertEqual([ev["turn"] for ev in events[1:]], [f"m{m6}", f"m{m7}"])

        # Settling m6 and finishing m8: cursor before unsettled rows catches both updates and new messages.
        self.log.arrived(m6)
        m8 = self.log.add("agent", "done 3", final=True)
        events, pages, _ = watch(m5)
        self.assertEqual(pages, 0)
        self.assertEqual([(ev["turn"], ev["message"].get("step"), ev["message"].get("final")) for ev in events[1:]],
                         [(f"m{m6}", "seen", None), (f"m{m7}", None, False), (f"m{m8}", None, True)])

        # 100+ missed rows fall back to log.page().
        for i in range(100):
            self.log.add("agent", f"bulk {i}", final=True)
        events, pages, _ = watch(m8)
        self.assertEqual(pages, 1)
        self.assertIn("turns", events[0])

    @unittest.skipUnless(NODE, "needs node")
    def test_chat_js_uses_background_mode_tracks_since_and_clears_on_reset(self):
        stubs = {
            "chat.js": STATIC/"chat.js",
            "lang.js": 'export const english=true, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const api=async()=>({});",
            "rules.js": 'export const agentFor=()=>"Claude", linkFor=()=>undefined, observeSession=()=>{}, paintSessions=()=>{}, standingIn=()=>false;',
            "timeline.js": "export const stats={pages:0,live:0,clears:0}; export function timeline(){return {page(){stats.pages++;},live(){stats.live++;},working(b){stats.busy=b;},began(){},accepted(){},clear(){stats.clears++;},scroll(){},nearEnd:()=>true,rename(){}};}",
            "dictation.js": "export const dictation=()=>({current:()=>false,listening:()=>false,start(){},stop(){}});",
            "prompts.js": 'export const tongue=()=>({turned(){},wanted(){},words:()=>"",said:()=>"",ready:async()=>{},kept:{pairs:[]}}), unturned=x=>x;',
            "media.js": 'export const attachment=()=>{}, preview=()=>{}, picker=()=>({update(){},has:()=>false,undecided:()=>false,loading:()=>false,pending:()=>false,settled:async()=>false,whole:()=>true,values:()=>[],files:()=>[],references:()=>[],list:()=>[],look:()=>"",accepted(){},forget(){}});',
            "thumbs.js": "export const showPictures=()=>{}, thumbs=()=>({known(){}});",
            "uploads.js": "export const sender=()=>({});",
            "attention.js": "export const decisions=()=>({update(){},reset(){}});",
            "targets.js": 'export const targets=[{id:"weather",name:"Weather",kind:"controller",about:"",ai:""}];',
            "floating.js": "export const onlyNames=()=>false;",
            "drafts.js": "export const chatDraft=()=>({save(){},sent(){}});",
            "stop.js": "export const stopButton=()=>()=>{};",
            "shift.js": 'export const dutyLine=()=>Object.assign(()=>{},{offered:()=>false}), writer=()=>"Claude";',
            "lane.js": """
              export const watches=[];
              export let nextWatch=()=>[];
              export function setWatch(fn){nextWatch=fn;}
              export async function stream(route,options){
                const body=JSON.parse(options.body);
                watches.push(body);
                const lines=nextWatch(body);
                return new Response(new ReadableStream({
                  start(c){
                    for(const line of lines)c.enqueue(new TextEncoder().encode(JSON.stringify(line)+"\\n"));
                    options.signal?.addEventListener("abort",()=>{try{c.error(new DOMException("aborted","AbortError"));}catch{}});
                  }
                }),{status:200,headers:{"Content-Type":"application/x-ndjson"}});
              }
            """,
        }
        entry = """
          globalThis.CustomEvent||=class extends Event{constructor(t,o){super(t);this.detail=o?.detail;}};
          globalThis.Option=class{constructor(t,v){this.text=t;this.value=v;}};
          globalThis.ResizeObserver=class{observe(){}};
          globalThis.requestAnimationFrame=fn=>fn();
          const docListeners={}, winListeners={};
          function makeEl(){
            const sub={};
            const el={className:"",dataset:{},style:{},value:"",textContent:"",hidden:false,disabled:false,readOnly:false,maxLength:16000,isConnected:false,children:[],options:[],
              setAttribute(){},remove(){},replaceChildren(...xs){this.children=xs;this.options=xs;},addEventListener(){},dispatchEvent(){},
              querySelector:s=>sub[s]||=makeEl(),querySelectorAll:()=>[]};
            return el;
          }
          const panel=makeEl(), docEls={};
          globalThis.document={documentElement:{lang:"en"},hidden:false,createElement:()=>panel,querySelector:s=>docEls[s]||=makeEl(),
            addEventListener:(t,fn)=>(docListeners[t]||=[]).push(fn),dispatchEvent(){}};
          globalThis.window={addEventListener:(t,fn)=>(winListeners[t]||=[]).push(fn)};
          globalThis.location={hash:""};
          let boot="boot1", historyCalls=0;
          globalThis.fetch=async(url,o)=>{
            if(url==="/controller/status")return new Response(JSON.stringify({
              state:"idle",ticket:"tk1",binding:"b1",boot,canSteer:true,media:true,lazy:true,standing:true,
              model:"claude-opus-5-6",effort:"xhigh",models:{"claude-opus-5-6":{label:"Opus",levels:["xhigh"]}},duty:{holder:"claude"}
            }),{status:200,headers:{"Content-Type":"application/json"}});
            if(url==="/controller/history"){
              historyCalls++;
              return new Response(JSON.stringify({turns:[
                {id:"m10",messages:[{id:"10",role:"owner",text:"hi",at:1000,step:"seen"}]},
                {id:"m11",messages:[{id:"11",role:"agent",text:"yo",at:2000,final:true}]}
              ],cursor:null})+"\\n",{status:200,headers:{"Content-Type":"application/x-ndjson"}});
            }
            throw new Error("unexpected "+url);
          };
          const {watches,setWatch}=await import("./lane.js");
          const {stats}=await import("./timeline.js");
          const wait=async(ok)=>{for(let i=0;i<200&&!ok();i++)await new Promise(r=>setImmediate(r));if(!ok())throw new Error("timed out");};
          setWatch(body=>{
            if(body.mode==="background")return [{background:true,state:"idle",standing:true,model:"claude-opus-5-6",effort:"xhigh",waitingForOwner:false}];
            if(watches.length===2)return [{state:"idle",syncedAt:3000},
              {turn:"m12",message:{id:"12",role:"owner",text:"next",at:3000,step:"sent"}},
              {turn:"m13",message:{id:"13",role:"agent",text:"working",at:3100,final:false}}];
            if(watches.length===3)return [{state:"idle",syncedAt:4000},
              {turn:"m12",message:{id:"12",role:"owner",text:"next",at:3000,step:"seen"}},
              {turn:"m13",message:{id:"13",role:"agent",text:"done",at:3100,final:true}}];
            return [{state:"active",syncedAt:5000}];
          });
          const {startChats,chat}=await import("./chat.js");
          startChats();
          await wait(()=>watches.length===1);
          const beforeHistory=historyCalls;
          panel.isConnected=true;
          chat("weather");
          await wait(()=>watches.length===2&&stats.live===2);
          const hideShow=()=>{
            document.hidden=true;for(const fn of docListeners.visibilitychange||[])fn();
            document.hidden=false;for(const fn of docListeners.visibilitychange||[])fn();
          };
          hideShow();
          await wait(()=>watches.length===3&&stats.live===4);
          hideShow();
          await wait(()=>watches.length===4);
          boot="boot2";
          hideShow();
          await wait(()=>watches.length===5&&stats.busy);
          for(const fn of winListeners.offline)fn();
          console.log(JSON.stringify({busyOffline:stats.busy,beforeHistory,historyCalls,clears:stats.clears,watches:watches.map(({mode,since})=>({mode,since:since??null}))}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertFalse(out["busyOffline"])
        self.assertEqual(out["beforeHistory"], 0)
        self.assertEqual(out["historyCalls"], 1)
        self.assertEqual(out["clears"], 1)
        self.assertEqual(out["watches"], [
            {"mode": "background", "since": None},
            {"mode": "visible", "since": "11"},
            {"mode": "visible", "since": "11"},
            {"mode": "visible", "since": "13"},
            {"mode": "visible", "since": None},
        ])

    def test_reconnect_with_since_emits_began_steered_owner_update(self):
        t0, t1, t2, t3, t4 = NOW, NOW+1, NOW+10, NOW+20, NOW+30
        self.store.cache_put("context/live/host", t0, {"busy": True, "turned": t0, "size": 200000, "used": 1000, "at": t0})
        with patch.object(seat.time, "time", return_value=t1):
            m10 = self.log.add("owner", "do step 2")
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET handed=?,steered=1 WHERE id=?", (t1, m10))
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "answer 1", "prompt_id": "p1"}, now=t2)
            m11 = db.execute("SELECT max(id) FROM seat_messages WHERE seat='host'").fetchone()[0]

        def watch(since):
            with (patch.object(self.log, "holds", return_value=True),
                  patch.object(self.log, "page", wraps=self.log.page) as page):
                return list(seat.follow(self.log, "seat-1", poll=0, lifetime=0, mode="visible", since=since)), page.call_count

        # Before turn 2 begins, idle reconnect does not re-emit settled m10.
        events, pages = watch(m11)
        self.assertEqual((pages, len(events)), (0, 1))

        # Turn 2 begins with queued m10 while disconnected: hook.began() clears steered and moves delivered to t3.
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "[WEB PAGE] do step 2"}, now=t3)
        events, pages = watch(m11)
        self.assertEqual(pages, 0)
        self.assertEqual([ev["turn"] for ev in events[1:]], [f"m{m10}"])
        self.assertEqual(events[1]["message"]["step"], "seen")
        self.assertEqual(events[1]["message"]["since"], int(t3*1000))
        self.assertNotIn("during", events[1]["message"])

        # Even if turn 2 already answered (m12) before reconnect with since=m11, both updated m10 and fresh m12 are sent.
        with self.store.db(True) as db:
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "answer 2", "prompt_id": "p2"}, now=t4)
            m12 = db.execute("SELECT max(id) FROM seat_messages WHERE seat='host'").fetchone()[0]
        events, pages = watch(m11)
        self.assertEqual(pages, 0)
        self.assertEqual([ev["turn"] for ev in events[1:]], [f"m{m10}", f"m{m12}"])
        self.assertEqual(events[1]["message"]["since"], int(t3*1000))
        self.assertNotIn("during", events[1]["message"])
        self.assertTrue(events[2]["message"]["final"])

        # Once caught up to m12, idle reconnect sends zero turns again.
        events, pages = watch(m12)
        self.assertEqual((pages, len(events)), (0, 1))

    def test_reconnect_with_since_emits_began_steered_owner_older_than_80_rows(self):
        t0, t1, t2, t3 = NOW, NOW+1, NOW+10, NOW+20

        def watch(log, since):
            with (patch.object(log, "holds", return_value=True),
                  patch.object(log, "page", wraps=log.page) as page):
                return list(seat.follow(log, "seat-1", poll=0, lifetime=0, mode="visible", since=since)), page.call_count

        # Case 1: Turn 1 has 50 progress notes + final m61, then Turn 2 begins with m10 and writes 30 notes (m10 > 80 rows behind max(id)).
        self.store.cache_put("context/live/host", t0, {"busy": True, "turned": t0, "size": 200000, "used": 1000, "at": t0})
        with patch.object(seat.time, "time", return_value=t1):
            m10 = self.log.add("owner", "steered work")
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET handed=?,steered=1 WHERE id=?", (t1, m10))
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,0)",
                           [(f"note {i}", t1+1) for i in range(50)])
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "answer 1", "prompt_id": "p1"}, now=t2)
            m61 = db.execute("SELECT max(id) FROM seat_messages WHERE seat='host'").fetchone()[0]
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "[WEB PAGE] steered work"}, now=t3)
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,0)",
                           [(f"turn2 {i}", t3+1) for i in range(30)])
        events, pages = watch(self.log, m61)
        self.assertEqual((pages, len(events)), (0, 32))
        self.assertEqual(events[1]["turn"], f"m{m10}")
        self.assertEqual((events[1]["message"]["step"], events[1]["message"]["since"]), ("seen", int(t3*1000)))
        self.assertNotIn("during", events[1]["message"])

        # Case 2: 0-note Turn 1 followed by 85 Turn 2 rows (len(fresh) < 100, zero rows <= since in reached() LIMIT 80).
        store2 = TracedStore(self.root/"data/case2.sqlite")
        alpha = seat.Log(store2, "host")
        store2.cache_put("context/live/host", t0, {"busy": True, "turned": t0, "size": 200000, "used": 1000, "at": t0})
        with patch.object(seat.time, "time", return_value=t1):
            a1 = alpha.add("owner", "queued work")
        with store2.db(True) as db:
            db.execute("UPDATE seat_messages SET handed=?,steered=1 WHERE id=?", (t1, a1))
            hook.handle(db, "host", {"hook_event_name": "Stop", "last_assistant_message": "a-ans 1", "prompt_id": "a1"}, now=t2)
            a2 = db.execute("SELECT max(id) FROM seat_messages WHERE seat='host'").fetchone()[0]
            hook.handle(db, "host", {"hook_event_name": "UserPromptSubmit", "prompt": "[WEB PAGE] queued work"}, now=t3)
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,0)",
                           [(f"a-note {i}", t3+1) for i in range(85)])
        events, pages = watch(alpha, a2)
        self.assertEqual((pages, len(events)), (0, 87))
        self.assertEqual(events[1]["turn"], f"m{a1}")
        self.assertEqual((events[1]["message"]["step"], events[1]["message"]["since"]), ("seen", int(t3*1000)))
        self.assertNotIn("during", events[1]["message"])

        # Case 3: Interleaved rows in other seats (>400 global id gap) stay on delta; >400 rows in THIS seat falls back to page().
        store3 = TracedStore(self.root/"data/case3.sqlite")
        beta = seat.Log(store3, "host")
        with store3.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered) VALUES('host','owner','first',?,1,?)", (t0, t0))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','done 0',?,1)", (t0+1,))
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('other','agent',?,?,1)",
                           [(f"other {i}", t0+2) for i in range(500)])
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered) VALUES('host','owner','second',?,1,?)", (t1, t1))
            b_end = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','done 1',?,1)", (t2,)).lastrowid
        events, pages = watch(beta, b_end)
        self.assertEqual((pages, len(events)), (0, 1))
        with store3.db(True) as db:
            db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,0)",
                           [(f"huge {i}", t3) for i in range(405)])
            b_big = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','done big',?,1)", (t3+1,)).lastrowid
        events, pages = watch(beta, b_big)
        self.assertEqual(pages, 1)
        self.assertIn("turns", events[0])

    @unittest.skipUnless(NODE, "needs node")
    def test_chat_js_aborts_stale_load_latest_on_reconnect(self):
        stubs = {
            "chat.js": STATIC/"chat.js",
            "lang.js": 'export const english=true, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const api=async()=>({});",
            "rules.js": 'export const agentFor=()=>"Claude", linkFor=()=>undefined, observeSession=()=>{}, paintSessions=()=>{}, standingIn=()=>false;',
            "timeline.js": "export const stats={pages:0,live:0,clears:0}; export function timeline(){return {page(){stats.pages++;},live(){stats.live++;},working(){},began(){},accepted(){},clear(){stats.clears++;},scroll(){},nearEnd:()=>true,rename(){}};}",
            "dictation.js": "export const dictation=()=>({current:()=>false,listening:()=>false,start(){},stop(){}});",
            "prompts.js": 'export const tongue=()=>({turned(){},wanted(){},words:()=>"",said:()=>"",ready:async()=>{},kept:{pairs:[]}}), unturned=x=>x;',
            "media.js": 'export const attachment=()=>{}, preview=()=>{}, picker=()=>({update(){},has:()=>false,undecided:()=>false,loading:()=>false,pending:()=>false,settled:async()=>false,whole:()=>true,values:()=>[],files:()=>[],references:()=>[],list:()=>[],look:()=>"",accepted(){},forget(){}});',
            "thumbs.js": "export const showPictures=()=>{}, thumbs=()=>({known(){}});",
            "uploads.js": "export const sender=()=>({});",
            "attention.js": "export const decisions=()=>({update(){},reset(){}});",
            "targets.js": 'export const targets=[{id:"weather",name:"Weather",kind:"controller",about:"",ai:""},{id:"alpha",name:"Alpha",kind:"controller",about:"",ai:""}];',
            "floating.js": "export const onlyNames=()=>false;",
            "drafts.js": "export const chatDraft=()=>({save(){},sent(){}});",
            "stop.js": "export const stopButton=()=>()=>{};",
            "shift.js": 'export const dutyLine=()=>Object.assign(()=>{},{offered:()=>false}), writer=()=>"Claude";',
            "lane.js": """
              export const watches=[], controllers={};
              export let nextWatch=()=>[];
              export function setWatch(fn){nextWatch=fn;}
              export async function stream(route,options){
                const body=JSON.parse(options.body);
                watches.push(body);
                const lines=nextWatch(body);
                return new Response(new ReadableStream({
                  start(c){
                    controllers[body.target]=c;
                    for(const line of lines)c.enqueue(new TextEncoder().encode(JSON.stringify(line)+"\\n"));
                    options.signal?.addEventListener("abort",()=>{try{c.error(new DOMException("aborted","AbortError"));}catch{}});
                  }
                }),{status:200,headers:{"Content-Type":"application/x-ndjson"}});
              }
            """,
        }
        entry = """
          globalThis.CustomEvent||=class extends Event{constructor(t,o){super(t);this.detail=o?.detail;}};
          globalThis.Option=class{constructor(t,v){this.text=t;this.value=v;}};
          globalThis.ResizeObserver=class{observe(){}};
          globalThis.requestAnimationFrame=fn=>fn();
          const timers=new Map(), docListeners={}, winListeners={};
          let tid=0;
          globalThis.setTimeout=(fn,ms)=>{const id=++tid;timers.set(id,{fn,ms});return id;};
          globalThis.clearTimeout=id=>{timers.delete(id);};
          function makeEl(){
            const sub={};
            return {className:"",dataset:{},style:{},value:"",textContent:"",hidden:false,disabled:false,readOnly:false,maxLength:16000,isConnected:false,children:[],options:[],
              setAttribute(){},remove(){},replaceChildren(...xs){this.children=xs;this.options=xs;},addEventListener(){},dispatchEvent(){},
              querySelector:s=>sub[s]||=makeEl(),querySelectorAll:()=>[]};
          }
          const panels=[], docEls={};
          globalThis.document={documentElement:{lang:"en"},hidden:false,createElement:()=>{const p=makeEl();panels.push(p);return p;},querySelector:s=>docEls[s]||=makeEl(),
            addEventListener:(t,fn)=>(docListeners[t]||=[]).push(fn),dispatchEvent(){}};
          globalThis.window={addEventListener:(t,fn)=>(winListeners[t]||=[]).push(fn)};
          globalThis.location={hash:""};
          const history={};
          globalThis.fetch=async(url,o)=>{
            const body=JSON.parse(o.body);
            if(url==="/controller/status")return new Response(JSON.stringify({
              state:"idle",ticket:"tk1",binding:"b1",boot:"boot1",canSteer:true,media:true,lazy:true,standing:true,
              model:"claude-opus-5-6",effort:"xhigh",models:{"claude-opus-5-6":{label:"Opus",levels:["xhigh"]}},duty:{holder:"claude"}
            }),{status:200,headers:{"Content-Type":"application/json"}});
            if(url==="/controller/history"){
              let resolve;
              const p=new Promise(r=>{resolve=r;});
              history[body.target]={signal:o.signal,resolve};
              return p;
            }
            throw new Error("unexpected "+url);
          };
          const {watches,controllers,setWatch}=await import("./lane.js");
          const {stats}=await import("./timeline.js");
          const wait=async(ok)=>{for(let i=0;i<200&&!ok();i++)await new Promise(r=>setImmediate(r));if(!ok())throw new Error("timed out");};
          setWatch(body=>{
            if(body.mode==="background")return [{background:true,state:"idle",standing:true,model:"claude-opus-5-6",effort:"xhigh",waitingForOwner:false}];
            if(body.target==="weather"&&!body.since)return [
              {state:"idle",turns:[{id:"m10",messages:[{id:"10",role:"owner",text:"hi",at:1000,step:"seen"}]}],cursor:null},
              {turn:"m11",message:{id:"11",role:"owner",text:"pending",at:2000,step:"sent"}}
            ];
            return [{state:"idle",syncedAt:3000}];
          });
          const {startChats,chat}=await import("./chat.js");
          startChats();
          await wait(()=>watches.length===2);
          // Open both background chats so both start slow loadLatest().
          panels[0].isConnected=true; chat("weather");
          panels[1].isConnected=true; chat("alpha");
          await wait(()=>history.weather&&history.alpha);
          // 1) Rollover on weather closes watch #1 without disconnect(); visible watch #2 must abort stale loadLatest().
          controllers.weather.close();
          await wait(()=>[...timers.values()].some(t=>t.ms===500));
          for(const [id,t] of [...timers.entries()])if(t.ms===500){timers.delete(id);t.fn();}
          await wait(()=>watches.some(w=>w.target==="weather"&&w.mode==="visible")&&stats.pages===1&&stats.live===1);
          const abortedOnRollover=history.weather.signal?.aborted===true;
          // Even if the slow history response still resolves late with older turns, it must not clobber page or unsettled.
          history.weather.resolve(new Response(JSON.stringify({turns:[
            {id:"m10",messages:[{id:"10",role:"owner",text:"hi",at:1000,step:"sent"}]}
          ],cursor:null})+"\\n",{status:200,headers:{"Content-Type":"application/x-ndjson"}}));
          for(let i=0;i<10;i++)await new Promise(r=>setImmediate(r));
          const pagesAfterStale=stats.pages;
          const retryScheduled=[...timers.values()].some(t=>t.ms===5000);
          // 2) Visibility hide calls disconnect(), which must abort alpha's in-flight loadLatest(); weather reconnect must still send since:"10".
          document.hidden=true; for(const fn of docListeners.visibilitychange||[])fn();
          const abortedOnDisconnect=history.alpha.signal?.aborted===true;
          document.hidden=false; for(const fn of docListeners.visibilitychange||[])fn();
          await wait(()=>watches.filter(w=>w.target==="weather"&&w.mode==="visible").length===2);
          const weatherWatches=watches.filter(w=>w.target==="weather").map(({mode,since})=>({mode,since:since??null}));
          console.log(JSON.stringify({abortedOnRollover,abortedOnDisconnect,pagesAfterStale,retryScheduled,weatherWatches}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertTrue(out["abortedOnRollover"])
        self.assertTrue(out["abortedOnDisconnect"])
        self.assertEqual(out["pagesAfterStale"], 1)
        self.assertFalse(out["retryScheduled"])
        self.assertEqual(out["weatherWatches"], [
            {"mode": "background", "since": None},
            {"mode": "visible", "since": None},
            {"mode": "visible", "since": "10"},
        ])


@unittest.skipUnless(NODE, "needs node")
class IdleAndTimerJsTests(unittest.TestCase):
    def test_live_lane_cannot_mask_one_silent_chat(self):
        out = run_node({"lane.js": STATIC/"lane.js"}, r"""
          const timers=new Map();
          globalThis.setTimeout=(fn,ms)=>{const id=()=>fn();timers.set(id,ms);return id;};
          globalThis.clearTimeout=fn=>timers.delete(fn);
          let write,opened=0;
          globalThis.fetch=async (path,options)=>{
            if(path==="/controller/lane")return new Response(new ReadableStream({start(c){
              write=s=>c.enqueue(new TextEncoder().encode(s+"\n"));write("{}");
            }}));
            opened++;
            return new Response(null,{status:202});
          };
          const {stream}=await import("./lane.js");
          const watch=()=>stream("/controller/watch",{headers:{}});
          let lost=false;
          watch().catch(()=>lost=true);
          const second=watch();
          while(opened<2)await new Promise(r=>setImmediate(r));
          const waiting=[...timers.keys()];
          write('{"id":2,"status":200}');
          write('{"id":2,"data":"alive"}');
          const reader=(await second).body.getReader();
          const first=await reader.read();
          for(const fn of waiting)if(timers.has(fn)&&timers.get(fn)<=60000)fn();
          await new Promise(r=>setImmediate(r));
          write('{"id":2,"data":"again"}');
          const next=await reader.read();
          console.log(JSON.stringify([lost,new TextDecoder().decode(first.value),new TextDecoder().decode(next.value)]));
          process.exit(0);
        """)
        self.assertEqual(out, [True, "alive", "again"])

    def test_attention_reset_skips_empty_workstatus(self):
        stubs = {
            "attention.js": STATIC/"attention.js",
            "lang.js": 'export const many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const explainTerms=()=>null;",
            "prompts.js": 'export const promptSwitch=()=>[], tongue=()=>({words:()=>"",ready:async()=>{}});',
            "shown.js": "export const chineseView=false, whenShown=(el,text,_a,fn)=>fn(text);",
        }
        entry = """
          let events=0;
          const makeEl=()=>({className:"",textContent:"",hidden:false,open:false,classList:{toggle(){}},append(){},replaceChildren(){},remove(){},close(){},showModal(){},querySelector:()=>null,querySelectorAll:()=>[],setAttribute(){},isConnected:true});
          const els={"#attention":makeEl(),"#decisions":makeEl(),"#requests":makeEl(),"#close-decisions":makeEl()};
          globalThis.document={documentElement:{lang:"en"},createElement:makeEl,querySelector:s=>els[s]||null,dispatchEvent:e=>{if(e.type==="workstatus")events++;}};
          const {decisions}=await import("./attention.js");
          const d=decisions("host","Host",{},()=>true);
          for(let i=0;i<5;i++){d.update({state:"idle"});d.reset();}
          const idleEvents=events;
          d.update({request:{key:"r1",kind:"native",title:"Check"}});
          const afterAdd=events;
          d.update({state:"idle"});
          const afterClear=events;
          d.update({state:"idle"});
          console.log(JSON.stringify({idleEvents,afterAdd,afterClear,afterSecondIdle:events}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out, {"idleEvents": 0, "afterAdd": 1, "afterClear": 2, "afterSecondIdle": 2})

    def test_rules_observe_session_suppresses_unchanged_heartbeats(self):
        stubs = {
            "rules.js": STATIC/"rules.js",
            "lang.js": 'export const formats={clock:{format:()=>""},time:{format:()=>""},day:{format:()=>""}}, many=(n,a,b)=>n===1?a:b, number={format:String}, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": 'export const age=()=>"0 s ago", api=async()=>({}), esc=String, opt=()=>"", when=()=>"", notice=()=>{};',
            "drafts.js": "export const formDraft=()=>({found:false,sent(){}});",
            "targets.js": 'export const providers=[{id:"claude",maker:"claude",name:"Claude"}], targets=[{id:"host",kind:"controller",name:"Host"}];',
            "shown.js": 'export const alsoCalled=()=>"", other=()=>"", toRead=x=>x;',
        }
        entry = """
          let now=1000000, work=0, paints=0;
          Date.now=()=>now;
          globalThis.setInterval=()=>1;
          globalThis.document={documentElement:{lang:"en"},hidden:false,addEventListener(){},dispatchEvent:e=>{if(e.type==="workstatus")work++;},
            querySelectorAll:s=>{if(s==="[data-context]")paints++;return [];}};
          const {observeSession,controllerStatus}=await import("./rules.js");
          const stats={reportedWindow:200000,lastInput:1000,reportedAt:1000};
          observeSession("host",{state:"idle",agent:"Claude",binding:"b1",contextStats:stats});
          const first=[work,paints];
          for(let i=0;i<5;i++){now+=10000;observeSession("host",{state:"idle",agent:"Claude",binding:"b1",syncedAt:now,contextStats:{...stats}});}
          const afterIdle=[work,paints];
          now+=550000;
          const stillFresh=controllerStatus("host").state;
          observeSession("host",{state:"idle",contextStats:{...stats,lastInput:2000}});
          const afterStats=[work,paints];
          observeSession("host",{state:"active",turnStartedAt:now/1000});
          console.log(JSON.stringify({first,afterIdle,stillFresh,afterStats,afterActive:[work,paints]}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out, {"first": [1, 1], "afterIdle": [1, 1], "stillFresh": "idle", "afterStats": [1, 2], "afterActive": [2, 3]})

    def test_timeline_guards_working_and_uses_one_hidden_aware_day_timer(self):
        stubs = {
            "timeline.js": STATIC/"timeline.js",
            "lang.js": 'export const english=true, formats={time:{format:d=>"T"+d.getUTCHours()+":"+d.getUTCMinutes()},second:{format:d=>"S"+d.toISOString()},day:{format:d=>"D"+d.getUTCDate()+" "+d.getUTCHours()+":"+d.getUTCMinutes()}}, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const explainTerms=()=>null;",
            "media.js": "export const richText=(el,text)=>{el.textContent=text;}, words=t=>({firstChild:{appendData(){}},textContent:t});",
            "pieces.js": "export const pstats={arrange:0,working:0}; export function pieces(){return {arrange(){pstats.arrange++;},working(){pstats.working++;},note(){},clear(){}};}",
            "shown.js": 'export const other=()=>"", ownFirst=x=>x, ownRest=()=>["",""], whenShown=(el,t,_a,fn)=>fn(t);',
        }
        entry = """
          let now=new Date(2026,11,25,12,0,0).getTime();
          const RealDate=Date;
          globalThis.Date=class extends RealDate{constructor(...a){a.length?super(...a):super(now);} static now(){return now;}};
          const intervals=[], timeouts=new Map(), listeners=[], winListeners={};
          let tid=0, rectCalls=0;
          globalThis.setInterval=(fn,ms)=>{intervals.push(ms);return ++tid;};
          globalThis.setTimeout=(fn,ms)=>{const id=++tid;timeouts.set(id,{fn,ms});return id;};
          globalThis.clearTimeout=id=>{timeouts.delete(id);};
          const timeEls=[];
          function makeEl(tag){
            let text="";
            const el={tag,className:"",dataset:{},children:[],hidden:false,title:"",dateTime:"",parentNode:null,writes:0,
              get textContent(){return text;}, set textContent(v){text=String(v);if(tag==="time")this.writes++;},
              append(...xs){for(const x of xs){this.children.push(x);if(x&&typeof x==="object")x.parentNode=this;}},
              insertBefore(x,ref){const i=this.children.indexOf(ref);if(i<0)this.children.push(x);else this.children.splice(i,0,x);if(x&&typeof x==="object")x.parentNode=this;},
              replaceChildren(...xs){this.children=[];this.append(...xs);},
              remove(){if(this.parentNode){const i=this.parentNode.children.indexOf(this);if(i>=0)this.parentNode.children.splice(i,1);this.parentNode=null;}},
              insertAdjacentHTML(){}, querySelector:()=>null};
            if(tag==="time")timeEls.push(el);
            return el;
          }
          globalThis.document={documentElement:{lang:"en"},hidden:false,createElement:makeEl,addEventListener:(t,fn)=>{if(t==="visibilitychange")listeners.push(fn);}};
          globalThis.window={addEventListener:(t,fn)=>(winListeners[t]||=[]).push(fn)};
          const {timeline}=await import("./timeline.js");
          const {pstats}=await import("./pieces.js");
          function makeLog(connected){
            const welcome=makeEl("div"), log=makeEl("div");
            Object.assign(log,{isConnected:connected,scrollHeight:200,scrollTop:200,clientHeight:200,
              getBoundingClientRect(){rectCalls++;return {top:0,bottom:200};},
              querySelector:s=>s===".welcome"?welcome:null});
            return log;
          }
          const logs=[], feeds=[];
          for(let i=0;i<12;i++){
            const log=makeLog(i===0);
            logs.push(log);
            feeds.push(timeline(log,makeEl("button"),()=>{},"Claude",null,"c"+i,true));
          }
          const oldAt=new RealDate(2026,11,23,12,0,0).getTime();
          const turns=[
            {id:"m1",messages:[{id:"1",role:"agent",text:"older",at:oldAt,final:true}]},
            {id:"m2",messages:[{id:"2",role:"agent",text:"today",at:now,final:true}]}
          ];
          feeds[0].page({turns,cursor:null});
          feeds[1].page({turns,cursor:null});
          // fill() walks turns in reverse order, so m2 (today) is created before m1 (older).
          const [today0,old0,today1,old1]=timeEls;
          // Guarded working(false) does no layout or arrange work.
          pstats.arrange=0; rectCalls=0;
          for(let i=0;i<5;i++)feeds[0].working(false);
          const idleWorking=[pstats.arrange,rectCalls];
          feeds[0].working(true);
          for(let i=0;i<5;i++)feeds[0].working(true);
          const busyWorking=pstats.arrange;
          feeds[0].working(false);
          const backIdle=pstats.arrange;
          // Hidden cancels the single shared timer; rollover updates only changed stamps on connected logs, and offscreen updates on mount.
          const timersVisible=timeouts.size, timerMs=[...timeouts.values()][0].ms;
          // Firing the capped 60s timer on the same day does zero DOM writes.
          const [[sameId,sameTimer]]=[...timeouts.entries()];
          timeouts.delete(sameId); sameTimer.fn();
          const sameDayWrites=[today0.writes,old0.writes,timeouts.size];
          document.hidden=true; for(const fn of listeners)fn();
          const timersHidden=timeouts.size;
          now=new RealDate(2026,11,26,0,1,0).getTime();
          document.hidden=false; for(const fn of listeners)fn();
          const afterRollover={old0:old0.writes,today0:today0.writes,today0Text:today0.textContent[0],today1:today1.writes};
          logs[1].isConnected=true;
          feeds[1].scroll();
          feeds[1].scroll();
          // Foreground wake across OS sleep (no visibilitychange): capped 60s timer, focus, and online each catch a new day.
          feeds[0].live({turn:"m3",message:{id:"3",role:"agent",text:"day2",at:now,final:true}});
          const day2El=timeEls.at(-1);
          now=new RealDate(2026,11,27,9,0,0).getTime();
          const [[wakeId,wakeTimer]]=[...timeouts.entries()];
          timeouts.delete(wakeId); wakeTimer.fn();
          const afterWakeTimer=[day2El.writes,day2El.textContent[0]];
          feeds[0].live({turn:"m4",message:{id:"4",role:"agent",text:"day3",at:now,final:true}});
          const day3El=timeEls.at(-1);
          now=new RealDate(2026,11,28,9,0,0).getTime();
          for(const fn of winListeners.focus||[])fn();
          const afterFocus=[day3El.writes,day3El.textContent[0]];
          feeds[0].live({turn:"m5",message:{id:"5",role:"agent",text:"day4",at:now,final:true}});
          const day4El=timeEls.at(-1);
          now=new RealDate(2026,11,29,9,0,0).getTime();
          for(const fn of winListeners.online||[])fn();
          const afterOnline=[day4El.writes,day4El.textContent[0]];
          if(timeouts.size!==1)throw new Error("duplicate day timer");
          console.log(JSON.stringify({intervals:intervals.length,idleWorking,busyWorking,backIdle,timersVisible,timerMs,sameDayWrites,timersHidden,
            afterRollover,today1AfterMount:today1.writes,today1Text:today1.textContent[0],old1AfterMount:old1.writes,afterWakeTimer,afterFocus,afterOnline}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["intervals"], 0)
        self.assertEqual(out["idleWorking"], [0, 0])
        self.assertEqual((out["busyWorking"], out["backIdle"]), (1, 2))
        self.assertEqual((out["timersVisible"], out["timerMs"], out["timersHidden"]), (1, 60000, 0))
        self.assertEqual(out["sameDayWrites"], [1, 1, 1])
        self.assertEqual(out["afterRollover"], {"old0": 1, "today0": 2, "today0Text": "D", "today1": 1})
        self.assertEqual((out["today1AfterMount"], out["today1Text"], out["old1AfterMount"]), (2, "D", 1))
        self.assertEqual((out["afterWakeTimer"], out["afterFocus"], out["afterOnline"]), ([2, "D"], [2, "D"], [2, "D"]))

    def test_film_stops_beat_loop_while_hidden(self):
        stubs = {
            "film.js": STATIC/"film.js",
            "phone.js": "export const onFilms=()=>{}, quiet=Promise.resolve(), sparing=()=>false;",
        }
        entry = """
          const timers=new Map(), listeners=[];
          let tid=0;
          globalThis.setTimeout=(fn,ms)=>{const id=++tid;timers.set(id,{fn,ms});return id;};
          globalThis.clearTimeout=id=>{timers.delete(id);};
          globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
          globalThis.devicePixelRatio=1;
          globalThis.fetch=async()=>({ok:true,json:async()=>({fps:12,characters:{hero:{idle:{file:"hero_idle.webp",frames:4,loop:true}}}}),blob:async()=>({})});
          globalThis.createImageBitmap=async()=>({width:1024,height:256,close(){}});
          globalThis.document={hidden:false,addEventListener:(t,fn)=>{if(t==="visibilitychange")listeners.push(fn);}};
          const canvas={width:128,height:128,classList:{toggle(){}},getContext:()=>({clearRect(){},drawImage(){}})};
          const {film}=await import("./film.js");
          const f=film(canvas,{watched:()=>true,shown(){}});
          await f.use("hero");
          const visibleTimers=timers.size;
          document.hidden=true;
          // Even if a pending tick ran before visibilitychange, beat() must not schedule a 500ms loop while hidden.
          const [id,pending]=[...timers.entries()][0]||[];
          timers.delete(id);
          pending?.fn();
          const afterTickHidden=timers.size;
          for(const fn of listeners)fn();
          const afterVisHidden=timers.size;
          document.hidden=false;
          for(const fn of listeners)fn();
          console.log(JSON.stringify({playing:f.playing(),visibleTimers,afterTickHidden,afterVisHidden,resumed:timers.size}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out, {"playing": "idle", "visibleTimers": 1, "afterTickHidden": 0, "afterVisHidden": 0, "resumed": 1})

    def test_overview_js_sends_have_and_guards_flex_grow(self):
        stubs = {
            "overview.js": STATIC/"overview.js",
            "lang.js": 'export const many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": 'export const calls=[]; export async function api(p,m="GET",d=null,h={}){calls.push([p,m,h]); if(globalThis.hold)return hold(); return h["X-Have"]?{at:1020,stamp:h["X-Have"],same:true}:{at:1000,stamp:"a".repeat(64),working:2,agents:2,helpers:{},spaces:[{space:"host",questions:0,counts:{working:2},total:2,working:[],yours:0,calls:[],today:0,finished:[],stuck:0,stops:[],unsure:0,items:[],crew:{rows:[],total:0,idle:0,told:0,ais:{},efforts:{},lead:null}}]};} export const scrollStrip=()=>{}, age=()=>"1 s ago", esc=x=>String(x??""), when=()=>"now";',
            "attention.js": "export const decisionCounts=()=>({});",
            "faces.js": 'export const face=()=>"";',
            "floating.js": 'export const sayThis=()=>"";',
            "reports.js": 'export const reportLinks=()=>"";',
            "rules.js": 'export const controllerStatus=()=>({state:"idle"});',
            "targets.js": 'export const providers=[], targets=[{id:"host",kind:"controller",title:"Host"}];',
            "shown.js": 'export const alsoCalled=()=>"", inChinese=()=>"", toRead=x=>x;',
        }
        entry = """
          Date.now=()=>1005000;
          globalThis.setInterval=()=>1;
          globalThis.localStorage={getItem:()=>null,setItem(){}};
          let flexWrites=0, flexVal="";
          const part={dataset:{n:"2"},style:{get flexGrow(){return flexVal;},set flexGrow(v){flexWrites++;flexVal=String(v);}}};
          const listeners={}, tasksCount={textContent:""}, tasksButton={title:"",setAttribute(){}};
          const hosted={addEventListener(){}};
          const body={parentElement:{scrollTop:0,getBoundingClientRect:()=>({top:0})},children:[],classList:{toggle(){}},
            insertBefore(n){this.children.push(n);},querySelectorAll:s=>s===".ov-bar [data-n]"?[part]:[],contains:()=>false};
          const root={className:"",innerHTML:"",isConnected:true,addEventListener(){},
            querySelector:s=>s===".ov-body"?body:{value:""}};
          globalThis.document={hidden:false,documentElement:{lang:"en",dataset:{hub:"h"}},activeElement:null,
            createElement:tag=>tag==="section"?{className:"",dataset:{},innerHTML:"",remove(){}}:root,
            querySelector:s=>({"#tasksCount":tasksCount,"#tasksButton":tasksButton,"#hosted":hosted}[s]||null),
            addEventListener:(t,fn)=>(listeners[t]||=[]).push(fn),dispatchEvent(){}};
          const {startOverview,tasksPage}=await import("./overview.js");
          const {calls}=await import("./ui.js");
          startOverview(()=>{});
          await new Promise(r=>setImmediate(r));
          tasksPage("",()=>"");
          await new Promise(r=>setImmediate(r));
          const writesAfterFirst=flexWrites;
          for(const fn of listeners.workstatus||[])fn();
          const count=String(tasksCount.textContent),writesAfterRedraw=flexWrites;
          // Each request takes longer than a poll period. Then the next two complete in reverse order.
          const pending=[],poll=listeners.visibilitychange[0],seen=[];
          globalThis.hold=()=>new Promise(r=>pending.push(working=>r({working,agents:working,at:1000,spaces:[],helpers:{}})));
          root.isConnected=false;
          const a=poll(),b=poll();
          pending[0](3);await a;seen.push(tasksCount.textContent);
          const c=poll();
          pending[2](5);await c;seen.push(tasksCount.textContent);
          pending[1](4);await b;seen.push(tasksCount.textContent);
          console.log(JSON.stringify({calls,count,writesAfterFirst,writesAfterRedraw,seen:seen.map(Number)}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["calls"][0], ["overview", "GET", {}])
        self.assertEqual(out["calls"][1], ["overview", "GET", {"X-Have": "a"*64}])
        self.assertEqual(out["count"], "2")
        self.assertEqual(out["seen"], [3,5,5])
        self.assertEqual((out["writesAfterFirst"], out["writesAfterRedraw"]), (1, 1))

    def test_ultra_js_guards_hidden_timer_updates_titles_in_place_and_sends_have(self):
        stubs = {
            "ultra.js": STATIC/"ultra.js",
            "lang.js": 'export const english=true, language="en", large=(n,f)=>String(f(n)), lower=s=>s, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), seatName=()=>{}, starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": """
              export const dashCalls=[];
              export let tickCalls=0;
              export const ahead=0;
              export const age=at=>Math.floor(Date.now()/1000-at)+" s ago", esc=x=>String(x??""), isOld=()=>false,
                when=at=>"W"+at, ago=()=>"", source=()=>"", opt=()=>"", empty=()=>"", patience=()=>undefined, reach=p=>p,
                answer=async p=>(await p).json(), tick=()=>{tickCalls++;};
              export async function api(path,method="GET",data=null,headers={}){
                if(path==="ultra/host/dashboard"){
                  dashCalls.push(headers);
                  if(headers["X-Have"]==="d".repeat(64))return {stamp:"d".repeat(64),same:true};
                  return {at:1797922995,stamp:"d".repeat(64),build:"b1",code:"c1",opening:[],reports:0,asks:0,spaces:{},issues:[],payer:"",
                    hardware:{gpus:[{memory:24576}],monitor:{latest:{at:1797922995,cpu_temp_c:50,gpu_temp_c:45,gpu_mem_mib:4096}}},
                    quota:{claude:{left:80,reset:1798009400,at:1797922990,old:false,until:1797924800},
                           codex:{left:90,reset:1798009400,at:1797922990,old:false,until:1797924800}}};
                }
                return {space:"host",stamp:"s1",rows:[],total:0,prefs:{tools:[],pins:[],hidden:{},last:0}};
              }
            """,
            "rules.js": 'export const agentFor=()=>"Claude", controllerStatus=()=>({state:"idle"}), linkFor=()=>undefined, newSession=()=>"", sessionNote=()=>"", standingIn=()=>false;',
            "targets.js": 'export const providers=[{id:"claude",maker:"claude",name:"Claude",bar:"Claude"},{id:"codex",maker:"codex",name:"Codex",bar:"Codex"}], targets=[{id:"host",kind:"controller",title:"Host",name:"Host controller"}];',
            "media.js": "export const richText=()=>{};",
            "chat.js": 'export const attachmentsBlock=()=>false, chat=()=>null, noteOf=()=>"", panelOf=()=>null, startChats=()=>{};',
            "overview.js": 'export const crewLine=()=>"", helpersBox=()=>"", helping=()=>0, showHelpers=()=>{}, startOverview=()=>{}, tasksPage=()=>null, who=()=>"";',
            "attention.js": "export const decisionCounts=()=>({});",
            "ultra-host.js": "export const hostView=async()=>({});",
            "ultra-viewer.js": "export const dispose=()=>{}, thumbnails=()=>{}, viewer=()=>{};",
            "newproject.js": "export const newProject=()=>{};",
            "shift.js": "export const shiftDialog=async()=>{};",
            "pictures.js": "export const picturesPage=async()=>null;",
            "putaway.js": "export const pushable=()=>{};",
            "prompts.js": "export const gate=()=>({}), promptSwitch=()=>[], tongue=()=>({}), tongueOf=()=>({});",
            "drafts.js": "export const all=()=>[], forget=()=>{}, kept=()=>true, read=()=>null, ready=Promise.resolve(), write=()=>{};",
            "backgrounds.js": "export const background=()=>{}, startBackgrounds=()=>{};",
            "faces.js": 'export const avatar=()=>"", face=()=>"", looksPanel=()=>null, picked=()=>"", seat=()=>{};',
            "brief.js": 'export const briefCard=async()=>({data:{lines:{}},html:()=>""}), briefPage=async()=>null, freshly=()=>"";',
            "health.js": "export const healthPage=async()=>null;",
            "reports.js": 'export const backTo=()=>{}, placeOf=()=>0, reportsPage=async()=>null, tabName=()=>"";',
            "floating.js": 'export const sayThis=()=>"", startFloating=()=>({talk(){},settings(){},fresh:()=>false,head(){},page(){}});',
            "desktop.js": "export const desktopRow=()=>[], startDesktop=()=>{};",
            "devices.js": "export const devicesRow=()=>[];",
            "plugins.js": "export const pluginsPanel=()=>null;",
            "switcher.js": "export let paints=0; export const startSwitcher=()=>({show(){},paint(){paints++;}});",
            "shown.js": 'export const alsoCalled=()=>"", called=()=>"", other=()=>"", renew=()=>{}, toRead=x=>x, whenShown=()=>{};',
            "phone.js": "export const sunSwitch=()=>{};",
        }
        entry = """
          Array.prototype.toSorted||=function(fn){return [...this].sort(fn);};
          if(typeof navigator==="undefined")globalThis.navigator={platform:""};
          let now=1797923000000;
          Date.now=()=>now;
          const intervals=[], docListeners={};
          globalThis.setInterval=(fn,ms)=>{intervals.push({fn,ms});return intervals.length;};
          globalThis.setTimeout=()=>1;
          globalThis.clearTimeout=()=>{};
          globalThis.CSSStyleSheet=class{replaceSync(){}};
          globalThis.ResizeObserver=class{observe(){}};
          globalThis.matchMedia=()=>({matches:true,onchange:null});
          globalThis.localStorage={getItem:()=>null,setItem(){}};
          globalThis.sessionStorage={getItem:()=>null,setItem(){},removeItem(){}};
          globalThis.location={hash:"#none",pathname:"/ultra",reload(){}};
          globalThis.history={pushState(){},replaceState(){}};
          globalThis.addEventListener=()=>{};
          globalThis.window=globalThis;
          let connRewrites=0;
          function makeEl(isConn=false){
            let html="";
            return {dataset:{},style:{setProperty(){},getPropertyValue:()=>""},classList:{toggle(){},add(){},remove(){},contains:()=>false},
              textContent:"",title:"",value:"",hidden:false,open:false,scrollTop:0,childElementCount:0,children:[],
              get innerHTML(){return html;},
              set innerHTML(v){html=String(v);if(isConn){connRewrites++;this.children=Array.from({length:(html.match(/class="signal"/g)||[]).length},()=>({title:""}));}},
              setAttribute(){},getAttribute:()=>null,removeAttribute(){},addEventListener(){},removeEventListener(){},dispatchEvent(){},
              replaceChildren(){},append(){},prepend(){},insertBefore(){},insertAdjacentHTML(){},remove(){},
              focus(){},select(){},click(){},scrollIntoView(){},close(){},showModal(){},
              querySelector:()=>null,querySelectorAll:()=>[],contains:()=>false,matches:()=>false,closest:()=>null,
              getBoundingClientRect:()=>({left:0,right:10,top:0,bottom:10})};
          }
          const conn=makeEl(true), els={"#connections":conn};
          globalThis.document={hidden:false,title:"Hub",adoptedStyleSheets:[],documentElement:{lang:"en",dataset:{hub:"h"}},body:{dataset:{}},
            createElement:()=>makeEl(),
            querySelector:s=>["#modelStates","#hubRoom small","dialog[open]"].includes(s)?null:(els[s]||=makeEl()),
            querySelectorAll:()=>[],
            addEventListener:(t,fn)=>(docListeners[t]||=[]).push(fn),dispatchEvent(){}};
          globalThis.fetch=async(url)=>{
            if(url==="/controller/accounts")return new Response(JSON.stringify({at:now/1000,providers:[{id:"claude",state:"Signed in"},{id:"codex",state:"Signed in"}]}));
            return new Response(JSON.stringify({items:[]}));
          };
          await import("./ultra.js");
          const ui=await import("./ui.js");
          const sw=await import("./switcher.js");
          for(let i=0;i<50&&!(conn.children[0]?.title.includes("Signed in")&&conn.children[0]?.title.includes("80% left"));i++)await new Promise(r=>setImmediate(r));
          await new Promise(r=>setImmediate(r));
          await new Promise(r=>setImmediate(r));
          const t0=ui.tickCalls, r0=connRewrites, p0=sw.paints, title0=conn.children[0].title;
          const every5=intervals.find(x=>x.ms===5000).fn, pulse=intervals.find(x=>x.ms===20000).fn;
          document.hidden=true;
          for(let i=0;i<3;i++)every5();
          const hiddenDelta=[ui.tickCalls-t0,connRewrites-r0,sw.paints-p0];
          now+=15000;
          document.hidden=false;
          for(const fn of docListeners.visibilitychange||[])fn();
          await new Promise(r=>setImmediate(r));
          await new Promise(r=>setImmediate(r));
          const afterVisible={ticks:ui.tickCalls-t0,rewrites:connRewrites-r0,paints:sw.paints-p0,title:conn.children[0].title};
          await pulse();
          console.log(JSON.stringify({title0,hiddenDelta,afterVisible,paintsAfterPulse:sw.paints-p0,rewritesAfterPulse:connRewrites-r0,dashCalls:ui.dashCalls}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertIn("80% left, read 10 s ago", out["title0"])
        self.assertEqual(out["hiddenDelta"], [0, 0, 0])
        self.assertEqual((out["afterVisible"]["ticks"], out["afterVisible"]["rewrites"], out["afterVisible"]["paints"]), (1, 0, 1))
        self.assertIn("80% left, read 25 s ago", out["afterVisible"]["title"])
        self.assertEqual((out["paintsAfterPulse"], out["rewritesAfterPulse"]), (1, 0))
        self.assertEqual(out["dashCalls"][0], {"X-Short": "1"})
        self.assertEqual(out["dashCalls"][-1], {"X-Short": "1", "X-Have": "d"*64})

    def test_pieces_schedules_soon_and_long_marks_with_real_timeline(self):
        stubs = {
            "timeline.js": STATIC/"timeline.js",
            "pieces.js": STATIC/"pieces.js",
            "lang.js": 'export const english=true, formats={time:{format:d=>"T"+d.getUTCHours()},second:{format:d=>"S"+d.toISOString()},day:{format:d=>"D"+d.getUTCDate()}}, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const explainTerms=()=>null;",
            "media.js": "export const richText=(el,text)=>{el.textContent=text;}, words=t=>({firstChild:{appendData(){}},textContent:t});",
            "shown.js": 'export const other=()=>"", ownFirst=x=>x, ownRest=()=>["",""], whenShown=(el,t,_a,fn)=>fn(t);',
        }
        entry = """
          const RealDate=Date;
          const start=new RealDate(2026,11,25,12,0,0).getTime();
          let now=start;
          globalThis.Date=class extends RealDate{constructor(...a){a.length?super(...a):super(now);} static now(){return now;}};
          globalThis.IntersectionObserver=class{observe(){} disconnect(){}};
          const timeouts=new Map(), listeners=[];
          let tid=0;
          globalThis.setTimeout=(fn,ms)=>{const id=++tid;timeouts.set(id,{fn,ms});return id;};
          globalThis.clearTimeout=id=>{timeouts.delete(id);};
          function makeEl(tag){
            return {tag,className:"",dataset:{},children:[],hidden:false,title:"",dateTime:"",parentNode:null,type:"",onclick:null,open:false,
              scrollHeight:200,scrollTop:200,clientHeight:200,isConnected:true,
              classList:{toggle(){},add(){},remove(){}},
              get textContent(){return this.children.map(c=>typeof c==="string"?c:c.textContent).join("");},
              set textContent(v){for(const c of this.children)if(c&&typeof c==="object")c.parentNode=null;this.children=v?[String(v)]:[];},
              get firstChild(){return this.children[0]||null;},
              get firstElementChild(){return this.children[0]||null;},
              get nextSibling(){if(!this.parentNode)return null;const i=this.parentNode.children.indexOf(this);return i>=0?this.parentNode.children[i+1]||null:null;},
              get nextElementSibling(){return this.nextSibling;},
              append(...xs){for(const x of xs){if(x&&typeof x==="object"){x.remove?.();x.parentNode=this;}this.children.push(x);}},
              insertBefore(x,ref){if(x&&typeof x==="object"){x.remove?.();x.parentNode=this;}const i=ref?this.children.indexOf(ref):-1;if(i<0)this.children.push(x);else this.children.splice(i,0,x);},
              replaceChildren(...xs){for(const c of this.children)if(c&&typeof c==="object")c.parentNode=null;this.children=[];this.append(...xs);},
              remove(){if(this.parentNode){const i=this.parentNode.children.indexOf(this);if(i>=0)this.parentNode.children.splice(i,1);this.parentNode=null;}},
              after(...xs){if(!this.parentNode)return;const ref=this.nextSibling;for(const x of xs)this.parentNode.insertBefore(x,ref);},
              contains(o){return o===this||this.children.some(c=>c&&typeof c==="object"&&c.contains?.(o));},
              closest:()=>null,insertAdjacentHTML(){},getBoundingClientRect:()=>({top:0,bottom:200}),
              querySelector(s){
                const cls=s.startsWith(".")?s.slice(1):null;
                for(const c of this.children){
                  if(!c||typeof c!=="object")continue;
                  if(cls&&c.className.split(" ").includes(cls))return c;
                  const found=c.querySelector(s);
                  if(found)return found;
                }
                return null;
              },
              querySelectorAll:()=>[]};
          }
          globalThis.document={documentElement:{lang:"en"},hidden:false,createElement:makeEl,addEventListener:(t,fn)=>{if(t==="visibilitychange")listeners.push(fn);}};
          const {timeline}=await import("./timeline.js");
          const log=makeEl("div"), older=makeEl("button"), welcome=makeEl("div");
          welcome.className="welcome";
          log.append(older,welcome);
          const feed=timeline(log,older,()=>{},"Claude",null,"host",true);
          const shortTimers=()=>[...timeouts.entries()].filter(([,t])=>t.fn.name!=="sweep");
          const said=()=>log.querySelector(".said")?.textContent||"";
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"hello",at:start,step:"stored"}});
          for(let i=0;i<4;i++)feed.working(false);
          const initial={said:said(),timers:shortTimers().map(([,t])=>t.ms)};
          // Hide pauses all timers; advancing past SOON while hidden waits until visible.
          document.hidden=true; for(const fn of listeners)fn();
          const hiddenTimers=timeouts.size;
          now=start+9000;
          const whileHidden=said();
          document.hidden=false; for(const fn of listeners)fn();
          const afterSoon={said:said(),timers:shortTimers().length};
          // Delivered while idle arms one LONG timeout; working(true) cancels it and working(false) re-arms it.
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"hello",at:start,step:"seen",since:now}});
          const afterSeen={said:said(),timers:shortTimers().map(([,t])=>t.ms)};
          feed.working(true);
          const whileBusy=shortTimers().length;
          feed.working(false);
          const backIdle=shortTimers().map(([,t])=>t.ms);
          now=start+60001;
          const [[id,t]]=shortTimers();
          timeouts.delete(id); t.fn();
          const afterLong={said:said(),timers:shortTimers().length};
          feed.live({turn:"m2",message:{id:"2",role:"owner",text:"stop",at:now,step:"stopped"}});
          const stopped={timers:shortTimers().length,text:log.textContent};
          console.log(JSON.stringify({stopped,initial,hiddenTimers,whileHidden,afterSoon,afterSeen,whileBusy,backIdle,afterLong}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["initial"], {"said": "", "timers": [8001]})
        self.assertEqual(out["hiddenTimers"], 0)
        self.assertEqual(out["whileHidden"], "")
        self.assertEqual(out["afterSoon"], {"said": "Not delivered yet, saved", "timers": 0})
        self.assertEqual(out["afterSeen"], {"said": "", "timers": [51001]})
        self.assertEqual(out["whileBusy"], 0)
        self.assertEqual(out["backIdle"], [51001])
        self.assertEqual(out["afterLong"], {"said": "Seen · No answer yet", "timers": 0})
        self.assertIn("Stopped by you.", out["stopped"]["text"])
        self.assertEqual(out["stopped"]["timers"], 0)

    def test_ultra_js_drops_stamp_when_recount_overrides_inflight_dashboard(self):
        stubs = {
            "ultra.js": STATIC/"ultra.js",
            "lang.js": 'export const english=true, language="en", large=(n,f)=>String(f(n)), lower=s=>s, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), seatName=()=>{}, starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": """
              export const dashCalls=[];
              export const ahead=0;
              export let release=null;
              export const scrollStrip=()=>{}, age=()=>"1 s ago", esc=x=>String(x??""), isOld=()=>false, when=()=>"now", ago=()=>"", source=()=>"",
                opt=()=>"", empty=()=>"", patience=()=>undefined, reach=p=>p, answer=async p=>(await p).json(), tick=()=>{};
              const base={at:1797922995,build:"b1",code:"c1",opening:[],asks:0,issues:[],payer:"",
                hardware:{gpus:[{memory:24576}],monitor:{latest:{at:1797922995,cpu_temp_c:50,gpu_temp_c:45,gpu_mem_mib:4096}}},quota:{}};
              export async function api(path,method="GET",data=null,headers={}){
                if(path==="ultra/host/dashboard"){
                  dashCalls.push(headers);
                  if(dashCalls.length===1)return {...base,stamp:"S0",reports:0,spaces:{host:{reports:0,asks:0}}};
                  if(dashCalls.length===2)return new Promise(r=>{release=()=>r({...base,stamp:"S1",reports:1,spaces:{host:{reports:1,asks:0}}});});
                  if(dashCalls.length===5)return new Promise(r=>{release=()=>r({...base,stamp:"S2",reports:2,spaces:{host:{reports:2,asks:0}}});});
                  if(dashCalls.length===6)return {...base,stamp:"S3",reports:3,spaces:{host:{reports:3,asks:0}}};
                  if(headers["X-Have"]==="S1")return {stamp:"S1",same:true};
                  return {...base,stamp:"S1",reports:1,spaces:{host:{reports:1,asks:0}}};
                }
                return {space:"host",stamp:"s1",rows:[],total:0,prefs:{tools:[],pins:[],hidden:{},last:0}};
              }
            """,
            "rules.js": 'export const agentFor=()=>"Claude", controllerStatus=()=>({state:"idle"}), linkFor=()=>undefined, newSession=()=>"", sessionNote=()=>"", standingIn=()=>false;',
            "targets.js": 'export const providers=[{id:"claude",maker:"claude",name:"Claude",bar:"Claude"}], targets=[{id:"host",kind:"controller",title:"Host",name:"Host controller"}];',
            "media.js": "export const richText=()=>{};",
            "chat.js": 'export const attachmentsBlock=()=>false, chat=()=>null, noteOf=()=>"", panelOf=()=>null, startChats=()=>{};',
            "overview.js": 'export const crewLine=()=>"", helpersBox=()=>"", helping=()=>0, showHelpers=()=>{}, startOverview=()=>{}, tasksPage=()=>null, who=()=>"";',
            "attention.js": "export const decisionCounts=()=>({});",
            "ultra-host.js": "export const hostView=async()=>({});",
            "ultra-viewer.js": "export const dispose=()=>{}, thumbnails=()=>{}, viewer=()=>{};",
            "newproject.js": "export const newProject=()=>{};",
            "shift.js": "export const shiftDialog=async()=>{};",
            "pictures.js": "export const picturesPage=async()=>null;",
            "putaway.js": "export const pushable=()=>{};",
            "prompts.js": "export const gate=()=>({}), promptSwitch=()=>[], tongue=()=>({}), tongueOf=()=>({});",
            "drafts.js": "export const all=()=>[], forget=()=>{}, kept=()=>true, read=()=>null, ready=Promise.resolve(), write=()=>{};",
            "backgrounds.js": "export const background=()=>{}, startBackgrounds=()=>{};",
            "faces.js": 'export const avatar=()=>"", face=()=>"", looksPanel=()=>null, picked=()=>"", seat=()=>{};',
            "brief.js": 'export const briefCard=async()=>({data:{lines:{}},html:()=>""}), briefPage=async()=>null, freshly=()=>"";',
            "health.js": "export const healthPage=async()=>null;",
            "reports.js": 'export let hooks=null; export const backTo=()=>{}, placeOf=()=>0, tabName=()=>"Reports", reportsPage=async o=>{hooks=o;return {className:""};};',
            "floating.js": 'export const sayThis=()=>"", startFloating=()=>({talk(){},settings(){},fresh:()=>false,head(){},page(){}});',
            "desktop.js": "export const desktopRow=()=>[], startDesktop=()=>{};",
            "devices.js": "export const devicesRow=()=>[];",
            "plugins.js": "export const pluginsPanel=()=>null;",
            "switcher.js": "export const startSwitcher=()=>({show(){},paint(){}});",
            "shown.js": 'export const alsoCalled=()=>"", called=()=>"", other=()=>"", renew=()=>{}, toRead=x=>x, whenShown=()=>{};',
            "phone.js": "export const sunSwitch=()=>{};",
        }
        entry = """
          Array.prototype.toSorted||=function(fn){return [...this].sort(fn);};
          if(typeof navigator==="undefined")globalThis.navigator={platform:""};
          Date.now=()=>1797923000000;
          const intervals=[];
          globalThis.setInterval=(fn,ms)=>{intervals.push({fn,ms});return intervals.length;};
          globalThis.setTimeout=()=>1;
          globalThis.clearTimeout=()=>{};
          globalThis.CSSStyleSheet=class{replaceSync(){}};
          globalThis.ResizeObserver=class{observe(){}};
          globalThis.matchMedia=()=>({matches:true,onchange:null});
          globalThis.localStorage={getItem:()=>null,setItem(){}};
          globalThis.sessionStorage={getItem:()=>null,setItem(){},removeItem(){}};
          globalThis.location={hash:"#briefing",pathname:"/ultra",reload(){}};
          globalThis.history={pushState(){},replaceState(){}};
          globalThis.addEventListener=()=>{};
          globalThis.window=globalThis;
          function makeEl(){
            return {dataset:{},style:{setProperty(){},getPropertyValue:()=>""},classList:{toggle(){},add(){},remove(){},contains:()=>false},
              textContent:"",title:"",value:"",hidden:false,open:false,scrollTop:0,childElementCount:0,children:[],innerHTML:"",
              setAttribute(){},getAttribute:()=>null,removeAttribute(){},addEventListener(){},removeEventListener(){},dispatchEvent(){},
              replaceChildren(){},append(){},prepend(){},insertBefore(){},insertAdjacentHTML(){},remove(){},
              focus(){},select(){},click(){},scrollIntoView(){},close(){},showModal(){},
              querySelector:()=>null,querySelectorAll:()=>[],contains:()=>false,matches:()=>false,closest:()=>null,
              getBoundingClientRect:()=>({left:0,right:10,top:0,bottom:10})};
          }
          const els={};
          globalThis.document={hidden:false,title:"Hub",adoptedStyleSheets:[],documentElement:{lang:"en",dataset:{hub:"h"}},body:{dataset:{}},
            createElement:makeEl,
            querySelector:s=>["#modelStates","#hubRoom small","dialog[open]"].includes(s)?null:(els[s]||=makeEl()),
            querySelectorAll:()=>[],addEventListener(){},dispatchEvent(){}};
          globalThis.fetch=async()=>new Response(JSON.stringify({items:[],providers:[]}));
          await import("./ultra.js");
          const ui=await import("./ui.js");
          const rep=await import("./reports.js");
          for(let i=0;i<50&&!rep.hooks?.decide?.waiting;i++)await new Promise(r=>setImmediate(r));
          const pulse=intervals.find(x=>x.ms===20000).fn;
          const inflight=pulse();
          for(let i=0;i<20&&!ui.release;i++)await new Promise(r=>setImmediate(r));
          // recount() runs while readDashboard() is in flight with a new report (stamp S1).
          rep.hooks.decide.waiting(0,{host:0});
          ui.release();
          await inflight;
          const afterOverride=String(els["#reportCount"].textContent);
          // Next poll must NOT send stale X-Have: S1 and must pick up reports: 1.
          await pulse();
          const afterNext=String(els["#reportCount"].textContent);
          await pulse();
          const dashCalls=ui.dashCalls.slice(),slow=pulse();
          await pulse();
          ui.release();await slow;
          const afterSlow=String(els["#reportCount"].textContent);
          console.log(JSON.stringify({afterOverride,afterNext,dashCalls,afterSlow}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["afterOverride"], "0")
        self.assertEqual(out["afterNext"], "1")
        self.assertEqual(out["afterSlow"], "3")
        self.assertEqual(out["dashCalls"], [
            {"X-Short": "1"},
            {"X-Short": "1", "X-Have": "S0"},
            {"X-Short": "1"},
            {"X-Short": "1", "X-Have": "S1"},
        ])


class OverviewAndDashboardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners": ["owner@example.com"], "sign_in": "tailscale"}')
        self.cfg = load_config(self.root)
        self.cfg["project_root"] = str(self.root)
        self.cfg["home"] = str(self.root)
        self.cfg["exclude"] = [t.folder.name for t in targets.BUILT_IN.values() if t.id != "host"]
        self.store = TracedStore(self.root/"data/test.sqlite")
        self.login = self.cfg["owners"][0]
        self.addCleanup(overview.known.clear)
        self.addCleanup(asks.known.clear)
        self.enterContext(patch.object(usage, "BALANCE", self.root/"no-balance.json"))

    def http(self, path, extra=()):
        lines = [f"GET {path} HTTP/1.1", "Host: localhost:8190", "Tailscale-User-Login: "+self.login, *extra]
        sock = MemorySocket(("\r\n".join(lines)+"\r\n\r\n").encode())
        server.Handler(sock, ("local", 0), SimpleNamespace(cfg=self.cfg, store=self.store))
        head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body)

    def add_project(self, ident, title, board):
        folder = self.root/ident/"agents"
        folder.mkdir(parents=True)
        (folder/"board.json").write_text(json.dumps(board))
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES(?,?,?,1,'','','',0,'open',?,?,?,?)", (ident, title, ident, NOW, self.login, NOW, NOW))

    def test_overview_summary_stamp_skips_redundant_scans_and_tracks_time_transitions(self):
        self.add_project("zproj1", "ZProj 1", {"tasks": [{"id": "Z1", "state": "active", "title": "Task one", "owner": "codex:dev", "updatedAt": NOW}], "events": []})
        self.add_project("zproj2", "ZProj 2", {"tasks": [], "events": []})
        with patch("hub.store.time.time", return_value=NOW):
            plan = self.store.save(self.login, {"title": "Upgrade disk", "status": "Planned"}, key="p1")
        with self.store.db(True) as db:
            m1 = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','one',?,1)", (NOW-300,)).lastrowid
            m2 = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','two',?,1)", (NOW-200,)).lastrowid
            m3 = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','three',?,1)", (NOW-100,)).lastrowid
            m4 = db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','owner','four',?,1)", (NOW-50,)).lastrowid
            db.execute("INSERT INTO message_notes VALUES(?,?,?,?)", (m3, "Checked backups", NOW-100, self.login))
            db.execute("INSERT INTO task_origins VALUES('host',?,?,?,?)", (str(plan["id"]), m2, NOW-200, self.login))
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES('host','Weekly report','All good','[]','','[]',?,?,?)",
                       (NOW-150, self.login, "d1"))
        todos.add(self.store, self.login, ["Host task"], message=m1)
        todos.change(self.store, self.login, "start", ["T1"], message=m4)
        with self.store.db(True) as db:
            db.execute("UPDATE todos SET at=?,started=?,changed=? WHERE id=1", (NOW, NOW, NOW))
            db.execute("UPDATE todo_log SET at=? WHERE todo=1", (NOW,))

        # alignment.linked("host") must not scan seat_messages, and overview.hub() must use the seat_owner index.
        with self.store.db() as db:
            plan = " ".join(str(r[-1]) for r in db.execute(
                "EXPLAIN QUERY PLAN SELECT id,at FROM (SELECT id,at FROM seat_messages WHERE seat='host' AND role='owner' AND author IS NULL ORDER BY id DESC LIMIT ?) "
                "WHERE at>? AND at<=? ORDER BY at DESC,id DESC", (reports.PAGE, NOW-overview.RECENT, NOW+overview.AHEAD)))
        self.assertIn("seat_owner", plan)
        self.store.sql.clear()
        placed = alignment.linked(self.store, self.cfg, "host", NOW)
        self.assertFalse(any("seat_messages" in q for q in self.store.sql))
        self.assertEqual([t["id"] for t in placed[m1]], ["T1"])
        self.assertEqual([t["title"] for t in placed[m2]], ["Upgrade disk"])

        with (targets.TARGETS.attached(self.store, self.root),
              patch.object(crew.workers, "current", return_value=()),
              patch.object(overview.workers, "current", return_value={}),
              patch.object(helpers, "folder", return_value=None),
              patch.object(alignment, "view", side_effect=AssertionError("alignment.view must not run")),
              patch.object(reports, "listing", side_effect=AssertionError("reports.listing must not run")),
              patch.object(todos, "board", wraps=todos.board) as todo_board,
              patch.object(asks, "naming", wraps=asks.naming) as asks_naming):
            self.store.sql.clear()
            first = overview.summary(self.store, self.cfg, NOW+10)
            with self.store.db() as db:
                for table, index in (("todo_log", "todo_messages"), ("task_origins", "origin_messages")):
                    sql, = [q for q in self.store.sql if q.startswith("SELECT") and f"FROM {table} " in q and "message IN (" in q]
                    details = " ".join(r["detail"] for r in db.execute("EXPLAIN QUERY PLAN "+sql))
                    self.assertIn(index, details)
                    self.assertIn("message=?", details)
            self.assertEqual(todo_board.call_count, 1)
            self.assertEqual(asks_naming.call_count, 1)
            host_card = next(s for s in first["spaces"] if s["space"] == "host")
            self.assertEqual([(i["kind"], i["title"]) for i in host_card["items"]], [("mark", "Checked backups")])
            # Full hub() excludes m1 (todo origin) and m4 (todo_log tied to T1), keeps m3 note, report, and m2 plan.
            self.assertEqual([(i["kind"], i["title"]) for i in overview.hub(self.store, self.cfg, NOW+10)],
                             [("mark", "Checked backups"), ("report", "Weekly report"), ("mark", "Upgrade disk")])
            # Unchanged poll returns same: True.
            self.assertEqual(overview.summary(self.store, self.cfg, NOW+30, stamp=first["stamp"]),
                             {"at": NOW+30, "stamp": first["stamp"], "same": True})
            # Time-based working -> quiet transition changes the fingerprint even without any DB write.
            later = overview.summary(self.store, self.cfg, NOW+700, stamp=first["stamp"])
            self.assertNotIn("same", later)
            self.assertNotEqual(later["stamp"], first["stamp"])
            self.assertEqual(next(s for s in later["spaces"] if s["space"] == "host")["counts"]["quiet"], 1)
            # HTTP GET /api/overview supports X-Have.
            with patch("hub.overview.time.time", return_value=NOW+10):
                code1, body1 = self.http("/api/overview")
                code2, body2 = self.http("/api/overview", [f"X-Have: {body1['stamp']}"])
            self.assertEqual((code1, code2), (200, 200))
            self.assertEqual(body2, {"at": NOW+10, "stamp": body1["stamp"], "same": True})

    def test_prompt_calls_index_and_day_only_quota_and_plugins(self):
        prompting.add(self.store, "english", "DeepSeek", 100, 200, 50, now=NOW-10*86400)
        prompting.add(self.store, "polish", "DeepSeek", 10, 40, 20, now=NOW-60)
        with self.store.db() as db:
            plan = " ".join(str(r[-1]) for r in db.execute("EXPLAIN QUERY PLAN SELECT at,kind,ai,cached,fresh,written FROM prompt_calls WHERE at>?", (NOW-86400,)))
        self.assertIn("prompt_calls_at", plan)
        self.store.sql.clear()
        with (patch.object(prompting, "view", side_effect=AssertionError("day-only helper should be used")),
              patch.object(prompting, "dollars", wraps=prompting.dollars) as priced):
            q = usage.quota(self.store, NOW)
            self.assertEqual((q["prompts"]["since"], q["prompts"]["tokens"], priced.call_count), (NOW-10*86400, 70, 1))
            range_scans = [s for s in self.store.sql if "FROM prompt_calls WHERE at>" in s]
            self.assertEqual(len(range_scans), 1)
            with patch("hub.prompting.time.time", return_value=NOW):
                info = plugins.view(self.store)
            self.assertEqual(info["plugins"][0]["day"]["tokens"], 70)

    def test_short_dashboard_skips_heavy_fields_preserves_blockers_and_checks_stamp(self):
        snap = {
            "hardware": {"at": NOW, "gpus": [{"memory": 24576}], "boots": [],
                         "monitor": {"latest": {"at": NOW, "cpu_temp_c": 50, "gpu_temp_c": 45, "gpu_mem_mib": 4096},
                                     "history": [{"at": NOW-10, "cpu_temp_c": 49}]}},
            "storage": {"at": NOW, "disks": [{"path": "/", "pct": 40, "at": NOW}]},
            "services": [], "spool": {"failed": 0, "at": NOW}, "queues": [], "work": {}, "unmatched": [],
            "projects": [{"name": "proj1", "title": "Proj 1", "at": NOW, "proc_ok": True, "processes": [], "units": [],
                          "panes": [{"session": "s1", "pane": "%1", "pid": 123, "agent": True, "agent_pids": []}],
                          "git": {}, "claude": {"count": 0, "latest": None}, "codex": {"count": 0, "latest": None},
                          "gemini": {"count": 0, "latest": None}, "activity": None}],
        }
        self.store.cache_put("overview", NOW, snap)
        self.store.cache_put("load", NOW, {"at": NOW, "threads": 8, "projects": {}})
        target = (datetime.fromtimestamp(NOW).date()+timedelta(days=2)).isoformat()
        with patch("hub.store.time.time", return_value=NOW):
            self.store.save(self.login, {"title": "Due plan", "target": target, "body": "- [x] done\n- [ ] todo"}, key="due1")

        with (targets.TARGETS.attached(self.store, self.root),
              patch("hub.dashboard.time.time", return_value=NOW),
              patch("hub.usage.time.time", return_value=NOW),
              patch.object(self.store, "sizes", side_effect=AssertionError("sizes must not run")),
              patch.object(self.store, "size_attempts", side_effect=AssertionError("size_attempts must not run")),
              patch.object(self.store, "requests", side_effect=AssertionError("requests must not run")),
              patch.object(self.store, "plans", side_effect=AssertionError("plans must not run")),
              patch.object(dashboard, "progress", side_effect=AssertionError("markdown progress must not run"))):
            code1, short = self.http("/api/ultra/host/dashboard", ["X-Short: 1"])
            code2, same = self.http("/api/ultra/host/dashboard", ["X-Short: 1", f"X-Have: {short['stamp']}"])
        self.assertEqual((code1, code2), (200, 200))
        expected = {"at", "hardware", "issues", "quota", "payer", "build", "code", "revision", "opening", "reports", "asks", "spaces", "stamp"}
        if machine.LACKS:
            self.assertEqual(short["lacks"], machine.LACKS)
            expected.add("lacks")
        self.assertEqual(set(short), expected)
        self.assertNotIn("history", short["hardware"]["monitor"])
        self.assertEqual({i["key"] for i in short["issues"]}, {"agent/proj1", "plan/1"})
        self.assertEqual(same, {"stamp": short["stamp"], "same": True})

        # Full dashboard without X-Short still includes heavy fields and checklists.
        with targets.TARGETS.attached(self.store, self.root), patch("hub.dashboard.time.time", return_value=NOW), patch("hub.usage.time.time", return_value=NOW):
            code3, full = self.http("/api/ultra/host/dashboard")
        self.assertEqual(code3, 200)
        self.assertIn("projects", full)
        self.assertIn("history", full["hardware"]["monitor"])
        self.assertEqual(full["plans"][0]["checklist"], [1, 2])
        self.assertNotIn("stamp", full)


if __name__ == "__main__":
    unittest.main()
