"""Local dictation boundary. A fake recognizer on a temporary socket, no model and no audio kept."""
import base64
import json
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from controller import gateway, speech
from controller.gateway import Gateway
from hub import machine
import ground
from hub.server import STATIC
from hub.store import Problem
from hub.targets import Target

SOUND = base64.b64encode(b"\x01\x02"*800).decode()


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"speech.sock"
        self.enterContext(patch.object(speech, "SOCKET", self.path))
        self.received = []

    def serve(self, answer):
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(str(self.path))
        server.listen(1)

        def once():
            link, _ = server.accept()
            with link, link.makefile("rb") as data:
                size, = struct.unpack(">I", data.read(4))
                self.received.append(data.read(size))
                link.sendall(answer)
        thread = threading.Thread(target=once)
        thread.start()
        self.addCleanup(thread.join, 5)

    @unittest.skipUnless(machine.SOCKETS, ground.LINUX_ONLY)
    def test_words_come_back_for_exactly_the_sent_audio(self):
        self.serve(json.dumps({"text": "Hello there"}).encode()+b"\n")
        self.assertEqual(speech.transcribe(SOUND), "Hello there")
        self.assertEqual(self.received, [b"\x01\x02"*800])

    def test_repeated_instruction_is_not_speech(self):
        for echo in (speech.PROMPT, speech.PROMPT[:90], speech.TERMS, "Claude, Opus, Codex, Gemini, Agent, Sonnet, Tailscale."):
            self.assertEqual(speech.spoken(echo), "", echo)
        self.assertEqual(speech.spoken(f"{speech.PROMPT} Put the temperature into the top bar."), "Put the temperature into the top bar.")
        for said in ("Show Claude, Gemini and Codex.", "Take out the words Claude, Opus, Codex, Gemini, Agent and add the temperature.", "GPU"):
            self.assertEqual(speech.spoken(said), said)

    def test_sentence_with_for_example_is_kept(self):
        for said in ("Add a test, for example for empty input. Then check the logs.", "Use a short name, for example foo."):
            self.assertEqual(speech.spoken(said), said)
        self.assertEqual(speech.spoken(f"{speech.PROMPT} Add a test, for example for empty input."), "Add a test, for example for empty input.")
        self.assertEqual(speech.spoken(speech.PROMPT[:60]), "")
        first, _, last = speech.PROMPT.partition(speech.TERMS)
        self.assertEqual(speech.spoken(first.partition(", ")[0].partition(chr(0xff0c))[0]+"."), "")
        mixed = first.replace(", ", chr(0xff0c))
        self.assertEqual(speech.spoken(mixed+"Agent Hub, Claude."), "")
        self.assertEqual(speech.spoken(mixed+speech.TERMS+last+" Put the temperature into the top bar."),
                         "Put the temperature into the top bar.")

    def test_heard_replacements_keep_spaces_before_symbols(self):
        with patch.object(speech, "MEANT", [(re.compile("offers"), "Opus")]):
            for text, want in (
                ('Ask offers to run --check on /tmp/log and compare (a) with "b" for $5.',
                 'Ask Opus to run --check on /tmp/log and compare (a) with "b" for $5.'),
                ("Ask offers to check .env, ./bin/hub, :8080, !flag and a != 0.",
                 "Ask Opus to check .env, ./bin/hub, :8080, !flag and a != 0."),
                ("Ask offers to run git add . and check [ -f /tmp/log ]",
                 "Ask Opus to run git add . and check [ -f /tmp/log ]"),
                ("Ask offers to run find . -name '*.py'",
                 "Ask Opus to run find . -name '*.py'"),
                ("Ask offers to run { echo ok; }",
                 "Ask Opus to run { echo ok; }"),
                ("Ask offers to check a ? b : c and if ! grep foo bar",
                 "Ask Opus to check a ? b : c and if ! grep foo bar"),
            ):
                self.assertEqual(speech.spoken(text), want)
        with patch.object(speech, "MEANT", [(re.compile(r"\bum\b"), "")]):
            for text, want in (
                ("um Ask um to run --check, please um, on (a um) and um.", "Ask to run --check, please, on (a) and."),
                ("Ask um to run git add . and check [ -f /tmp/log ]", "Ask to run git add . and check [ -f /tmp/log ]"),
                ("Ask um", "Ask"),
                ("um hi", "hi"),
                ("Wait um...", "Wait..."),
                ("Really um?!", "Really?!"),
                ("Stop um!!", "Stop!!"),
                ("What um??", "What??"),
                ("\uff08Ask um.\uff09", "\uff08Ask.\uff09"),
                ("\u300cAsk um.\u300d", "\u300cAsk.\u300d"),
                ("\u2018Ask um.\u2019", "\u2018Ask.\u2019"),
                ('Search for "foo um" in the logs', 'Search for "foo" in the logs'),
                ("He said 'hello um'", "He said 'hello'"),
                ('Ask um "b"', 'Ask "b"'),
            ):
                self.assertEqual(speech.spoken(text), want)
        with patch.object(speech, "MEANT", [(re.compile("\u6e29\u5ea6"), "Opus ")]):
            for text, want in (
                ("\u628a\u6e29\u5ea6\uff0c\u52a0\u5230 /tmp/log\u3002", "\u628aOpus\uff0c\u52a0\u5230 /tmp/log\u3002"),
                ("\u628a\u6e29\u5ea6\u52a0\u5230", "\u628aOpus \u52a0\u5230"),
                ("\u628a\u6e29\u5ea6", "\u628aOpus"),
                ("\u7528\u6e29\u5ea6:\u68c0\u67e5\u65e5\u5fd7", "\u7528Opus:\u68c0\u67e5\u65e5\u5fd7"),
                ("\u7528\u6e29\u5ea6?\u8fd8\u662fSonnet", "\u7528Opus?\u8fd8\u662fSonnet"),
                ("\u628a\u6e29\u5ea6\u2026\u2026", "\u628aOpus\u2026\u2026"),
                ("\u300e\u6e29\u5ea6\u300f", "\u300eOpus\u300f"),
                ('\u628a"\u6e29\u5ea6"\u52a0\u5230\u65e5\u5fd7', '\u628a"Opus"\u52a0\u5230\u65e5\u5fd7'),
                ("\u6e29\u5ea6's log", "Opus's log"),
                ("\u628a\u6e29\u5ea6'*.py'", "\u628aOpus '*.py'"),
                ('\u628a\u6e29\u5ea6"foo"', '\u628aOpus "foo"'),
                ("\u628a\u6e29\u5ea6's'", "\u628aOpus 's'"),
                ("\u628a\u6e29\u5ea6'\u65e5\u5fd7'", "\u628aOpus '\u65e5\u5fd7'"),
            ):
                self.assertEqual(speech.spoken(text), want)
        with patch.object(speech, "MEANT", [(re.compile(r"\bcomma\b"), ","), (re.compile(r"\bperiod\b"), "."),
                                            (re.compile("\u6e29\u5ea6"), "Opus "), (re.compile("\u53e5\u53f7"), chr(0x3002)),
                                            (re.compile("dotenv"), ".env")]):
            for text, want in (
                ("Ask Opus comma then check", "Ask Opus, then check"),
                ("Ask Opus period Then check", "Ask Opus. Then check"),
                ("\u68c0\u67e5\u65e5\u5fd7 \u53e5\u53f7", "\u68c0\u67e5\u65e5\u5fd7\u3002"),
                ("\u7528\u6e29\u5ea6\u53e5\u53f7", "\u7528Opus\u3002"),
                ("Ask Opus to check dotenv", "Ask Opus to check .env"),
            ):
                self.assertEqual(speech.spoken(text), want)

    def test_stopped_or_broken_recognizer_is_explained(self):
        if not machine.SOCKETS:
            # At once and with what helps there. The page would wait for a recognizer that is only restarting.
            with self.assertRaisesRegex(Problem, r"Win \+ H") as refused:
                speech.transcribe(SOUND)
            self.assertEqual(refused.exception.status, 400)
            return
        with self.assertRaisesRegex(Problem, "does not respond"):
            speech.transcribe(SOUND)
        self.serve(b"")
        with self.assertRaisesRegex(Problem, "does not respond"):
            speech.transcribe(SOUND)

    def test_only_short_plain_audio_is_accepted(self):
        self.assertEqual(speech.decode(SOUND), b"\x01\x02"*800)
        for bad in ("", "***", base64.b64encode(b"abc").decode(), base64.b64encode(bytes(speech.LIMIT+2)).decode()):
            with self.assertRaises(Problem):
                speech.transcribe(bad)

    def test_page_needs_a_live_ticket_and_reaches_no_controller(self):
        calls = []

        def run(payload):
            calls.append(payload)
            yield {"thread": "seat", "state": "idle"}
        web = Gateway(run)
        body = {"ticket": web.status("owner")["ticket"], "audio": SOUND}
        with patch.object(gateway.speech, "transcribe", return_value="Good") as local:
            self.assertEqual(web.voice("owner", body), {"text": "Good"})
            for actor, bad in (("other", body), ("owner", {**body, "ticket": "x"}), ("owner", {**body, "path": "/"}),
                               ("owner", {**body, "audio": 1})):
                with self.assertRaises(Problem):
                    web.voice(actor, bad)
            with self.assertRaisesRegex(Problem, "refresh"):
                web.voice("owner", {"ticket": "x", "sdp": "v=0"})
            self.assertEqual(local.call_count, 1)
        self.assertEqual(calls, [{}])

    def test_words_become_english_under_the_same_ticket(self):
        web = Gateway(lambda payload: iter([{"thread": "seat", "state": "idle"}]))
        body = {"ticket": web.status("owner")["ticket"], "text": "Good", "about": "host"}
        with patch.object(gateway.english, "prompt", return_value={"text": "Good", "by": "x"}) as turn:
            self.assertEqual(web.voice("owner", body, True)["text"], "Good")
            self.assertEqual(turn.call_args.args[:3], ("Good", True, False))
            for actor, bad in (("other", body), ("owner", {**body, "ticket": "x"}), ("owner", {**body, "audio": SOUND}), ("owner", {**body, "text": 1})):
                with self.assertRaises(Problem):
                    web.voice(actor, bad)
            # Words without a chat are never taken for the host's.
            with self.assertRaises(Problem) as refused:
                web.voice("owner", {k: v for k, v in body.items() if k != "about"})
            self.assertEqual((refused.exception.status, turn.call_count), (400, 1))
            # An answer on a card, by the host's gateway: the chat that asked decides who may read it.
            known = {**gateway.english.TARGETS, "diary": Target("diary", "controller", "Diary controller", "Diary", Path("/tmp/notes")),
                     "helper": Target("helper", "agent", "Helper", "Helper", Path("/tmp/notes"), parent="diary")}
            with patch.object(gateway.english, "TARGETS", known):
                with patch.dict(gateway.english.SETTINGS, claude_only=[], as_is=[]):
                    for about, private in (("diary", False), ("helper", False), ("host", False), ("unknown", True)):
                        web.voice("owner", {**body, "about": about})
                        self.assertEqual(turn.call_args.args[:3], ("Good", private, False))
                with patch.dict(gateway.english.SETTINGS, claude_only=["diary"], as_is=[]):
                    for about, private in (("diary", True), ("helper", True), ("host", False)):
                        web.voice("owner", {**body, "about": about})
                        self.assertEqual(turn.call_args.args[:3], ("Good", private, False))
                        web.voice("owner", {**body, "about": about, "spoken": "yes"})
                        self.assertEqual(turn.call_args.args[:3], ("Good", private, True))
                with patch.dict(gateway.english.SETTINGS, claude_only=["notes"], as_is=[]):
                    for about, private in (("diary", True), ("helper", True), ("host", False)):
                        web.voice("owner", {**body, "about": about})
                        self.assertEqual(turn.call_args.args[:3], ("Good", private, False))
                with patch.dict(gateway.english.SETTINGS, claude_only=["host"], as_is=[]):
                    for about, private in (("host", True), ("diary", False)):
                        web.voice("owner", {**body, "about": about})
                        self.assertEqual(turn.call_args.args[:3], ("Good", private, False))
        self.assertEqual([name for name, *_ in gateway.english.WAYS(True)], ["Claude"])
        with patch.object(gateway.english.deepseek, "kept", return_value=True):  # Without a key nobody asks there.
            self.assertEqual([name for name, *_ in gateway.english.WAYS(False)], ["DeepSeek Pro", "DeepSeek", "Claude"])

    def test_report_is_one_line_of_numbers_and_a_device_name(self):
        good = {"outcome": "silent", "device": "Mic\nx", "seconds": 4, "peak": 0.0, "frames": 9, "pieces": 0, "inputs": 2,
                "muted": True, "switched": False, "known": True, "held": 0, "english": "off"}
        line = speech.report(good)
        self.assertNotIn("\n", line)
        self.assertEqual(json.loads(line)["peak"], 0.0)
        self.assertEqual(json.loads(speech.report({k: v for k, v in good.items() if k != "english"}))["english"], "unknown")
        for bad in ({**good, "text": "x"}, {**good, "outcome": "spoken words"}, {**good, "english": "spoken words"}, {**good, "peak": float("nan")},
                    {**good, "pieces": True}, {**good, "device": "x"*81}, []):
            with self.assertRaises(Problem):
                speech.report(bad)


