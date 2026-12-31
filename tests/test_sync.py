"""Bound history and live synchronization."""
import io
import json
import os
import runpy
import select
import socket
import sys
from types import SimpleNamespace
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from controller import accounts, decisions, feed, seat, session, transport
from controller.gateway import Gateway, OwnerHandler
from hub import machine, shifts
from hub.store import Problem, Store
from page_words import page_words

ROOT = Path(__file__).resolve().parents[1]

THREAD = "owner"
META = {"id":THREAD, "cwd":str(session.ROOT), "status":{"type":"idle"}}
USER = {"id":"u", "type":"userMessage","content":[
    {"type":"text","text":"Hello"}, {"type":"image","url":"excluded"}]}
AGENT = {"id":"a", "type":"agentMessage","text":"Answer","memoryCitation":"excluded"}


def event(method, thread=THREAD, **kwargs):
    return {"method":method,"params":{"threadId":thread,**kwargs}}


class ModelTests(unittest.TestCase):
    def test_renew_updates_models_when_controller_supplies_them(self):
        claude = {"claude-opus": {"label": "Opus", "levels": ["high"]}}
        codex = {"codex": {"label": "codex", "levels": []}}
        holder = [codex]
        def seat_run(payload):
            yield {"thread": THREAD, "state": "idle", "models": holder[0]}
        g = Gateway(seat_run)
        first = g.status("owner")
        self.assertEqual((first["renewed"], first["models"]), (False, codex))
        holder[0] = claude
        second = g.status("owner", renew=True)
        self.assertEqual((second["renewed"], second["models"]), (False, claude))
        # Legacy Codex sessions omit models on renew, so the page keeps its cached list.
        def legacy_run(payload):
            yield {"thread": THREAD, "state": "idle", "models": {} if payload.get("renew") else codex}
        legacy = Gateway(legacy_run)
        self.assertEqual(legacy.status("owner")["renewed"], False)
        renewed = legacy.status("owner", renew=True)
        self.assertEqual((renewed["renewed"], renewed["models"]), (True, {}))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_chat_refreshes_models_when_standing_model_changes(self):
        static = ROOT/"hub/static"
        stubs = {
            "lang.js": "export const english=true,say=s=>s,tr=(s,...v)=>String.raw({raw:s},...v),formats={day:{format:()=>''}};",
            "lane.js": "export const stream=(...a)=>globalThis.__stream(...a);",
            "ui.js": "export const api=async()=>{},ago=()=>'',answer=async()=>{},esc=s=>s,reading=s=>s;",
            "rules.js": "export const agentFor=()=>'Codex',linkFor=()=>({there:true,link:'idle',text:''}),observeSession=()=>{},paintSessions=()=>{},standingIn=()=>false;",
            "timeline.js": "export const timeline=()=>({page(){},live(){},working(){},clear(){},nearEnd:()=>true,scroll(){},rename(){},began(){}});",
            "dictation.js": "export const dictation=()=>({current:()=>false,listening:()=>false,stop(){}});",
            "prompts.js": "export const tongue=()=>({turned:()=>false,wanted:()=>false}),unturned=s=>s;",
            "media.js": "export const attachment=()=>{},preview=()=>{},picker=()=>({update(){},undecided:()=>false,loading:()=>false,has:()=>false,forget(){},pending:()=>false,list:()=>[],look:()=>''});",
            "thumbs.js": "export const showPictures=()=>{},thumbs=()=>({known(){}});",
            "uploads.js": "export const sender=()=>()=>{};",
            "attention.js": "export const decisions=()=>({update(){},reset(){}});",
            "targets.js": "export const targets=[{id:'host',name:'Host',kind:'controller',about:'',ai:''}];",
            "floating.js": "export const onlyNames=()=>false;",
            "drafts.js": "export const chatDraft=()=>({save(){},sent(){}});",
            "stop.js": "export const stopButton=()=>()=>{};",
        }
        driver = r"""
          const leaf=()=>({textContent:"",disabled:false,onclick:null});
          const node=()=>{
            const map=new Map();
            return {dataset:{},classList:{toggle(){}},options:[],value:"",textContent:"",hidden:false,disabled:false,readOnly:false,isConnected:true,
              children:[leaf(),leaf(),leaf()],before(){},setAttribute(){},remove(){},querySelectorAll:()=>[],
              querySelector(s){if(!map.has(s))map.set(s,node());return map.get(s);},
              replaceChildren(...a){this.options=a;this.value=a.some(o=>o.value===this.value)?this.value:a[0]?.value??"";}};
          };
          const created=[];
          globalThis.document={hidden:false,addEventListener(){},dispatchEvent(){},querySelector:()=>null,createElement:()=>{const n=node();created.push(n);return n;}};
          globalThis.window={addEventListener(){}};
          globalThis.ResizeObserver=class{observe(){}};
          globalThis.Option=class{constructor(text,value=""){this.text=text;this.value=value;}};
          globalThis.setTimeout=()=>0;
          globalThis.clearTimeout=()=>{};
          AbortSignal.timeout=()=>undefined;
          const statuses=[
            {state:"idle",standing:true,agent:"Codex",model:"codex",effort:"",waiting:false,models:{codex:{label:"codex",levels:[]}},renewed:false,duty:{holder:"codex",state:"asked",number:1,offered:true},ticket:"t1",binding:"b1",boot:"x",canSteer:true,canStop:true,media:true,lazy:true},
            {state:"idle",standing:true,agent:"Codex",model:"gpt-5.4",effort:"high",waiting:false,models:{"gpt-5.4":{label:"gpt-5.4",levels:["high"]}},renewed:false,duty:{holder:"codex",state:"on",number:1,offered:true},ticket:"t2",binding:"b1",boot:"x",canSteer:true,canStop:true,media:true,lazy:true},
          ];
          const bodies=[];
          globalThis.fetch=async(url,opts)=>{
            bodies.push([url,JSON.parse(opts.body)]);
            return new Response(JSON.stringify(statuses[Math.min(bodies.length-1,statuses.length-1)]),{status:200,headers:{"Content-Type":"application/json"}});
          };
          let pulled=0,doneWatch;
          const watched=new Promise(r=>{doneWatch=r;}),enc=new TextEncoder();
          globalThis.__stream=async()=>new Response(new ReadableStream({
            pull(c){
              if(pulled++===0)c.enqueue(enc.encode(JSON.stringify({state:"idle",standing:true,agent:"Codex",model:"gpt-5.4",effort:"high",waiting:false,duty:{holder:"codex",state:"on",number:1,offered:true}})+"\n"));
              else{doneWatch();return new Promise(()=>{});}
            }
          }));
          const {startChats}=await import("./chat.js");
          startChats();
          await watched;
          for(let i=0;i<10;i++)await new Promise(r=>setImmediate(r));
          const panel=created[0],model=panel.querySelector("#model"),effort=panel.querySelector("#effort");
          const out={calls:bodies.length,renewedSecond:bodies[1]?.[1]?.renew===true,model:model.value,effort:effort.value,options:model.options.map(o=>o.value)};
          await new Promise((d,f)=>process.stdout.write(JSON.stringify(out)+"\n",e=>e?f(e):d()));
          process.exit(0);
        """
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base/"package.json").write_text('{"type":"module"}')
            page_words(base)
            for name in ("chat.js", "shift.js"):
                shutil.copy(static/name, base/name)
            for name, body in stubs.items():
                (base/name).write_text(body)
            (base/"run.mjs").write_text(driver)
            run = subprocess.run([shutil.which("node"), "run.mjs"], cwd=base, capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {"calls": 2, "renewedSecond": True, "model": "gpt-5.4", "effort": "high", "options": ["gpt-5.4"]})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_exported_demo_renew_updates_models(self):
        script = r"""
          import fs from "node:fs";
          import vm from "node:vm";
          const source=fs.readFileSync(process.argv[1],"utf8").replace("%FILES%","[]").replace("%WORDS%","{}");
          const data={
            docs:{
              targets:[{id:"journal"},{id:"guest"}],
              "chat/journal":{about:{models:{"claude-opus":{label:"Opus",levels:["high"]}}},turns:[]},
              "chat/guest":{about:{models:{}},turns:[]}
            },
            waves:[],assets:{},following:{},known:{},targets:[],say:{},defaults:{},
            zero:"2026-12-25 08:00",busy:[],story:{steps:[{t:0}],last:{}}
          };
          const store=()=>{const k={};return {getItem:n=>k[n]??null,setItem(n,v){k[n]=String(v);},removeItem(n){delete k[n];}};};
          class Thing{get src(){return "";}set src(_){}get innerHTML(){return "";}set innerHTML(_){}}
          const world={
            console,URL,Response,ReadableStream,TextEncoder,TextDecoder,DOMException,AbortSignal,atob,Uint8Array,Date,setTimeout,Intl,WeakMap,
            setInterval(){},history:{pushState(){},replaceState(){}},localStorage:store(),sessionStorage:store(),name:"",
            HTMLImageElement:class extends Thing{},Element:class extends Thing{},HTMLFormElement:class{},
            CanvasRenderingContext2D:class{getImageData(){}},location:{pathname:"/a/index.html",reload(){}},
            document:{documentElement:{lang:"en",dataset:{hub:"demo-hub"}},addEventListener(){}},
            fetch:async()=>new Response(JSON.stringify(data))
          };
          world.globalThis=world.self=world;
          world.origin="http://demo";
          vm.createContext(world);
          vm.runInContext(source,world);
          await world.ALONE.open();
          const ask=async target=>(await world.fetch("/controller/status",{method:"POST",body:JSON.stringify({target,renew:true})})).json();
          const a=await ask("journal"),b=await ask("guest");
          await new Promise((d,f)=>process.stdout.write(JSON.stringify({journal:a.renewed,models:a.models,guest:b.renewed})+"\n",e=>e?f(e):d()));
          process.exit(0);
        """
        run = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(ROOT/"demo/page/alone.js")],
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {"journal": False, "models": {"claude-opus": {"label": "Opus", "levels": ["high"]}}, "guest": True})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_exported_demo_markdown_links_stay_linear(self):
        script = r"""
          import fs from "node:fs";
          import vm from "node:vm";
          const source=fs.readFileSync(process.argv[1],"utf8").replace("%FILES%","[]").replace("%WORDS%","{}");
          const data={
            docs:{targets:[],"ultra/host/dashboard":{plans:[]}},
            waves:[],assets:{},following:{},known:{},targets:[],say:{},
            defaults:{plan:{title:"",body:"",status:"Idea",priority:"Normal",project:"",target:"",tags:[]}},
            zero:"2026-12-25 08:00",busy:[],story:{steps:[{t:0}],last:{}}
          };
          const store=()=>{const k={};return {getItem:n=>k[n]??null,setItem(n,v){k[n]=String(v);},removeItem(n){delete k[n];}};};
          class Thing{get src(){return "";}set src(_){}get innerHTML(){return "";}set innerHTML(_){}}
          const world={
            console,URL,Response,ReadableStream,TextEncoder,TextDecoder,DOMException,AbortSignal,atob,Uint8Array,Date,setTimeout,Intl,WeakMap,
            setInterval(){},history:{pushState(){},replaceState(){}},localStorage:store(),sessionStorage:store(),name:"",
            HTMLImageElement:class extends Thing{},Element:class extends Thing{},HTMLFormElement:class{},
            CanvasRenderingContext2D:class{getImageData(){}},location:{pathname:"/a/index.html",reload(){}},
            document:{documentElement:{lang:"en",dataset:{hub:"demo-hub"}},addEventListener(){}},
            fetch:async url=>new Response(JSON.stringify(String(url).includes("-more")?{actions:{}}:data))
          };
          world.globalThis=world.self=world;
          world.origin="http://demo";
          vm.createContext(world);
          vm.runInContext(source,world);
          await world.ALONE.open();
          await world.fetch("/api/plans",{method:"POST",body:JSON.stringify({key:"k",fields:{title:"T",body:"[a [Guide](https://example.org)"}})});
          const detail=await (await world.fetch("/api/plans/1")).json();
          await new Promise((d,f)=>process.stdout.write(JSON.stringify(detail.html)+"\n",e=>e?f(e):d()));
          process.exit(0);
        """
        run = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(ROOT/"demo/page/alone.js")],
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), '<p>[a <a href="https://example.org" rel="noreferrer">Guide</a></p>')


