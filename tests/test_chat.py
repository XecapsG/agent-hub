"""Chat composer request ids, duty model refreshes, reconnects after aborted sends, and upload ticket renewal."""
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controller import gateway, seat, uploads
from hub.server import STATIC
from hub.store import Store
from page_words import page_words

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()
JPEG_URL = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0\x00\x10JFIF").decode()

STUBS = {
    "lang.js": 'export const english=true,called=s=>s,downloadName=s=>s,many=(n,a,b)=>n===1?a:b,say=s=>s,tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),formats={day:{format:()=>""},exact:{format:()=>""}};',
    "ui.js": 'export const api=async()=>({}),ago=()=>"",answer=async p=>(await p).json(),esc=s=>s,reading=()=>"";',
    "targets.js": "export const targets=globalThis.__targets;",
    "rules.js": 'export const agentFor=id=>globalThis.__agent[id]||"Claude",linkFor=()=>({there:true,link:"idle",text:""}),'
                "observeSession=(id,d)=>{if(d?.agent)globalThis.__agent[id]=d.agent;},paintSessions=()=>{},standingIn=()=>false;",
    "timeline.js": "export const timeline=()=>({rename(){},working(){},began(){},page(){},live(){},nearEnd:()=>true,clear(){},scroll(){},accepted(){}});",
    "thumbs.js": "export const showPictures=()=>{},thumbs=()=>({known:new Set()});",
    "attention.js": "export const decisions=()=>({reset(){},update(){}});",
    "floating.js": "export const onlyNames=s=>globalThis.__onlyNames?globalThis.__onlyNames(s):false;",
    "stop.js": "export const stopButton=()=>()=>{};",
    "prompts.js": "export const unturned=v=>v,tongue=({text})=>({turned:()=>{},wanted:()=>false,kept:{pairs:[]},words:()=>text.value,"
                  "ready:()=>globalThis.__ownReady?globalThis.__ownReady():Promise.resolve(),said:()=>undefined});",
    "dictation.js": "export const dictation=()=>({current:()=>globalThis.__voice.current(),listening:()=>globalThis.__voice.listening(),"
                    "stop:i=>globalThis.__voice.stop(i),start:()=>globalThis.__voice.start()});",
    "media.js": """export const attachment=()=>{},preview=()=>{};
export function picker(form,panel,hint,controls,transfer){
  const state={has:false,values:[],files:[],list:[],controls,transfer};
  globalThis.__pickers[panel.dataset.chat]=state;
  return {
    update(){},has:()=>state.has,undecided:()=>false,loading:()=>!!state.loading,forget(){},
    list:()=>state.list,look:()=>({raw:false,edge:512}),pending:()=>false,settled:async()=>"",
    canReload:()=>!state.pending,whole:()=>!state.incomplete,references:()=>[],values:()=>state.values,files:()=>state.files,
    accepted(){state.has=false;state.values=[];state.files=[];state.list=[];controls();}
  };
}""",
    "drafts.js": """export function chatDraft(place,text,{number,images}){
  const log={number,saved:[]};
  globalThis.__drafts[place]=log;
  const before=globalThis.__restore?.[place];
  if(before){
    number.set(before.number||"");
    if(before.meta?.length){
      images.expect(before.meta,{raw:false,edge:512});
      Promise.resolve().then(()=>images.restore(before.files,[]));
    }
  }
  return {filesKept:()=>globalThis.__pickers[place.slice(5)]?.safe,save(){log.saved.push(number.get());},sent(){log.saved.push("sent:"+number.get());}};
}""",
    "lane.js": "export const stream=(route,opts)=>globalThis.__watch(route,opts);",
}

HARNESS = """export function setup(targets){
  globalThis.__targets=targets;
  globalThis.__agent={};
  globalThis.__pickers={};
  globalThis.__drafts={};
  globalThis.__restore={};
  globalThis.__voice={current:()=>false,listening:()=>false,stop:async()=>false,start:()=>{}};
  globalThis.__ownReady=null;
  globalThis.__onlyNames=null;
  AbortSignal.timeout=undefined;
  globalThis.CustomEvent??=class extends Event{constructor(t,o){super(t);this.detail=o?.detail;}};
  globalThis.Option=class{constructor(text="",value=""){this.text=text;this.value=value;}};
  globalThis.ResizeObserver=class{observe(){}disconnect(){}};
  globalThis.requestAnimationFrame=fn=>fn();
  globalThis.location={hash:""};

  let nextId=1;
  const timers=new Map(),autoMs=new Set();
  globalThis.setTimeout=(fn,ms)=>{
    if(autoMs.has(ms)){queueMicrotask(fn);return 0;}
    const id=nextId++;timers.set(id,{fn,ms});return id;
  };
  globalThis.clearTimeout=id=>{timers.delete(id);};
  globalThis.setInterval=()=>0;
  globalThis.clearInterval=()=>{};

  const mkSelect=()=>{
    let val="";
    return {
      options:[],disabled:false,onchange:null,
      replaceChildren(...kids){this.options=kids;val=kids[0]?.value??"";},
      get value(){return val;},
      set value(v){val=this.options.some(o=>o.value===v)?v:"";}
    };
  };
  const mkEl=(tag="div")=>{
    const nodes=new Map();
    return {
      tag,className:"",hidden:false,disabled:false,readOnly:false,checked:false,value:"",textContent:"",title:"",placeholder:"",href:"",
      maxLength:16000,selectionStart:0,selectionEnd:0,isConnected:true,dataset:{},classList:{toggle(){}},
      children:[],
      set innerHTML(s){if(s.includes("<button"))this.children=[mkEl("i"),mkEl("span"),mkEl("button")];},
      before(){},remove(){},focus(){},setAttribute(){},setRangeText(){},append(){},replaceChildren(){},addEventListener(){},
      dispatchEvent(ev){if(ev.type==="input")this.oninput?.(ev);},
      querySelector(sel){
        if(sel===".receiver>span:not(.portrait)")return null;
        if(!nodes.has(sel))nodes.set(sel,sel==="#model"||sel==="#effort"?mkSelect():mkEl(sel));
        return nodes.get(sel);
      },
      querySelectorAll(){return [];}
    };
  };

  const docListeners=new Map(),winListeners=new Map();
  const listen=map=>(type,fn)=>{if(!map.has(type))map.set(type,[]);map.get(type).push(fn);};
  const fire=map=>(type,ev={type})=>{for(const fn of map.get(type)||[])fn(ev);};
  const bar=mkEl("div");bar.hidden=true;
  globalThis.document={
    documentElement:{lang:"zh",dataset:{}},
    body:{classList:{add(){},remove(){}}},
    hidden:false,
    addEventListener:listen(docListeners),
    dispatchEvent:ev=>fire(docListeners)(ev.type,ev),
    createElement:tag=>mkEl(tag),
    createTextNode:s=>({textContent:s}),
    querySelector:sel=>sel==="#recording"?bar:sel==="#refresh"?{click(){}}:null
  };
  globalThis.window=globalThis;
  globalThis.addEventListener=listen(winListeners);

  const watches=[];
  globalThis.__watch=(route,options)=>{
    let ctrl;
    const body=new ReadableStream({start(c){ctrl=c;},cancel(){}});
    const entry={
      route,body:JSON.parse(options.body),aborted:false,
      push(obj){ctrl.enqueue(new TextEncoder().encode(JSON.stringify(obj)+"\\n"));},
      close(){try{ctrl.close();}catch{}}
    };
    options.signal?.addEventListener("abort",()=>{
      entry.aborted=true;
      try{ctrl.error(new DOMException("aborted","AbortError"));}catch{}
    });
    watches.push(entry);
    return Promise.resolve(new Response(body,{status:200}));
  };

  const flush=async()=>{for(let i=0;i<20;i++)await new Promise(r=>setImmediate(r));};
  const fireTimer=ms=>{
    let count=0;
    for(const [id,t] of [...timers])if(t.ms===ms){timers.delete(id);t.fn();count++;}
    return count;
  };
  const hasTimer=ms=>[...timers.values()].some(t=>t.ms===ms);
  const ndjson=(...objs)=>new Response(new ReadableStream({start(c){
    for(const o of objs)c.enqueue(new TextEncoder().encode(JSON.stringify(o)+"\\n"));
    c.close();
  }}));
  const json=obj=>new Response(JSON.stringify(obj),{status:200,headers:{"Content-Type":"application/json"}});
  return {watches,timers,autoMs,flush,fireTimer,hasTimer,ndjson,json,fireDoc:fire(docListeners),fireWin:fire(winListeners)};
}
"""


class RepeatedSendTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        self.log = seat.Log(self.store, "host")

    def test_two_tickets_one_picture_then_slash_to_app_server(self):
        from controller import stand_in
        gate = gateway.Gateway(lambda p: seat.serve(self.log, "thread", p))
        tickets = [gate.status("owner")["ticket"] for _ in range(3)]
        body = {"model": "", "effort": "", "text": "", "images": [PNG_URL], "request": "a"*36}
        turns = [next(gate.send("owner", {**body, "ticket": t}))["turn"] for t in tickets[:2]]
        self.assertEqual(turns[0], turns[1])
        long = "/"+"a"*15999
        next(gate.send("owner", {**body, "text": long, "images": [], "request": "b"*36, "ticket": tickets[2]}))
        d = stand_in.StandIn("host", self.store)
        d.thread = "thread"
        d.row = {"effort": stand_in.EFFORT}
        with patch.object(d, "call", return_value={"turn": {"id": "a"}}) as send:
            d.send(d.log.claim())
            d.send(d.log.claim())
            self.assertIsNone(d.log.claim())
        first, second = send.call_args_list
        self.assertEqual(first.kwargs["input"][0]["url"], PNG_URL)
        self.assertEqual(second.kwargs["input"][-1]["text"], long)
        self.assertNotEqual(first.kwargs["clientUserMessageId"], second.kwargs["clientUserMessageId"])

    def test_repeated_translation_keeps_changed_original(self):
        request = "1"*36
        body = {"text": "Go", "said": "Start", "request": request}
        self.assertTrue(next(seat.serve(self.log, "s", body))["accepted"])
        self.assertTrue(next(seat.serve(self.log, "s", body))["accepted"])
        changed = {**body, "said": "Continue"}
        handler = gateway.OwnerHandler.__new__(gateway.OwnerHandler)
        handler.server = SimpleNamespace(store=self.store)
        with patch.object(gateway, "opus", return_value=True):
            self.assertTrue(json.loads(handler.stored("host", changed)).get("already"))
        self.assertTrue(next(seat.serve(self.log, "s", changed)).get("already"))
        self.assertEqual(len(self.log.page()["turns"]), 1)

    def test_repeated_checks_images_and_files(self):
        req_img = "-".join(("1"*8, "1"*4, "1"*4, "1"*4, "1"*12))
        mid = self.log.add("owner", "", [PNG_URL], ref="send/"+req_img)
        self.assertEqual(self.log.repeated(req_img, "", [PNG_URL]), {"accepted": True, "turn": f"m{mid}", "steered": False})
        for images in ([JPEG_URL], [], [PNG_URL, JPEG_URL]):
            ans = self.log.repeated(req_img, "", images)
            self.assertTrue(ans.get("already"), images)
            self.assertNotIn("accepted", ans)

        u1 = uploads.save(self.store, "host", "a.txt", 3, io.BytesIO(b"one"))
        u2 = uploads.save(self.store, "host", "b.txt", 3, io.BytesIO(b"two"))
        u1_again = uploads.save(self.store, "host", "a.txt", 3, io.BytesIO(b"one"))
        u1_renamed = uploads.save(self.store, "host", "c.txt", 3, io.BytesIO(b"one"))
        req_file = "-".join(("2"*8, "2"*4, "2"*4, "2"*4, "2"*12))
        fid = self.log.add("owner", (""+uploads.note(self.store, [u1])).strip(), attached=[u1["id"]], ref="send/"+req_file)
        self.assertEqual(self.log.repeated(req_file, "", (), [u1["id"]]), {"accepted": True, "turn": f"m{fid}", "steered": False})
        # A reload re-uploads the same file under a new id; the same content and name still match the earlier send.
        self.assertEqual(self.log.repeated(req_file, "", (), [u1_again["id"]]), {"accepted": True, "turn": f"m{fid}", "steered": False})
        for files in ([u2["id"]], [u1_renamed["id"]], [], [u1["id"], u2["id"]], ["0"*16]):
            ans = self.log.repeated(req_file, "", (), files)
            self.assertTrue(ans.get("already"), files)
            self.assertNotIn("accepted", ans)

        handler = gateway.OwnerHandler.__new__(gateway.OwnerHandler)
        handler.server = SimpleNamespace(store=self.store)
        with patch.object(gateway, "opus", return_value=True):
            self.assertTrue(json.loads(handler.stored("host", {"request": req_img, "text": "", "images": [PNG_URL]}))["accepted"])
            self.assertTrue(json.loads(handler.stored("host", {"request": req_img, "text": "", "images": [JPEG_URL]}))["already"])
            self.assertTrue(json.loads(handler.stored("host", {"request": req_file, "text": "", "files": [u1["id"]]}))["accepted"])
            self.assertTrue(json.loads(handler.stored("host", {"request": req_file, "text": "", "files": [u2["id"]]}))["already"])