DICTATION = r"""
let now=0,nextId=1;
const timers=new Map(),nodes=[];
globalThis.setTimeout=(fn,ms=0,...args)=>{const id=nextId++;timers.set(id,{at:now+ms,fn,args});return id;};
globalThis.clearTimeout=id=>{timers.delete(id);};
if(globalThis.AbortSignal)Object.defineProperty(AbortSignal,"timeout",{configurable:true,writable:true,value:()=>new AbortController().signal});
globalThis.addEventListener=()=>{};
globalThis.window=globalThis;
globalThis.NodeFilter={SHOW_TEXT:4};
globalThis.matchMedia=()=>({matches:true});
globalThis.document={addEventListener(){},createTreeWalker:()=>({nextNode:()=>null}),body:{querySelectorAll:()=>[]},hidden:false,hasFocus:()=>true,documentElement:{lang:"en",dataset:{hub:"agents",prompts:"en"},classList:{remove(){}}}};
Object.defineProperty(globalThis,"localStorage",{configurable:true,writable:true,value:{getItem:()=>null,setItem(){}}});
const stream=()=>{
  const tracks=[{label:"Test mic",muted:false,readyState:"live",addEventListener(){},stop(){this.readyState="ended";},getSettings(){return {groupId:"g1"};}}];
  return {getTracks:()=>tracks,getAudioTracks:()=>tracks};
};
Object.defineProperty(globalThis,"navigator",{configurable:true,writable:true,value:{
  userAgent:"",platform:"",maxTouchPoints:0,
  mediaDevices:{getUserMedia:async()=>stream(),enumerateDevices:async()=>[]}
}});
globalThis.AudioContext=class{
  constructor(){this.sampleRate=16000;this.state="running";this.destination={};this.audioWorklet={addModule:async()=>{}};}
  addEventListener(){}
  async resume(){}
  async close(){this.state="closed";}
  createMediaStreamSource(){return {connect:x=>x};}
};
globalThis.AudioWorkletNode=class{
  constructor(){this.port={onmessage:null};nodes.push(this);}
  connect(x){return x;}
  disconnect(){}
};
globalThis.OfflineAudioContext=class{
  constructor(_ch,len){this.data=new Float32Array(len);}
  createBuffer(){const data=this.data;return {copyToChannel(src,_c,at){data.set(src,at);}};}
  createBufferSource(){return {connect(){},start(){}};}
  get destination(){return {};}
  async startRendering(){return {getChannelData:()=>this.data};}
};
const {dictation}=await import("./dictation.js");
const prompts=await import("./prompts.js");
const flush=async()=>{for(let i=0;i<40;i++)await Promise.resolve();};
const advance=async ms=>{
  const target=now+ms;
  for(;;){
    let pick=null;
    for(const [id,t] of timers)if(t.at<=target&&(!pick||t.at<pick.t.at))pick={id,t};
    if(!pick)break;
    timers.delete(pick.id);
    now=pick.t.at;
    pick.t.fn(...pick.t.args);
    await flush();
  }
  now=target;
  await flush();
};
class Box extends EventTarget{
  constructor(value=""){
    super();
    this.value=value;this.selectionStart=this.selectionEnd=value.length;
    this.maxLength=16000;this.isConnected=true;this.readOnly=false;this.scrollTop=this.scrollHeight=0;
  }
  focus(){}
  setRangeText(rep,start=this.selectionStart,end=this.selectionEnd,mode="preserve"){
    this.value=this.value.slice(0,start)+rep+this.value.slice(end);
    if(mode==="end")this.selectionStart=this.selectionEnd=start+rep.length;
    else if(mode==="start")this.selectionStart=this.selectionEnd=start;
    else if(mode==="select"){this.selectionStart=start;this.selectionEnd=start+rep.length;}
    else{
      const delta=rep.length-(end-start),shift=p=>p>end?p+delta:p>start?start+rep.length:p;
      this.selectionStart=shift(this.selectionStart);this.selectionEnd=shift(this.selectionEnd);
    }
  }
}
const ok=body=>Promise.resolve({ok:true,status:200,json:async()=>body});
const feed=(node,n,v)=>{for(let i=0;i<n;i++)node.port.onmessage({data:new Float32Array(2048).fill(v)});};
const speak=async(node,s,words)=>{
  feed(node,5,.2);feed(node,7,0);await flush();
  s.audio.at(-1).resolve(words);await flush();
  s.audio.at(-1).resolve(words);await flush();
};
function session(initial="",{english=false,translate=s=>"EN:"+s}={}){
  const text=new Box(initial),span={textContent:""},hints=[],audio=[],translated=[];
  const mic={querySelector:()=>span,setAttribute(){},style:{setProperty(){},removeProperty(){}}};
  const swap={hidden:true,textContent:"",onclick:null};
  const post=(_action,body,signal)=>{
    if(body.report)return ok({});
    if("text" in body){translated.push(body.text);return ok({text:translate(body.text)});}
    if(signal?.aborted)return Promise.reject(new DOMException("aborted","AbortError"));
    let resolve,reject;
    const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});
    signal?.addEventListener("abort",()=>reject(new DOMException("aborted","AbortError")));
    const blocks=Buffer.from(body.audio,"base64").length/4096;
    audio.push({blocks,reply:resolve,resolve:words=>resolve({ok:true,status:200,json:async()=>({text:words})})});
    return promise;
  };
  const way={post,ticket:()=>"t1",renew:async()=>{},about:"host"};
  const own=english?prompts.tongue({text,swap,...way}):null;
  const voice=dictation({text,mic,hint:m=>hints.push(m),controls(){},...way,...(own?{turned:own.turned,wanted:own.wanted}:{})});
  return {text,voice,audio,translated,hints};
}
const start=async s=>{await s.voice.start();if(!s.voice.listening())throw new Error("not listening: "+s.hints.join("; "));return nodes.at(-1);};
const kind=process.argv[2];
let out;
if(kind==="as_said"){
  document.createElement=()=>({setAttribute(){}});
  const [button]=prompts.promptSwitch("host"),original="\u4fdd\u5b58",late=()=>{button.onclick();return "Save";};
  const text=new Box(original),field=prompts.tongue({text,swap:{},ticket:()=>"t",post:()=>ok({text:late()})});
  await field.ready();
  out=[field.words()];
  button.onclick();
  const s=session("",{english:true,translate:late}),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve(original);await flush();
  const done=s.voice.stop();
  await advance(250);
  s.audio[1].resolve(original);await done;
  out.push(s.translated,s.text.value);
}else if(kind==="other_field"){
  const a=session(),b=session();
  a.text.focus=()=>{document.activeElement=a.text;};
  await start(a);
  a.voice.stop();
  document.activeElement=b.text;
  await advance(250);
  out=document.activeElement===b.text;
}else if(kind==="two_tabs"){
  let held=false;
  navigator.locks={async request(name,options,run){
    if(held)return run(null);
    held=true;
    try{await run({name});}finally{held=false;}
  }};
  const a=session(),b=session();
  const other=(await import("./dictation.js?tab")).dictation;
  const second=other({text:b.text,mic:{querySelector:()=>({}),setAttribute(){},style:{removeProperty(){}}},
    hint(){},controls(){},ticket:()=>"t",post:()=>ok({})});
  await start(a);
  await second.start();
  out=[second.listening(),nodes.length];
  await a.voice.stop(true);
  await flush();
  await second.start();
  out.push(second.listening());
}else if(kind==="offline_draft"){
  const calls=[];
  globalThis.fetch=async(url,options)=>{
    const body=JSON.parse(options.body);
    calls.push([url,body]);
    return ok({ticket:"draft"});
  };
  const way=prompts.gate("new project");
  await way.renew();
  out={calls,ticket:way.ticket()};
}else if(kind==="late_devices"||kind==="filter_devices"){
  const s=session();
  await start(s);
  const opened=[];
  let list;
  navigator.mediaDevices.enumerateDevices=()=>new Promise(r=>{list=r;});
  navigator.mediaDevices.getUserMedia=async({audio})=>{opened.push(audio.deviceId.exact);return stream();};
  await advance(800);
  if(kind==="late_devices")await s.voice.stop(true);
  const input=(deviceId,groupId=deviceId)=>({kind:"audioinput",deviceId,groupId,label:deviceId});
  list([input("loopback"),input("duplicate","g1"),input("headset")]);
  await flush();
  out=opened;
}else if(kind==="broken_body"){
  const s=session(),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].reply({ok:true,status:200,json:async()=>{throw new SyntaxError();}});
  await flush();await advance(700);
  const before=s.text.value;
  s.audio.at(-1).resolve("back");await flush();
  out=[before,s.text.value,s.audio.map(a=>a.blocks)];
}else if(kind==="empty_selection"){
  const s=session("keep");
  s.text.selectionStart=0;
  const node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve("");await flush();
  out=s.text.value;
}else if(kind==="empty_final"||kind==="erase_preview"){
  const s=session("draft"),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve("wait");await flush();
  if(kind==="erase_preview"){
    s.text.setRangeText("",5,10,"end");
    s.text.dispatchEvent(new Event("input"));
  }
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve("");await flush();
  out=[await done,s.text.value];
}else if(kind==="blank_tail"){
  const s=session(),node=await start(s);
  await speak(node,s,"Wait.");
  feed(node,4,.2);  // A last word too short for a preview.
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve("");await flush();
  s.audio.at(-1).resolve("Wait.");await flush();
  out=[await done,s.text.value];
}else if(kind==="short_tail"){
  const s=session(),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve("read");await flush();
  feed(node,2,.2);feed(node,7,0);await flush();
  s.text.setRangeText("set",0,4,"end");
  s.text.dispatchEvent(new Event("input"));
  s.audio[1].resolve("read go");await flush();
  s.audio.at(-1).resolve("go");await flush();
  out=[s.text.value,s.audio.at(-1).blocks];
}else if(kind==="quote_overflow"){
  const s=session(),node=await start(s);
  s.text.maxLength=10;
  feed(node,4,.2);
  s.text.dispatchEvent(new CustomEvent("quote",{detail:"map",cancelable:true}));
  await flush();
  s.audio[0].resolve("12345678");await flush();
  const done=s.voice.stop();await advance(250);
  out=[await done,s.text.value];
}else if(kind==="stop_during_preview"){
  const s=session(),node=await start(s);
  feed(node,6,.2);await flush();
  feed(node,3,.2);
  const done=s.voice.stop();
  feed(node,1,.2);
  s.audio[0].resolve("First part");await flush();
  const beforeTimer={current:s.voice.current(),calls:s.audio.length,text:s.text.value};
  await advance(250);
  feed(node,5,.4);feed(node,7,0);await flush();
  for(let i=1;i<s.audio.length&&i<5;i++){s.audio[i].resolve(i===1?"First part, final words":"Late");await flush();}
  out={beforeTimer,okDone:await done,current:s.voice.current(),blocks:s.audio.map(a=>a.blocks),text:s.text.value};
}else if(kind==="stop_during_queued"){
  const s=session(),node=await start(s);
  await speak(node,s,"One.");
  feed(node,5,.2);feed(node,7,0);await flush();
  s.audio[2].resolve("Two");await flush();
  feed(node,4,.2);
  const done=s.voice.stop();
  s.audio[3].resolve("Two.");await flush();
  const beforeTimer={current:s.voice.current(),blocks:s.audio.map(a=>a.blocks)};
  await advance(250);
  for(let i=4;i<s.audio.length&&i<8;i++){
    s.audio[i].resolve(s.audio[i].blocks===4?"Three.":s.audio[i].blocks===28?"One, two, three.":"One. Two.");
    await flush();
  }
  out={beforeTimer,okDone:await done,blocks:s.audio.map(a=>a.blocks),text:s.text.value};
}else if(kind==="stop_preview_after_timer"){
  const s=session(),node=await start(s);
  feed(node,6,.2);await flush();
  feed(node,3,.2);
  const done=s.voice.stop();
  await advance(250);
  s.audio[0].resolve("First part");await flush();
  for(let i=1;i<s.audio.length&&i<5;i++){s.audio[i].resolve("First part, final words");await flush();}
  out={okDone:await done,blocks:s.audio.map(a=>a.blocks),text:s.text.value};
}else if(kind==="delete_across_start_short"){
  const zh="\u628a\u6e29\u5ea6\u52a0\u5230\u9876\u680f";
  const s=session("Already in the draft",{english:true,translate:()=>"Put the temperature in the top bar."}),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve("one");await flush();
  s.text.value="";s.text.selectionStart=s.text.selectionEnd=0;s.text.dispatchEvent(new Event("input"));
  feed(node,5,.2);
  const done=s.voice.stop();
  await advance(250);
  s.audio[1].resolve(zh);await flush();
  out={okDone:await done,translated:s.translated,text:s.text.value};
}else if(kind==="delete_across_start_long"){
  const zh="\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u6d4b\u8bd5\u6587\u672c";
  const s=session("Ten chars!",{english:true,translate:()=>"Translated whole text."}),node=await start(s);
  await speak(node,s,"one");
  s.text.value="";s.text.selectionStart=s.text.selectionEnd=0;s.text.dispatchEvent(new Event("input"));
  feed(node,5,.2);
  const done=s.voice.stop();
  await advance(250);
  s.audio[2].resolve(zh);await flush();
  out={okDone:await done,blocks:s.audio.map(a=>a.blocks),translated:s.translated,text:s.text.value};
}else if(kind==="delete_partial_across_start"){
  const zh="\u628a\u6e29\u5ea6\u52a0\u5230\u9876\u680f";
  const s=session("Keep: old prefix text",{english:true,translate:()=>"Put the temperature in the top bar."}),node=await start(s);
  feed(node,6,.2);await flush();
  s.audio[0].resolve("one");await flush();
  s.text.value="Keep: ";s.text.selectionStart=s.text.selectionEnd=6;s.text.dispatchEvent(new Event("input"));
  feed(node,5,.2);
  const done=s.voice.stop();
  await advance(250);
  s.audio[1].resolve(zh);await flush();
  out={okDone:await done,translated:s.translated,text:s.text.value};
}else throw new Error("unknown case: "+kind);
console.log(JSON.stringify(out));
process.exit(0);
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class DictationTests(unittest.TestCase):
    def run_case(self, kind):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("dictation.js", "lang.js", "english.js", "hearing.js", "prompts.js", "shown.js", "ui.js", "clock.js"):
                if (STATIC/name).exists():  # The published copy is English alone and needs no word list.
                    shutil.copy(STATIC/name, folder)
            (Path(folder)/"targets.js").write_text("export const targets=[];")
            (Path(folder)/"package.json").write_text('{"type":"module"}')
            (Path(folder)/"run.js").write_text(DICTATION)
            run = subprocess.run([shutil.which("node"), "run.js", kind], cwd=folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_as_said_wins_while_english_is_on_the_way(self):
        original = "\u4fdd\u5b58"
        self.assertEqual(self.run_case("as_said"), [original, [original], original])

    def test_late_stop_keeps_focus_in_other_chat(self):
        self.assertTrue(self.run_case("other_field"))

    def test_second_tab_can_record_only_after_first_stops(self):
        self.assertEqual(self.run_case("two_tabs"), [False, 1, True])

    def test_late_devices_cannot_reopen_microphone(self):
        self.assertEqual(self.run_case("late_devices"), [])

    def test_search_skips_loopback_and_current_input(self):
        self.assertEqual(self.run_case("filter_devices"), ["headset"])

    def test_broken_body_retries_the_same_audio(self):
        self.assertEqual(self.run_case("broken_body"), ["", "back", [6, 6]])

    def test_empty_preview_keeps_selected_text(self):
        self.assertEqual(self.run_case("empty_selection"), "keep")

    def test_empty_final_leaves_preview_for_review(self):
        self.assertEqual(self.run_case("empty_final"), [False, "draft wait"])

    def test_erased_preview_cannot_send_an_older_draft(self):
        self.assertEqual(self.run_case("erase_preview"), [False, "draft"])

    def test_unheard_last_word_without_preview_blocks_direct_send(self):
        self.assertEqual(self.run_case("blank_tail"), [False, "Wait."])

    def test_edit_does_not_drop_a_short_last_word(self):
        self.assertEqual(self.run_case("short_tail"), ["set go", 9])

    def test_quote_that_no_longer_fits_blocks_send(self):
        self.assertEqual(self.run_case("quote_overflow"), [False, "12345678"])

    def test_recorder_mixes_channels_and_preserves_block_edges(self):
        script = """
          const blocks=[];
          globalThis.AudioWorkletProcessor=class{port={postMessage:a=>blocks.push(a.slice())};};
          globalThis.registerProcessor=(_,Recorder)=>{
            const r=new Recorder();
            r.process([[]]);
            for(let i=0;i<32;i++)r.process([[new Float32Array(128).fill(i),new Float32Array(128).fill(i+1)]]);
            console.log(JSON.stringify(blocks.map(a=>[a.length,a[0],a.at(-1)])));
          };
        """
        run = subprocess.run([shutil.which("node"), "-"], input=script+(STATIC/"recorder.js").read_text(),
                             capture_output=True, text=True, timeout=5)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), [[2048, .5, 15.5], [2048, 16.5, 31.5]])

    def test_draft_asks_for_a_voice_ticket(self):
        self.assertEqual(self.run_case("offline_draft"), {
            "calls": [["/controller/status", {"target": "host", "voice": "new project"}]], "ticket": "draft"})

    def test_stopping_while_recognition_finishes_keeps_the_last_words(self):
        seen = self.run_case("stop_during_preview")
        self.assertEqual(seen["beforeTimer"], {"current": True, "calls": 1, "text": "First part"})
        self.assertEqual((seen["okDone"], seen["current"], seen["blocks"], seen["text"]), (True, False, [6, 10], "First part, final words"))

        queued = self.run_case("stop_during_queued")
        self.assertEqual(queued["beforeTimer"], {"current": True, "blocks": [6, 12, 6, 12]})
        self.assertEqual((queued["okDone"], queued["blocks"], queued["text"]), (True, [6, 12, 6, 12, 4, 28], "One, two, three."))

        after = self.run_case("stop_preview_after_timer")
        self.assertEqual((after["okDone"], after["blocks"], after["text"]), (True, [6, 9], "First part, final words"))

    def test_deleting_across_dictation_start_still_translates_new_speech(self):
        short = self.run_case("delete_across_start_short")
        zh = "\u628a\u6e29\u5ea6\u52a0\u5230\u9876\u680f"
        self.assertEqual(short, {"okDone": True, "translated": [zh], "text": "Put the temperature in the top bar."})

        long = self.run_case("delete_across_start_long")
        long_zh = "\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u6d4b\u8bd5\u6587\u672c"
        self.assertEqual(long, {"okDone": True, "blocks": [6, 12, 5], "translated": [long_zh], "text": "Translated whole text."})

        partial = self.run_case("delete_partial_across_start")
        self.assertEqual(partial, {"okDone": True, "translated": [zh], "text": "Keep: Put the temperature in the top bar."})


if __name__ == "__main__":
    unittest.main()