class HistoryTests(unittest.TestCase):
    def test_missing_turn_and_status_fields_leave_watch_open(self):
        for bad in (event("thread/status/changed", status=None), event("turn/started", turn={}), event("turn/completed", turn=None),
                    event("thread/status/changed", status={"activeFlags": None})):
            client = Mock(media_root=None)
            client.call.side_effect = [{"thread": META}, {"data": []}]
            client.next_event.side_effect = [bad, event("item/completed", turnId="t", item=AGENT), event("thread/closed")]
            rows = list(feed.follow(client, THREAD, session.check, lambda: THREAD))
            self.assertEqual(rows[1]["message"]["text"], AGENT["text"])
            self.assertFalse(rows[0]["waitingForOwner"])

    def test_mixed_items_keep_good_text_and_cursor(self):
        client = Mock(media_root=Path("/srv/demo"))
        items = [None, {}, {"type": "agentMessage", "text": "no key"},
                 dict(USER, content=[None, *USER["content"]]), AGENT]
        client.call.side_effect = [{"data": [{"id": "t", "status": "inProgress"}]},
                                   {"data": [{"turnId": "t", "item": i} for i in items]}]
        page = feed.page(client, THREAD)
        self.assertEqual([m["text"] for m in page["turns"][0]["messages"]], ["Hello", "Answer"])

    def test_changed_event_does_not_stop_watch(self):
        client = Mock(media_root=None)
        active = dict(META, status={"type": "active", "activeFlags": ["waitingOnApproval"]})
        client.call.side_effect = [{"thread": active}, {"data": []}]
        client.next_event.side_effect = [{"method": "future", "params": [1]},
                                         event("item/completed", turnId="t", item=None),
                                         event("item/agentMessage/delta", turnId="t", delta="x"),
                                         event("item/completed", turnId="t", item=AGENT), event("thread/closed")]
        rows = list(feed.follow(client, THREAD, session.check, lambda: THREAD))
        self.assertTrue(rows[0]["waitingForOwner"])
        self.assertEqual(rows[1]["message"]["text"], AGENT["text"])

    def test_reply_survives_unknown_and_partial_events(self):
        client = Mock()
        client.receive.side_effect = [{"method": "future", "params": [1]},
                                      event("item/completed", turnId="t", item={"type": "agentMessage"}),
                                      event("item/completed", turnId="t", item=dict(AGENT, text=None)),
                                      event("item/completed", turnId="t", item=AGENT),
                                      event("turn/completed", turn={"id": "t", "status": "completed"})]
        self.assertEqual(list(session.reply(client, THREAD, "t")), [{"item": "a", "text": AGENT["text"]}, {"done": True}])

    def test_start_already_in_snapshot_keeps_the_question_and_cursor(self):
        client = Mock(media_root=None)
        head = {"data": [{"id": "live", "status": "inProgress"}]}
        question = {**AGENT, "completedAtMs": 2, "questions": [{"question": "Go?"}]}
        client.call.side_effect = [{"thread": META}, head, {"data": [{"turnId": "live", "item": question}]},
                                   {"data": []}]
        client.next_event.side_effect = [event("turn/started", turn={"id": "live"}),
                                         event("turn/completed", turn={"id": "live"}), event("thread/closed")]
        rows = list(feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible"))
        self.assertTrue(rows[0]["questionDrafts"])
        self.assertFalse(any(r.get("questionDrafts") == [] for r in rows if r.get("state") == "active"))
        self.assertEqual(client.call.call_args.args[1]["cursor"]["itemId"], question["id"])

    def test_replayed_start_of_finished_head_does_not_reopen_it(self):
        client = Mock(media_root=None)
        client.call.side_effect = [{"thread": META}, {"data": [{"id": "done", "status": "completed"}]}, {"data": []}]
        client.next_event.side_effect = [event("turn/started", turn={"id": "done"}), event("thread/closed")]
        rows = list(feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible"))
        self.assertEqual([r["state"] for r in rows], ["idle"])

    def test_new_start_does_not_hide_a_whole_missed_turn(self):
        client = Mock(media_root=None)
        client.call.side_effect = [{"thread": META}, {"data": []},
            {"data": [{"id": "b", "status": "inProgress"}, {"id": "a", "status": "completed"}]},
            {"data": []}]
        clock = [0]
        def receive(timeout):
            if not clock[0]:
                clock[0] = 1
                return event("turn/started", turn={"id": "b"})
            clock[0] = 12
            return None
        client.next_event.side_effect = receive
        with patch.object(feed.time, "monotonic", lambda: clock[0]):
            stream = feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible")
            self.assertEqual(next(stream)["turns"], [])
            self.assertEqual(next(stream)["activeTurn"], "b")
            self.assertIsNone(next(stream, None))
        self.assertEqual(client.call.call_args.args[1]["limit"], 2)

    def test_new_start_without_end_reloads_the_missing_tail(self):
        client = Mock(media_root=None)
        client.call.side_effect = [{"thread": META}, {"data": [{"id": "a", "status": "inProgress"}]},
                                   {"data": [{"turnId": "a", "item": AGENT}]}]
        client.next_event.side_effect = [event("turn/started", turn={"id": "b"}), event("thread/closed")]
        stream = feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible")
        self.assertFalse(next(stream)["turns"][0]["messages"][0]["complete"])
        self.assertIsNone(next(stream, None))

    def test_old_reply_is_history_and_does_not_dismiss_the_live_draft(self):
        client = Mock(media_root=None)
        client.call.side_effect = [{"thread": META}, {"data": [{"id": "live", "status": "inProgress"}]},
            {"data": [{"turnId": "live", "item": {**AGENT, "questions": [{"question": "Go?"}]}}]}]
        client.next_event.side_effect = [event("item/completed", turnId="old", item=USER), event("thread/closed")]
        initial, late = feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible")
        self.assertTrue(initial["questionDrafts"])
        self.assertEqual(late, {"activeTurn": "old", "catchup": [feed.row(USER)]})

    def test_late_question_after_idle_does_not_open_a_draft(self):
        client = Mock(media_root=None)
        client.call.side_effect = [{"thread": META}, {"data": [{"id": "t", "status": "completed"}]}, {"data": []}]
        client.next_event.side_effect = [
            event("item/completed", turnId="t", item={**AGENT, "questions": [{"question": "Go?"}]}),
            event("thread/closed")]
        rows = list(feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible"))
        self.assertFalse(any(r.get("questionDrafts") for r in rows))
        self.assertEqual(rows[-1]["message"]["id"], "a")

    def test_replay_behind_anchor_cannot_change_the_latest_question(self):
        head = {"data": [{"id": "t", "status": "inProgress"}]}
        question = {**AGENT, "completedAtMs": 2, "questions": [{"question": "Go?"}]}
        for items, late, expected in [([question, USER], question, []), ([USER, question], USER, ["Go?"])]:
            with self.subTest(expected=expected):
                client = Mock(media_root=None)
                client.call.side_effect = [{"thread": META}, head,
                    {"data": [{"turnId": "t", "item": i} for i in items]}, head, {"data": []}]
                clock = [0]
                def receive(timeout):
                    if not clock[0]:
                        clock[0] = 1
                        return event("item/completed", turnId="t", item=late)
                    clock[0] = 12
                    return None
                client.next_event.side_effect = receive
                with patch.object(feed.time, "monotonic", lambda: clock[0]):
                    stream = feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible")
                    update = next(r for r in stream if "catchup" in r)
                self.assertIn("questionDrafts", update)
                self.assertEqual([q["title"] for q in update["questionDrafts"]], expected)

    def test_idle_watch_reloads_after_a_whole_turn_was_missed(self):
        client = Mock()
        client.call.return_value = {"data":[{"id":"new", "status":"completed"}]}
        self.assertIsNone(feed.reconcile(client, THREAD, None, {"lastTurn":"old"}))

    def test_watch_rechecks_duty_before_showing_the_first_page(self):
        client = Mock()
        client.call.side_effect = [{"thread":META}, {"data":[]}]
        stream = feed.follow(client, THREAD, session.check, lambda:"other")
        self.assertIsNone(next(stream, None))

    def test_late_turn_does_not_replace_questions_or_end_the_live_watch(self):
        client = Mock()
        client.call.side_effect = [{"thread":META}, {"data":[{"id":"live", "status":"inProgress"}]}, {"data":[]}]
        client.next_event.side_effect = [
            event("item/completed", turnId="old", item={**AGENT, "questions":[{"question":"Old?"}]}),
            event("turn/completed", turn={"id":"old"}),
            event("item/agentMessage/delta", turnId="live", itemId="b", delta="next"),
            event("thread/closed")]
        with patch.object(feed.time, "monotonic", return_value=0):
            rows = list(feed.follow(client, THREAD, session.check, lambda:THREAD, mode="visible"))
        self.assertEqual(rows[-1].get("delta"), "next")
        self.assertFalse(any(row.get("questionDrafts") for row in rows))

    def test_history_is_chronological_and_filters_non_chat(self):
        client = Mock()
        client.call.side_effect = [
            {"nextCursor":"p2","data":[{"id":"b"},{"id":"a"}]},
            {"data":[{"turnId":"a","item":USER},
                     {"turnId":"a","item":{"type":"reasoning","text":"excluded"}}]},
            {"data":[{"turnId":"b","item":AGENT},
                     {"turnId":"b","item":{"type":"commandExecution","output":"excluded"}}]}]
        page = feed.page(client,THREAD,"p1")
        self.assertEqual([t["id"] for t in page["turns"]], ["a","b"])
        self.assertNotIn("excluded",json.dumps(page))
        self.assertEqual(page["cursor"],"p2")
        self.assertEqual(client.call.call_args_list[0].args[1]["cursor"],"p1")
        self.assertEqual(client.call.call_args.args[1]["threadId"],THREAD)

    def test_long_turn_restores_all_items_and_recovers_missed_input(self):
        client=Mock()
        meta={"id":"live","status":"inProgress","items":[]}
        def entry(i,kind="agentMessage"):
            item={"id":i,"type":kind,"text":i,"completedAtMs":50}
            if kind=="userMessage":
                item["content"]=[{"type":"text","text":i}]
            return {"turnId":"live","item":item,"startedAtMs":10}
        client.call.side_effect=[
            {"data":[meta]},
            {"data":[entry("a","userMessage"),entry("b")],"nextCursor":"more"},
            {"data":[entry("b"),entry("c","userMessage"),entry("d")]},
            {"data":[meta]}, {"data":[entry("e")]},
            {"data":[meta]}, {"data":[]},
            {"data":[{"id":"next","status":"inProgress"}]}]
        tail={}
        page=feed.page(client,THREAD,tail=tail)
        self.assertEqual([m["id"] for m in page["turns"][0]["messages"]],list("abcd"))
        self.assertEqual(client.call.call_args_list[0].args[1]["itemsView"],"notLoaded")
        self.assertEqual(client.call.call_args_list[2].args[1]["cursor"],"more")
        self.assertEqual(tail["anchor"],"d")
        delta=feed.reconcile(client,THREAD,"live",tail)["catchup"]
        self.assertEqual([m["id"] for m in delta],["e"])
        self.assertEqual(delta[0]["at"],10)
        self.assertEqual(client.call.call_args_list[4].args[1]["cursor"],{"type":"item","itemId":"d"})
        self.assertEqual(feed.reconcile(client,THREAD,"live",tail)["catchup"],[])
        self.assertIsNone(feed.reconcile(client,THREAD,"live",tail))

    def test_incomplete_items_do_not_advance_catchup_anchor(self):
        client = Mock()
        client.media_root = Path("/project")
        meta = {"id": "live", "status": "inProgress", "items": []}
        question = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hel"}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hello", "questions": question, "completedAtMs": 30}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 35},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "completed", "result": png, "completedAtMs": 40}, "startedAtMs": 35},
            ]},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        self.assertEqual(page["turns"][0]["messages"][1]["complete"], False)
        self.assertEqual(tail["anchor"], "u1")

        first = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[3].args[1]["cursor"], {"type": "item", "itemId": "u1"})
        self.assertEqual(first["catchup"], [{"role": "agent", "id": "a1", "text": "Hello", "at": 20}])
        self.assertEqual(first["questionDrafts"][0]["title"], "Continue?")
        self.assertEqual(tail["anchor"], "t1")

        second = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[5].args[1]["cursor"], {"type": "item", "itemId": "t1"})
        self.assertEqual(second["catchup"][0]["id"], "g1")
        self.assertEqual(second["catchup"][0]["files"], [{"name": "Generated picture", "image": True}])
        self.assertNotIn("complete", second["catchup"][0])
        self.assertEqual(tail["anchor"], "g1")

    def test_initial_status_leaves_anchor_unset_for_incomplete_items(self):
        meta = {"id": "live", "status": "inProgress", "items": []}
        items = [
            {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
            {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hel"}, "startedAtMs": 20},
            {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
        ]

        def fake_call(method, params):
            if method == "thread/turns/list":
                return {"data": [meta]}
            if params.get("sortDirection") == "desc":
                return {"data": list(reversed(items))[:params["limit"]]}
            after = (params.get("cursor") or {}).get("itemId")
            start = next((i + 1 for i, r in enumerate(items) if r["item"]["id"] == after), 0) if after else 0
            return {"data": [dict(r, item=dict(r["item"])) for r in items[start:]]}

        client = Mock()
        client.media_root = None
        client.call.side_effect = fake_call
        tail = {}
        feed.initial_status(client, THREAD, tail)
        self.assertNotIn("anchor", tail)
        items[1]["item"] = {"id": "a1", "type": "agentMessage", "text": "Full reply", "completedAtMs": 30}
        update = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual([m["id"] for m in update["catchup"]], ["u1", "a1"])
        self.assertEqual(update["catchup"][1]["text"], "Full reply")
        self.assertEqual(tail["anchor"], "t1")

        # Even with has_question=True (limit=24) ending on a completed item, anchor stays unset.
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        client2 = Mock()
        client2.call.side_effect = [
            {"data": [{"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}]},
            {"data": [{"turnId": "live", "completedAtMs": 50, "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q}}]},
        ]
        tail2 = {}
        init = feed.initial_status(client2, THREAD, tail2)
        self.assertNotIn("anchor", tail2)
        self.assertEqual(init["questionDrafts"][0]["title"], "Continue?")

    def test_failed_image_generation_does_not_freeze_catchup_anchor(self):
        client = Mock()
        client.media_root = Path("/project")
        meta = {"id": "live", "status": "inProgress", "items": []}
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Draw"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "failed", "completedAtMs": 20}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "g2", "type": "imageGeneration", "status": "cancelled"}, "startedAtMs": 22},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Could not draw", "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": []},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        self.assertEqual([m["id"] for m in page["turns"][0]["messages"]], ["u1", "a1"])
        self.assertEqual(tail["anchor"], "a1")
        update = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[3].args[1]["cursor"], {"type": "item", "itemId": "a1"})
        self.assertEqual(update["catchup"], [])

    def test_reconcile_omits_unchanged_question_drafts_on_catchup_replay(self):
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        meta = {"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}

        client = Mock()
        client.media_root = None
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Working"}},
                {"turnId": "live", "completedAtMs": 20, "item": {"id": "a1", "type": "agentMessage", "text": "Ask", "questions": q}},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 20}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Working"}, "startedAtMs": 25},
            ]},
        ]
        tail = {}
        init = feed.initial_status(client, THREAD, tail)
        self.assertEqual(init["questionDrafts"][0]["title"], "Continue?")
        first = feed.reconcile(client, THREAD, "live", tail)
        self.assertTrue(any(m["role"] == "owner" for m in first["catchup"]))
        self.assertNotIn("questionDrafts", first)
        self.assertEqual(tail["anchor"], "a1")

        client2 = Mock()
        client2.media_root = None
        client2.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Start"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "u3", "type": "userMessage", "content": [{"type": "text", "text": "Yes"}]}, "startedAtMs": 35},
            ]},
        ]
        tail2 = {}
        page = feed.page(client2, THREAD, tail=tail2)
        self.assertEqual(page["questionDrafts"][0]["title"], "Continue?")
        self.assertEqual(tail2["anchor"], "u1")
        again = feed.reconcile(client2, THREAD, "live", tail2)
        self.assertTrue(any(m["role"] == "owner" for m in again["catchup"]))
        self.assertNotIn("questionDrafts", again)
        cleared = feed.reconcile(client2, THREAD, "live", tail2)
        self.assertEqual(cleared["questionDrafts"], [])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_attention_keeps_open_and_dismissed_drafts_across_catchup_replays(self):
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        meta = {"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}
        client = Mock()
        client.media_root = None
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Start"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "u3", "type": "userMessage", "content": [{"type": "text", "text": "Yes"}]}, "startedAtMs": 35},
            ]},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        again = feed.reconcile(client, THREAD, "live", tail)
        cleared = feed.reconcile(client, THREAD, "live", tail)
        payload = json.dumps({"q": page["questionDrafts"], "again": again, "cleared": cleared})
        static = Path(__file__).resolve().parents[1]/"hub/static"
        script = """
const el=(tag)=>{
  const e={tag,children:[],dataset:{},textContent:"",value:"",hidden:false,className:"",
    classList:{toggle(){},remove(){}},
    append(...xs){for(const x of xs)if(x&&typeof x==="object"){x.parent=e;e.children.push(x);}},
    replaceChildren(...xs){e.children=[];e.append(...xs);},
    remove(){if(e.parent)e.parent.children=e.parent.children.filter(c=>c!==e);e.parent=null;},
    setAttribute(){},querySelector(){return null;},querySelectorAll(){return [];},
    get isConnected(){return true;}};
  return e;
};
globalThis.Option=class Option{constructor(t="",v=""){this.text=t;this.value=v;this.dataset={};}};
globalThis.Event??=class Event{constructor(t){this.type=t;}};
globalThis.addEventListener=()=>{};
const ids={"#attention":el("button"),"#decisions":Object.assign(el("dialog"),{open:false,showModal(){},close(){}}),
           "#requests":el("div"),"#close-decisions":el("button")};
globalThis.document={documentElement:{lang:"en",dataset:{hub:"agents",prompts:""},classList:{remove(){}}},
  createElement:el,querySelector:s=>ids[s]||null,querySelectorAll:()=>[]};
const {decisions,decisionCounts}=await import("./attention.js");
const {q,again,cleared}=JSON.parse(process.argv[2]);
const filled=[];
const d=decisions("host","Hub",{post:async()=>({ok:true})},text=>{filled.push(text);return true;});
const findBox=()=>ids["#requests"].children[0]?.children.find(c=>c.tag==="details")?.children.find(c=>c.tag==="div");
const findSelect=()=>findBox()?.children.find(c=>c.tag==="label")?.children.find(c=>c.tag==="select");
// 1) Active draft and in-progress selection survive replayed owner catchup.
d.update({questionDrafts:q});
const pick=findSelect();
pick.value="0";
d.update(again);
const same=findSelect();
const kept={count:decisionCounts().host,same:same===pick,value:same?.value};
// 2) Dismissing into the composer stays dismissed across subsequent catchup replays.
await findBox().children.find(c=>c.tag==="div" && c.className==="row").children[0].onclick();
const dismissed=decisionCounts().host;
d.update(again);
const afterReplay=decisionCounts().host;
// 3) Reconcile clearing questionDrafts (owner replied) removes an open draft.
d.update({questionDrafts:q});
d.update(cleared);
const afterClear=decisionCounts().host;
// 4) Live owner message still removes an open draft.
d.update({questionDrafts:q});
d.update({message:{role:"owner",id:"u4",text:"Done"}});
console.log(JSON.stringify({kept,filled,dismissed,afterReplay,afterClear,afterLiveOwner:decisionCounts().host}));
"""
        with tempfile.TemporaryDirectory() as folder:
            for name in ("attention.js", "lang.js", "ui.js", "prompts.js", "shown.js"):
                shutil.copy(static/name, folder)
            (Path(folder)/"targets.js").write_text("export const targets=[];")
            (Path(folder)/"package.json").write_text('{"type":"module"}')
            page_words(Path(folder))
            (Path(folder)/"try.js").write_text(script)
            run = subprocess.run([shutil.which("node"), "try.js", payload], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            out = json.loads(run.stdout)
        self.assertEqual(out, {"kept": {"count": 1, "same": True, "value": "0"}, "filled": ["Continue? Yes"],
                               "dismissed": 0, "afterReplay": 0, "afterClear": 0, "afterLiveOwner": 0})

    def test_turn_completed_catchup_recovers_dropped_completion_and_questions(self):
        client = Mock()
        client.media_root = None
        meta = {"id": "live", "status": "inProgress", "items": []}
        question = [{"question": "Ship it?", "options": [{"label": "Go"}]}]
        client.call.side_effect = [
            {"thread": META, "model": "example", "reasoningEffort": "high"},
            {"data": [meta]},
            {"data": [{"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Part"}, "startedAtMs": 10}]},
            {"data": [{"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Full answer", "questions": question, "completedAtMs": 90}, "startedAtMs": 10}]},
        ]
        client.next_event.side_effect = [
            event("turn/completed", turn={"id": "live"}),
            event("thread/closed"),
        ]
        with patch.object(feed.time, "monotonic", return_value=0.0):
            data = list(feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible"))
        self.assertEqual(data[0]["turns"][0]["messages"][0]["complete"], False)
        self.assertEqual(data[1]["state"], "idle")
        self.assertEqual(data[1]["catchup"], [{"role": "agent", "id": "a1", "text": "Full answer", "at": 10}])
        self.assertEqual(data[1]["questionDrafts"][0]["title"], "Ship it?")
        self.assertNotIn("cursor", client.call.call_args_list[3].args[1])

    def test_bad_cursor_and_mismatched_turn_are_rejected(self):
        client=Mock()
        for result in ({"data":[{"turnId":"wrong","item":USER}]},{"data":[],"nextCursor":"again"}):
            client.call.side_effect=[{"data":[{"id":"a"}]},result,result]
            with self.assertRaises(ValueError):
                feed.page(client,THREAD)

    def test_question_replies_only_render_the_answer(self):
        data=[{"questionItemId":"hidden","question":"hidden","answer":"Agreed"}]
        tag="send_user_message_question_reply"
        self.assertEqual(feed.visible_text("<"+tag+">"+json.dumps(data)+"</"+tag+">"),"Agreed")
        self.assertEqual(feed.visible_text("<"+tag+">bad data"),"")

    def test_voice_wrappers_are_not_presented(self):
        self.assertEqual(feed.visible_text("<realtime_delegation><input>Hello</input><transcript_delta>excluded</transcript_delta></realtime_delegation>"),"Hello")
        self.assertEqual(feed.visible_text("<environment_context>private"),"")
        self.assertEqual(feed.visible_text("[COMPLETE] Reply"),"Reply")
        self.assertEqual(feed.visible_text("<realtime_delegation><source>control</source><input>excluded</input>"),"")

    def test_live_events_and_settings(self):
        client = Mock()
        client.call.side_effect = [{"thread":META, "model":"example","reasoningEffort":"high"},{"data":[]}]
        client.next_event.side_effect = [
            event("item/completed","other",turnId="t",item=AGENT),
            event("item/started",turnId="t",item=USER),
            event("item/completed",turnId="t",item={"type":"reasoning","text":"excluded"}),
            event("item/agentMessage/delta",turnId="t",itemId="a",delta="Ans"),
            event("item/completed",turnId="t",item=AGENT),
            event("turn/completed")]
        data = list(feed.follow(client,THREAD,session.check,lambda:THREAD))
        self.assertEqual(len(data),5)
        self.assertEqual(data[-1],{"state":"idle"})
        self.assertEqual((data[0]["model"],data[0]["effort"]),("example","high"))
        self.assertEqual(data[1]["message"]["text"],"Hello")
        self.assertEqual(data[2]["delta"],"Ans")
        self.assertEqual(data[3]["message"]["text"],"Answer")
        self.assertNotIn("excluded",json.dumps(data))

    def test_binding_change_prevents_history(self):
        with patch.object(session,"duty",return_value="other"),patch.object(session,"connect") as connect:
            result,=session.exchange({"action":"history","thread":THREAD,"cursor":"p"})
            self.assertIn("error",result)
            connect.return_value.__enter__.return_value.call.assert_not_called()


class GatewaySyncTests(unittest.TestCase):
    def setUp(self):
        def fake(payload):
            if not payload:
                yield {"thread":THREAD,"state":"idle"}
            elif payload["action"]=="watch":
                yield {"cursor":"private","turns":[]}
            else:
                yield {"cursor":None,"turns":[]}
        self.gateway=Gateway(fake)
        self.auth={"ticket":self.gateway.status("owner")["ticket"]}

    def test_cursor_not_controlled_by_browser(self):
        page,=self.gateway.stream("owner","watch",self.auth)
        self.assertNotEqual(page["cursor"],"private")
        params=dict(self.auth,cursor=page["cursor"])
        self.assertEqual(list(self.gateway.stream("owner","history",params)),[{"turns":[],"cursor":None}])
        for bad in (dict(params,cursor="arbitrary"),dict(params,thread="other"),dict(params,path="/")):
            with self.assertRaises(Problem):
                next(self.gateway.stream("owner","history",bad))
        with self.assertRaises(Problem):
            next(self.gateway.stream("other","history",params))

    def test_shift_form_probes_installed_codex_without_app_server(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)/"hub.sqlite3")
            handler = SimpleNamespace(server=SimpleNamespace(store=store))
            done = subprocess.CompletedProcess([], 0)
            for error in (FileNotFoundError, ConnectionRefusedError):
                with (patch.object(shifts, "offered", return_value=True),
                      patch.object(seat, "alive", return_value=True),
                      patch.object(accounts, "connect", side_effect=error),
                      patch.object(accounts, "find", return_value=Path("/srv/bin/codex")),
                      patch.object(accounts.subprocess, "run", return_value=done) as run):
                    info = OwnerHandler.shift(handler, {"target": "host", "op": "form"})
                self.assertEqual(info["signedIn"], "Signed in", error)
                binary, *args = run.call_args.args[0]
                self.assertEqual(Path(binary), Path("/srv/bin/codex"))
                self.assertEqual(args, ["login", "status"])

    def test_call_stops_on_time_even_during_pings(self):
        stream = io.BytesIO(b"\x89\x00"*10)
        sock = Mock()
        sock.gettimeout.return_value = 5
        client = transport.Client(sock, stream)
        clock = [10]
        def sent(frame):
            if frame[0] == 0x8a:
                clock[0] += 4
        sock.sendall.side_effect = sent
        with patch.object(transport.time, "monotonic", lambda: clock[0]), self.assertRaises(TimeoutError):
            client.call("test", {})
        self.assertEqual(stream.tell(), 4)
        sock.settimeout.assert_called_with(5)

    def test_call_uses_one_budget_across_notifications_and_short_reads(self):
        for patience in (None, 60):
            with self.subTest(patience=patience):
                budget = patience or 8
                sock = Mock()
                sock.gettimeout.return_value = 5
                clock, waits = [100], []
                note, reply = b'{"method":"update"}', b'{"id":1,"result":{"ok":true}}'
                frames = io.BytesIO(bytes([129, len(note)])+note+bytes([129, len(reply)])+reply)
                def read(size):
                    waits.append(sock.settimeout.call_args.args[0] if sock.settimeout.called else 5)
                    if len(waits) == 2:
                        clock[0] += budget-3
                    if len(waits) == 4:
                        clock[0] += 2
                        size = 1
                    return frames.read(size)
                client = transport.Client(sock, Mock(read=read))
                client.capture, client.patience = True, patience
                with patch.object(transport.time, "monotonic", lambda: clock[0]):
                    self.assertEqual(client.call("test", {}), {"ok": True})
                self.assertEqual(waits, [budget, budget, 3, 3, 1])
                sock.settimeout.assert_called_with(5)
                self.assertEqual(client.next_event(0), {"method": "update"})

    def test_only_a_rejection_means_nothing_started(self):
        for fields, error in (({}, ValueError), ({"result": None}, ValueError), ({"result": []}, ValueError),
                              ({"error": None}, ValueError), ({"error": {}, "result": {}}, ValueError),
                              ({"error": {"code": -1, "message": "no"}}, transport.Refused)):
            data = json.dumps({"id": 1, **fields}).encode()
            client = transport.Client(Mock(), io.BytesIO(bytes([129, len(data)])+data))
            with self.subTest(fields=fields), self.assertRaises(error):
                client.call("thread/start", {})

    def test_control_frames_share_the_original_wait_deadline(self):
        stream = io.BytesIO(b"\x89\x02hi\x8a\x00")
        client = transport.Client(Mock(), stream)
        with patch.object(transport.time, "monotonic", side_effect=[10, 10, 11, 11, 12, 12]), \
                patch.object(transport.select, "select", side_effect=[([client.sock], [], []), ([client.sock], [], []), ([], [], [])]) as wait:
            self.assertIsNone(client.next_event(4))
        self.assertEqual([call.args[-1] for call in wait.call_args_list], [4, 3, 2])
        client.sock.sendall.assert_called_once()
        pong = client.sock.sendall.call_args.args[0]
        self.assertEqual(pong[:2], b"\x8a\x82")
        self.assertEqual(bytes(a ^ b for a, b in zip(pong[2:4], pong[6:])), b"hi")

    def test_next_event_handles_ping_and_pong_without_blocking(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.settimeout(0.1)
        reader, peer = a.makefile("rb", buffering=0), b.makefile("rb", buffering=0)
        self.addCleanup(reader.close)
        self.addCleanup(peer.close)
        client = transport.Client(a, reader)
        b.sendall(bytes([0x89, 2]) + b"hi")
        self.assertIsNone(client.next_event(0))
        pong = peer.read(8)
        self.assertEqual(pong[:2], b"\x8a\x82")
        self.assertEqual(bytes(x ^ pong[2 + i % 4] for i, x in enumerate(pong[6:])), b"hi")
        b.sendall(b"\x8a\x00")
        self.assertIsNone(client.next_event(0))
        b.sendall(bytes([0x89, 1]) + b"x")
        waits, ticks = [], iter([10.0, 10.0, 11.5, 11.5])
        def fake_select(r, w, x, timeout=None):
            waits.append(timeout)
            return ([a], [], []) if len(waits) == 1 else ([], [], [])
        with patch.object(transport.time, "monotonic", side_effect=ticks), patch.object(transport.select, "select", side_effect=fake_select):
            got = client.next_event(4)
        self.assertIsNone(got)
        self.assertEqual(waits, [4.0, 2.5])
        self.assertEqual(peer.read(7)[:2], b"\x8a\x81")
        raw = json.dumps({"method": "ok"}).encode()
        b.sendall(bytes([0x89, 0]) + bytes([0x81, len(raw)]) + raw)
        with patch.object(transport.time, "monotonic", side_effect=iter([20.0, 20.0, 20.1, 20.1])):
            got = client.next_event(4)
        self.assertEqual(got, {"method": "ok"})
        self.assertEqual(peer.read(6)[:2], b"\x8a\x80")
        p1, p2 = b'{"method":', b'"frag"}'
        b.sendall(bytes([0x01, len(p1)]) + p1 + bytes([0x89, 0]) + bytes([0x80, len(p2)]) + p2)
        self.assertEqual(client.next_event(0), {"method": "frag"})
        self.assertEqual(peer.read(6)[:2], b"\x8a\x80")

    @unittest.skipIf(machine.WINDOWS, "Windows select cannot poll a pipe")
    def test_buffered_stdin_does_not_strand_second_approval_answer(self):
        r, w = os.pipe()
        writer = os.fdopen(w, "wb", 0)
        self.addCleanup(writer.close)
        stdin = io.TextIOWrapper(io.BufferedReader(io.FileIO(r, "rb")))
        self.addCleanup(stdin.close)
        sock, peer = socket.socketpair()
        self.addCleanup(sock.close)
        self.addCleanup(peer.close)
        client = Mock(sock=sock, pending=[])
        req = decisions.Requests(THREAD, lambda: THREAD)
        def permit(ident, cmd):
            return req.add({"id": ident, "method": "item/commandExecution/requestApproval",
                            "params": {"threadId": THREAD, "turnId": "t1", "command": cmd, "cwd": "/tmp"}})["request"]["key"]
        k1, k2 = permit(1, "echo one"), permit(2, "echo two")
        writer.write((json.dumps({"key": k1, "value": "accept"}) + "\n" + json.dumps({"key": k2, "value": "decline"}) + "\n").encode())
        real_select = select.select
        with patch.object(decisions.sys, "stdin", stdin), patch.object(decisions.select, "select", lambda *a: real_select(*a[:3], 0)):
            self.assertEqual(req.next(client, "t1"), {"answerResult": {"submitted": k1}})
            self.assertEqual(req.next(client, "t1"), {"answerResult": {"submitted": k2}})
            k3 = permit(3, "echo three")
            part = (json.dumps({"key": k3, "value": "accept"}) + "\n").encode()
            writer.write(part[:10])
            self.assertIsNone(req.next(client, "t1"))
            writer.write(part[10:])
            self.assertEqual(req.next(client, "t1"), {"answerResult": {"submitted": k3}})
            self.assertIsNone(req.next(client, "t1"))
            writer.close()
            self.assertEqual(req.next(client, "t1"), {"method": "thread/closed", "params": {"threadId": THREAD}})
        self.assertEqual([c.args[0] for c in client.send.call_args_list],
                         [{"id": 1, "result": {"decision": "accept"}}, {"id": 2, "result": {"decision": "decline"}},
                          {"id": 3, "result": {"decision": "accept"}}])
        oversized = decisions.Requests(THREAD, lambda: THREAD)
        oversized.stdin.buf.extend(b"x" * 4097)
        with self.assertRaises(ValueError):
            oversized.next(client, "t1")

    @unittest.skipIf(machine.WINDOWS, "Windows select cannot poll a pipe")
    def test_worker_initial_read_is_chunked_and_keeps_queued_answers(self):
        r, w = os.pipe()
        writer = os.fdopen(w, "wb", 0)
        self.addCleanup(writer.close)
        stdin = io.TextIOWrapper(io.BufferedReader(io.FileIO(r, "rb")))
        self.addCleanup(stdin.close)
        stdout = io.TextIOWrapper(io.BytesIO())
        self.addCleanup(stdout.close)
        sock, peer = socket.socketpair()
        self.addCleanup(sock.close)
        self.addCleanup(peer.close)
        client = Mock(sock=sock, pending=[])
        req = decisions.Requests(THREAD, lambda: THREAD)
        k1 = req.add({"id": 1, "method": "item/commandExecution/requestApproval",
                      "params": {"threadId": THREAD, "turnId": "t1", "command": "echo one", "cwd": "/tmp"}})["request"]["key"]
        k2 = req.add({"id": 2, "method": "item/commandExecution/requestApproval",
                      "params": {"threadId": THREAD, "turnId": "t1", "command": "echo two", "cwd": "/tmp"}})["request"]["key"]
        writer.write((json.dumps({"action": "watch"}) + "\n" + json.dumps({"key": k1, "value": "accept"}) + "\n").encode())
        seen, real_select = [], select.select
        def fake_exchange(payload, **kwargs):
            self.assertIs(decisions.Requests(THREAD, lambda: THREAD, kwargs["stdin"]).stdin, kwargs["stdin"])
            req.stdin = kwargs["stdin"]
            self.assertIn(k1.encode(), req.stdin.buf)
            writer.write((json.dumps({"key": k2, "value": "decline"}) + "\n").encode())
            with patch.object(decisions.select, "select", lambda *a: real_select(*a[:3], 0)):
                seen.append((payload, req.next(client, "t1"), req.next(client, "t1")))
            return iter(())
        with (patch.object(session, "exchange", fake_exchange), patch.object(sys, "stdin", stdin),
              patch.object(sys, "stdout", stdout), patch("signal.signal")):
            runpy.run_module("controller", run_name="__main__")
        self.assertEqual(seen, [({"action": "watch"}, {"answerResult": {"submitted": k1}}, {"answerResult": {"submitted": k2}})])
        class CountingRaw(io.RawIOBase):
            def __init__(self, data):
                self.data, self.pos, self.reads = data, 0, 0
            def readable(self):
                return True
            def readinto(self, b):
                self.reads += 1
                n = min(len(b), len(self.data) - self.pos)
                b[:n] = self.data[self.pos:self.pos+n]
                self.pos += n
                return n
        raw = CountingRaw(json.dumps({"text": "x" * 200000}).encode() + b"\n")
        big_in = io.TextIOWrapper(io.BufferedReader(raw))
        self.addCleanup(big_in.close)
        got = []
        def capture(payload, **kwargs):
            got.append((len(payload["text"]), bytes(kwargs["stdin"].buf)))
            return iter(())
        with (patch.object(session, "exchange", capture), patch.object(sys, "stdin", big_in),
              patch.object(sys, "stdout", stdout), patch("signal.signal")):
            runpy.run_module("controller", run_name="__main__")
        self.assertEqual(got, [(200000, b"")])
        self.assertLessEqual(raw.reads, 10)


if __name__ == "__main__":
    unittest.main()