@unittest.skipUnless(shutil.which("node"), "needs node")
class ChatPageTests(unittest.TestCase):
    def test_delivery_reason_survives_typing_and_clears_on_receipt(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
document.documentElement.lang="en";
globalThis.fetch=async()=>env.json({binding:"one",state:"idle",ticket:"t",models:{},deliveryWait:"draft"});
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const panel=chat(),text=panel.querySelector("textarea"),box=panel.querySelector(".delivery-wait");
text.value="Later";text.oninput();
const lines=[box.textContent];
for(const deliveryWait of ["cover","question","turn","compact","handover","receipt","refused","quota",null]){
  env.watches.at(-1).push({state:"active",deliveryWait});
  await env.flush();
  lines.push(box.textContent);
}
console.log(JSON.stringify(lines));
""")
        for line, word in zip(out, ["draft", "covered", "question", "turn", "compacting", "handover", "receipt", "did not take", "quota"]):
            self.assertIn(word, line.lower())
        self.assertEqual(out[-1], "")

    def test_ready_session_in_chat(self):
        for language, width in (("zh", 390), ("en", 390), ("zh", 1440), ("en", 1440)):
            out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
document.documentElement.lang="LANG";
globalThis.innerWidth=WIDTH;
const requests=[];
globalThis.fetch=async(url,options)=>{
  if(url.endsWith("/new-session"))requests.push(JSON.parse(options.body));
  return env.json({binding:"one",state:"idle",ticket:"t",models:{}});
};
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const box=chat("host").querySelector(".chat-away");
box.append=(...nodes)=>box.children=nodes;
box.replaceChildren=()=>box.children=[];
const watch=env.watches.at(-1);
watch.push({sessionReady:"one"});
watch.push({sessionReady:"one"});
await env.flush();
const [label,button]=box.children;
await button.onclick();
console.log(JSON.stringify([label.trim(),button.textContent,requests,box.children.length]));
""".replace("LANG", language).replace("WIDTH", str(width)))
            labels = ["Ready for a new session", "Start the new session"]
            if language == "zh" and (STATIC/"english.js").exists():
                labels = ["Ready for a new session", "Start the new session"]
            self.assertEqual(out, [*labels, [{"target": "host", "ready": "one"}], 0])

    def test_long_watch_renews_at_the_end_and_keeps_earlier_reachable(self):
        with patch.dict(STUBS, {
            "timeline.js": (STATIC/"timeline.js").read_text(),
            "pieces.js": "export const pieces=log=>({arrange:m=>log.count=m.size,clear(){},note(){}});",
            "ui.js": STUBS["ui.js"]+"export const explainTerms=()=>null;",
            "media.js": STUBS["media.js"]+"export const words=s=>s,richText=()=>{};",
            "shown.js": "export const other=()=>'',ownFirst=s=>s,ownRest=s=>s,whenShown=()=>{};",
        }):
            out = self.run_chat("""
import {setup} from "./harness.mjs";
setup(JSON.parse(process.argv[2]));
globalThis.cancelAnimationFrame=()=>{};
const {timeline}=await import("./timeline.js");
const log=document.createElement("div"),older={dataset:{}};
Object.assign(log,{scrollTop:0,clientHeight:200,scrollHeight:200,getBoundingClientRect:()=>({top:0}),insertBefore(){}});
const feed=timeline(log,older);
const turn=n=>({id:"m"+n,messages:[{id:String(n),role:"agent",by:"hub",text:"Answer "+n,final:true}]});
const page=n=>({turns:Array.from({length:30},(_,i)=>turn(n-29+i)),cursor:"before"+(n-29)});
for(let n=1;n<=2000;n++){
  feed.live({turn:"m"+n,message:turn(n).messages[0]});
  if(n%50===0&&feed.crowded)feed.page(page(n));
}
const count=log.count;
feed.page(page(1620),true);
const earlier=older.dataset.cursor;
log.scrollHeight=1000;
for(let n=2001;n<=2401;n++)feed.live({turn:"m"+n,message:turn(n).messages[0]});
feed.page(page(2401));
const reading=log.count;
log.scrollTop=800;
log.querySelectorAll=()=>[{paused:false}];
feed.page(page(2401));
console.log(JSON.stringify([count,earlier,reading,log.count]));
""")
        self.assertEqual(out, [380, "before1591", 811, 811])

    def run_chat(self, script, targets=None, real_media=False):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ("chat.js", "shift.js", "uploads.js", *(("media.js",) if real_media else ())):
                shutil.copy(STATIC/name, base/name)
            (base/"package.json").write_text('{"type":"module"}')
            for name, content in STUBS.items():
                if real_media and name == "media.js":
                    continue
                (base/name).write_text(content)
            page_words(base)
            (base/"harness.mjs").write_text(HARNESS)
            (base/"run.mjs").write_text(script)
            run = subprocess.run([shutil.which("node"), "run.mjs", json.dumps(targets or [{"id": "host", "name": "Host", "kind": "controller", "about": "", "ai": ""}])],
                                 cwd=base, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    def test_chat_status_before_dashboard(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
const at=1800000000000;
Date.now=()=>at-180000;
globalThis.fetch=async()=>{
  const res=env.json({binding:"one",state:"idle",ticket:"t",models:{}});
  res.headers.set("Date",new Date(at).toUTCString());
  return res;
};
const {serverNow}=await import("./clock.js");
const {startChats}=await import("./chat.js");
startChats();await env.flush();
console.log(JSON.stringify(Math.abs(serverNow()-at)<5000));
""")
        self.assertTrue(out)

    def test_chats_keep_separate_request_numbers(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
globalThis.fetch=async()=>env.json({binding:"one",state:"idle",ticket:"t",models:{}});
const {startChats,chat,panelOf}=await import("./chat.js");
startChats();await env.flush();
for(const id of ["host","map"]){
  const text=chat(id).querySelector("textarea");
  text.value=id;text.oninput();
  __drafts["chat/"+id].number.set(id);
}
console.log(JSON.stringify(["host","map"].map(id=>[
  panelOf(id).querySelector("textarea").value,__drafts["chat/"+id].number.get()
])));
""", targets=[{"id": key, "name": key, "kind": "controller"} for key in ("host", "map")])
        self.assertEqual(out, [["host", "host"], ["map", "map"]])

    def test_access_refusal_clears_open_chat(self):
        with patch.dict(STUBS, {"timeline.js": STUBS["timeline.js"].replace("clear(){}", "clear(){globalThis.clears++;}")}):
            out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
globalThis.clears=0;
globalThis.fetch=async()=>env.json({binding:"one",state:"idle",models:{},ticket:"t"});
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const heading=chat().querySelector(".welcome h2"),online=heading.textContent;
globalThis.fetch=async()=>new Response("{}",{status:403});
env.fireWin("online");await env.flush();
if(heading.textContent===online)throw Error("still shows connected greeting");
console.log(JSON.stringify([clears,env.watches[0].aborted]));
""")
        self.assertEqual(out, [1, True])

    def send_case(self, scenario):
        return self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2])),sends=[];
let status={agent:"Claude",binding:"one",boot:"a",state:"idle",ticket:"t",models:{},canSteer:true};
let signal,check=()=>env.json(status),reply=()=>env.ndjson({accepted:true,turn:"m1"});
globalThis.fetch=async(url,opts)=>{
  if(url.endsWith("/status"))return check();
  sends.push(JSON.parse(opts.body));
  signal=opts.signal;
  return reply();
};
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const panel=chat(),text=panel.querySelector("textarea"),form=panel.querySelector("form");
const edit=v=>{text.value=v;text.oninput();};
edit("first");
""" + scenario + """
await env.flush();
console.log(JSON.stringify([sends.map(s=>s.text),text.value]));
""")

    def test_pressing_send_preserves_an_active_draft_and_posts_once(self):
        self.assertEqual(self.send_case("""
globalThis.matchMedia=q=>({matches:q==="(pointer:coarse)"});
const send=panel.querySelector("button[type=submit]");
// A tap focuses the button on mouse down unless the page prevents that default.
function press(on=send){
  const event=new Event("mousedown",{cancelable:true});
  Object.defineProperty(event,"target",{value:on});
  form.onmousedown?.(event);
  if(!event.defaultPrevented)document.activeElement=send;
}
document.activeElement=text;
press();
await Promise.all([form.onsubmit(),form.onsubmit()]);
if(document.activeElement!==text)throw Error("Send took focus from the draft");
// Send is disabled now, so a second tap reaches the row around it.
press(send.parentElement);
if(document.activeElement!==text)throw Error("The second tap took focus from the draft");
document.activeElement=null;
press();
if(document.activeElement!==send)throw Error("Send blocked focus without an active draft");
"""), [["first"], ""])

    def test_offline_file_replacement_does_not_travel_on_the_first_click(self):
        self.assertEqual(self.send_case("""
const tray=__pickers.host;
const pick=id=>{tray.has=true;tray.list=[new File([id],"a.pdf",{lastModified:1})];tray.files=[id];tray.controls();};
pick("a");
env.fireWin("offline");
let finish;
check=()=>new Promise(r=>{finish=r;});
await form.onsubmit();
pick("b");
finish(env.json(status));
"""), [[], "first"])

    def test_ready_file_wakes_an_offline_send(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
let finish;
check=()=>new Promise(r=>{finish=r;});
await form.onsubmit();
const tray=__pickers.host;
tray.loading=true;tray.controls();
finish(env.json(status));
await env.flush();
tray.loading=false;tray.controls();
"""), [["first"], ""])

    def test_heartbeat_after_acceptance_does_not_hold_the_composer(self):
        self.assertEqual(self.send_case(r"""
let stream;
reply=()=>new Response(new ReadableStream({start(c){
  stream=c;
  signal.addEventListener("abort",()=>c.error(new DOMException("lost","AbortError")));
}}));
const pending=form.onsubmit();
await env.flush();
stream.enqueue(new TextEncoder().encode('{"accepted":true,"turn":"m1"}\n'));
await env.flush();
const clocks=()=>[...env.timers].filter(([,t])=>t.ms>=20000&&t.ms<21000);
const first=clocks();
stream.enqueue(new TextEncoder().encode('{"waiting":true}\n'));
await env.flush();
if(first.length && clocks().some(([id])=>!first.some(([i])=>i===id)))throw Error("accepted send kept alive");
for(const [,t] of first)env.fireTimer(t.ms);
await pending;
"""), [["first"], ""])

    def test_long_paste_is_whole_or_refused(self):
        self.assertEqual(self.send_case("""
let blocked=false;
const paste=words=>text.onpaste?.({clipboardData:{getData:()=>words},preventDefault(){blocked=true;}});
text.selectionStart=0;text.selectionEnd=5;
paste("x".repeat(16001));
if(!blocked||!panel.querySelector(".chat-info").textContent)throw Error("would silently cut the paste");
blocked=false;
const exact="/"+"x".repeat(15999);
paste(exact);
if(blocked)throw Error("the whole message fits");
edit(exact);await form.onsubmit();
"""), [["/"+"x"*15999], ""])

    def test_accepted_steer_has_no_confirmation_prompt(self):
        self.assertEqual(self.send_case("""
status={...status,standing:true,model:"m",models:{m:{label:"M",levels:["high"]}},effort:"high"};
env.fireWin("online");await env.flush();
reply=()=>env.ndjson({accepted:true,steered:true,turn:"m2"});
await form.onsubmit();
const hint=panel.querySelector(".chat-info").textContent;
if(hint!==""" + json.dumps("Added to the current task.") + """)throw Error(hint);
"""), [["first"], ""])

    def test_long_send_explains_the_wait_even_with_heartbeats(self):
        self.assertEqual(self.send_case(r"""
const box=panel.querySelector(".send-wait"),tray=__pickers.host;
tray.loading=true;tray.controls();
env.fireTimer(40000);
const upload=box.textContent;
if(!upload)throw Error("silent upload");
tray.loading=false;tray.controls();
let stream;
reply=()=>new Response(new ReadableStream({start(c){stream=c;}}));
const sent=form.onsubmit();
await env.flush();
stream.enqueue(new TextEncoder().encode('{"waiting":true}\n'));
await env.flush();
env.fireTimer(40000);
if(!box.textContent||box.textContent===upload)throw Error("silent receipt wait");
stream.enqueue(new TextEncoder().encode('{"accepted":true,"turn":"m1"}\n'));
stream.close();
await sent;
if(box.textContent)throw Error("stale warning");
"""), [["first"], ""])

    def test_accepted_send_with_no_end_unlocks_without_retry(self):
        self.assertEqual(self.send_case("""
if(panel.querySelector("#mic").disabled)throw Error("microphone locked while idle");
const picker=__pickers.host;
picker.loading=true;picker.controls();
if(!panel.querySelector("button[type=submit]").disabled)throw Error("can send unfinished file");
picker.loading=false;picker.controls();
if(!panel.querySelector("#model").disabled)throw Error("empty model list enabled");
reply=()=>new Response(new ReadableStream({start(c){
  c.enqueue(new TextEncoder().encode('{"accepted":true,"turn":"m1"}\\n'));
  signal.addEventListener("abort",()=>c.error(new DOMException("lost","AbortError")));
}}));
const pending=form.onsubmit();
await env.flush();
for(const sel of ["button[type=submit]","#mic","#model"])if(!panel.querySelector(sel).disabled)throw Error(sel+" enabled during send");
for(const {ms} of [...env.timers.values()])if(ms>=20000&&ms<21000)env.fireTimer(ms);
await env.flush();
if(text.readOnly)throw Error("still sending");
await pending;
"""), [["first"], ""])

    def test_silent_send_after_waiting_line_retries_same_request(self):
        self.assertEqual(self.send_case("""
env.autoMs.add(500);
reply=()=>{
  reply=()=>env.ndjson({accepted:true,turn:"m1"});
  return new Response(new ReadableStream({start(c){
    c.enqueue(new TextEncoder().encode('{"waiting":true}\\n'));
    signal.addEventListener("abort",()=>c.error(new DOMException("lost","AbortError")));
  }}));
};
const pending=form.onsubmit();
await env.flush();
for(const {ms} of [...env.timers.values()])if(ms>=20000&&ms<21000)env.fireTimer(ms);
await env.flush();
if(sends.length!==2||sends[0].request!==sends[1].request)throw Error("lost retry");
await pending;
"""), [["first","first"], ""])

    def test_recording_ended_during_check_does_not_send_partial_text(self):
        self.assertEqual(self.send_case("""
let finish,active=true;
globalThis.__voice={current:()=>active,listening:()=>active,stop:async()=>false};
check=()=>new Promise(r=>{finish=r;});
env.fireWin("online");
const pending=form.onsubmit();
active=false;
edit("partial");
finish(env.json(status));
await pending;
"""), [[], "partial"])

    def test_file_added_during_voice_check_needs_another_click(self):
        self.assertEqual(self.send_case("""
let finish;
globalThis.__voice={current:()=>true,listening:()=>true,stop:async()=>true};
check=()=>new Promise(r=>{finish=r;});
env.fireWin("online");
const pending=form.onsubmit();
const tray=__pickers.host;
tray.has=true;tray.list=[new File(["a"],"a.pdf")];tray.files=["a"];tray.controls();
finish(env.json(status));
await pending;
"""), [[], "first"])

    def test_reconnecting_reference_leaves_focus_in_the_other_chat(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
const status={binding:"one",state:"idle",ticket:"t",models:{}};
globalThis.fetch=async()=>env.json(status);
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const panel=chat(),text=panel.querySelector("textarea"),other=chat("map").querySelector("textarea");
text.focus=()=>{document.activeElement=text;};
text.value='Report “Work”:';
globalThis.__onlyNames=value=>value===text.value;
text.oninput();
env.fireWin("offline");
await panel.querySelector("form").onsubmit();
document.activeElement=other;
await env.flush();
console.log(JSON.stringify([document.activeElement===other,!!panel.querySelector(".chat-info").textContent]));
""", targets=[{"id": key, "name": key, "kind": "controller"} for key in ("host", "map")])
        self.assertEqual(out, [True, True])

    def test_replaced_chat_releases_offline_queue_for_refresh(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
check=()=>env.json({...status,binding:"two"});
await form.onsubmit();
await env.flush();
if(!panel.querySelector(".chat-back").hidden)throw Error("Stale queue blocks reload");
"""), [[], "first"])

    def test_access_refusal_cancels_automatic_send(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
check=()=>new Response("{}",{status:403});
await form.onsubmit();await env.flush();
check=()=>env.json(status);
env.fireWin("online");
"""), [[], "first"])

    def test_suggested_answer_waits_for_dictation_and_fits_exactly(self):
        with patch.dict(STUBS, {"attention.js": """
export const decisions=(_,name,way,fill)=>{
  globalThis.fill=fill;
  return {reset(){},update(){}};
};"""}):
            self.assertEqual(self.send_case("""
__voice.current=()=>true;
if(fill("Yes"))throw Error("changed a recording");
__voice.current=()=>false;
text.maxLength=9;
if(fill("Long")||!fill("Yes"))throw Error("wrong limit");
edit("");
text.maxLength=3;
if(!fill("Yes"))throw Error("no separator needed");
"""), [[], "Yes"])

    def test_reconnect_leaves_unsubmitted_draft_alone(self):
        self.assertEqual(self.send_case("""
env.fireWin("online");
"""), [[], "first"])

    def test_stop_needs_ticket_and_sent_hint_lasts_five_seconds(self):
        with patch.dict(STUBS, {"stop.js": "export const stopButton=()=>(_,enabled)=>globalThis.canStop=enabled;"}):
            self.assertEqual(self.send_case("""
if(!globalThis.canStop)throw Error("connected");
await form.onsubmit();
await env.flush();
const info=panel.querySelector(".chat-info");
env.fireTimer(2500);
if(!info.textContent)throw Error("hint vanished");
env.fireTimer(5000);
if(info.textContent)throw Error("hint stayed");
env.fireWin("offline");
if(globalThis.canStop)throw Error("offline");
"""), [["first"], ""])

    def test_reconnect_still_sends_when_idle(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
await form.onsubmit();
"""), [["first"], ""])

    def test_reconnect_does_not_steer_a_new_task_of_codex(self):
        # A seat of Claude takes the words in order, so there the promise to send them by itself holds.
        for agent, sends, left in (("Codex", [], "first"), ("Claude", ["first"], "")):
            with self.subTest(agent=agent):
                self.assertEqual(self.send_case("""
status={...status,agent:AGENT};
env.fireWin("offline");
let finish;
check=()=>new Promise(r=>{finish=r;});
await form.onsubmit();
finish(env.json({...status,state:"active",activeTurn:"m2"}));
""".replace("AGENT", json.dumps(agent))), [sends, left])

    def test_an_uncertain_message_that_arrived_does_not_stay_as_a_draft(self):
        self.assertEqual(self.send_case("""
let finish;
check=()=>new Promise(r=>{finish=r;});
reply=()=>{reply=()=>env.ndjson({already:true,accepted:true,turn:"m1"});return new Response("{}",{status:502});};
await form.onsubmit();await env.flush();
finish(env.json({...status,state:"active",activeTurn:"m1"}));
""")[1], "")

    def test_reload_waits_for_a_send_during_connection_check(self):
        page = (STATIC/"ultra.js").read_text()
        blocked = page[page.index("function blocked("):page.index("// Unsent words are stored")]
        self.assertEqual(self.send_case("""
const unsent=()=>[panel],replaced=new Set(),view={querySelector:()=>null},attachmentsBlock=()=>false;
const tr=()=>"wait",lower=s=>s.toLowerCase();
panel.querySelector("#mic").getAttribute=()=>"false";
let finish;
check=()=>new Promise(r=>{finish=r;});
env.fireWin("online");
const pending=form.onsubmit();
""" + blocked + """
if(!blocked("update")||!blocked("reload",true))throw Error("send can be lost during status check");
edit("changed");
finish(env.json(status));
await pending;
if(blocked("update"))throw Error("cancelled send still blocking");
"""), [[], "changed"])

    def test_edit_while_checking_needs_another_click(self):
        self.assertEqual(self.send_case("""
let finish;
check=()=>new Promise(r=>{finish=r;});
env.fireWin("online");
const pending=form.onsubmit();
if(!text.readOnly)edit("still writing");
finish(env.json(status));
await pending;
"""), [[], "still writing"])

    def test_replacing_file_while_checking_needs_another_click(self):
        self.assertEqual(self.send_case("""
const tray=__pickers.host;
const pick=id=>{
  tray.has=true;
  tray.list=[new File([id],"a.pdf",{lastModified:1})];
  tray.files=[id];
  tray.controls();
};
pick("a");
let finish;
check=()=>new Promise(r=>{finish=r;});
env.fireWin("online");
const pending=form.onsubmit();
tray.has=false;tray.list=[];tray.files=[];tray.controls();
pick("b");
finish(env.json(status));
await pending;
"""), [[], "first"])

    def test_new_turn_during_translation_keeps_draft(self):
        self.assertEqual(self.send_case("""
let finish;
globalThis.__ownReady=()=>new Promise(r=>{finish=r;});
const pending=form.onsubmit();
env.watches[0].push({state:"active",activeTurn:"m2"});
await env.flush();
finish();await pending;
"""), [[], "first"])

    def test_new_turn_during_dictation_keeps_draft(self):
        self.assertEqual(self.send_case("""
env.watches[0].push({state:"active",activeTurn:"m1"});
await env.flush();
let finish;
globalThis.__voice={current:()=>true,listening:()=>true,stop:()=>new Promise(r=>{finish=r;})};
const pending=form.onsubmit();
env.watches[0].push({state:"active",activeTurn:"m2"});
await env.flush();
finish(true);await pending;
"""), [[], "first"])

    def test_composing_shortcut_does_not_send(self):
        self.assertEqual(self.send_case("""
text.onkeydown({key:"Enter",ctrlKey:true,isComposing:true,preventDefault(){}});
"""), [[], "first"])

    def test_incomplete_attachment_keeps_the_words_and_blocks_send(self):
        self.assertEqual(self.send_case("""
globalThis.__pickers[panel.dataset.chat].incomplete=true;
await form.onsubmit();
"""), [[], "first"])

    def test_busy_database_retries_same_send(self):
        self.assertEqual(self.send_case("""
env.autoMs.add(500);
reply=()=>sends.length===1?new Response("{}",{status:423}):env.ndjson({accepted:true});
await form.onsubmit();
if(!sends[0].request||sends[0].request!==sends[1]?.request)throw Error("request changed");
"""), [["first","first"], ""])

    def test_edit_cancels_offline_send(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
let finish;
check=()=>new Promise(r=>{finish=r;});
await form.onsubmit();
edit("changed");
finish(env.json(status));
"""), [[], "changed"])

    def test_translation_over_limit_blocks_send(self):
        self.assertEqual(self.send_case("""
globalThis.__ownReady=async()=>edit("longer");
text.maxLength=5;
await form.onsubmit();
"""), [[], "longer"])

    def test_hidden_after_translation_keeps_draft(self):
        self.assertEqual(self.send_case("""
globalThis.__ownReady=async()=>{document.hidden=true;};
await form.onsubmit();
"""), [[], "first"])

    def test_send_refusal_without_a_json_error_never_retries(self):
        self.assertEqual(self.send_case("""
env.autoMs.add(500);env.autoMs.add(2000);
reply=()=>sends.length===1?new Response("Denied",{status:403}):env.ndjson({accepted:true});
await form.onsubmit();
"""), [["first"], "first"])

    def test_cancel_offline_send_before_reconnect(self):
        self.assertEqual(self.send_case("""
env.fireWin("offline");
let finish;
check=()=>new Promise(done=>finish=done);
await form.onsubmit();
const cancel=panel.querySelector(".chat-back"),wait=panel.querySelector(".chat-wait");
if(cancel.hidden||!wait.textContent)throw Error("no way to cancel");
cancel.onclick();
if(!cancel.hidden||wait.textContent)throw Error("still queued");
finish(env.json(status));
"""), [[], "first"])

    def test_picture_progress_stops_at_the_reply(self):
        self.assertEqual(self.send_case("""
const tray=__pickers.host,info=panel.querySelector(".chat-info");
Object.assign(tray,{has:true,values:["image"]});tray.controls();
let tick,finish;
globalThis.setInterval=fn=>{tick=fn;return 100;};
globalThis.clearInterval=id=>{if(id===100)tick=null;};
reply=()=>new Promise(resolve=>{finish=resolve;});
const done=form.onsubmit();await env.flush();
const start=info.textContent;
tick?.();
if(!info.textContent||info.textContent===start)throw Error("no progress while sending pictures");
finish(env.ndjson({accepted:true,turn:"m1"}));await done;
if(tick)throw Error("progress still running");
"""), [["first"], ""])

    def test_shortcut_binds_files_and_text_to_current_turn_once(self):
        self.assertEqual(self.send_case("""
env.watches[0].push({state:"active",activeTurn:"m5"});
await env.flush();
const tray=__pickers.host;
Object.assign(tray,{has:true,values:["image"],files:["file"]});tray.controls();
const key=(key,ctrlKey)=>text.onkeydown({key,ctrlKey,preventDefault(){}});
key("Enter",false);key("Tab",true);
if(text.readOnly)throw Error("unintended send");
key("Enter",true);key("Enter",true);
await env.flush();
const [s]=sends;
if(s.target!=="host"||s.ticket!=="t"||!s.request||s.expectedTurn!=="m5"||
   s.images?.[0]!=="image"||s.files?.[0]!=="file"||s.model||s.effort||tray.has)throw Error("wrong envelope");
"""), [["first"], ""])

    def test_selected_model_and_effort_go_only_with_a_new_task(self):
        self.assertEqual(self.send_case("""
status.models={m:{label:"Model",levels:["low","high"]}};
env.fireWin("online");await env.flush();
const model=panel.querySelector("#model"),effort=panel.querySelector("#effort");
model.value="m";model.onchange();effort.value="high";effort.onchange();
await form.onsubmit();await env.flush();
if(sends[0].model!=="m"||sends[0].effort!=="high")throw Error("lost setting");
edit("next");await form.onsubmit();
if(sends[1].model||sends[1].effort)throw Error("old setting");
"""), [["first", "next"], ""])

    def test_microphone_and_recording_bar_share_one_recording(self):
        self.assertEqual(self.send_case("""
const mic=panel.querySelector("#mic"),bar=document.querySelector("#recording");
let active=false,starts=0,stops=0;
globalThis.__voice={current:()=>active,listening:()=>active,
  start(){active=true;starts++;text.oninput();},stop(){active=false;stops++;text.oninput();}};
mic.onclick();
if(bar.hidden||bar.querySelector("a").href!=="#chat"||!bar.querySelector("span").textContent.includes("0:00"))throw Error("missing recording");
bar.querySelector("button").onclick();
if(!bar.hidden)throw Error("still recording");
mic.onclick();mic.onclick();
env.fireWin("offline");mic.onclick();
if(starts!==2||stops!==2)throw Error("wrong recording");
"""), [[], "first"])

    def test_history_ignores_a_late_page_after_cursor_change(self):
        with patch.dict(STUBS, {"timeline.js": STUBS["timeline.js"].replace(
                "page(){}", "page(data,older){globalThis.pages.push([data.cursor,older]);}")}):
            self.assertEqual(self.send_case("""
const button=panel.querySelector("#earlier");
globalThis.pages=[];
let finish;
globalThis.fetch=async(path,o)=>{
  const body=JSON.parse(o.body);
  if(!path.endsWith("/history")||body.cursor!=="a"||body.ticket!=="t")throw Error("wrong request");
  return new Promise(done=>finish=done);
};
button.dataset.cursor="a";
for(const late of [false,true]){
  const request=button.onclick();
  if(!button.disabled)throw Error("not locked");
  if(late)button.dataset.cursor="b";
  finish(env.ndjson({cursor:"prior",turns:[]}));
  await request;
  if(button.disabled)throw Error("still locked");
}
if(JSON.stringify(pages)!=='[["prior",true]]')throw Error("wrong history");
"""), [[], "first"])

    def test_explicit_refusal_keeps_draft(self):
        self.assertEqual(self.send_case("""
reply=()=>env.ndjson({error:"Declined"});
env.autoMs.add(500);env.autoMs.add(2000);
await form.onsubmit();
"""), [["first"], "first"])

    def test_retry_advice_follows_the_seat_that_answered_status(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
document.documentElement.lang="en";
env.autoMs.add(500);
let standing=false,seq=0;
const sends=[];
globalThis.fetch=async(url,opts)=>{
  if(url.endsWith("/status"))return env.json({agent:"Codex",standing,binding:"one",boot:"a",state:"idle",
    ticket:"t"+(++seq),models:{},canSteer:true});
  const {ticket,request}=JSON.parse(opts.body);
  sends.push({ticket,request});
  if(sends.length===5)return env.ndjson({accepted:true,turn:"m7"});
  if(sends.length%2)return env.ndjson();
  return new Response("",{status:409});
};
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const panel=chat(),text=panel.querySelector("textarea"),form=panel.querySelector("form");
text.value="first";text.oninput();
await form.onsubmit();await env.flush();
const warning=panel.querySelector(".chat-info").textContent;
const attempts=new Set(sends.map(s=>s.ticket)).size;
// A stand-in on the seat that logs requests can confirm the same send on a new ticket.
standing=true;env.fireWin("online");await env.flush();
text.value="";text.oninput();text.value="second";text.oninput();
await form.onsubmit();await env.flush();
console.log(JSON.stringify({warning,attempts,second:sends.slice(2),left:text.value}));
""")
        self.assertIn("check in the codex app", out["warning"].lower())
        self.assertEqual(out["attempts"], 1)
        self.assertEqual(len({s["request"] for s in out["second"]}), 1)
        self.assertEqual(len({s["ticket"] for s in out["second"]}), 2)
        self.assertEqual(out["left"], "")

    def test_boot_change_reopens_a_watch_even_before_the_old_stream_ends(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
let boot="a";
globalThis.fetch=async()=>env.json({agent:"Claude",binding:"one",boot,state:"idle",ticket:boot,models:{}});
const {startChats}=await import("./chat.js");
startChats();await env.flush();
env.fireWin("online");await env.flush();
boot="b";env.fireWin("online");await env.flush();
console.log(JSON.stringify(env.watches.map(w=>[w.body.ticket,w.aborted])));
""")
        self.assertEqual(out, [["a", True], ["b", False]])

    def test_reconnect_page_includes_the_part_waiting_for_a_frame(self):
        with patch.dict(STUBS, {
            "timeline.js": (STATIC/"timeline.js").read_text(),
            "pieces.js": "export const pieces=()=>({arrange(){},note(t,m,el){globalThis.row=el;}});",
            "ui.js": STUBS["ui.js"]+"export const explainTerms=()=>null;",
            "media.js": STUBS["media.js"]+"export const words=s=>({firstChild:{data:s,appendData(v){this.data+=v;}}}),richText=()=>{};",
            "shown.js": "export const other=()=>'',ownFirst=s=>s,ownRest=s=>s,whenShown=()=>{};",
        }):
            out = self.run_chat("""
import {setup} from "./harness.mjs";
setup(JSON.parse(process.argv[2]));
let flush;
globalThis.requestAnimationFrame=fn=>{flush=fn;return 1;};
const make=document.createElement;
document.createElement=tag=>({...make(tag),append(...nodes){this.children.push(...nodes);this.firstChild??=nodes[0];},replaceChildren(node){this.firstChild=node;}});
const {timeline}=await import("./timeline.js");
const log=document.createElement("div");
Object.assign(log,{scrollTop:0,clientHeight:200,scrollHeight:200,getBoundingClientRect:()=>({top:0}),insertBefore(){}});
const feed=timeline(log,{dataset:{}},null,"AI");
feed.live({turn:"t",item:"a",delta:"Hi"});
feed.page({turns:[{id:"t",messages:[{id:"a",role:"agent",text:"Hi",complete:false}]}]});
flush();
console.log(JSON.stringify(row.children[1].firstChild.firstChild.data));
""")
        self.assertEqual(out, "Hi")

    def test_disjoint_watch_page_resets_links_and_earlier_cursor(self):
        with patch.dict(STUBS, {
            "timeline.js": (STATIC/"timeline.js").read_text(),
            "pieces.js": "export const pieces=log=>({arrange:m=>log.ids=[...m.keys()].sort(),clear(){}});",
            "ui.js": STUBS["ui.js"]+"export const explainTerms=()=>null;",
            "media.js": STUBS["media.js"]+"export const words=s=>s,richText=()=>{};",
            "shown.js": "export const other=()=>'',ownFirst=s=>s,ownRest=s=>s,whenShown=()=>{};",
        }):
            out = self.run_chat("""
import {setup} from "./harness.mjs";
setup(JSON.parse(process.argv[2]));
globalThis.cancelAnimationFrame=()=>{};
const {timeline}=await import("./timeline.js");
const log=document.createElement("div"),older={dataset:{}};
Object.assign(log,{scrollTop:0,clientHeight:200,scrollHeight:200,getBoundingClientRect:()=>({top:0}),insertBefore(){}});
const feed=timeline(log,older);
const page=(ids,cursor,prepend=false)=>{
  feed.page({turns:ids.map(id=>({id,messages:[]})),cursor},prepend);
  return [log.ids,older.dataset.cursor,!!log.dataset.paged];
};
page([3,4],"c3");
page([1,2],"c1",true);
const overlap=page([4,5],"c4");
const wake=page([8,9],"c8");
const earlier=page([6,7],"c6",true);
console.log(JSON.stringify({overlap,wake,earlier}));
""")
        self.assertEqual(out, {"overlap": [[1, 2, 3, 4, 5], "c1", True], "wake": [[8, 9], "c8", False],
                               "earlier": [[6, 7, 8, 9], "c6", True]})

    def test_file_added_during_lost_send_waits_for_another_click(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2])),sent=[];
