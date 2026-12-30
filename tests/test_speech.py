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
        for echo in (speech.PROMPT, speech.PROMPT[:90], speech.TERMS, "Claude, Opus, Codex, Gemini, Agent, Tailscale."):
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

    def test_real_lists_and_spelling_requests_are_not_prompt_echoes(self):
        ending = speech.PROMPT.partition(speech.TERMS)[2]
        for said in ("Claude, Codex, GitHub, token, CPU, GPU.", "GPU, CPU, GPU, CPU, GPU, CPU.",
                     "Use Chinese for the panel"+ending):
            with self.subTest(said=said):
                self.assertEqual(speech.spoken(said), said)
        for copies in (1, 2):
            self.assertEqual(speech.spoken((ending[1:]*copies).strip()), "")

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
        with self.assertRaisesRegex(Problem, "did not respond"):
            speech.transcribe(SOUND)
        self.serve(b"")
        with self.assertRaisesRegex(Problem, "did not respond"):
            speech.transcribe(SOUND)

    @unittest.skipIf("speech" in machine.LACKS, ground.LINUX_ONLY)
    def test_exit_halfway_through_a_word_leaves_no_partial_result(self):
        with patch.object(speech.socket, "socket") as client:
            link = client.return_value.__enter__.return_value
            link.recv.side_effect = [b'{"text":"hel', b"", b'{"text":"hello"}\n']
            with self.assertRaises(Problem) as caught:
                speech.transcribe(SOUND)
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(speech.transcribe(SOUND), "hello")
            first, second = link.sendall.call_args_list
            self.assertEqual(first, second)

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
            with self.assertRaisesRegex(Problem, "Reload"):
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
        with patch.dict(gateway.english.SETTINGS, translation_flash_only=False), patch.object(gateway.english.deepseek, "translation_kept", return_value=True):
            self.assertEqual([name for name, *_ in gateway.english.WAYS(True)], ["Claude"])
            self.assertEqual([name for name, *_ in gateway.english.WAYS(False)], ["DeepSeek Pro", "DeepSeek", "Claude"])

    def test_report_is_one_line_of_numbers_and_a_device_name(self):
        good = {"outcome": "silent", "device": "Mic\nx", "seconds": 4, "peak": 0.0, "frames": 9, "pieces": 0, "inputs": 2,
                "muted": True, "switched": False, "known": True, "held": 0, "english": "off"}
        line = speech.report(good)
        self.assertEqual(json.loads(line)["reason"], 0)
        self.assertEqual(json.loads(speech.report({**good, "reason": 1}))["reason"], 1)
        for reason in (-1, 99, True, "private"):
            with self.assertRaises(Problem):
                speech.report({**good, "reason": reason})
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
  userAgent:process.argv[2].startsWith("desktop_")?"Windows agents-desktop/1.0 Electron/45.8.2":
    process.argv[2]==="other_denied"?"Linux Electron/45.8.2":"",platform:"",maxTouchPoints:0,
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
    if(body.report){result.report=body.report;return ok({});}
    if("text" in body){translated.push(body.text);return ok({text:translate(body.text)});}
    if(signal?.aborted)return Promise.reject(new DOMException("aborted","AbortError"));
    let resolve,reject;
    const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});
    signal?.addEventListener("abort",()=>reject(new DOMException("aborted","AbortError")));
    const blocks=Buffer.from(body.audio,"base64").length/4096;
    audio.push({blocks,reject,reply:resolve,resolve:words=>resolve({ok:true,status:200,json:async()=>({text:words})})});
    return promise;
  };
  const way={post,ticket:()=>"t1",renew:async()=>{},about:"host"};
  const own=english?prompts.tongue({text,swap,...way}):null;
  const voice=dictation({text,mic,hint:m=>hints.push(m),controls(){},...way,...(own?{turned:own.turned,wanted:own.wanted}:{})});
  const result={text,voice,audio,translated,hints};
  return result;
}
const start=async s=>{await s.voice.start();if(!s.voice.listening())throw new Error("not listening: "+s.hints.join("; "));return nodes.at(-1);};
const kind=process.argv[2];
let out;
if(kind==="lock" || kind==="switch_app"){
  const events=new EventTarget();
  document.addEventListener=events.addEventListener.bind(events);
  const s=session("typed"), node=await start(s);
  feed(node,4,.2);
  document.hidden=true;events.dispatchEvent(new Event("visibilitychange"));await flush();
  const first=s.audio[0];
  first.reject(kind==="lock"?new DOMException("network","AbortError"):new TypeError());
  await flush();
  document.hidden=false;events.dispatchEvent(new Event("visibilitychange"));
  await advance(700);
  s.audio.at(-1).resolve("spoken");await flush();
  out=[s.voice.current(),s.text.value,s.audio.map(p=>p.blocks)];
}else if(kind==="mixed_review"){
  const s=session(),node=await start(s);
  await speak(node,s,"go ".repeat(16));
  feed(node,6,.2);await flush();
  s.audio.at(-1).resolve("read the report and stop there");await flush();
  const done=s.voice.stop();await advance(250);
  s.audio.at(-1).resolve("read");await flush();
  out=[await done,s.report.reason,s.hints.at(-1)];
}else if(kind==="full_translation"){
  const s=session("",{english:true,translate:()=>"Send it."}),node=await start(s);
  s.text.maxLength="Send it only if I".length;
  feed(node,3,.2);
  const done=s.voice.stop();await advance(250);
  s.audio[0].resolve("Send it only if I confirm.");
  out=[await done,s.text.value,s.translated,s.report.reason];
}else if(kind==="trim_overflow"){
  const s=session(),node=await start(s);
  s.text.maxLength=5;
  feed(node,6,.2);await flush();
  s.audio[0].resolve("start after lunch");await flush();
  s.text.setRangeText("Start",0,5,"end");
  s.text.dispatchEvent(new Event("input"));
  const done=s.voice.stop();await advance(250);
  out=[await done,s.text.value,s.hints.at(-1)];
}else if(kind==="form"){
  const s=session(),node=await start(s);
  feed(node,3,.2);
  out=s.hints.at(-1);
  await s.voice.stop(true);
}else if(kind==="edit_split"){
  const s=session(),node=await start(s);
  feed(node,150,.2);await flush();
  s.audio[0].resolve("Read");await flush();
  feed(node,7,.2);await flush();
  s.audio[1].resolve("Read the report and stop there.");await flush();
  s.text.setRangeText("edit",0,4,"end");
  s.text.dispatchEvent(new Event("input"));
  const done=s.voice.stop();await advance(250);
  for(let i=2;i<s.audio.length;i++){
    s.audio[i].resolve("Now.");await flush();
  }
  out=[await done,s.text.value,s.audio.at(-1).blocks];
}else if(kind==="split_preview"){
  const s=session(),node=await start(s);
  const whole="Read the report and stop there.";
  feed(node,150,.2);await flush();
  s.audio[0].resolve("Read");await flush();
  feed(node,7,.2);await flush();
  s.audio[1].resolve(whole);await flush();
  s.audio[2].resolve("Read the report");await flush();
  const done=s.voice.stop();await advance(250);
  for(let i=3;i<s.audio.length;i++){
    const part=s.audio[i];
    part.resolve(part.blocks>150?whole:"and stop there.");await flush();
  }
  out=[await done,s.text.value];
}else if(kind==="half"||kind==="capital"||kind==="period"||kind==="fits"){
  const s=session(),node=await start(s);
  if(kind==="fits")s.text.maxLength=5;
  feed(node,6,.2);await flush();
  s.audio[0].resolve(kind==="fits"?"continue":"read the report and stop there");await flush();
  const done=s.voice.stop();await advance(250);
  s.audio.at(-1).resolve(kind==="fits"?"stop":kind==="capital"?"Read the report.":kind==="period"?"read the report.":"read the report");await flush();
  out=[await done,s.text.value,s.hints.at(-1)];
}else if(kind==="half_stretch"){
  const s=session(),node=await start(s);
  const first="Read the whole report and check the numbers carefully.";
  for(const words of [first,"Wait and do nothing."]){
    feed(node,115,.2);feed(node,7,0);await flush();
    s.audio.at(-1).resolve(words);await flush();
    s.audio.at(-1).resolve(words);await flush();
  }
  const done=s.voice.stop();await advance(250);
  s.audio.at(-1).resolve(first);await flush();
  s.audio.at(-1).resolve("Wait");
  out=[await done,s.text.value];
}else if(kind==="tap"||kind==="phone"){
  navigator.userAgent="iPhone";
  const s=session("keep");
  const v=(await import("./dictation.js?phone")).dictation({text:s.text,mic:{querySelector:()=>({}),setAttribute(){},style:{removeProperty(){},setProperty(){}}},
    hint:m=>s.hints.push(m),controls(){},post:()=>ok({}),ticket:()=>"t"});
  await v.start();
  if(kind==="phone"){feed(nodes.at(-1),7,0);await advance(800);}
  const done=v.stop();await advance(250);
  out=[await done,s.text.value,s.hints];
}else if(kind==="polish"){
  const s=session("",{english:true,translate:()=>undefined}),node=await start(s);
  feed(node,3,.2);
  const done=s.voice.stop();await advance(250);
  s.audio[0].resolve("Please read the whole report.");
  out=[await done,s.text.value,s.hints.at(-1)];
}else if(kind==="orders"){
  out=[];
  for(const word of ["stop","yes","continue","GPU","\u505c\u6b62 GPU"]){
    const s=session(),node=await start(s);
    feed(node,2,.2);
    const at=now,done=s.voice.stop();await advance(250);await advance(90);
    s.audio[0].resolve(word);s.audio[0].resolve(word);
    out.push([await done,s.text.value,s.hints.at(-1),now-at]);
  }
}else if(kind==="idle"){
  const s=session(),node=await start(s);
  await speak(node,s,"yes");
  for(let i=0;i<46;i++){feed(node,8,0);await advance(1024);}
  out=[s.voice.current(),s.text.value,s.hints.at(-1),s.report.outcome];
}else if(kind==="quiet_split"){

  const s=session(),node=await start(s);
  // The 20-second cut lands in a pause, leaving only quiet blocks.
  feed(node,153,.2);feed(node,4,0);await flush();
  const done=s.voice.stop();await advance(250);
  for(const part of s.audio){
    part.resolve(part.blocks<5?"":"Read the report.");
    await flush();
  }
  out=[await done,s.text.value,s.audio.map(a=>a.blocks)];
}else if(kind==="blank_first"){
  const s=session(),node=await start(s);
  await speak(node,s,"");
  await speak(node,s,"go");
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve("go");
  out=[await done,s.text.value,s.report.reason,s.hints.at(-1)];
}else if(kind==="clauses"){
  const {reread}=await import("./hearing.js");
  const {default:assert}=await import("node:assert/strict");
  const list="\u70b9\u5f00\u5730\u56fe \u6362\u4e2a\u989c\u8272 \u8c03\u6574\u4eae\u5ea6 \u653e\u5927\u56fe\u6807 \u9690\u85cf\u6807\u5c3a \u4fdd\u7559\u539f\u56fe \u589e\u52a0\u7559\u767d \u7f29\u77ed\u6807\u9898 \u52a0\u4e0a\u65e5\u671f \u505c\u7528\u97f3\u6548".split(" ").map(t=>t+"\u3002");
  const full=list.join(""),counts=[0,0,0,0,0];
  for(let bits=1;bits<1024;bits++){
    const rest=list.filter((_,k)=>!(bits&(1<<k))),lost=list.length-rest.length;
    if(lost>4)continue;
    counts[lost]++;
    assert.equal(reread(full,rest.join("")),full);
    // A correct word on either side of a gap still belongs in the text.
    const fix=t=>t.replace("\u70b9\u5f00","\u6253\u5f00").replace("\u505c\u7528","\u7981\u7528");
    const wanted=list.map(t=>rest.includes(t)?fix(t):t).join("");
    assert.equal(reread(full,fix(rest.join(""))),wanted);
  }
  for(const [a,b] of [
    ["\u4e0d\u8981\u6539\u53d8\u65e5\u671f","\u6539\u53d8\u65e5\u671f"],["\u6ca1\u5f00\u706f","\u5f00\u706f"],["\u522b\u53d1\u5e03","\u53d1\u5e03"],["\u8bf7\u52ff\u66f4\u6539","\u8bf7\u66f4\u6539"],
    ["Do not send","Do send"],["Don\u2019t delete","Delete"],["Never upload","Upload"],
    ["No more copies","More copies"],["Do not read and do not write","Do read and do not write"],
    ["\u8bbe\u4e3a\u4e09\u5341\u79d2","\u8bbe\u4e3a\u5341\u79d2"],["\u4fdd\u7559 12 \u4efd","\u4fdd\u7559 2 \u4efd"],["Set GPU 2 to 2","Set GPU to 2"],
    ["Save five files","Save files"],["Keep -1.25","Keep 1.25"],["Use API v2.1","Use API v2.2"]
  ])assert.equal(reread(a+". Save the mapp.",b+". Save the map."),a+". Save the map.");
  for(const [a,b] of [
    ["\u55ef\uff0c\u6253\u5f00\u5730\u56fe\u3002","\u6253\u5f00\u5730\u56fe\uff01"],["Uh, open the the map.","Open the map."],
    ["Read. Save.","Read and save."],["\u68c0\u67e5 GPU\u3002\u4fdd\u5b58\u3002","\u8bf7\u68c0\u67e5 GPU \u7684\u8fd0\u884c\u72b6\u6001\u3002\u522b\u5173\u673a\u3002\u4fdd\u5b58\u3002"]
  ])assert.equal(reread(a,b),b);
  assert.equal(reread("\u6253\u5f00\u5730\u56fe\uff0ccheck GPU 2\uff1b\u4fdd\u5b58\u539f\u56fe\u3002","\u6253\u5f00\u5730\u56fe\uff0c\u4fdd\u5b58\u539f\u56fe\uff01"),"\u6253\u5f00\u5730\u56fe\uff0ccheck GPU 2\uff1b\u4fdd\u5b58\u539f\u56fe\u3002");
  assert.equal(reread("Open the map. Save. Stop.","Start the music. Go home."),null);
  assert.equal(reread("Open the map. Open the file.","Open the file. Open the file."),null);
  assert.equal(reread("Open map and close settings and stop.","Open the map and stop."),"Open the map and close settings and stop.");
  assert.equal(reread("Save 12 labels. Keep 15 copies.","Save 15 labels. Keep 12 copies."),"Save 12 labels. Keep 15 copies.");
  // Three minutes at one short request per second. Time only the local comparison.
  const long=Array.from({length:180},(_,i)=>"\u68c0\u67e5 GPU "+i+" \u7684\u72b6\u592a\u3002");
  const fix=t=>t.replace("\u72b6\u592a","\u72b6\u6001"),before=long.join(""),after=long.filter((_,i)=>i!==90).map(fix).join("");
  const start=performance.now(),kept=reread(before,after),ms=performance.now()-start;
  assert.equal(kept,long.map((t,i)=>i===90?t:fix(t)).join(""));
  out=[counts,ms];
}else if(kind==="boundaries"){
  const {reread}=await import("./hearing.js");
  out=[];
  for(const [draft,next] of [
    ["Set delay to .5 seconds.","Set delay to 5 seconds."],
    ["Keep - 2 degrees.","Keep 2 degrees."],
    ["Keep 10 %.","Keep 10."],
    ["Turn off the lights.","Turn on the lights."],
    ["\u8bf7\u5173\u95ed\u81ea\u52a8\u4fdd\u5b58\u3002","\u8bf7\u6253\u5f00\u81ea\u52a8\u4fdd\u5b58\u3002"]
  ])out.push(reread(draft+" Save the mapp.",next+" Save the map.")===draft+" Save the map.");
  for(const [draft,next] of [
    ["Run the tests and save the log.","Run the test save the log."],
    ["Open the mapp.\nSave the file.\nClose the window.","Open the map save the file. Close the window."],
    ["\u6253\u5f00\u5730\u5154\u3002\u4e0d\u8981\u63d0\u4ea4\u3002\u4fdd\u5b58\u3002","\u6253\u5f00\u5730\u56fe\u63d0\u4ea4\u3002\u4fdd\u5b58\u3002"]
  ])out.push(reread(draft,next)===null);
}else if(kind==="reread"){
  const draft=["Open the mapp.","Do not change 12 labels.","Save the repot."];
  out=[];
  for(const answer of [
    "Open the map. Save the report.",
    "Open the map. Do change 12 labels. Save the report.",
    "Open the map. Do not change 21 labels. Save the report.",
    "Open the map. Do not change 12 labels. Zoom in. Save the report.",
    null
  ]){
    const s=session("Typed."),node=await start(s);
    for(const words of draft)await speak(node,s,words);
    const done=s.voice.stop();await advance(250);
    if(answer===null){
      s.text.value=s.text.value.replace("the mapp","my map");
      s.text.dispatchEvent(new Event("input"));
    }
    s.audio.at(-1).resolve(answer??"Open the map. Save the report.");
    out.push([await done,s.text.value,s.audio.length]);
  }
}else if(kind==="partial_reread"){
  const s=session(),node=await start(s);
  const first="Read the whole report and check the numbers carefully.";
  for(const words of [first,"Wait."]){
    feed(node,115,.2);feed(node,7,0);await flush();
    s.audio.at(-1).resolve(words);await flush();
    s.audio.at(-1).resolve(words);await flush();
  }
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve(first);await flush();
  s.audio.at(-1).resolve("");
  out=[await done,s.text.value];
}else if(kind==="loop"){
  const s=session(),node=await start(s);
  await speak(node,s,"go ".repeat(100).trim());
  const done=s.voice.stop();await advance(250);
  out=[await done,s.text.value.split(" ").length];
}else if(kind==="stalled_module"||kind==="no_frames"){
  const s=session(),input=stream();
  navigator.mediaDevices.getUserMedia=async()=>input;
  if(kind==="stalled_module")globalThis.AudioContext=class extends AudioContext{
    constructor(){super();this.audioWorklet.addModule=()=>new Promise(()=>{});}
  };
  s.voice.start();await flush();await advance(46000);
  out=[s.voice.current(),input.getTracks()[0].readyState];
}else if(kind==="cancel_render"){
  const s=session(),node=await start(s);
  let resume;
  OfflineAudioContext.prototype.startRendering=function(){
    return new Promise(resolve=>{resume=()=>resolve({getChannelData:()=>this.data});});
  };
  feed(node,6,.2);await flush();
  await s.voice.stop(true);
  resume();await flush();
  out=[s.audio.length,s.voice.current()];
}else if(kind==="change_input"){
  const s=session(),node=await start(s);
  navigator.mediaDevices.enumerateDevices=async()=>[{kind:"audioinput",deviceId:"new",groupId:"g2",label:"Headset"}];
  await advance(800);
  const headset=nodes.at(-1);
  feed(node,6,.01);await flush();
  feed(headset,4,.2);
  s.audio[0].resolve("Old input");await flush();
  const before=s.text.value;
  if(node.port.onmessage)feed(node,2,.01);  // Messages posted before the old node was disconnected.
  const done=s.voice.stop();await advance(250);
  s.audio.at(-1).resolve("New input");await flush();
  s.audio.at(-1).resolve("New input");await flush();
  out=[before,s.audio.at(-1).blocks,s.text.value,await done];
}else if(kind==="late_caret"){
  const s=session("keep",{english:true,translate:()=>"Save"}),node=await start(s);
  feed(node,4,.2);
  const done=s.voice.stop();await advance(250);
  s.text.selectionStart=0;s.text.selectionEnd=2;
  s.audio.at(-1).resolve("\u4fdd\u5b58");await done;
  out=[s.text.value,s.text.selectionStart,s.text.selectionEnd];
}else if(kind==="ten_minutes"){
  const s=session(),node=await start(s);
  for(let i=0;i<391;i++)await speak(node,s,"word");
  const done=s.voice.stop();await advance(250);
  out=[await done,s.text.value.split(" ").length,s.audio.length];
}else if(kind==="desktop_hidden"||kind==="browser_hidden"){
  globalThis.matchMedia=()=>({matches:false});
  const events=new EventTarget(),input=stream();
  document.addEventListener=events.addEventListener.bind(events);
  navigator.mediaDevices.getUserMedia=async()=>input;
  const s=session("keep");
  await start(s);
  document.hidden=true;
  events.dispatchEvent(new Event("visibilitychange"));
  out=[input.getTracks()[0].readyState,s.text.value];
  await s.voice.stop(true);
}else if(kind==="denied"||kind==="desktop_denied"||kind==="other_denied"){
  navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException("","NotAllowedError");};
  const s=session("keep");
  await s.voice.start();
  out=[s.voice.current(),s.text.value,s.hints.at(-1)];
}else if(kind==="late_reply"){
  const s=session(),node=await start(s);
  feed(node,6,.2);await flush();
  await s.voice.stop(true);
  const next=await start(s);
  feed(next,6,.2);await flush();
  s.audio[1].resolve("new");s.audio[0].resolve("old");await flush();
  out=s.text.value;
}else if(kind==="track_taken"||kind==="call"){
  const s=session(),input=stream(),track=input.getTracks()[0];
  let ended,interrupt;
  track.addEventListener=(_,fn)=>{ended=fn;};
  navigator.mediaDevices.getUserMedia=async()=>input;
  AudioContext.prototype.addEventListener=function(_,fn){
    interrupt=()=>{this.state="interrupted";fn();};
  };
  const node=await start(s);
  feed(node,4,.2);
  if(kind==="call")interrupt();
  else{track.readyState="ended";ended();}
  const done=s.voice.stop();await advance(250);
  s.audio.at(-1).resolve("Start");await flush();
  out=[await done,s.text.value,track.readyState];
}else if(kind==="clock_forward"||kind==="clock_back"){
  let skew=0;
  Date.now=()=>1700000000000+now+skew;
  Object.defineProperty(globalThis,"performance",{value:{now:()=>now}});
  const s=session(),node=await start(s);
  feed(node,4,.2);
  const done=s.voice.stop();await advance(250);
  const forward=kind==="clock_forward";
  for(let i=0;i<(forward?2:90)&&s.voice.current();i++){
    s.audio.at(-1).reply({ok:false,status:503,json:async()=>({})});
    await flush();
    skew=forward?3600000:-3600000;
    await advance(700);
  }
  if(forward){s.audio.at(-1).resolve("back");await flush();}
  out=[s.voice.current(),s.text.value,s.report?.outcome,s.report?.seconds];
  await s.voice.stop(true);
  out.push(await done);
}else if(kind==="restart"){
  const s=session(),node=await start(s);
  feed(node,4,.2);
  const done=s.voice.stop();await advance(250);
  for(const status of [503,409]){
    s.audio.at(-1).reply({ok:false,status,json:async()=>({})});
    await flush();await advance(700);
  }
  s.audio.at(-1).resolve("back");
  out=[await done,s.text.value,s.audio.map(a=>a.blocks)];
}else if(kind==="as_said"){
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
}else if(kind==="last_input"||kind==="switched"){
  navigator.mediaDevices.enumerateDevices=async()=>[{kind:"audioinput",deviceId:"headset",groupId:"g2",label:"Headset"}];
  const s=session(),first=await start(s);
  await advance(800);
  const spare=nodes[1];
  feed(first,2,.01);
  feed(spare,3,.2);
  if(kind==="switched")feed(spare,1,.2);
  const done=s.voice.stop();
  feed(spare,1,.2);
  // A block already in transit from the first microphone.
  first.port.onmessage?.({data:new Float32Array(2048).fill(.01)});
  await advance(250);
  s.audio[0].resolve("Hi");
  await done;
  out=[s.audio[0].blocks,s.report.switched,s.report.held];
}else if(kind==="silence"){
  const s=session("keep these five words intact",{english:true});
  s.text.selectionStart=0;
  const node=await start(s);
  document.hasFocus=()=>false;
  feed(node,157,0);
  await advance(250);
  out=[s.voice.current(),s.audio.length,s.translated,s.text.value];
}else if(kind==="selection"){
  const s=session("keep"),node=await start(s);
  s.text.selectionStart=0;
  feed(node,6,.2);await flush();
  s.audio[0].resolve("more");await flush();
  out=[s.text.selectionStart,s.text.selectionEnd];
}else if(kind==="wake"){
  const {getEventListeners}=await import("node:events");
  let cancel;
  globalThis.AbortController=class extends AbortController{
    constructor(){super();cancel??=this.signal;}
  };
  AudioContext.prototype.resume=function(){
    this.state="suspended";
    return new Promise(resolve=>setTimeout(()=>{this.state="running";resolve();},50));
  };
  const s=session(),ready=start(s);
  await flush();await advance(50);await ready;
  out=getEventListeners(cancel,"abort").length;
  await s.voice.stop(true);
}else if(kind==="bad_reply"){
  out=[];
  for(const response of [ok({}),Promise.resolve({ok:false,status:400,json:async()=>({text:"wrong"})})]){
    try{out.push(await prompts.english("hello",{ticket:()=>"t",post:()=>response}));}
    catch{out.push("failed");}
  }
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
  if(kind==="erase_preview")out.push(s.hints.at(-1));
}else if(kind==="blank_tail"){
  const s=session(),node=await start(s);
  await speak(node,s,"Wait.");
  feed(node,4,.2);  // A last word too short for a preview.
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve("");await flush();
  s.audio.at(-1).resolve("Wait.");await flush();
  out=[await done,s.text.value];
}else if(kind==="tap_at_the_end"){
  const s=session("",{english:true,translate:()=>"Save it."}),node=await start(s);
  await speak(node,s,"\u4fdd\u5b58");
  feed(node,2,.004);feed(node,1,.3);feed(node,1,.004);  // The room and the finger on the button.
  const done=s.voice.stop();
  await advance(250);
  s.audio.at(-1).resolve("");await flush();
  if(s.audio.length>3)s.audio.at(-1).resolve("\u4fdd\u5b58");
  await flush();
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
    @classmethod
    def setUpClass(cls):
        # Each case loads its own modules in a new Node process. Only the input files are shared.
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        for name in ("dictation.js", "lang.js", "english.js", "hearing.js", "prompts.js", "shown.js", "ui.js", "clock.js"):
            if (STATIC/name).exists():  # The published copy is English alone and needs no word list.
                shutil.copy(STATIC/name, cls.folder)
        (cls.folder/"targets.js").write_text("export const targets=[];")
        (cls.folder/"package.json").write_text('{"type":"module"}')
        (cls.folder/"run.js").write_text(DICTATION)

    def run_case(self, kind):
        run = subprocess.run([shutil.which("node"), "run.js", kind], cwd=self.folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_mobile_background_cut_retries_the_final_words(self):
        for case in ("lock", "switch_app"):
            with self.subTest(case):
                self.assertEqual(self.run_case(case), [False, "typed spoken", [4, 4]])

    def test_partial_hint_and_loop_report_keep_their_own_priority(self):
        sent, reason, hint = self.run_case("mixed_review")
        self.assertEqual([sent, reason], [False, 4])
        self.assertIn("Only part", hint)

    def test_clipped_final_is_not_rewritten(self):
        self.assertEqual(self.run_case("full_translation"), [False, "Send it only if I", [], 5])

    def test_editing_a_clipped_preview_still_needs_review(self):
        sent, text, hint = self.run_case("trim_overflow")
        self.assertEqual([sent, text], [False, "Start"])
        self.assertIn("full", hint)

    def test_form_has_no_send_arrow(self):
        self.assertEqual(self.run_case("form"), "Listening")

    def test_short_orders_once(self):
        self.assertEqual(self.run_case("orders"), [[True, word, "Turned into text. The microphone is off.", 340]
                         for word in ("stop", "yes", "continue", "GPU", "\u505c\u6b62 GPU")])

    def test_idle_after_yes(self):
        current, value, hint, outcome = self.run_case("idle")
        self.assertEqual([current, value, outcome], [False, "yes", "text"])
        self.assertIn("quiet for a while, so recording stopped", hint)

    def test_half_final_keeps_preview_for_review(self):
        for kind in ("half", "capital", "period"):
            with self.subTest(kind=kind):
                sent, value, hint = self.run_case(kind)
                self.assertEqual([sent, value], [False, "read the report and stop there"])
                self.assertIn("Review", hint)

    def test_edit_across_timed_cut_only_reads_new_audio(self):
        self.assertEqual(self.run_case("edit_split"), [True, "edit the report and stop there. Now.", 7])

    def test_split_preview_includes_audio_from_the_next_piece(self):
        self.assertEqual(self.run_case("split_preview"), [True, "Read the report and stop there."])

    def test_fitting_final_replaces_long_preview(self):
        self.assertEqual(self.run_case("fits"), [True, "stop", "Turned into text. The microphone is off."])

    def test_shortened_second_stretch(self):
        self.assertEqual(self.run_case("half_stretch"), [True, "Read the whole report and check the numbers carefully. Wait and do nothing."])

    def test_stop_before_first_frame(self):
        sent, value, hints = self.run_case("tap")
        self.assertEqual([sent, value, hints[-1]], [False, "keep", "Recording ended."])

    def test_phone_does_not_claim_to_search(self):
        sent, value, hints = self.run_case("phone")
        self.assertEqual([sent, value], [False, "keep"])
        self.assertNotIn("Checking other microphones", " ".join(hints))

    def test_polish_failure_keeps_english(self):
        sent, value, hint = self.run_case("polish")
        self.assertEqual([sent, value], [True, "Please read the whole report."])
        self.assertNotIn("Chinese", hint)

    def test_stop_keeps_the_last_syllable_on_the_selected_input(self):
        self.assertEqual(self.run_case("last_input"), [3, False, 0])

    def test_old_microphone_cannot_add_frames_after_switch(self):
        self.assertEqual(self.run_case("switched"), [5, True, 0])

    def test_silence_away_releases_mic_without_translation(self):
        self.assertEqual(self.run_case("silence"), [False, 0, [], "keep these five words intact"])

    def test_preview_preserves_selection_ending_at_insertion(self):
        self.assertEqual(self.run_case("selection"), [0, 4])

    def test_wake_releases_cancel_listener(self):
        self.assertEqual(self.run_case("wake"), 0)

    def test_translation_needs_success_and_text(self):
        self.assertEqual(self.run_case("bad_reply"), ["failed", "failed"])

    def test_quiet_split_needs_no_confirmation(self):
        self.assertEqual(self.run_case("quiet_split"), [True, "Read the report.", [6, 154]])

    def test_missing_first_piece_blocks_send(self):
        sent, value, reason, hint = self.run_case("blank_first")
        self.assertEqual([sent, value, reason], [False, "go", 1])
        self.assertNotIn("final", hint)
        self.assertIn("Draft may be incomplete. Check the draft.", hint)

    def test_clauses_missing_in_the_second_reading(self):
        counts, ms = self.run_case("clauses")
        self.assertEqual(counts, [0, 10, 45, 120, 210])
        self.assertLess(ms, 50)

    def test_reread_keeps_decimal_signs_and_avoids_duplicate_merged_steps(self):
        self.assertEqual(self.run_case("boundaries"), [True]*8)

    def test_reread_repairs_the_draft_but_never_an_edit(self):
        kept = "Typed. Open the map. Do not change 12 labels. Save the report."
        fuller = kept.replace("Save", "Zoom in. Save")
        edited = "Typed. Open my map. Do not change 12 labels. Save the repot."
        self.assertEqual(self.run_case("reread"), [[True, text, 7] for text in (kept, kept, kept, fuller, edited)])

    def test_partial_second_read_keeps_complete_first_read(self):
        self.assertEqual(self.run_case("partial_reread"), [True, "Read the whole report and check the numbers carefully. Wait."])

    def test_loop_needs_review(self):
        self.assertEqual(self.run_case("loop"), [False, 100])

    def test_stalled_module_releases_input(self):
        self.assertEqual(self.run_case("stalled_module"), [False, "ended"])

    def test_missing_frames_release_input(self):
        self.assertEqual(self.run_case("no_frames"), [False, "ended"])

    def test_cancel_while_rendering(self):
        self.assertEqual(self.run_case("cancel_render"), [0, False])

    def test_new_input_excludes_old_preview_and_frames(self):
        self.assertEqual(self.run_case("change_input"), ["", 4, "New input", False])

    def test_english_keeps_selection_elsewhere(self):
        self.assertEqual(self.run_case("late_caret"), ["keep Save", 0, 2])

    def test_ten_minutes_of_short_pieces(self):
        self.assertEqual(self.run_case("ten_minutes"), [True, 391, 782])

    def test_hiding_the_windows_app_releases_the_mic_even_outside_chat(self):
        self.assertEqual(self.run_case("desktop_hidden"), ["ended", "keep"])
        self.assertEqual(self.run_case("browser_hidden"), ["live", "keep"])

    def test_permission_refused(self):
        for client, hint in (("denied", "Browser lacks microphone access"), ("other_denied", "Browser lacks microphone access"), ("desktop_denied", "Windows Settings")):
            current, text, message = self.run_case(client)
            self.assertEqual((current, text), (False, "keep"))
            self.assertIn(hint, message)

    def test_old_reply_after_restart(self):
        self.assertEqual(self.run_case("late_reply"), "new")

    def test_lost_microphone_needs_review(self):
        for case in ("track_taken", "call"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case(case), [False, "Start", "ended"])

    def test_restart_then_expired_ticket(self):
        self.assertEqual(self.run_case("restart"), [True, "back", [4, 4, 4]])

    def test_restart_after_clock_change_keeps_one_minute_to_retry(self):
        with self.subTest("forward"):
            self.assertEqual(self.run_case("clock_forward"), [False, "back", "text", 2, True])
        with self.subTest("back"):
            self.assertEqual(self.run_case("clock_back"), [False, "", "recognizer", 60, False])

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
        self.assertEqual(self.run_case("erase_preview"), [False, "draft", "Recording ended."])

    def test_unheard_last_word_without_preview_blocks_direct_send(self):
        self.assertEqual(self.run_case("blank_tail"), [False, "Wait."])

    def test_the_tap_that_stops_is_no_lost_word(self):
        self.assertEqual(self.run_case("tap_at_the_end"), [True, "Save it."])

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


@unittest.skipUnless((Path(__file__).resolve().parents[1]/"controller/speech_engine.py").is_file(), "separate local service")
class Warmup(unittest.TestCase):
    def test_one_second_of_silence_before_listening(self):
        import runpy
        import sys
        from unittest.mock import Mock

        audio = Mock()
        audio.frombuffer.side_effect = StopIteration
        with patch.dict(sys.modules, numpy=audio, torch=Mock(), transformers=Mock()), patch.object(sys, "path", sys.path.copy()), \
                patch.object(socket, "socket", side_effect=AssertionError), self.assertRaises(StopIteration):
            runpy.run_module("controller.speech_engine", run_name="__main__")
        audio.frombuffer.assert_called_once_with(bytes(16000*2), "<i2")


if __name__ == "__main__":
    unittest.main()
