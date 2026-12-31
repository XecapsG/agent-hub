"""Regression tests for lazy chat watches, idle heartbeats, hidden timers, overview and short dashboard polling."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from email.message import Message
import gzip
import io
import json
import sqlite3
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
from empty_db import fresh
from page_words import page_words, search_helper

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
        super().__init__(fresh(path))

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
        else:
            shutil.copy(STATIC/"clock.js", root)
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

    def test_history_excerpt_keeps_the_hit_after_expanding_letters(self):
        self.log.add("owner", "Stra\u00dfe " * 80 + "Last phrase")
        hit, = self.log.reading(find="last PHRASE")["rows"]
        self.assertIn("Last phrase", hit["text"])

    def test_day_search_and_direct_jump_in_a_large_chat(self):
        from controller import uploads
        store = Store(self.root/"old.sqlite")
        log = seat.Log(store)
        with store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(id,seat,role,text,at,final) VALUES(?,'host','owner',?,?,1)",
                           ((i*2, f"Message {i}", NOW+i*60) for i in range(1,12001)))
            db.execute("UPDATE seat_messages SET said='Old RIVER %_' WHERE id IN (2,4,8)")
            db.execute("UPDATE seat_messages SET text=? WHERE id=6", ("Body\n"+uploads.HEAD+"secret-path",))
            db.execute("INSERT INTO uploads VALUES('f','host','f',1,'s',?,6,0)", (NOW,))
            db.execute("INSERT INTO seat_messages(id,seat,role,text,at,final) VALUES(5,'other','agent','RIVER %_',?,1)", (NOW+120,))
        gate = gateway.Gateway(lambda p: seat.serve(log, "thread", p) if p else iter([{"thread":"thread","canFind":True}]))
        ticket = gate.status("owner")["ticket"]

        def read(**data):
            reply, = gate.stream("owner", "history", {"ticket":ticket, **data})
            self.assertIsNone(getattr(store.reading, "db", None))
            return reply

        day = dict(start=str((NOW+120)*1000), end=str((NOW+240)*1000), before="")
        with patch.object(log, "view", side_effect=AssertionError("opened media")):
            result = read(find="river %_", **day)
            self.assertEqual([r["id"] for r in result["rows"]], ["4"])
            self.assertIn("RIVER", result["rows"][0]["text"])
            self.assertEqual(read(find="secret-path", **day)["rows"], [])
            self.assertEqual(read(around="5")["rows"], [])
            for n in (2,12000,24000):
                context = read(around=str(n))
                self.assertEqual([int(r["id"]) for r in context["rows"]], list(range(max(2,n-24), min(24000,n+24)+1,2)))
                self.assertEqual((context["earlier"],context["later"]), (n>26,n<23976))
                self.assertNotIn("secret-path", str(context))
            first = read(find="message", start="", end="", before="")
            self.assertEqual(len(first["rows"]), 12)
            second = read(find="message", start="", end="", before=first["before"])
            self.assertEqual([int(r["id"]) for r in first["rows"]+second["rows"]], list(range(24000,23952,-2)))
        for bad in ({"around":"0"}, {"around":"-1"}, {"around":4}, {"around":"4","cursor":""},
                    dict(day,find="x"*161), dict(day,find="x",end=""), dict(day,find="x",before="abc")):
            with self.assertRaises(Problem):
                read(**bad)
        with self.assertRaises(Problem):
            next(gate.stream("other", "history", {"ticket":ticket,"around":"4"}))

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

    def test_first_watch_line_needs_padding_only_on_its_own_connection(self):
        for shared in (False, True):
            h = object.__new__(gateway.OwnerHandler)
            h.headers = Message()
            if shared:
                h.headers["X-Lane"] = "a"*32+"/1"
            h.headers["Content-Type"] = "application/json"
            h.headers["Content-Length"] = "2"
            h.path, h.actor = "/controller/watch", "owner"
            h.rfile, h.wfile = io.BytesIO(b"{}"), io.BytesIO()
            h.trust = h.end_headers = lambda: None
            h.send_response = h.send_header = lambda *a: None
            h.entrance = lambda target: SimpleNamespace(stream=lambda *a: iter([{"state": "idle"}]))
            h.answer_post()
            line = h.wfile.getvalue()
            self.assertEqual(json.loads(line), {"state": "idle"})
            self.assertEqual(len(line), 17 if shared else gateway.FIRST+1)

    def test_status_uses_one_read_for_the_holder_and_model_menu(self):
        pin = self.root/"session"
        pin.write_text("test")
        with (patch.object(seat, "pin", return_value=pin),
              patch.object(seat, "alive", return_value=True),
              patch.object(seat, "engine", wraps=seat.engine) as engine):
            reply, = seat.exchange({"renew": True}, self.store)
        self.assertIn(reply["model"], reply["models"])
        self.assertEqual(engine.call_count, 1)

    def test_background_beat_reuses_reads_and_releases_before_sleep(self):
        with (patch.object(seat, "pin", return_value=self.root/"absent"),
              patch.object(self.log, "holds", return_value=True),
              patch.object(seat.time, "sleep"),
              patch.object(seat.time, "monotonic", side_effect=range(0, 500, 11)),
              patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened):
            watch = seat.follow(self.log, "seat", mode="background")
            next(watch)
            opened.reset_mock()
            self.assertIn("syncedAt", next(watch))
            self.assertIsNone(getattr(self.store.reading, "db", None))
            self.assertLessEqual(opened.call_count, 2)

    def test_quiet_chat_checks_the_clock_without_reading_history(self):
        with (patch.object(seat, "pin", return_value=self.root/"absent"),
              patch.object(self.log, "holds", return_value=True),
              patch.object(seat.time, "sleep"),
              patch.object(seat.time, "monotonic", side_effect=range(0, 500, 11)),
              patch.object(self.log, "since", wraps=self.log.since) as history,
              patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened):
            watch = seat.follow(self.log, "seat", mode="visible")
            next(watch)
            opened.reset_mock()
            self.assertIn("deliveryWait", next(watch))
            self.assertEqual((opened.call_count, history.call_count), (1, 0))
            number = self.log.add("owner", "A new question")
            self.assertEqual(next(watch)["message"]["id"], str(number))
            self.assertIsNone(getattr(self.store.reading, "db", None))
            self.assertIn("syncedAt", next(watch))
            self.assertIsNone(getattr(self.store.reading, "db", None))
            opened.reset_mock()
            status = next(seat.serve(self.log, "seat", {}, {}))
            self.assertIn("state", status)
            self.assertEqual(opened.call_count, 1)

    @unittest.skipUnless(NODE, "needs node")
    def test_a_switch_reads_the_page_over_the_shared_stream(self):
        # The switcher needs the current note of a busy controller.
        out = self.chat_watch(busy=True)
        self.assertEqual((out["beforeHistory"], out["historyCalls"]), (0, 1))
        self.assertEqual(out["watches"][1], {"mode": "visible", "since": "11"})
        opened = self.chat_watch(shared=True)
        self.assertEqual(opened["historyCalls"], 0)
        self.assertEqual(opened["watches"][1], {"mode": "visible", "since": None})
        self.assertEqual(opened["watches"][2], {"mode": "visible", "since": "11"})

    def test_silent_watch_reports_wait_within_fifty_seconds(self):
        clock = [0]
        def sleep(seconds):
            clock[0] += seconds
        with patch("time.time", side_effect=lambda: NOW+clock[0]), patch("time.monotonic", side_effect=lambda: clock[0]), \
                patch("time.sleep", side_effect=sleep), patch.object(self.log, "holds", return_value=True):
            self.log.add("owner", "Check")
            self.log.delay("cover")
            clock[0] = 9
            watch = seat.follow(self.log, "s")
            self.assertIsNone(next(watch)["deliveryWait"])
            while clock[0] < 49:
                if clock[0] >= 29:
                    self.log.delay("cover")
                state = next(watch)
                if state.get("deliveryWait"):
                    break
            self.assertEqual((clock[0], state["deliveryWait"]), (49, "cover"))
            watch.close()

    def test_receipt_survives_eighty_progress_lines_in_one_watch(self):
        number = self.log.add("owner", "More")
        self.log.claim()
        with patch.object(self.log, "holds", return_value=True), patch.object(seat.time, "sleep"):
            watch = seat.follow(self.log, "seat")
            next(watch)
            with self.log.store.db(True) as db:
                db.executemany("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent','note',?,0)",
                               [(NOW+n,) for n in range(85)])
            for _ in range(86):
                next(watch)
            self.log.arrived(number)
            self.log.add("agent", "Done")
            self.assertEqual(next(watch)["message"].get("step"), "seen")
            watch.close()

    def test_background_watch_skips_page_and_suppresses_turns(self):
        for n in range(5):
            mid = self.log.add("owner", f"msg {n}")
            self.log.arrived(mid)
            last = self.log.add("agent", f"reply {n}", final=True)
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
        self.assertEqual([event.get("answerId") for event in events[:2]], [last, last+1])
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

    def chat_watch(self, busy=False, shared=False):
        stubs = {
            "chat.js": STATIC/"chat.js",
            "lang.js": 'export const english=true, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const api=async()=>({});",
            "rules.js": 'export const agentFor=()=>"Claude", linkFor=()=>undefined, observeSession=()=>{}, paintSessions=()=>{}, standingIn=()=>false;',
            "timeline.js": "export const stats={pages:0,live:0,clears:0}; export function timeline(){return {page(){stats.pages++;},live(event){stats.live++;if(event.messages)stats.batch=event.messages.map(m=>m.id);},working(b){stats.busy=b;},began(){},accepted(){},clear(){stats.clears++;},scroll(){},nearEnd:()=>true,rename(){}};}",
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
              export const shared=()=>globalThis.shared;
              export let wake;
              export let nextWatch=()=>[];
              export function setWatch(fn){nextWatch=fn;}
              export async function stream(route,options){
                const body=JSON.parse(options.body);
                watches.push({...body,signal:options.signal});
                const lines=nextWatch(body);
                return new Response(new ReadableStream({
                  start(c){
                    wake=()=>c.enqueue(new TextEncoder().encode(JSON.stringify({state:"active"})+"\\n"));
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
            const el={className:"",classList:{toggle(){}},dataset:{},style:{},value:"",textContent:"",hidden:false,disabled:false,readOnly:false,maxLength:16000,isConnected:false,children:[],options:[],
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
            if(watches.length===2)return [{state:"idle",syncedAt:3000,...(globalThis.shared?{turns:[
              {id:"m11",messages:[{id:"11",role:"agent",text:"yo",at:2000,final:true}]}
            ],cursor:null}:{})},
              {turn:"m12",message:{id:"12",role:"owner",text:"next",at:3000,step:"sent"}},
              {turn:"m13",message:{id:"13",role:"agent",text:"working",at:3100,final:false}}];
            if(watches.length===3)return [{state:"idle",syncedAt:4000},
              {turn:"m12",message:{id:"12",role:"owner",text:"next",at:3000,step:"seen"}},
              {turn:"m13",message:{id:"13",role:"agent",text:"done",at:3100,final:true}}];
            if(watches.length===4)return [{activeTurn:"run",catchup:[{id:"a"},{id:"b"}]},{error:"offline"}];
            return [{state:"active",syncedAt:5000}];
          });
          const {startChats,chat}=await import("./chat.js");
          startChats();
          await wait(()=>watches.length===1);
          const beforeHistory=historyCalls;
          if(busy){
            // No click. The controller starts work on its background watch.
            (await import("./lane.js")).wake();
            await wait(()=>watches.length===2);
          }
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
          await wait(()=>watches.length===4&&stats.batch);
          const released=watches[3].signal.aborted;
          boot="boot2";
          hideShow();
          await wait(()=>watches.length===5&&stats.busy);
          for(const fn of winListeners.offline)fn();
          console.log(JSON.stringify({released,batch:stats.batch,busyOffline:stats.busy,beforeHistory,historyCalls,clears:stats.clears,watches:watches.map(({mode,since})=>({mode,since:since??null}))}));
          process.exit(0);
        """
        return run_node(stubs, "const busy="+json.dumps(busy)+";globalThis.shared="+json.dumps(shared)+";\n"+entry)

    @unittest.skipUnless(NODE, "needs node")
    def test_chat_js_uses_background_mode_tracks_since_and_clears_on_reset(self):
        out = self.chat_watch()
        self.assertTrue(out["released"])
        self.assertEqual(out["batch"], ["a","b"])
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
            return {className:"",classList:{toggle(){}},dataset:{},style:{},value:"",textContent:"",hidden:false,disabled:false,readOnly:false,maxLength:16000,isConnected:false,children:[],options:[],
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
          // The last pending history stalls. Its retry falls due in a different chat.
          const fire=ms=>{for(const [id,t] of [...timers])if(t.ms===ms){timers.delete(id);t.fn();}};
          const stalled=history.alpha;
          fire(30000);
          const timedOut=stalled.signal.aborted;
          stalled.resolve(new Response("",{status:503}));
          await wait(()=>[...timers.values()].some(t=>t.ms===5000));
          panels[1].isConnected=false;
          fire(5000);
          const retriedAway=history.alpha!==stalled;
          panels[1].isConnected=true;chat("alpha");
          await wait(()=>history.alpha!==stalled);
          // A clean end before the first page must not strand a visible chat.
          const empty=history.alpha;
          empty.resolve(new Response(""));
          for(let i=0;i<10;i++)await new Promise(r=>setImmediate(r));
          fire(5000);
          const retriedEmpty=history.alpha!==empty;
          // 2) Visibility hide calls disconnect(), which must abort alpha's in-flight loadLatest(); weather reconnect must still send since:"10".
          document.hidden=true; for(const fn of docListeners.visibilitychange||[])fn();
          const abortedOnDisconnect=history.alpha.signal?.aborted===true;
          document.hidden=false; for(const fn of docListeners.visibilitychange||[])fn();
          await wait(()=>watches.filter(w=>w.target==="weather"&&w.mode==="visible").length===2);
          const weatherWatches=watches.filter(w=>w.target==="weather").map(({mode,since})=>({mode,since:since??null}));
          const earlier=panels[0].querySelector("#earlier");
          const more=earlier.onclick(),bounded=!!history.weather.signal;
          history.weather.resolve(new Response("",{status:503}));
          await more;
          console.log(JSON.stringify({retriedEmpty,bounded,timedOut,retriedAway,abortedOnRollover,abortedOnDisconnect,pagesAfterStale,retryScheduled,weatherWatches}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertTrue(out["retriedEmpty"])
        self.assertTrue(out["bounded"])
        self.assertEqual([out["timedOut"],out["retriedAway"]], [True,False])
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
    def test_turning_a_screen_with_one_wallpaper_shape(self):
        out = run_node({
            "backgrounds.js": STATIC/"backgrounds.js", "lang.js": STATIC/"lang.js",
            "ui.js": "export const esc=String,fold=()=>{};",
            "motion.js": "export const moving=()=>{},allowed=()=>true;",
            "phone.js": "export const askFilms=()=>{},onSun=()=>{},small=()=>false,sunny=()=>false,wantsFilms=()=>false;",
            "glass.js": "export let reads=0;export const through=()=>{reads++;return {strong:1,share:()=>1};};",
            "look.js": """
              export const usual={},save=()=>{},startLook=async()=>{},onLook=()=>{};
              export const index={pictures:[{id:"sky",l:{x:50,y:50,ratio:2}}],defaults:{pixel:"sky"}};
              export const look={gone:{},picks:{},rooms:{},shine:100,open:80};
            """,
        }, """
          let resize;
          globalThis.innerWidth=1440;globalThis.innerHeight=800;
          const style={setProperty(){},removeProperty(){},getPropertyValue:()=>""};
          const wall={style,dataset:{},classList:{add(){},remove(){}},appendChild:x=>x};
          globalThis.document={documentElement:{lang:"en",style,dataset:{hub:"agents"},classList:{contains:()=>false,remove(){}}},querySelector:()=>wall,
            createElement:()=>({getBoundingClientRect:()=>({height:20}),remove(){}}),addEventListener(){}};
          globalThis.getComputedStyle=()=>({fontSize:"16px",getPropertyValue:()=>"16px",
            backgroundSize:"1440px 720px",backgroundPosition:"0px 0px"});
          globalThis.Image=class{async decode(){}};
          globalThis.matchMedia=()=>({matches:innerWidth<800});
          globalThis.addEventListener=(k,f)=>{if(k==="resize")resize=f;};
          globalThis.setInterval=()=>0;
          globalThis.setTimeout=f=>f();
          const {background,startBackgrounds}=await import("./backgrounds.js");
          startBackgrounds(["pixel"]);background("pixel");
          await new Promise(r=>setImmediate(r));
          const modes=[wall.dataset.art];
          for(const width of [390,1440]){globalThis.innerWidth=width;resize();modes.push(wall.dataset.art);}
          // A picture is read once for each size of the window. Reading it again would stop a phone.
          console.log(JSON.stringify([modes,(await import("./glass.js")).reads]));
        """)
        self.assertEqual(out, [["full", "top", "full"], 2])

    def test_scene_callbacks_and_slow_frames_belong_to_one_wallpaper(self):
        out = run_node({
            "motion.js": STATIC/"motion.js",
            "phone.js": "export const quiet=Promise.resolve(),sparing=()=>false,onFilms=()=>{};",
            "scenes.js": """
              export const live=(box,scene,events)=>{
                history.push(events);
                let n=0;
                return {play(){},stop(){},frames:()=>[++n,n]};
              };
              export const films=live;
            """,
        }, """
          globalThis.history=[];
          let beat,visible=false;
          globalThis.setInterval=f=>beat=f;
          globalThis.MutationObserver=class{observe(){}};
          globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
          const wall={prepend(){},classList:{add(){visible=true;},remove(){visible=false;}}};
          globalThis.document={querySelector:s=>s==="#wall"?wall:null,
            createElement:()=>({setAttribute(){},remove(){}}),addEventListener(){}};
          const {moving}=await import("./motion.js");
          moving({file:"/one.js"});beat();beat();
          moving({file:"/two.js"});
          history[0].shown();
          const states=[visible];
          history[1].shown();history[0].failed();states.push(visible);
          for(let i=0;i<3;i++){beat();states.push(visible);}
          console.log(JSON.stringify(states));
        """)
        self.assertEqual(out, [False, True, True, True, False])

    def test_glass_checks_the_bright_top_edge_and_partial_cells(self):
        out = run_node({"glass.js": STATIC/"glass.js"}, """
          globalThis.innerWidth=17;globalThis.innerHeight=160;
          globalThis.document={documentElement:{dataset:{}},createElement:()=>({getContext:()=>({
            drawImage(){},getImageData(w0,h0,w,h){
              const data=new Uint8ClampedArray(w*h*4);
              data.fill(255,0,4*w);
              return {data};
            }
          })})};
          globalThis.setInterval=()=>0;
          const {through}=await import("./glass.js");
          const {strong,share}=through({},17,160,0,0,true);
          const edge=share({from:16,limit:.08,tint:[0,0,0]});
          console.log(JSON.stringify([strong.toFixed(2),edge.toFixed(2)]));
        """)
        self.assertEqual(out, ["0.58", "0.53"])

    def test_live_scene_releases_after_a_minute_out_of_sight(self):
        out = run_node({
            "motion.js": STATIC/"motion.js",
            "phone.js": "export const quiet=Promise.resolve(),sparing=()=>false,onFilms=()=>{};",
            "scenes.js": """
              export const live=()=>{starts++;return {play(){},pause(){},stop(){stops++;}};};
              export const films=live;
            """,
        }, """
          let visibility,covered=false;
          globalThis.starts=globalThis.stops=0;
          globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
          globalThis.MutationObserver=class{observe(){}};
          globalThis.setInterval=()=>1;
          const waits=new Map();let id=0;
          globalThis.setTimeout=(f,ms)=>{waits.set(++id,[f,ms]);return id;};globalThis.clearTimeout=n=>waits.delete(n);
          const pass=()=>{const own=[...waits.values()];waits.clear();own.forEach(([f])=>f());return own.map(w=>w[1]);};
          const wall={prepend(){},classList:{remove(){}}};
          globalThis.document={querySelector:s=>s==="#wall"?wall:covered,
            createElement:()=>({setAttribute(){},remove(){}}),addEventListener:(k,f)=>visibility=f};
          const {moving}=await import("./motion.js");
          moving({file:"/scene.js"});
          covered=true;visibility();covered=false;visibility();
          const counts=[starts-stops,starts];
          // A short look elsewhere starts nothing anew.
          document.hidden=true;visibility();document.hidden=false;visibility();counts.push(pass().length,starts);
          document.hidden=true;visibility();visibility();counts.push(starts-stops,...pass(),starts-stops);
          document.hidden=false;visibility();visibility();counts.push(starts,stops);
          moving(null);counts.push(starts-stops);
          console.log(JSON.stringify(counts));
        """)
        self.assertEqual(out, [1,1,0,1,1,60000,0,2,1,0])

    def test_chat_start_skips_host_tools(self):
        initial = server.modules("chat-start")
        self.assertIn("chat.js", initial)
        for name in ("ultra-host.js", "usage.js", "files.js", "plan.js"):
            self.assertIn("/"+name, server.ASSETS)
            self.assertNotIn(name, initial)

    def test_lane_releases_last_status_check_and_restarts_after_gone(self):
        out = run_node({"lane.js": STATIC/"lane.js"}, r"""
          const signals=[],joins=[];
          globalThis.fetch=async (path,options)=>{
            if(path==="/controller/lane"){
              signals.push(options.signal);
              return new Response(new ReadableStream({start(c){c.enqueue(new TextEncoder().encode("{}\n"));}}));
            }
            joins.push(options.headers["X-Lane"]);
            return {status:410};
          };
          const {prepare,stream}=await import("./lane.js");
          const one=prepare(),two=prepare();
          one();
          if(signals.length!==1||signals[0].aborted)throw Error("lost a shared lane");
          two();
          if(!signals[0].aborted)throw Error("kept an unused lane");
          for(let i=0;i<2;i++){
            await stream("/watch",{}).then(()=>{throw Error("missing lane");},()=>{});
          }
          console.log(JSON.stringify([signals.map(s=>s.aborted),new Set(joins).size]));
        """)
        self.assertEqual(out, [[True, True, True], 2])

    def test_live_lane_cannot_mask_one_silent_chat(self):
        out = run_node({"lane.js": STATIC/"lane.js"}, r"""
          globalThis.setInterval=()=>0;
          const timers=new Map();
          globalThis.setTimeout=(fn,ms)=>{const id=()=>fn();timers.set(id,ms);return id;};
          globalThis.clearTimeout=fn=>timers.delete(fn);
          let write,opened=0,lane;
          globalThis.fetch=async (path,options)=>{
            if(path==="/controller/lane"){
              lane=JSON.parse(options.body).lane;
              if(!/^[a-f0-9]{32}$/.test(lane))throw Error("bad lane name");
              return new Response(new ReadableStream({start(c){
              write=s=>c.enqueue(new TextEncoder().encode(s+"\n"));write("{}");
            }}));}
            opened++;
            if(options.headers["X-Lane"]!==lane+"/"+opened)throw Error("wrong stream");
            return new Response(null,{status:202});
          };
          const {stream}=await import("./lane.js");
          const watch=()=>stream("/controller/watch",{headers:{}});
          let lost=false;
          watch().catch(()=>lost=true);
          const second=watch();
          await new Promise(r=>setImmediate(r));
          if(opened!==2)throw Error("Both watches must start");
          const waiting=[...timers.keys()];
          write('{"id":2,"status":200}');
          write('{"id":2,"data":"alive"}');
          const reader=(await second).body.getReader();
          const first=await reader.read();
          for(const fn of waiting)if(timers.has(fn)&&timers.get(fn)<=60000)fn();
          await new Promise(r=>setImmediate(r));
          write('{"id":2,"data":"again"}');
          const next=await reader.read();
          write('{"id":2,"end":true}');
          const end=await reader.read();
          if(!end.done||timers.size)throw Error("watch did not close");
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
            "lang.js": 'export const roundPercent=(n,d=0)=>n.toFixed(d),formats={clock:{format:()=>""},time:{format:()=>""},day:{format:()=>""}}, many=(n,a,b)=>n===1?a:b, number={format:String}, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": search_helper()+'export const age=()=>"0 s ago", api=async()=>({}), esc=String, fold=()=>null, opt=()=>"", when=()=>"", notice=()=>{};',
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
          const {newSession}=await import("./rules.js");
          const active={first,afterIdle,stillFresh,afterStats,afterActive:[work,paints]};
          const badges=[31000,30000,-86400000].map(delta=>{
            observeSession("host",{newSince:now+delta});
            return Boolean(newSession("host"));
          });
          observeSession("host",{state:"idle"});
          if(controllerStatus("host").started)throw Error("idle still has a start");
          const before=work;
          observeSession("host",{duty:{holder:"codex"}});
          if(work!==before+1)throw Error("missed duty change");
          console.log(JSON.stringify({...active,badges}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out.pop("badges"), [False, True, False])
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

    def test_film_closes_sheet_when_resize_fails(self):
        out = run_node({
            "film.js": STATIC/"film.js",
            "phone.js": "export const onFilms=()=>{}, quiet=Promise.resolve(), sparing=()=>false;",
        }, """
          globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
          globalThis.devicePixelRatio=1;
          globalThis.document={addEventListener(){}};
          globalThis.setTimeout=()=>1;
          globalThis.fetch=async()=>({ok:true,json:async()=>({characters:{hero:{idle:{file:"idle.webp"}}}}),blob:async()=>({})});
          let closed=0;
          globalThis.createImageBitmap=async(source,options)=>{
            if(options)throw Error("resize failed");
            return {width:1024,height:256,close(){closed++;}};
          };
          const {film}=await import("./film.js");
          await film({getContext:()=>({})},{watched:()=>true,shown(){}}).use("hero");
          console.log(JSON.stringify({closed}));
        """)
        self.assertEqual(out["closed"], 1)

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
          const calm={matches:true,addEventListener(t,fn){this.change=fn;}};
          globalThis.matchMedia=()=>calm;
          globalThis.devicePixelRatio=1;
          globalThis.fetch=async()=>({ok:true,json:async()=>({fps:12,characters:{hero:{idle:{file:"hero_idle.webp",frames:4,loop:true}}}}),blob:async()=>({})});
          const load=fetch;
          let requests=0;
          globalThis.fetch=(...args)=>{requests++;return load(...args);};
          globalThis.createImageBitmap=async()=>({width:1024,height:256,close(){}});
          globalThis.document={hidden:false,addEventListener:(t,fn)=>{if(t==="visibilitychange")listeners.push(fn);}};
          const canvas={width:128,height:128,classList:{toggle(){}},getContext:()=>({clearRect(){},drawImage(){}})};
          const {film}=await import("./film.js");
          const f=film(canvas,{watched:()=>true,shown(){}});
          await f.use("hero");
          const reduced=requests;
          calm.matches=false;
          await calm.change();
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
          console.log(JSON.stringify({reduced,playing:f.playing(),visibleTimers,afterTickHidden,afterVisHidden,resumed:timers.size}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out, {"reduced": 0, "playing": "idle", "visibleTimers": 1, "afterTickHidden": 0, "afterVisHidden": 0, "resumed": 1})

    def test_overview_js_sends_have_and_draws_a_long_list_in_parts(self):
        stubs = {
            "overview.js": STATIC/"overview.js",
            "lang.js": 'export const many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": search_helper()+'export const calls=[]; export async function api(p,m="GET",d=null,h={}){calls.push([p,m,h]); if(globalThis.hold)return hold(); return h["X-Have"]?{at:1020,stamp:h["X-Have"],same:true}:{at:1000,stamp:"a".repeat(64),working:2,agents:2,helpers:{},spaces:[{space:"host",questions:0,counts:{working:2},total:2,working:[],yours:0,calls:[],today:0,finished:[],stuck:0,stops:[],unsure:0,items:[],crew:{rows:[],total:0,idle:0,told:0,ais:{},efforts:{},lead:null}}]};} export const scrollStrip=()=>{}, age=()=>"1 s ago", esc=x=>String(x??""), when=()=>"now", hours=String;',
            "attention.js": "export const decisionCounts=()=>({});",
            "faces.js": 'export const face=()=>{globalThis.faces++;return "";};',
            "floating.js": 'export const sayThis=()=>"";',
            "places.js": 'export const reportLinks=()=>{globalThis.links++;return "";};', "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";',
            "rules.js": 'export const controllerStatus=()=>({state:"idle"});',
            "targets.js": 'export const providers=[], targets=[{id:"host",kind:"controller",title:"Host"}];',
            "shown.js": 'export const alsoCalled=()=>"", inChinese=()=>"", toRead=x=>x;',
        }
        entry = """
          Date.now=()=>1005000;
          let interval;globalThis.setInterval=fn=>interval=fn;
          globalThis.localStorage={getItem:()=>null,setItem(){}};
          let writes=0, bounds=0;
          const listeners={}, tasksCount={textContent:""}, tasksButton={title:"",setAttribute(){writes++;}};
          const hosted={addEventListener(){}};
          const body={parentElement:{scrollTop:0,getBoundingClientRect:()=>{bounds++;return {top:0};}},children:[],classList:{toggle(){}},
            insertBefore(n){this.children.push(n);},querySelectorAll:()=>[],contains:()=>false};
          const input={};
          const root={className:"",innerHTML:"",isConnected:true,addEventListener(t,f){this[t]=f;},
            querySelector:s=>s===".ov-body"?body:input};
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
          const initialLabelWrites=writes;
          for(const fn of listeners.workstatus||[])fn();
          const count=String(tasksCount.textContent);
          writes=0;
          document.hidden=true;interval();document.hidden=false;
          interval();await new Promise(r=>setImmediate(r));
          // Each request takes longer than a poll period. Then the next two complete in reverse order.
          const pending=[],poll=listeners.visibilitychange.at(-1),seen=[];
          globalThis.hold=()=>new Promise(r=>pending.push(working=>r({working,agents:working,at:1000,spaces:[],helpers:{}})));
          root.isConnected=false;
          const idle=writes, atTop=bounds;
          const a=poll(),b=poll();
          pending[0](3);await a;seen.push(tasksCount.textContent);
          const c=poll();
          pending[2](5);await c;seen.push(tasksCount.textContent);
          pending[1](4);await b;seen.push(tasksCount.textContent);
          // Type before any list has arrived. Each group starts folded to ten rows.
          root.isConnected=true;
          const replies=[];
          globalThis.hold=()=>new Promise(resolve=>replies.push(resolve));
          globalThis.faces=globalThis.links=0;
          for(const value of ["r","ro","row"]){input.value=value;input.oninput();}
          const rows=n=>Array.from({length:n},(_,id)=>({id:String(id),title:"row "+id,at:id,group:"done",lane:"done"}));
          for(const reply of replies)reply({stamp:"ok",tasks:rows(400),items:rows(300)});
          await new Promise(r=>setImmediate(r));
          const cost=[replies.length,faces,links];
          globalThis.getSelection=()=>"";
          root.click({target:{closest:s=>s.includes("data-open")?{dataset:{open:"all/done"}}:null}});
          const full=body.children.find(n=>n.dataset.key==="all/done").innerHTML;
          console.log(JSON.stringify({day:String(new Date(Date.now()).setHours(0,0,0,0)/1000),atTop,cost,ordered:full.indexOf("row 399")>=0&&full.indexOf("row 399")<full.indexOf("row 0"),idle,initialLabelWrites,calls,count,seen:seen.map(Number)}));
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["atTop"], 0)
        self.assertTrue(out["ordered"])
        self.assertEqual(out["cost"], [1, 10, 10])
        self.assertEqual(out["calls"][0], ["overview", "GET", {"X-Day-Start": out["day"]}])
        self.assertEqual(out["calls"][1], ["overview", "GET", {"X-Day-Start": out["day"], "X-Given": "1", "X-Have": "a"*64}])
        self.assertEqual(out["count"], "2")
        self.assertEqual(out["seen"], [3,5,5])
        self.assertEqual(out["initialLabelWrites"], 1)
        self.assertEqual(out["idle"], 0)

    def test_ultra_js_guards_hidden_timer_updates_titles_in_place_and_sends_have(self):
        stubs = {
            "ultra.js": (STATIC/"ultra.js").read_text().replace("function rail(){", "function rail(){globalThis.rails++;")
            + "\nexport const retryPage=()=>again(epoch);export {checkProviders,load,diskNotice,dashboard,opened};export const selectTask=t=>{card=t;};",
            "lang.js": 'export const roundPercent=(n,d=0)=>n.toFixed(d),english=true, language="en", large=(n,f)=>String(f(n)), lower=s=>s, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), seatName=()=>{}, starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": search_helper()+"""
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
                return {space:"host",stamp:"s1",rows:globalThis.boardRows||[],total:0,prefs:{tools:[],pins:[],hidden:{},last:0}};
              }
            """,
            "rules.js": 'export const agentFor=()=>"Claude", controllerStatus=()=>({state:"idle"}), linkFor=()=>undefined, newSession=()=>"", sessionNote=()=>"", standingIn=()=>false, settingsRules=()=>document.createElement("details");',
            "targets.js": 'export const providers=[{id:"claude",maker:"claude",name:"Claude",bar:"Claude"},{id:"codex",maker:"codex",name:"Codex",bar:"Codex"}], targets=[{id:"host",kind:"controller",title:"Host",name:"Host controller"}];',
            "media.js": "export const richText=()=>{};",
            "chat.js": 'export const attachmentsBlock=()=>false, chat=()=>null, noteOf=()=>"", panelOf=()=>null, startChats=()=>{}, arrived=()=>Promise.resolve(), warm=()=>{};',
            "overview.js": 'export const agoText=()=>"", crewLine=()=>"", helpersBox=()=>"", helping=()=>0, removed=()=>[], showHelpers=()=>{}, startOverview=()=>{}, taskThread=()=>{}, tasksPage=()=>null, who=()=>"", attached=()=>false;',
            "attention.js": "export const decisionCounts=()=>({});",
            "ultra-host.js": "export const hostView=async()=>({});",
            "ultra-viewer.js": "export const dispose=()=>{}, thumbnails=()=>{}, viewer=()=>{};",
            "newproject.js": "export const newProject=()=>{};",
            "shift.js": "export const shiftDialog=async()=>{}, awayLine=()=>{};",
            "pictures.js": "export const picturesPage=async()=>null;",
            "asks.js": "",
            "putaway.js": "export const pushable=()=>{};",
            "chatlist.js": "export const askRemoval=()=>{},bringBack=()=>{},removedRows=()=>'',removedTitle=()=>'';",
            "prompts.js": "export const gate=()=>({}), promptSwitch=()=>[], tongue=()=>({}), tongueOf=()=>({});",
            "drafts.js": "export const all=()=>[], forget=()=>{}, kept=()=>true, read=()=>null, ready=Promise.resolve(), write=()=>{};",
            "backgrounds.js": "export const background=()=>{}, startBackgrounds=()=>{};",
            "faces.js": 'export const agentPath=``, avatar=()=>"", face=()=>"", picked=()=>"", seat=()=>{}, styleSheet=()=>new CSSStyleSheet();',
            "brief.js": 'export const briefCard=async()=>({data:{lines:{}},html:()=>""}), briefPage=async()=>null, freshly=()=>"";',
            "health.js": "export const healthPage=async()=>null;",
            "reports.js": "export const reportsPage=async()=>null;", "places.js": 'export const backTo=()=>{}, placeOf=()=>0, tabName=()=>"", settingsPath=()=>null;',
            "floating.js": 'export const closePath=``, sayThis=()=>"", startFloating=()=>({talk(){},settings(){},fresh:()=>false,head(){},page(){}});',
            "desktop.js": "export const startDesktop=()=>{};",
            "cloud.js": "export const cameBack=()=>{};",
            "settings.js": "export const startSettings=()=>()=>{};", "asked.js": "export const follow=()=>{},standing=()=>'';",
            "switcher.js": "export let paints=0; export const plusPath=``, startSwitcher=()=>({show(){},paint(){paints++;}});",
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
          globalThis.MutationObserver=class{observe(){}};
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
            querySelector:s=>["#hubRoom small","dialog[open]"].includes(s)?null:(els[s]||=makeEl()),
            querySelectorAll:()=>[],
            addEventListener:(t,fn)=>(docListeners[t]||=[]).push(fn),dispatchEvent(){}};
          globalThis.fetch=async(url)=>{
            if(url==="/controller/accounts")return new Response(JSON.stringify({at:now/1000,providers:[{id:"claude",state:"Signed in"},{id:"codex",state:"Signed in"}]}));
            return new Response(JSON.stringify({items:[]}));
          };
          const {retryPage,checkProviders}=await import("./ultra.js");
          const ui=await import("./ui.js");
          const sw=await import("./switcher.js");
          for(let i=0;i<50&&!(conn.children[0]?.title.includes("Signed in")&&conn.children[0]?.title.includes("80% left"));i++)await new Promise(r=>setImmediate(r));
          await new Promise(r=>setImmediate(r));
          await new Promise(r=>setImmediate(r));
          let changes=0;
          for(const id of ["#modelStates","#projectStates"])els[id]={set innerHTML(html){changes++;}};
          const every5=intervals.find(x=>x.ms===5000).fn;
          every5();
          let badgeWrites=0;
          for(const [id,key] of [["#reportCount","hidden"],["#briefs","title"],["#pendingButton","title"]]){
            let value=els[id][key];
            Object.defineProperty(els[id],key,{get:()=>value,set:v=>{value=v;badgeWrites++;}});
          }
          const firstWrites=changes;
          every5();
          const repeatWrites=changes-firstWrites, repeatBadge=badgeWrites;
          const t0=ui.tickCalls, r0=connRewrites, p0=sw.paints, title0=conn.children[0].title;
          const pulse=intervals.find(x=>x.ms===20000).fn;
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
          const paintsAfterPulse=sw.paints-p0,rewritesAfterPulse=connRewrites-r0;
          globalThis.rails=0;
          let redraws=0;
          for(const id of ["#list","#shelves","#strip"])Object.defineProperty(els[id],"innerHTML",{set(){redraws++;}});
          const before=ui.dashCalls.length;
          await Promise.all([pulse(),intervals.find(x=>x.ms===60000).fn()]);
          const minute=[ui.dashCalls.length-before,rails], repeatedLists=redraws;
          const replies=[],originalFetch=globalThis.fetch;
          globalThis.fetch=()=>new Promise(r=>replies.push(r));
          // The phone is two days fast. The account reply gives the server time.
          Date.now=()=>now+2*86400000;
          const first=checkProviders(),last=checkProviders();
          replies[1](new Response(JSON.stringify({at:now/1000,providers:[{id:"claude",state:"Current"}]}),
            {headers:{Date:new Date(now).toUTCString()}}));
          await last;
          replies[0](new Response("",{status:503}));
          await first;
          const latest=conn.children[0].title,changed=changes>firstWrites;
          const heat=els["#hardware"].innerHTML;
          globalThis.fetch=originalFetch;
          const tries=[];
          globalThis.setTimeout=(fn,ms)=>{if(ms===4000)tries.push(fn);};
          document.hidden=true;
          retryPage();
          const calls=ui.dashCalls.length;
          await tries.shift()();
          const hiddenRetry=ui.dashCalls.length-calls;
          const page=await import("./ultra.js");
          let stored="{}", saves=0;
          globalThis.localStorage={getItem:()=>stored,setItem(k,v){stored=v;saves++;}};
          await page.opened([]);
          const pending=[{id:"rain",state:"opening"}];
          await page.opened(pending);
          await page.opened(pending);
          stored="{}";  // Another window.
          await page.opened(pending);
          let link=null,notice="";
          els["#notice"]={querySelector:()=>link,append:a=>{link=a;},set textContent(v){notice=v;link=null;}};
          page.dashboard.issues=[{storage:true,title:"Low space"}];
          page.diskNotice();
          const initialLink=link?.textContent;
          page.selectTask({id:"A",revision:1});
          globalThis.boardRows=[{id:"A",revision:2}];
          await page.load("host");
          const warning=[initialLink,!!notice,link?.textContent,link?.href];
          console.log(JSON.stringify({repeatedLists,repeatBadge,saves,changed,firstWrites,repeatWrites,warning,title0,hiddenDelta,afterVisible,paintsAfterPulse,rewritesAfterPulse,
            dashCalls:ui.dashCalls,minute,hiddenRetry,latest,heat}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["repeatedLists"], 0)
        self.assertEqual(out["repeatBadge"], 0)
        self.assertEqual(out["saves"], 2)
        self.assertTrue(out["changed"])
        self.assertEqual([out["firstWrites"], out["repeatWrites"]], [2, 0])
        self.assertIn("80% left, read 10 s ago", out["title0"])
        self.assertIn("Current", out["latest"])
        self.assertIn("80% left", out["latest"])
        self.assertIn("50°", out["heat"])
        warning = " ⚠ Low disk space. Saving may stop. Check storage use."
        self.assertEqual(out["warning"], [warning, True, warning, "#storage"])
        self.assertEqual(out["hiddenRetry"], 0)
        self.assertEqual(out["minute"], [1,1])
        self.assertEqual(out["hiddenDelta"], [0, 0, 0])
        self.assertEqual((out["afterVisible"]["ticks"], out["afterVisible"]["rewrites"], out["afterVisible"]["paints"]), (1, 0, 1))
        self.assertIn("80% left, read 25 s ago", out["afterVisible"]["title"])
        self.assertEqual((out["paintsAfterPulse"], out["rewritesAfterPulse"]), (1, 0))
        self.assertEqual(out["dashCalls"][0], {"X-Short": "1"})
        self.assertEqual(out["dashCalls"][-1], {"X-Short": "1", "X-Have": "d"*64})

    def test_quote_stops_at_first_readable_line(self):
        out = run_node({
            "pieces.js": (STATIC/"pieces.js").read_text()+"\nexport {words};",
            "lang.js": "export const formats={},many=(n,a,b)=>n===1?a:b,tr=s=>s[0];",
            "shown.js": "export const ownFirst=x=>x,whenShown=()=>{};",
        }, r"""
          globalThis.document={documentElement:{lang:"en"}};
          const {words}=await import("./pieces.js");
          const original=String.prototype.replace;
          let rest=0;
          String.prototype.replace=function(...args){
            if(String(this)==="unused")rest++;
            return original.apply(this,args);
          };
          const quote=words({text:"**\n  First   line\nunused"});
          const file=words({text:"  ",files:[{name:"note.txt"}]});
          console.log(JSON.stringify({quote,file,rest}));
        """)
        self.assertEqual(out, {"quote": "First line", "file": "▤ note.txt", "rest": 0})

    def test_last_watch_closes_shared_connection(self):
        out = run_node({"lane.js": STATIC/"lane.js"}, """
          globalThis.setInterval=globalThis.setTimeout=()=>0;
          let connection;
          globalThis.fetch=async (path,options)=>{
            if(path!=="/controller/lane")return new Response(null,{status:202});
            connection=options.signal;
            return new Response(new ReadableStream({start(c){c.enqueue(new TextEncoder().encode("{}\\n"));}}));
          };
          const {stream}=await import("./lane.js");
          const a=new AbortController(),b=new AbortController();
          const watch=c=>stream("/controller/watch",{signal:c.signal}).catch(e=>e.name);
          const first=watch(a),second=watch(b);
          await new Promise(r=>setImmediate(r));
          a.abort();
          const afterOne=connection.aborted;
          b.abort();
          console.log(JSON.stringify([await first,await second,afterOne,connection.aborted]));
        """)
        self.assertEqual(out, ["AbortError", "AbortError", False, True])

    def restart_case(self, options):
        return run_node({
            "desktop.js": STATIC/"desktop.js",
            "lang.js": 'export const language="en",tr=s=>s[0];',
            "ui.js": "export const age=()=>0,api=()=>{};",
        }, """
          const opts=""" + json.dumps(options) + """;
          let button,installed=0,reason="",saved;
          Date.now=()=>1000;
          globalThis.window=globalThis;
          Object.defineProperty(globalThis,"navigator",{value:{userAgent:"agents-desktop/1.0"}});
          globalThis.document={documentElement:{dataset:{hub:"agents"}},addEventListener(){},
            createElement:()=>({firstChild:{},lastChild:{},setAttribute(){}}),querySelector:()=>({before:b=>button=b})};
          let unload,reply;
          globalThis.addEventListener=(name,fn)=>{if(name==="beforeunload")unload=fn;};
          globalThis.setTimeout=(fn,ms)=>{
            if(ms>0&&ms<1000)queueMicrotask(()=>{if(ms>=100)reply?.();fn();});
          };
          globalThis.location={hash:"#chat/map"};
          globalThis.sessionStorage={"agents-window":"tab",other:"skip",getItem(k){return this[k];}};
          globalThis.localStorage={getItem:()=>null,setItem(k,v){if(opts.full)throw Error();saved=JSON.parse(v);}};
          globalThis.BroadcastChannel=class{postMessage(data){
            if(data==="leaving"&&opts.busy)reply=()=>this.onmessage({data:{reason:"busy"}});
            if(data.reason)reason=data.reason;
          } constructor(){globalThis.line=this;}};
          if(!opts.small)globalThis.agentsUpdate={read:async()=>({state:"ready"}),install:async()=>++installed};
          const {startDesktop}=await import("./desktop.js");
          startDesktop({settle:async()=>!opts.blocked,waits:()=>opts.busy?"busy":"",keep:()=>!opts.unsaved,toast(){}});
          if(opts.quit){
            const event={defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}};
            unload(event);
            console.log(JSON.stringify(event.defaultPrevented));
          }else{
            if(opts.small)line.onmessage({data:"leaving"});
            else if(opts.double)await Promise.all([button.onclick(),button.onclick()]);
            else await button.onclick();
            if(installed&&!button.disabled)throw Error("can restart twice");
            console.log(JSON.stringify([installed,!!reason,saved?.items]));
          }
        """)

    def test_native_quit_or_reload_warns_in_either_window(self):
        for small in (True, False):
            for cause in ("full", "unsaved", "busy", "safe"):
                with self.subTest(small=small, cause=cause):
                    blocked = self.restart_case({"quit": True, "small": small, cause: True})
                    self.assertEqual(blocked, cause != "safe")

    def test_small_window_reports_unsaved_words(self):
        self.assertEqual(self.restart_case(dict(small=True, unsaved=True)), [0, True, None])

    def test_small_window_reports_failed_restart_save(self):
        self.assertEqual(self.restart_case(dict(small=True, full=True)), [0, True, None])

    def test_small_window_passes_on_hold(self):
        self.assertEqual(self.restart_case(dict(small=True, busy=True)), [0, True, None])

    def test_double_restart_respects_other_window(self):
        self.assertEqual(self.restart_case(dict(double=True, busy=True)), [0, False, None])
        self.assertEqual(self.restart_case(dict(double=True)), [1, False, {"agents-window": "tab"}])

    def test_restart_respects_other_window(self):
        self.assertEqual(self.restart_case(dict(busy=True)), [0, False, None])

    def test_restart_respects_local_hold(self):
        self.assertEqual(self.restart_case(dict(blocked=True)), [0, False, None])

    def test_restart_requires_storage(self):
        self.assertEqual(self.restart_case(dict(full=True)), [0, False, None])

    def test_restart_keeps_only_window_keys(self):
        self.assertEqual(self.restart_case({}), [1, False, {"agents-window": "tab"}])

    def timeline_case(self, scenario):
        stubs = {
            "timeline.js": STATIC/"timeline.js",
            "pieces.js": STATIC/"pieces.js",
            "lang.js": 'export const english=true, formats={time:{format:d=>"T"+new Date(d).getUTCHours()},second:{format:d=>"S"+d.toISOString()},day:{format:d=>"D"+d.getUTCDate()}}, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": "export const explainTerms=()=>null;",
            "media.js": "export const richText=(el,text,files)=>{el.textContent=text;el.files=files;}, words=t=>({firstChild:{appendData(){}},textContent:t});",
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
        """
        return run_node(stubs, entry+scenario)

    def test_complete_answer_survives_late_partial(self):
        self.assertEqual(self.timeline_case("""
          feed.live({turn:"t",message:{id:"a",role:"agent",text:"done",at:start}});
          feed.live({turn:"t",message:{id:"a",role:"agent",text:"draft",complete:false}});
          console.log(JSON.stringify(log.querySelector(".chat-turn").firstChild.children[1].textContent));
        """), "done")

    def test_renewed_file_key_replaces_old_link(self):
        self.assertEqual(self.timeline_case("""
          for(const key of ["old","new"])feed.live({turn:"t",message:{
            id:"a",role:"owner",text:"map",files:[{name:"map.txt",key}]}});
          console.log(JSON.stringify(log.querySelector(".chat-turn").firstChild.children[1].files[0].key));
        """), "new")

    def test_note_becomes_final_answer(self):
        self.assertEqual(self.timeline_case("""
          for(const final of [false,true])feed.live({turn:"m1",message:{
            id:"1",role:"agent",text:final?"done":"working",at:start,final}});
          const row=log.querySelector(".chat-item").firstChild;
          console.log(JSON.stringify([row.className,row.children[1].textContent,!!log.querySelector(".piece")]));
        """), ["bubble agent", "done", False])

    def test_failed_note_is_visible_and_leaves_the_question_open(self):
        out = self.timeline_case("""
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"Question",step:"seen",at:start,since:start,during:true}});
          feed.live({turn:"m2",message:{id:"2",role:"agent",by:"hub",notice:true,text:"Not delivered",at:start+1,final:false}});
          const before=[!!log.querySelector(".piece"),log.querySelector(".agent").textContent.includes("Not delivered"),
                        !!log.querySelector(".follows")];
          feed.live({turn:"m3",message:{id:"3",role:"agent",text:"Answer",at:start+2,final:true,answers:[1]}});
          console.log(JSON.stringify([...before,log.querySelector(".follows")?.textContent.includes("Question")]));
        """)
        self.assertEqual(out, [False, True, False, True])

    def test_late_owner_row_precedes_answer(self):
        self.assertEqual(self.timeline_case("""
          feed.live({turn:"m2",message:{id:"2",role:"agent",text:"yes",at:start,final:true}});
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"ready?",at:start,step:"seen",since:start}});
          console.log(JSON.stringify(log.children.filter(c=>c.className==="chat-item").map(c=>c.firstChild.className)));
        """), ["bubble owner", "bubble agent"])

    def test_a_handoff_never_asks_to_wait_and_the_answer_after_it_counts(self):
        # The turn it went into confirms it only at its end. A receipt that really is missing has its own line over the field.
        out = self.timeline_case("""
          feed.working(true);
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"next",step:"sent",during:true,at:start,since:start}});
          const before=said();
          feed.live({turn:"m2",message:{id:"2",role:"agent",text:"yes",final:true,answers:[1],at:start+1}});
          console.log(JSON.stringify([before,said()]));
        """)
        self.assertEqual(out[0], "Delivered · will answer after the current work")
        self.assertIn("answer ↓", out[1])

    def test_answer_at_delivery_is_not_early(self):
        self.assertEqual(self.timeline_case("""
          feed.live({turn:"m1",message:{id:"1",role:"owner",text:"ready?",at:start,step:"seen",since:start}});
          feed.live({turn:"m2",message:{id:"2",role:"agent",text:"yes",at:start,final:true}});
          console.log(JSON.stringify([!!log.querySelector(".follows"),!!log.querySelector(".own")]));
        """), [False, False])

    def test_chat_reader_day_link_excerpt_and_place(self):
        out = run_node({"chat-history.js": STATIC/"chat-history.js", "lang.js": STATIC/"lang.js",
                        "chat.js": "export const panelOf=()=>new EventTarget(), readChat=(...args)=>globalThis.read(...args);"}, r"""
          process.env.TZ="America/Los_Angeles";
          function node(tag){
            return Object.assign(new EventTarget(),{tag,children:[],dataset:{},isConnected:true,scrollTop:0,value:"",
              append(x){this.children.push(x);if(typeof x==="object")x.parentNode=this;},
              replaceChildren(){this.children=[];this.scrollTop=0;},blur(){},focus(){},remove(){},
              getBoundingClientRect(){
                const top=this.parentNode?this.parentNode.children.indexOf(this)*100-this.parentNode.scrollTop:0;
                return {top,bottom:top+400};
              }});
          }
          globalThis.document={documentElement:{lang:"en"},createElement:node};
          globalThis.location={origin:"https://example.test",pathname:"/ultra"};
          const nodes=new Map(),get=s=>{if(!nodes.has(s))nodes.set(s,node(s));return nodes.get(s);};
          const root=get(".chat-history"),sheet=node("sheet"),list=get(".matches"),view=get(".passage"),copy=get(".copy-part");
          root.querySelector=get;sheet.open=true;
          node("div").append(copy);
          const written=[];
          Object.defineProperty(globalThis,"navigator",{value:{clipboard:{writeText:t=>written.push(t)}}});
          const midnight=new Date("2026-11-01T00:00:00").getTime(),calls=[];
          globalThis.read=async(target,q)=>{
            calls.push([target,q]);
            if(!q.around)return {rows:[{id:"100",at:midnight,text:"<sample>"}]};
            return {earlier:true,later:true,rows:Array.from({length:25},(_,i)=>{
              const n=Number(q.around)+i-12;
              return {id:String(n),at:n<100?midnight-1:midnight,role:"owner",text:"<line "+n+">"};
            })};
          };
          const {openHistory}=await import("./chat-history.js");
          await openHistory({target:"host",sheet,panel:root,modal(){}});
          get("[type=date]").value="2026-11-01";get("[type=search]").value="line";
          await get("form").onsubmit({preventDefault(){}});
          list.scrollTop=73;await list.children[0].onclick();
          const items=()=>view.children.filter(e=>e.tag==="article"),found=items().find(e=>e.className==="found");
          const headings=view.children.filter(e=>e.tag==="h3").length;
          await found.children[0].children[1].onclick();
          for(const item of [items()[13],found]){
            const field=item.children[0].children[0].children[0];field.checked=true;field.onchange();
          }
          await copy.onclick();
          view.scrollTop=0;
          const was=items()[0].getBoundingClientRect().top;
          await view.children[0].onclick();
          const moved=items()[12].getBoundingClientRect().top-was,kept=items().length;
          get(".back-results").onclick();
          console.log(JSON.stringify({headings,moved,kept,written,calls,place:list.scrollTop}));
        """)
        self.assertEqual(out["calls"][1], ["host", {"find": "line", "start": "1793516400000",
                                                   "end": "1793606400000", "before": ""}])
        self.assertEqual(out["calls"][2:], [["host", {"around":"100"}], ["host", {"around":"88"}]])
        self.assertEqual((out["headings"],out["moved"],out["kept"],out["place"]), (2,0,25,73))
        link, text = out["written"]
        self.assertEqual(link, "https://example.test/ultra#chat/host/100")
        self.assertEqual([s for s in text.splitlines() if s.startswith("<")], ["<line 100>", "<line 101>"])

    def test_earlier_page_preserves_the_visible_note_inside_an_open_fold(self):
        out = self.timeline_case("""
          const note=n=>({id:"m"+n,messages:[{id:String(n),role:"agent",final:false,text:"note"+n,at:start+n}]});
          feed.page({turns:[note(3),note(4),note(5)],cursor:"earlier"});
          const fold=log.querySelector(".piece"),body=fold.querySelector(".piece-notes");
          fold.open=true;
          log.scrollHeight=900;log.scrollTop=100;
          welcome.getBoundingClientRect=()=>({top:0,bottom:0});
          fold.getBoundingClientRect=()=>({top:-log.scrollTop,bottom:400-log.scrollTop});
          for(const item of body.children)item.getBoundingClientRect=()=>{
            const top=40+body.children.indexOf(item)*50-log.scrollTop;
            return {top,bottom:top+50};
          };
          const visible=body.children[1],before=visible.getBoundingClientRect().top;
          feed.page({turns:[note(1),note(2)]},true);
          console.log(JSON.stringify([visible.getBoundingClientRect().top-before,fold.open,body.children.length]));
        """)
        self.assertEqual(out, [0, True, 5])

    def test_reading_late_in_a_long_chat_needs_few_layout_reads(self):
        out = self.timeline_case("""
          let reads=0;
          welcome.getBoundingClientRect=()=>({top:0,bottom:0});
          for(let i=0;i<12000;i++){
            const item=makeEl("div");
            item.getBoundingClientRect=()=>{reads++;return {top:i-11989,bottom:i-11988};};
            log.append(item);
          }
          log.scrollHeight=12000;log.scrollTop=11000;
          feed.began(start);
          console.log(JSON.stringify(reads));
        """)
        self.assertLess(out, 20)

    def test_note_before_later_question_keeps_its_place(self):
        self.assertEqual(self.timeline_case("""
          feed.live({turn:"m1",message:{id:"1",role:"agent",text:"checking",final:false,at:start}});
          feed.live({turn:"m2",message:{id:"2",role:"owner",text:"more",at:start+1,since:start+2,step:"seen"}});
          console.log(JSON.stringify(log.children.slice(-2).map(c=>c.className.split(" ")[0])));
        """), ["piece", "chat-item"])

    def test_new_session_line_separates_prior_work(self):
        self.assertEqual(self.timeline_case("""
          feed.began(start);
          for(const id of ["1","2"])feed.live({turn:"m"+id,message:{
            id,role:"agent",text:"done",final:true,at:start+Number(id)-2}});
          if(!log.querySelector(".new-session").textContent)throw Error("missing session time");
          console.log(JSON.stringify(log.children.slice(-3).map(c=>c.className)));
        """), ["chat-item", "new-session", "chat-item"])

    def test_answer_quotes_only_known_questions(self):
        self.assertEqual(self.timeline_case("""
          for(const id of ["1","2"])feed.live({turn:"m"+id,message:{
            id,role:"owner",text:"ask"+id,step:"seen",at:start,since:start+Number(id)}});
          feed.live({turn:"m3",message:{id:"3",role:"agent",text:"yes",at:start+1,final:true,answers:[1]}});
          const list=log.querySelector(".follows");
          console.log(JSON.stringify([list.children.length,list.textContent.includes("ask1"),list.textContent.includes("ask2")]));
        """), [3, True, False])

    # Marks of the owner's messages below, by number. "" is none.
    MARKS = """
          const ask=(n,more)=>feed.live({turn:"m"+n,message:{id:String(n),role:"owner",text:"ask"+n,step:"seen",at:start+n*10,since:start+n*10+1,...more}});
          const say=(n,more)=>feed.live({turn:"m"+n,message:{id:String(n),role:"agent",text:"text"+n,at:start+n*10,final:false,...more}});
          const marks=()=>log.children.filter(el=>el.querySelector(".owner")).map(el=>el.querySelector(".said")?.textContent||"");
          const last=()=>log.children.filter(el=>el.querySelector(".agent")).at(-1);
    """

    def test_two_questions_and_an_answer_to_one(self):
        out = self.timeline_case(self.MARKS+"""
          feed.working(true);ask(1);ask(2,{during:true});say(3,{open:true,answers:[1]});
          const during=marks();
          feed.working(false);say(4,{final:true,answers:[]});
          const ended=[marks(),last().querySelector(".follows")?.textContent||"",!!last().querySelector(".own")];
          // The other one stays open through later work, until something names it.
          ask(5);say(6,{final:true,answers:[5]});say(7,{final:true,answers:[]});
          const later=marks();
          ask(8);say(9,{final:true,answers:[2,8]});
          console.log(JSON.stringify([during,ended,later,marks()]));
        """)
        after = "May not be answered yet · See what came after ↓"
        self.assertEqual(out[0][0], "See the answer ↓")
        self.assertIn("Seen", out[0][1])
        self.assertEqual(out[1:], [[["See the answer ↓", after], "", False], ["See the answer ↓", after, ""], ["See the answer ↓"]*2+["", "See the answer ↓"]])

    def test_an_answer_that_names_no_message_clears_none(self):
        out = self.timeline_case(self.MARKS+"""
          ask(1);ask(2);ask(3);say(4,{final:true,answers:[]});
          const [head,...rows]=last().querySelector(".follows").children.map(li=>li.textContent);
          const before=[marks(),head,rows.length,!!last().querySelector(".own")];
          // The answer changes: now it is known what it was for.
          say(4,{final:true,answers:[1,3]});
          console.log(JSON.stringify([before,marks(),last().querySelector(".follows").textContent.includes("ask2")]));
        """)
        after = "May not be answered yet · See what came after ↓"
        self.assertEqual(out, [[[after]*3, "Written after these 3 messages. It does not say which one it answers", 3, False], ["See the answer ↓", after, "See the answer ↓"], False])

    def test_three_messages_answered_in_one_text_and_a_decision(self):
        out = self.timeline_case(self.MARKS+"""
          ask(1);ask(2);ask(3);ask(4,{text:"[DECISION] 7: yes"});say(5,{final:true,answers:[1,2,3]});
          const list=last().querySelector(".follows");
          console.log(JSON.stringify([marks(),list.children.length,list.textContent.includes("DECISION")]));
        """)
        self.assertEqual(out, [["See the answer ↓"]*3+[""], 4, False])

    def test_pieces_leave_completed_exchanges_alone_until_an_older_row_changes(self):
        out = self.timeline_case("""
          const row=n=>({id:"m"+n,messages:[{id:String(n),at:start+n,text:"row"+n,
            ...n%3===1?{role:"owner",step:"seen",since:start+n}:{role:"agent",final:n%3===0,...n%3===0&&{answers:[n-2]}}}]});
          feed.page({turns:Array.from({length:300},(_,i)=>row(i+1))});
          const fold=log.querySelector(".piece");
          fold.open=true;
          let visits=0;
          const answers=log.children.filter(el=>el.firstChild?.className==="bubble agent");
          for(const answer of answers){
            const label=answer.firstChild.firstChild,find=label.querySelector;
            label.querySelector=function(s){visits++;return find.call(this,s);};
          }
          for(let n=301;n<=330;n++){
            if(n%3===1)feed.working(true);
            feed.live({turn:"m"+n,message:row(n).messages[0]});
            if(n%3===0)feed.working(false);
          }
          const before=[answers.length,visits,fold===log.querySelector(".piece"),fold.open];
          feed.live({turn:"m1",message:{...row(1).messages[0],during:true,text:"updated"}});
          const fixed=answers[0].querySelector(".follows")?.textContent.includes("updated");
          globalThis.cancelAnimationFrame=()=>{};
          feed.clear();
          feed.page({turns:[row(1),row(2),row(3)]});
          console.log(JSON.stringify([before,fixed,log.children.slice(2).map(el=>el.className)]));
        """)
        self.assertEqual(out, [[100, 0, True, True], True, ["chat-item", "piece", "chat-item"]])

    def test_pieces_keep_delayed_questions_and_the_following_answer(self):
        out = self.timeline_case("""
          const answer=n=>feed.live({turn:"m"+n,message:{id:String(n),role:"agent",at:start+n,text:"reply"+n,final:true,answers:n===4?[2]:[]}});
          answer(1);
          feed.live({turn:"m2",message:{id:"2",role:"owner",step:"seen",at:start+2,since:start+4,during:true,text:"late"}});
          for(const n of [3,4,5,6])answer(n);
          const answers=log.children.filter(el=>el.firstChild?.className==="bubble agent");
          console.log(JSON.stringify([!!answers[1].querySelector(".follows")?.textContent.includes("late"),
            answers[2].querySelector(".follows")?.textContent.includes("late"),
            !!answers[3].querySelector(".own"),!!answers[4].querySelector(".own")]));
        """)
        self.assertEqual(out, [False, True, False, True])

    def test_pieces_session_divider_follows_a_note_that_becomes_an_answer(self):
        out = self.timeline_case("""
          const push=(n,final)=>feed.live({turn:"m"+n,message:{id:String(n),role:"agent",at:start+n,text:"row"+n,final}});
          const order=()=>log.children.slice(2).map(el=>el.className);
          feed.began(start+3);
          push(1,true);push(2,false);push(3,false);push(3,true);
          const changed=order();
          push(4,true);
          const continued=order();
          feed.began(start+2);
          console.log(JSON.stringify([changed,continued,order()]));
        """)
        expected = ["chat-item", "piece", "new-session", "chat-item"]
        self.assertEqual(out, [expected, expected+["chat-item"], ["chat-item", "new-session", "piece", "chat-item", "chat-item"]])

    def test_a_sent_message_stands_at_once_and_only_once(self):
        out = self.timeline_case("""
          const row=(n,role,text,more)=>feed.live({turn:"m"+n,message:{id:String(n),role,text,at:start+n,...more}});
          const texts=()=>log.children.slice(2).map(el=>el.querySelector(".bubble")?.children[1].textContent||el.className);
          row(1,"agent","before",{final:true});
          feed.accepted("m3","mine","");
          const sent=texts();
          row(2,"agent","in between",{final:true});
          const between=texts();
          row(3,"owner","mine",{step:"stored"});
          const kept=texts();
          // The watch was faster than the answer to the sending.
          row(4,"owner","next",{step:"stored"});
          feed.accepted("m4","next","");
          console.log(JSON.stringify([sent,between,kept,texts()]));
        """)
        kept = ["before", "in between", "mine"]
        self.assertEqual(out, [["before", "mine"], kept, kept, kept+["next"]])

    def test_pieces_schedules_soon_and_long_marks_with_real_timeline(self):
        out = self.timeline_case("""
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
          // A long turn in time order, then a delayed message between the first two.
          let reads=0,layouts=0;
          const create=document.createElement;
          log.getBoundingClientRect=()=>{layouts++;return {top:0};};
          document.createElement=tag=>{
            const el=create(tag);
            if(tag==="div")Object.defineProperty(el.dataset,"stamp",{
              get(){reads++;return this.at;},set(v){this.at=v;}
            });
            return el;
          };
          const messages=Array.from({length:2000},(_,i)=>({id:"r"+i,role:"agent",text:"row",at:now+2*i}));
          feed.live({turn:"run",messages});
          const ordered=[reads,layouts];
          feed.live({turn:"run",message:{id:"late",role:"agent",text:"late",at:now+1}});
          const rows=log.querySelector(".chat-turn").children;
          const order=[rows.length,...rows.slice(0,3).map(row=>row.dataset.stamp-now)];
          console.log(JSON.stringify({ordered,order,stopped,initial,hiddenTimers,whileHidden,afterSoon,afterSeen,whileBusy,backIdle,afterLong}));
        """)
        self.assertEqual(out["order"], [2001,0,1,2])
        self.assertEqual(out["ordered"], [0,1])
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
            "ultra.js": (STATIC/"ultra.js").read_text()+"\nexport {route};",
            "lang.js": 'export const roundPercent=(n,d=0)=>n.toFixed(d),english=true, language="en", large=(n,f)=>String(f(n)), lower=s=>s, many=(n,a,b)=>n===1?a:b, say=x=>String(x??""), seatName=()=>{}, starter=x=>x||"", tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b);',
            "ui.js": search_helper()+"""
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
            "rules.js": 'export const agentFor=()=>"Claude", controllerStatus=()=>({state:"idle"}), linkFor=()=>undefined, newSession=()=>"", sessionNote=()=>"", standingIn=()=>false, settingsRules=()=>document.createElement("details");',
            "targets.js": 'export const providers=[{id:"claude",maker:"claude",name:"Claude",bar:"Claude"}], targets=[{id:"host",kind:"controller",title:"Host",name:"Host controller"}];',
            "media.js": "export const richText=()=>{};",
            "chat.js": 'export const attachmentsBlock=()=>false, chat=()=>null, noteOf=()=>"", panelOf=()=>null, startChats=()=>{}, arrived=()=>Promise.resolve(), warm=()=>{};',
            "overview.js": 'export const agoText=()=>"", crewLine=()=>"", helpersBox=()=>"", helping=()=>0, removed=()=>[], showHelpers=()=>{}, startOverview=()=>{}, taskThread=()=>{}, tasksPage=()=>null, who=()=>"", attached=()=>false;',
            "attention.js": "export const decisionCounts=()=>({});",
            "ultra-host.js": "export const hostView=async()=>({});",
            "ultra-viewer.js": "export const dispose=()=>{}, thumbnails=()=>{}, viewer=()=>{};",
            "newproject.js": "export const newProject=()=>{};",
            "shift.js": "export const shiftDialog=async()=>{}, awayLine=()=>{};",
            "pictures.js": "export const picturesPage=async()=>null;",
            "asks.js": "",
            "putaway.js": "export const pushable=()=>{};",
            "chatlist.js": "export const askRemoval=()=>{},bringBack=()=>{},removedRows=()=>'',removedTitle=()=>'';",
            "prompts.js": "export const gate=()=>({}), promptSwitch=()=>[], tongue=()=>({}), tongueOf=()=>({});",
            "drafts.js": "export const all=()=>[], forget=()=>{}, kept=()=>true, read=()=>null, ready=Promise.resolve(), write=()=>{};",
            "backgrounds.js": "export const background=()=>{}, startBackgrounds=()=>{};",
            "faces.js": 'export const agentPath=``, avatar=()=>"", face=()=>"", picked=()=>"", seat=()=>{}, styleSheet=()=>new CSSStyleSheet();',
            "brief.js": 'export const briefCard=async()=>({data:{lines:{}},html:()=>""}), briefPage=async()=>null, freshly=()=>"";',
            "health.js": "export const healthPage=async()=>null;",
            "places.js": 'export const backTo=()=>{}, placeOf=()=>0, tabName=()=>"Reports", settingsPath=()=>null;',
            "reports.js": 'export let hooks=null; export const reportsPage=async o=>{hooks=o;return {className:""};};',
            "floating.js": 'export const closePath=``, sayThis=()=>"", startFloating=()=>({talk(){},settings(){},fresh:()=>false,head(){},page(){}});',
            "desktop.js": "export const startDesktop=()=>{};",
            "cloud.js": "export const cameBack=()=>{};",
            "settings.js": "export const startSettings=()=>()=>{};", "asked.js": "export const follow=()=>{},standing=()=>'';",
            "switcher.js": "export const plusPath=``, startSwitcher=()=>({show(){},paint(){}});",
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
          globalThis.MutationObserver=class{observe(){}};
          globalThis.matchMedia=()=>({matches:true,onchange:null});
          globalThis.localStorage={getItem:()=>null,setItem(){}};
          globalThis.sessionStorage={getItem:()=>null,setItem(){},removeItem(){}};
          globalThis.location={hash:"#briefing",pathname:"/ultra",reload(){}};
          let back,hashchange;
          globalThis.history={
            pushState(state,_,hash){back={state:this.state,hash:location.hash};this.state=state;location.hash=hash;},
            replaceState(state){this.state=state;}
          };
          globalThis.addEventListener=(type,fn)=>{if(type==="hashchange")hashchange=fn;};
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
          const previous=rep.hooks;
          location.hash="#briefing/decide";
          await (await import("./ultra.js")).route();
          const decisions=rep.hooks;
          decisions.decide.waiting(1,{host:1});
          location.hash="#briefing/reports";
          await (await import("./ultra.js")).route();
          rep.hooks.unread(3,{host:3});
          previous.unread(4,{host:4});
          decisions.decide.waiting(2,{host:2});
          const counts=[els["#reportCount"].textContent,els["#decisionCount"].textContent,document.title];
          els["#find"].value="Host";
          els["#list"].scrollTop=87;
          els["#list [data-go]"]={dataset:{go:"tasks"}};
          els["#find"].onkeydown({key:"Enter",preventDefault(){}});
          await new Promise(r=>setImmediate(r));
          const closed=els[".find"].hidden;
          els["#list"].scrollTop=0;
          location.hash=back.hash;history.state=back.state;
          await hashchange({type:"hashchange"});
          const restored=[closed,els[".find"].hidden,els["#find"].value,els["#list"].scrollTop];
          history.state=null;location.hash="#tasks";
          await hashchange({type:"hashchange"});
          restored.push(els[".find"].hidden);
          location.hash=back.hash;history.state=back.state;
          await hashchange({type:"hashchange"});
          els["#searchOpen"].onclick();  // Dismiss the restored search.
          await els["#pendingButton"].onclick();
          location.hash=back.hash;history.state=back.state;
          await hashchange({type:"hashchange"});
          restored.push(els[".find"].hidden,els["#find"].value);
          console.log(JSON.stringify({afterOverride,afterNext,dashCalls,afterSlow,counts,restored}));
          process.exit(0);
        """
        out = run_node(stubs, entry)
        self.assertEqual(out["restored"], [True,False,"Host",87,True,True,""])
        self.assertEqual(out["afterOverride"], "0")
        self.assertEqual(out["afterNext"], "1")
        self.assertEqual(out["afterSlow"], "3")
        self.assertEqual(list(map(str, out["counts"][:2])), ["3", "1"])
        self.assertTrue(out["counts"][2].startswith("(1) "))
        self.assertEqual(out["dashCalls"], [
            {"X-Short": "1"},
            {"X-Short": "1", "X-Have": "S0"},
            {"X-Short": "1"},
            {"X-Short": "1", "X-Have": "S1"},
        ])


class OverviewAndDashboardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()  # The short name of a folder on Windows is not the one that a board is read by.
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
        path = self.root/ident/overview.extra(ident).board
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(board))
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES(?,?,?,1,'','','',0,'open',?,?,?,?)", (ident, title, ident, NOW, self.login, NOW, NOW))

    def test_board_reads_share_connections_and_expire_without_a_write(self):
        for name in ("red", "green", "blue"):
            self.add_project(name, name.title(), {"tasks": [], "events": []})
        with patch("time.time", return_value=NOW):
            todos.add(self.store, self.login, ["Check"])
            todos.change(self.store, self.login, "done", ["T1"])
        with (targets.TARGETS.attached(self.store, self.root),
              patch.object(overview, "workspaces", return_value=("host", "red", "green", "blue")),
              patch.object(crew.workers, "current", return_value=()),
              patch.object(overview.workers, "current", return_value={}),
              patch.object(helpers, "folder", return_value=None),
              patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened):
            first = overview.summary(self.store, self.cfg, NOW)
            self.assertEqual({r["space"]:r["problem"] for r in first["spaces"] if "problem" in r}, {})
            with self.subTest("card batch"):
                self.assertLessEqual(opened.call_count, 6)
            with patch.object(todos, "board", wraps=todos.board) as read:
                self.assertEqual(len(overview.read(self.store, self.cfg, "host", NOW+1)[0]), 1)
                with self.subTest("same file"):
                    read.assert_not_called()
            self.assertFalse(overview.read(self.store, self.cfg, "host", NOW+overview.RECENT+1)[0])
            self.assertTrue(overview.read(self.store, self.cfg, "host", NOW+overview.RECENT+1,
                                          [{"space": "host", "task": "T1"}])[0])
            todos.add(self.store, self.login, ["Another"])
            self.assertEqual(len(overview.read(self.store, self.cfg, "host", NOW)[0]), 2)
            opened.reset_mock()
            code, result = self.http("/api/ultra/host/index")
            self.assertEqual((code, result["total"]), (200, 2))
            self.assertLessEqual(opened.call_count, 3)  # Includes creating preferences.
            self.assertIsNone(getattr(self.store.reading, "db", None))
            # Another device of the same reader needs the rows, with fresh preferences.
            with patch.object(overview.collaboration, "linked", wraps=overview.collaboration.linked) as linked:
                again = self.http("/api/ultra/host/index")[1]
                self.assertEqual(again["rows"], result["rows"])
                self.assertEqual(linked.call_count, 0)
                todos.add(self.store, self.login, ["Updated"])
                self.assertEqual(self.http("/api/ultra/host/index")[1]["total"], 3)
                self.assertEqual(linked.call_count, 1)

    def test_asset_batch_checks_only_the_requested_file_and_rejects_replacements(self):
        def read(path):
            request = f"GET {path} HTTP/1.1\r\nHost: localhost\r\nTailscale-User-Login: {self.login}\r\n\r\n"
            sock = MemorySocket(request.encode())
            server.Handler(sock, ("local", 0), SimpleNamespace(cfg=self.cfg, store=self.store))
            return bytes(sock.response).split(b"\r\n\r\n", 1)
        with patch.multiple(server, STATIC=self.root, OWN=self.root/"private"):
            script = self.root/"ultra.js"
            script.write_text("one")
            path = "/v/"+server.build()+"/ultra.js"
            with patch.object(server, "code", wraps=server.code) as scans:
                self.assertIn(b"immutable", read(path)[0])
                replacement = self.root/"new"
                replacement.write_text("two")
                replacement.replace(script)
                header, body = read(path)
                self.assertEqual(body, b"two")
                self.assertIn(b"no-store", header)
                scans.assert_not_called()

    def test_a_new_page_never_gets_rows_from_a_rolled_back_change(self):
        from hub import ultra
        with patch("time.time", return_value=NOW):
            todos.add(self.store, self.login, ["First"])
        with self.store.db(True) as db:
            db.execute("UPDATE todos SET title='Draft' WHERE id=1")
            db.execute("INSERT INTO todo_log(todo,state,who,note,at,actor) VALUES(1,'','','Rename',?,'test')", (NOW,))
            rows = ultra.index_rows(self.store, self.cfg, self.login, "host", NOW, None)[1]
            self.assertEqual(rows[0]["title"], "Draft")
            db.rollback()
        # A real edit reuses the aborted log id.
        todos.change(self.store, self.login, "note", ["T1"], title="Saved")
        code, page = self.http("/api/ultra/host/index")
        self.assertEqual(code, 200)
        self.assertEqual(page["rows"][0]["title"], "Saved")

    def test_short_brief_matches_the_card_without_reading_detail(self):
        from hub import briefs
        with (targets.TARGETS.attached(self.store, self.root),
              patch.object(crew.workers, "current", return_value=()),
              patch.object(overview.workers, "current", return_value={}),
              patch.object(helpers, "folder", return_value=None),
              patch("time.time", return_value=NOW)):
            todos.add(self.store, self.login, ["First task"])
            for written in (False, True):
                if written:
                    with self.store.db(True) as db:
                        db.execute("""INSERT INTO briefs VALUES(NULL,'host','Sample','["Here"]','["Next"]',
                                    '[]','[]','[]',?,?,?,'key')""", (NOW-900, NOW-800, self.login))
                path = "/api/brief/host"
                code, full = self.http(path)
                self.assertEqual(code, 200)
                with (patch.object(briefs, "versions", wraps=briefs.versions) as versions,
                      patch.object(briefs, "work", wraps=briefs.work) as work):
                    code, card = self.http(path, ["X-Short: 1"])
                    self.assertEqual(code, 200)
                    for key in ("space", "lines", "behind", "running", "questions"):
                        self.assertEqual(card[key], full[key])
                    self.assertEqual(bool(card["brief"]), written)
                    self.assertEqual((versions.call_count, work.call_count), (0, int(not written)))
                    self.assertNotIn("work", card)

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
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES('host','Weekly report','All good','[]','usage','[]',?,?,?)",
                       (NOW-150, self.login, "d1"))
        todos.add(self.store, self.login, ["Host task"], message=m1)
        todos.change(self.store, self.login, "start", ["T1"], message=m4)
        with self.store.db(True) as db:
            db.execute("UPDATE todos SET at=?,started=?,changed=? WHERE id=1", (NOW, NOW, NOW))
            db.execute("UPDATE todo_log SET at=? WHERE todo=1", (NOW,))

        # alignment.linked("host") must not scan seat_messages, and overview.hub() must seek marks by seat and time.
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
                sql, = [q for q in self.store.sql if q.startswith("SELECT m.id,m.at,n.understood")]
                details = " ".join(r["detail"] for r in db.execute("EXPLAIN QUERY PLAN "+sql))
                self.assertIn("seat_voice_at", details)
                self.assertIn("todo_messages (message=?)", details)
                self.assertEqual(details.count("origin_messages (space=? AND message=?"), 2, details)
                sql, = [q for q in self.store.sql if q.startswith("SELECT task,message FROM task_origins") and "message IN (" in q]
                self.assertIn("origin_messages (space=? AND message=?)", " ".join(r["detail"] for r in db.execute("EXPLAIN QUERY PLAN "+sql)))
            self.assertEqual(todo_board.call_count, 1)
            self.assertEqual(asks_naming.call_count, 1)
            host_card = next(s for s in first["spaces"] if s["space"] == "host")
            self.assertEqual([(i["kind"], i["title"]) for i in host_card["items"]], [("mark", "Checked backups")])
            # Full hub() excludes m1 (todo origin) and m4 (todo_log tied to T1), keeps m3 note, report, and m2 plan.
            self.assertEqual([(i["kind"], i["title"]) for i in overview.hub(self.store, NOW+10)],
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

    def test_small_board_poll_accepts_gzip(self):
        request = ("GET /api/ultra/host/index HTTP/1.1\r\nHost: localhost:8190\r\n"
                   f"Tailscale-User-Login: {self.login}\r\nAccept-Encoding: gzip\r\n\r\n")
        sock = MemorySocket(request.encode())
        server.Handler(sock, ("local", 0), SimpleNamespace(cfg=self.cfg, store=self.store))
        head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
        self.assertIn(b"Content-Encoding: gzip", head)
        self.assertEqual(json.loads(gzip.decompress(body))["space"], "host")

    def test_short_dashboard_skips_heavy_fields_preserves_blockers_and_checks_stamp(self):
        snap = {
            "hardware": {"at": NOW, "gpus": [{"memory": 24576}, {"memory": 8192}], "boots": [],
                         "monitor": {"latest": {"at": NOW, "cpu_temp_c": 50, "gpu_temp_c": 45, "gpu_mem_mib": 4096},
                                     "history": [{"at": NOW-10, "cpu_temp_c": 49}]}, "uptime": 12345},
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
        expected = {"at", "hardware", "issues", "quota", "payer", "build", "code", "revision", "opening", "away", "reports", "asks", "spaces", "desks", "stamp"}
        if machine.LACKS:
            self.assertEqual(short["lacks"], machine.LACKS)
            expected.add("lacks")
        self.assertEqual(set(short), expected)
        self.assertEqual(short["hardware"]["gpus"], snap["hardware"]["gpus"][:1])
        self.assertNotIn("uptime", short["hardware"])
        self.assertEqual(short["hardware"]["monitor"]["latest"], snap["hardware"]["monitor"]["latest"])
        self.assertNotIn("history", short["hardware"]["monitor"])
        self.assertEqual({i["key"] for i in short["issues"]}, {"agent/proj1", "plan/1"})
        self.assertEqual(same, {"stamp": short["stamp"], "same": True})

        # Full dashboard without X-Short still includes heavy fields and checklists.
        with targets.TARGETS.attached(self.store, self.root), patch("hub.dashboard.time.time", return_value=NOW), patch("hub.usage.time.time", return_value=NOW):
            code3, full = self.http("/api/ultra/host/dashboard")
        self.assertEqual(code3, 200)
        self.assertEqual(full["hardware"]["gpus"], snap["hardware"]["gpus"])
        self.assertEqual(full["hardware"]["uptime"], 12345)
        self.assertIn("projects", full)
        self.assertIn("history", full["hardware"]["monitor"])
        self.assertEqual(full["plans"][0]["checklist"], [1, 2])
        self.assertNotIn("stamp", full)


if __name__ == "__main__":
    unittest.main()