const create=document.createElement;
let drop;
document.createElement=tag=>{
  const el=create(tag);
  el.addEventListener=(type,fn)=>{if(type==="drop")drop=fn;};
  return el;
};
for(const delay of [500,1000,2000])env.autoMs.add(delay);
globalThis.XMLHttpRequest=class{
  constructor(){this.upload={};}
  open(){} setRequestHeader(){}
  send(){this.responseText='{"id":"0123456789abcdef","size":3,"name":"next.txt"}';this.status=200;this.onload();this.onloadend();}
};
globalThis.fetch=async(url,opts)=>{
  if(url.endsWith("/status"))return env.json({agent:"Claude",binding:"one",state:"idle",media:true,
    ticket:"t",models:{},canSteer:true});
  sent.push(JSON.parse(opts.body).files||[]);
  if(sent.length===1){
    drop({preventDefault(){},dataTransfer:{types:["Files"],files:[{name:"next.txt",size:3,type:"text/plain"}]}});
  }
  if(sent.length<=3)throw new TypeError("lost");
  return env.ndjson({accepted:true,turn:"m1"});
};
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const form=chat().querySelector("form"),text=chat().querySelector("textarea");
text.value="first";text.oninput();
await form.onsubmit();await env.flush();
env.fireTimer(120000);await env.flush();
const before=[sent.length,text.value];
await form.onsubmit();await env.flush();
console.log(JSON.stringify([before,sent,text.value]));
""", real_media=True)
        self.assertEqual(out, [[3, "first"], [[], [], [], ["0123456789abcdef"]], ""])

    def test_changed_send_uploads_a_fresh_copy_only_after_already(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
env.autoMs.add(1000);
let ticket=0;
const sent=[],uploaded=[];
globalThis.fetch=async(url,opts)=>{
  if(url.endsWith("/status"))return env.json({agent:"Claude",binding:"one",boot:"a",state:"idle",media:true,
    ticket:"t"+(++ticket),models:{},canSteer:true});
  sent.push(JSON.parse(opts.body));
  return sent.length===1?env.ndjson({already:true,error:"First sent"}):env.ndjson({accepted:true,turn:"m1"});
};
globalThis.XMLHttpRequest=class{
  constructor(){this.upload={};}
  open(){} setRequestHeader(){}
  send(file){
    uploaded.push(file.name);
    this.responseText=JSON.stringify({name:file.name,size:file.size,id:String(uploaded.length).padStart(16,"0")});
    this.status=200;this.onload();this.onloadend();
  }
};
const {startChats,chat}=await import("./chat.js");
startChats();await env.flush();
const panel=chat(),form=panel.querySelector("form"),input=form.querySelector("input[type=file]"),text=panel.querySelector("textarea");
input.files=[{name:"doc.pdf",type:"application/pdf",size:3,lastModified:1}];
await input.onchange();await env.flush();
text.value="edited";text.oninput();
globalThis.__drafts["chat/host"].number.set("first");
await form.onsubmit();await env.flush();
const before=[sent.length,text.value];
await form.onsubmit();await env.flush();
console.log(JSON.stringify({uploaded,before,files:sent.map(b=>b.files),numbers:sent.map(b=>b.request),left:text.value}));
""", real_media=True)
        self.assertEqual(out["before"], [1, "edited"])
        self.assertEqual(out["uploaded"], ["doc.pdf", "doc.pdf"])
        self.assertEqual(out["files"], [["0000000000000001"], ["0000000000000002"]])
        self.assertEqual(out["numbers"][0], "first")
        self.assertNotEqual(out["numbers"][1], "first")
        self.assertEqual(out["left"], "")

    def test_clearing_composer_resets_request_id(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
let tSeq=0,statusOffline=false,sendDrops=true;
const sent=[];
globalThis.fetch=async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(url==="/controller/status"){
    if(statusOffline)throw new TypeError("offline");
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  if(url==="/controller/send"){
    sent.push(body);
    return sendDrops?env.ndjson():env.ndjson({accepted:true,turn:"m"+sent.length});
  }
  throw new Error(url);
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();
const panel=chat("host"),text=panel.querySelector("textarea"),form=panel.querySelector("form"),back=panel.querySelector(".chat-back");
const picker=globalThis.__pickers.host,draft=globalThis.__drafts["chat/host"];

// Dropped reply on short text, then owner cancels retry, empties the field, and sends the same text again.
text.value="ok";text.oninput();
statusOffline=true;sendDrops=true;
const p1=form.onsubmit();
await env.flush();env.fireTimer(500);await env.flush();env.fireTimer(2000);await env.flush();
await p1;await env.flush();
const req1=sent.at(-1).request;
back.onclick();
statusOffline=false;sendDrops=false;
env.fireTimer(3000);await env.flush();
text.value="";text.oninput();
const clearedTextNumber=draft.saved.at(-1);
text.value="ok";text.oninput();
await form.onsubmit();await env.flush();
const req2=sent.at(-1).request;

// Dropped reply on a captionless attachment, then owner empties the tray and sends another attachment.
picker.has=true;picker.values=["data:image/png;base64,AAA"];picker.list=[{name:"a.png",size:10}];picker.controls();
statusOffline=true;sendDrops=true;
const p2=form.onsubmit();
await env.flush();env.fireTimer(500);await env.flush();env.fireTimer(2000);await env.flush();
await p2;await env.flush();
const reqImg1=sent.at(-1).request;
back.onclick();
statusOffline=false;sendDrops=false;
env.fireTimer(3000);await env.flush();
picker.has=false;picker.values=[];picker.list=[];picker.controls();
const clearedImgNumber=draft.saved.at(-1);
picker.has=true;picker.values=["data:image/png;base64,BBB"];picker.list=[{name:"b.png",size:20}];picker.controls();
await form.onsubmit();await env.flush();
const reqImg2=sent.at(-1).request;

console.log(JSON.stringify({req1,req2,clearedTextNumber,reqImg1,reqImg2,clearedImgNumber}));
""")
        self.assertEqual(out["clearedTextNumber"], "")
        self.assertNotEqual(out["req1"], out["req2"])
        self.assertEqual(out["clearedImgNumber"], "")
        self.assertNotEqual(out["reqImg1"], out["reqImg2"])

    def test_duty_switch_refreshes_model_picker_without_breaking_legacy_renew(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
const claudeModels={"claude-opus-5-6":{label:"Opus 5.6",levels:["low","high"]},"claude-sonnet-5-6":{label:"Sonnet 5.6",levels:["low","high"]}};
const codexModels={codex:{label:"codex",levels:[]}};
let tSeq=0,hostStage=0,legacyCalls=0;
const statusBodies=[];
globalThis.fetch=async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(url!=="/controller/status")throw new Error(url);
  statusBodies.push(body);
  if(body.target==="legacy"){
    legacyCalls++;
    return env.json({renewed:!!body.renew,state:"idle",binding:"leg-1",boot:"1",ticket:"lt"+(++tSeq),agent:"Codex",
      models:body.renew?{}:{"gpt-5":{label:"GPT-5",levels:["low","high"]}},standing:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  const claude=hostStage===1;
  return env.json({renewed:!!body.renew,state:"idle",binding:"same-pin",boot:"1",ticket:"t"+(++tSeq),
    agent:claude?"Claude":"Codex",models:claude?claudeModels:codexModels,standing:true,
    model:claude?"claude-opus-5-6":"codex",effort:claude?"high":"",waiting:false,canSteer:true,canStop:true,media:true,lazy:true,
    duty:{offered:true,holder:claude?"claude":"codex",state:"on",number:hostStage+1}});
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();
const host=chat("host"),model=host.querySelector("#model"),effort=host.querySelector("#effort");
const legacy=chat("legacy"),legacyModel=legacy.querySelector("#model");
const snap=()=>({models:model.options.map(o=>o.value),model:model.value,efforts:effort.options.map(o=>o.value),effort:effort.value,effortDisabled:effort.disabled});
if(model.disabled)throw Error("cannot choose a model");
env.watches.find(w=>w.body.target==="legacy").push({state:"active",activeTurn:"work"});
await env.flush();
if(!legacyModel.disabled)throw Error("busy session can switch models");
const initial=snap(),legacyBefore=legacyModel.options.map(o=>o.value);

// 1. Codex -> Claude handover via watch() duty event.
hostStage=1;
env.watches.find(w=>w.body.target==="host").push({state:"idle",standing:true,model:"claude-opus-5-6",effort:"high",waiting:false,
  agent:"Claude",duty:{offered:true,holder:"claude",state:"on",number:2}});
await env.flush();
const afterToClaude=snap();

// 2. Claude -> Codex handover discovered directly inside status({renew: true}) after tab return;
// legacy also runs status({renew: true}) with empty models and must keep its cached options.
document.hidden=true;env.fireDoc("visibilitychange");await env.flush();
hostStage=2;
document.hidden=false;env.fireDoc("visibilitychange");await env.flush();
const afterToCodex=snap(),legacyAfter=legacyModel.options.map(o=>o.value);
console.log(JSON.stringify({initial,afterToClaude,afterToCodex,legacyBefore,legacyAfter,
  hostRenews:statusBodies.filter(b=>b.target==="host").map(b=>!!b.renew),
  legacyRenews:statusBodies.filter(b=>b.target==="legacy").map(b=>!!b.renew)}));
""", targets=[{"id": "host", "name": "Host", "kind": "controller", "about": "", "ai": ""},
              {"id": "legacy", "name": "Legacy", "kind": "controller", "about": "", "ai": ""}])
        self.assertEqual(out["initial"]["models"], ["codex"])
        self.assertEqual(out["afterToClaude"], {"models": ["claude-opus-5-6", "claude-sonnet-5-6"], "model": "claude-opus-5-6",
                                                "efforts": ["low", "high"], "effort": "high", "effortDisabled": False})
        self.assertEqual(out["afterToCodex"], {"models": ["codex"], "model": "codex", "efforts": [], "effort": "", "effortDisabled": True})
        self.assertEqual(out["hostRenews"], [False, False, True])
        self.assertEqual(out["legacyRenews"], [False, True])
        self.assertEqual(out["legacyBefore"], ["", "gpt-5"])
        self.assertEqual(out["legacyAfter"], ["", "gpt-5"])

    def test_skipped_check_during_aborted_send_runs_afterward(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
let tSeq=0,statusCount=0;
globalThis.fetch=async url=>{
  if(url==="/controller/status"){
    statusCount++;
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  throw new Error(url);
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();
const panel=chat("host"),text=panel.querySelector("textarea"),form=panel.querySelector("form");

// 1. Tab hidden and returned while awaiting own.ready(), which then fails with a non-network error.
text.value="hello";text.oninput();
let failReady;
globalThis.__ownReady=()=>new Promise((_,rej)=>{failReady=rej;});
const p1=form.onsubmit();
await env.flush();
document.hidden=true;env.fireDoc("visibilitychange");await env.flush();
document.hidden=false;env.fireDoc("visibilitychange");await env.flush();
const statusDuring1=statusCount;
failReady(new Error("translation failed"));
await p1;await env.flush();
const afterTabReturn={statusDuring1,statusCount,watchCount:env.watches.length,watchOpen:!env.watches.at(-1).aborted,hasKeepalive:env.hasTimer(120000)};

// 2. Keepalive 120s timer fires while awaiting voice.stop(), which then returns false.
globalThis.__ownReady=null;
let voiceOn=true,finishVoice;
globalThis.__voice={current:()=>voiceOn,listening:()=>voiceOn,stop:()=>new Promise(r=>{finishVoice=v=>{voiceOn=false;r(v);};}),start:()=>{}};
globalThis.__pickers.host.controls();
const p2=form.onsubmit();
await env.flush();
const fired=env.fireTimer(120000);await env.flush();
const statusDuring2=statusCount;
finishVoice(false);
await p2;await env.flush();
const afterTimer={fired,statusDuring2,statusCount,hasKeepalive:env.hasTimer(120000)};
console.log(JSON.stringify({afterTabReturn,afterTimer}));
""")
        self.assertEqual(out["afterTabReturn"], {"statusDuring1": 1, "statusCount": 2, "watchCount": 2, "watchOpen": True, "hasKeepalive": True})
        self.assertEqual(out["afterTimer"], {"fired": 1, "statusDuring2": 2, "statusCount": 3, "hasKeepalive": True})

    def test_file_waits_for_confirmation_and_checks_before_sending_again(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup([]);
document.documentElement.lang="en";
const {sender,uploads}=await import("./uploads.js");
let ticket="",xhr,bytes=0,label;
const old=document.createElement;
document.createElement=tag=>{const el=old(tag);if(tag==="small")label=el;return el;};
globalThis.XMLHttpRequest=class{
  upload={};headers={};open(){}setRequestHeader(k,v){this.headers[k]=v;}
  send(file){bytes+=file.size;xhr=this;}
};
const u=uploads(sender("host",()=>ticket),()=>u.rows(false));
u.add([new File(["abc"],"file.heic")]);
const waiting=label.textContent;
ticket="one";env.fireTimer(1000);await env.flush();
const key=xhr.headers["X-Upload"];
xhr.upload.onprogress({loaded:3,total:3});
const confirming=label.textContent;
xhr.onabort();xhr.onloadend();await env.flush();
const retrying=label.textContent;
env.fireTimer(2000);await env.flush();
xhr.status=200;xhr.responseText=JSON.stringify({id:"0123456789abcdef",name:"file.heic",size:3});xhr.onload();xhr.onloadend();
await env.flush();
console.log(JSON.stringify([bytes,waiting,confirming,retrying,u.ids(),!!key&&key===xhr.headers["X-Upload"]]));
""")
        self.assertEqual(out[0], 3)
        self.assertIn("connection", out[1])
        self.assertIn("confirm", out[2])
        self.assertIn("retry", out[3])
        self.assertEqual(out[4:], [["0123456789abcdef"], True])

    def test_upload_deadline_survives_clock_changes(self):
        self.assertEqual(self.run_chat("""
const {sender}=await import("./uploads.js");
let xhr,wall=10000000,now=0,aborts=0;
Date.now=()=>wall;
Object.defineProperty(globalThis,"performance",{value:{now:()=>now}});
let check;
globalThis.setInterval=fn=>{check=fn;return 1;};
globalThis.clearInterval=()=>{check=null;};
globalThis.XMLHttpRequest=class{
  upload={};open(){}setRequestHeader(){}send(){xhr=this;}
  abort(){aborts++;this.onabort();this.onloadend();}
};
sender("host",()=>"ticket")({name:"a"},new AbortController().signal,()=>{}).catch(()=>{});
function tick(ms,shift){
  wall+=shift;now+=ms;
  check?.();
  return aborts;
}
const result=[tick(2000,3600000)];
xhr.upload.onprogress({loaded:1,total:1});
result.push(tick(26000,-7200000),tick(66000,66000));
console.log(JSON.stringify(result));
"""), [0, 0, 1])

    def test_upload_releases_timer_and_listener(self):
        self.assertEqual(self.run_chat("""
const {sender}=await import("./uploads.js");
let timers=0,aborts=0;
globalThis.setInterval=()=>++timers;
globalThis.clearInterval=()=>--timers;
globalThis.XMLHttpRequest=class{
  upload={};open(){} setRequestHeader(){} abort(){aborts++;}
  send(file){
    if(file.name==="gone")throw Error("file unavailable");
    this.status=200;this.responseText=JSON.stringify({id:"0123456789abcdef",name:file.name,size:file.size});this.onload();this.onloadend();
  }
};
const results=[];
for(const name of ["sent","gone"]){
  const c=new AbortController();
  const sent=await sender("host",()=>"ticket")({name},c.signal,()=>{}).then(()=>true,()=>false);
  c.abort();
  results.push([sent,timers,aborts]);
}
console.log(JSON.stringify(results));
"""), [[True, 0, 0], [False, 0, 0]])

    def test_upload_keeps_a_whole_character_at_the_name_limit(self):
        name = "📷"+"a"*195+".jpg"
        self.assertEqual(self.run_chat("""
const {sender}=await import("./uploads.js");
let sent;
globalThis.XMLHttpRequest=class{
  upload={};
  open(){}
  setRequestHeader(k,v){if(k==="X-Name")sent=decodeURIComponent(v);}
  send(file){this.status=200;this.responseText=JSON.stringify({id:"0123456789abcdef",name:file.name,size:file.size});this.onload();this.onloadend();}
};
await sender("host",()=>"ticket")({name:"📷"+"a".repeat(195)+".jpg"},new AbortController().signal,()=>{});
console.log(JSON.stringify(sent));
"""), name)

    def test_upload_renews_expired_ticket(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
env.autoMs.add(1000);
let tSeq=0,statusCount=0;
globalThis.fetch=async url=>{
  if(url==="/controller/status"){
    statusCount++;
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  throw new Error(url);
};
const xhrTickets=[];
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onabort?.();}
  send(){
    const ticket=this.headers["X-Ticket"];
    xhrTickets.push(ticket);
    queueMicrotask(()=>{
      if(this.aborted)return;
      if(ticket==="t2"){this.status=200;this.responseText='{"id":"0123456789abcdef","name":"doc.pdf","size":10}';}
      else{this.status=409;this.responseText='{"error":"Please connect again."}';}
      this.onloadend?.();
      this.onload?.();
    });
  }
};
const {startChats}=await import("./chat.js");
startChats();
await env.flush();
const res=await globalThis.__pickers.host.transfer({name:"doc.pdf",size:10},new AbortController().signal,()=>{});

// Also check direct sender(): aborting during renew() stops without sleeping or retrying.
const {sender}=await import("./uploads.js");
const sleeps=[];
globalThis.setTimeout=(fn,ms)=>{sleeps.push(ms);queueMicrotask(fn);return sleeps.length;};
let directTicket="stale",abortTickets=[];
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onabort?.();}
  send(){
    abortTickets.push(this.headers["X-Ticket"]);
    queueMicrotask(()=>{if(this.aborted)return;this.status=409;this.responseText='{"error":"expired"}';this.onloadend?.();this.onload?.();});
  }
};
const ac=new AbortController();
let cancelErr="";
try{await sender("host",()=>directTicket,async()=>{ac.abort();})({name:"a.txt",size:3},ac.signal,()=>{});}
catch(e){cancelErr=e.message;}
console.log(JSON.stringify({id:res.id,xhrTickets,statusCount,cancelErr,abortTickets,sleeps}));
""")
        self.assertEqual(out, {"id": "0123456789abcdef", "xhrTickets": ["t1", "t2"], "statusCount": 2,
                               "cancelErr": "Cancelled", "abortTickets": ["stale"], "sleeps": []})

    def test_reloading_captionless_attachment_draft_keeps_request_id(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
const restoredId="an-earlier-number";
const file={name:"doc.pdf",type:"application/pdf",size:12,lastModified:1};
globalThis.__restore["chat/host"]={number:restoredId,meta:[{name:file.name,size:file.size}],files:[file]};
let tSeq=0;
const sent=[];
globalThis.fetch=async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(url==="/controller/status"){
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  if(url==="/controller/send"){
    sent.push(body);
    return env.ndjson({accepted:true,turn:"m1"});
  }
  throw new Error(url);
};
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onabort?.();}
  send(){
    queueMicrotask(()=>{
      if(this.aborted)return;
      this.status=200;this.responseText='{"id":"0123456789abcdef","name":"doc.pdf","size":12}';
      this.onloadend?.();
      this.onload?.();
    });
  }
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();
const draft=globalThis.__drafts["chat/host"];
const savedBeforeSend=draft.saved.slice();
const panel=chat("host"),form=panel.querySelector("form");
const sendDisabled=panel.querySelector("button[type=submit]").disabled;
await form.onsubmit();
await env.flush();
console.log(JSON.stringify({savedBeforeSend,sendDisabled,sent:sent[0]}));
""", real_media=True)
        self.assertFalse(out["sendDisabled"])
        self.assertTrue(out["savedBeforeSend"])
        self.assertEqual(set(out["savedBeforeSend"]), {"an-earlier-number"})
        self.assertEqual(out["sent"]["request"], "an-earlier-number")
        self.assertEqual(out["sent"]["files"], ["0123456789abcdef"])
        self.assertEqual(out["sent"]["text"], "")

    def test_hidden_tab_upload_renews_expired_ticket_without_watch(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
env.autoMs.add(1000);
let tSeq=0;
const statusBodies=[];
globalThis.fetch=async(url,opts)=>{
  if(url==="/controller/status"){
    statusBodies.push(JSON.parse(opts.body));
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  throw new Error(url);
};
const xhrTickets=[];
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onabort?.();}
  send(){
    const ticket=this.headers["X-Ticket"];
    xhrTickets.push(ticket);
    queueMicrotask(()=>{
      if(this.aborted)return;
      if(ticket==="t2"){this.status=200;this.responseText='{"id":"0123456789abcdef","name":"bg.pdf","size":10}';}
      else{this.status=409;this.responseText='{"error":"Please connect again."}';}
      this.onloadend?.();
      this.onload?.();
    });
  }
};
const {startChats}=await import("./chat.js");
startChats();
await env.flush();
document.hidden=true;env.fireDoc("visibilitychange");await env.flush();
const res=await globalThis.__pickers.host.transfer({name:"bg.pdf",size:10},new AbortController().signal,()=>{});
await env.flush();
console.log(JSON.stringify({id:res.id,xhrTickets,statusBodies,watchCount:env.watches.length,hasKeepalive:env.hasTimer(120000)}));
""")
        self.assertEqual(out, {"id": "0123456789abcdef", "xhrTickets": ["t1", "t2"],
                               "statusBodies": [{"target": "host"}, {"renew": True, "target": "host"}],
                               "watchCount": 1, "hasKeepalive": False})

    def test_codex_real_model_after_handover_refreshes_picker(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
const claudeModels={"claude-opus-5-6":{label:"Opus 5.6",levels:["low","high"]}};
let tSeq=0,stage=0,statusCount=0;
globalThis.fetch=async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(url!=="/controller/status")throw new Error(url);
  statusCount++;
  if(stage===0){
    return env.json({renewed:!!body.renew,state:"idle",binding:"same-pin",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:claudeModels,standing:true,model:"claude-opus-5-6",effort:"high",waiting:false,canSteer:true,canStop:true,media:true,lazy:true,
      duty:{offered:true,holder:"claude",state:"on",number:1}});
  }
  const real=stage===2;
  return env.json({renewed:!!body.renew,state:"idle",binding:"same-pin",boot:"1",ticket:"t"+(++tSeq),agent:"Codex",
    models:real?{"gpt-5.4":{label:"gpt-5.4",levels:["high"]}}:{codex:{label:"codex",levels:[]}},standing:true,
    model:real?"gpt-5.4":"codex",effort:real?"high":"",waiting:false,canSteer:true,canStop:true,media:true,lazy:true,
    duty:{offered:true,holder:"codex",state:real?"on":"asked",number:2}});
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();
const host=chat("host"),model=host.querySelector("#model"),effort=host.querySelector("#effort");
const snap=()=>({models:model.options.map(o=>o.value),model:model.value,efforts:effort.options.map(o=>o.value),effort:effort.value,statusCount});

// 1. Handover begins: holder flips to codex while model is still the placeholder "codex".
stage=1;
env.watches.at(-1).push({state:"idle",standing:true,model:"codex",effort:"",waiting:false,agent:"Codex",
  duty:{offered:true,holder:"codex",state:"asked",number:2}});
await env.flush();
const asked=snap();

// 2. Codex opens its thread and watch() reports its real model/effort without changing holder.
stage=2;
env.watches.at(-1).push({state:"idle",standing:true,model:"gpt-5.4",effort:"high",waiting:false,agent:"Codex",
  duty:{offered:true,holder:"codex",state:"on",number:2}});
await env.flush();
const started=snap();

// 3. Repeat watch event with the same real model does not trigger extra status polls.
env.watches.at(-1).push({state:"idle",standing:true,model:"gpt-5.4",effort:"high",waiting:false,agent:"Codex",
  duty:{offered:true,holder:"codex",state:"on",number:2}});
await env.flush();
console.log(JSON.stringify({asked,started,statusAfterRepeat:statusCount}));
""")
        self.assertEqual(out["asked"], {"models": ["codex"], "model": "codex", "efforts": [], "effort": "", "statusCount": 2})
        self.assertEqual(out["started"], {"models": ["gpt-5.4"], "model": "gpt-5.4", "efforts": ["high"], "effort": "high", "statusCount": 3})
        self.assertEqual(out["statusAfterRepeat"], 3)

    def test_replaced_chat_can_reload_with_saved_attachments_only(self):
        page = (STATIC/"ultra.js").read_text()
        blocked = page[page.index("function blocked("):page.index("// Unsent words are stored")]
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
let binding="one";
globalThis.fetch=async()=>env.json({state:"idle",binding,agent:"Claude",boot:"a",ticket:"t",models:{},media:true});
const chat=await import("./chat.js"), {attachmentsBlock}=chat;
const replaced=new Set(), view={querySelector:()=>null}, tr=()=>"wait", lower=s=>s.toLowerCase();
document.addEventListener("replaced",e=>replaced.add(e.detail));
chat.startChats();await env.flush();
const panel=chat.chat(),unsent=()=>[panel],picker=globalThis.__pickers.host;
panel.querySelector("#mic").getAttribute=()=>"false";
panel.querySelector(".chat-back").hidden=true;  // The initial state in the chat form.
panel.querySelector(".attachment-tray").childElementCount=1;
picker.has=true;picker.safe=true;picker.controls();
""" + blocked + """
const answers=[!!blocked()];
binding="two";env.fireWin("online");await env.flush();
answers.push(!!blocked());
picker.safe=false;answers.push(!!blocked());
picker.safe=true;picker.pending=true;answers.push(!!blocked());
console.log(JSON.stringify(answers));
""")
        self.assertEqual(out, [True, False, True, True])

    def test_replaced_session_cancels_waiting_and_inflight_uploads(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
document.documentElement.lang="en";
const origCreate=document.createElement;
document.createElement=tag=>{
  const el=origCreate(tag);
  el.append=function(...a){this.children.push(...a);};
  el.replaceChildren=function(...a){this.children=a;};
  return el;
};
let tSeq=0;
const bindings={wait:"b1",flight:"b1",conflict:"b1",hidden:"b1"};
globalThis.fetch=async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(url==="/controller/status"){
    return env.json({state:"idle",binding:bindings[body.target],boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  throw new Error(url);
};
const xhrs=[];
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};this.aborted=false;}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onloadend?.();this.onabort?.();}
  send(){xhrs.push(this);}
  respond(status,body){
    if(this.aborted)return;
    this.status=status;this.responseText=JSON.stringify(body);
    this.onloadend?.();this.onload?.();
  }
};
const {startChats,chat}=await import("./chat.js");
startChats();
await env.flush();

const wire=id=>{
  const form=chat(id).querySelector("form");
  const tray=form.querySelector(".attachment-tray"),input=form.querySelector("input[type=file]");
  tray.append=function(...a){this.children.push(...a);};
  tray.replaceChildren=function(...a){this.children=a;};
  return {tray,input,row:()=>tray.children[0]};
};
const wWait=wire("wait"),wFlight=wire("flight"),wConflict=wire("conflict"),wHidden=wire("hidden");

// 1. Offline upload waiting for a ticket cancels immediately when the session is replaced.
env.fireWin("offline");
await env.flush();
wWait.input.files=[{name:"wait.pdf",type:"application/pdf",size:100,lastModified:1}];
await wWait.input.onchange();
await env.flush();
const waitingHadTimer=env.hasTimer(1000);
bindings.wait="b2";
env.fireTimer(3000);
await env.flush();
const waitRow=wWait.row();
const waitAfter={
  waitingHadTimer,
  hasTimer1000:env.hasTimer(1000),
  failed:"failed" in waitRow.dataset,
  barHidden:waitRow.children.find(c=>c.tag==="progress").hidden,
  name:waitRow.children.find(c=>c.tag==="b").textContent,
};
// Clicking Retry on a failed upload after replacement must not re-enter the wait loop.
waitRow.children.find(c=>c.tag==="button"&&c.textContent==="Retry").onclick();
await env.flush();
const waitAfterRetry={
  hasTimer1000:env.hasTimer(1000),
  failed:"failed" in wWait.row().dataset,
  barHidden:wWait.row().children.find(c=>c.tag==="progress").hidden,
};

// 2. XHR in flight is aborted when status() observes a replaced binding.
wFlight.input.files=[{name:"flight.pdf",type:"application/pdf",size:200,lastModified:2}];
await wFlight.input.onchange();
await env.flush();
const flightXhr=xhrs.find(x=>x.headers["X-Target"]==="flight");
bindings.flight="b2";
env.fireTimer(120000);
await env.flush();
const flightRow=wFlight.row();
const flightAfter={
  xhrAborted:flightXhr.aborted,
  hasTimer1000:env.hasTimer(1000),
  failed:"failed" in flightRow.dataset,
  barHidden:flightRow.children.find(c=>c.tag==="progress").hidden,
  name:flightRow.children.find(c=>c.tag==="b").textContent,
};

// 3. XHR failing with 409 triggers renew(), discovers the replaced binding, and stops without looping.
wConflict.input.files=[{name:"conflict.pdf",type:"application/pdf",size:300,lastModified:3}];
await wConflict.input.onchange();
await env.flush();
const conflictXhr=xhrs.find(x=>x.headers["X-Target"]==="conflict");
bindings.conflict="b2";
conflictXhr.respond(409,{error:"Please connect again."});
await env.flush();
const conflictRow=wConflict.row();
const conflictAfter={
  hasTimer1000:env.hasTimer(1000),
  failed:"failed" in conflictRow.dataset,
  barHidden:conflictRow.children.find(c=>c.tag==="progress").hidden,
  name:conflictRow.children.find(c=>c.tag==="b").textContent,
};

// 4. Hidden tab: XHR failing with 409 calls renew() directly, sees binding changed, marks stale and stops without retrying.
wHidden.input.files=[{name:"hidden.pdf",type:"application/pdf",size:400,lastModified:4}];
await wHidden.input.onchange();
await env.flush();
const hiddenXhr=xhrs.find(x=>x.headers["X-Target"]==="hidden");
document.hidden=true;
env.fireDoc("visibilitychange");
await env.flush();
bindings.hidden="b2";
hiddenXhr.respond(409,{error:"Please connect again."});
await env.flush();
const hiddenRow=wHidden.row();
const hiddenAfter={
  xhrCount:xhrs.filter(x=>x.headers["X-Target"]==="hidden").length,
  hasTimer1000:env.hasTimer(1000),
  failed:"failed" in hiddenRow.dataset,
  barHidden:hiddenRow.children.find(c=>c.tag==="progress").hidden,
  name:hiddenRow.children.find(c=>c.tag==="b").textContent,
  presenceState:chat("hidden").querySelector("#presence").dataset.state,
};
console.log(JSON.stringify({waitAfter,waitAfterRetry,flightAfter,conflictAfter,hiddenAfter}));
""", targets=[{"id": t, "name": t, "kind": "controller", "about": "", "ai": ""} for t in ("wait", "flight", "conflict", "hidden")], real_media=True)
        self.assertEqual(out["waitAfter"], {"waitingHadTimer": True, "hasTimer1000": False, "failed": True, "barHidden": True, "name": "wait.pdf"})
        self.assertEqual(out["waitAfterRetry"], {"hasTimer1000": False, "failed": True, "barHidden": True})
        self.assertEqual(out["flightAfter"], {"xhrAborted": True, "hasTimer1000": False, "failed": True, "barHidden": True, "name": "flight.pdf"})
        self.assertEqual(out["conflictAfter"], {"hasTimer1000": False, "failed": True, "barHidden": True, "name": "conflict.pdf"})
        self.assertEqual(out["hiddenAfter"], {"xhrCount": 1, "hasTimer1000": False, "failed": True, "barHidden": True, "name": "hidden.pdf", "presenceState": "offline"})

    def test_upload_renews_expired_ticket_after_connection_reset(self):
        out = self.run_chat("""
import {setup} from "./harness.mjs";
const env=setup(JSON.parse(process.argv[2]));
let tSeq=0,statusCount=0;
globalThis.fetch=async url=>{
  if(url==="/controller/status"){
    statusCount++;
    return env.json({state:"idle",binding:"b1",boot:"1",ticket:"t"+(++tSeq),agent:"Claude",
      models:{"claude-opus-5-6":{label:"Opus",levels:["high"]}},standing:true,model:"claude-opus-5-6",effort:"high",
      waiting:false,canSteer:true,canStop:true,media:true,lazy:true});
  }
  throw new Error(url);
};
const xhrTickets=[];
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onloadend?.();this.onabort?.();}
  send(){
    const ticket=this.headers["X-Ticket"];
    xhrTickets.push(ticket);
    queueMicrotask(()=>{
      if(this.aborted)return;
      if(ticket==="t2"){
        this.status=200;this.responseText='{"id":"abcdef0123456789","name":"big.bin","size":50000000}';
        this.onloadend?.();this.onload?.();
      }else{
        this.onloadend?.();this.onerror?.();
      }
    });
  }
};
const {startChats}=await import("./chat.js");
startChats();
await env.flush();
let res=null,err="";
const pending=globalThis.__pickers.host.transfer({name:"big.bin",size:50_000_000},new AbortController().signal,()=>{})
  .then(r=>{res=r;},e=>{err=e.message;});
await env.flush();
const hadBackoff=env.hasTimer(2000);
for(const ms of [2000,4000,6000]){env.fireTimer(ms);await env.flush();}
await pending;

// Aborting during the err.lost backoff cancels immediately without calling renew().
const {sender}=await import("./uploads.js");
let renewed=0;
globalThis.XMLHttpRequest=class{
  constructor(){this.headers={};this.upload={};}
  open(){}
  setRequestHeader(k,v){this.headers[k]=v;}
  abort(){this.aborted=true;this.onloadend?.();this.onabort?.();}
  send(){queueMicrotask(()=>{if(!this.aborted){this.onloadend?.();this.onerror?.();}});}
};
const ac=new AbortController();
let cancelErr="";
const abortRun=sender("host",()=>"stale",async()=>{renewed++;})({name:"big.bin",size:50_000_000},ac.signal,()=>{})
  .catch(e=>{cancelErr=e.message;});
await env.flush();
const backoffBeforeAbort=env.hasTimer(2000);
ac.abort();
await abortRun;
const backoffAfterAbort=env.hasTimer(2000);
console.log(JSON.stringify({id:res?.id||null,err,xhrTickets,statusCount,hadBackoff,cancelErr,renewed,backoffBeforeAbort,backoffAfterAbort}));
""")
        self.assertEqual(out, {
            "id": "abcdef0123456789", "err": "", "xhrTickets": ["t1", "t2"], "statusCount": 2, "hadBackoff": True,
            "cancelErr": "Cancelled", "renewed": 0, "backoffBeforeAbort": True, "backoffAfterAbort": False,
        })


if __name__ == "__main__":
    unittest.main()
