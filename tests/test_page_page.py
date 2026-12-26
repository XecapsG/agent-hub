"""Browser-side behaviour of floating.js, switcher.js, phone.js and ultra.js, run directly in Node."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub import system
from hub.server import STATIC


FLOATING_RUN = """
const set=(k,v)=>Object.defineProperty(globalThis,k,{value:v,configurable:true,writable:true});
const store=()=>{const map=new Map();return {getItem:k=>map.has(k)?map.get(k):null,setItem:(k,v)=>map.set(k,String(v))};};
const local=store(),session=store(),frames=[],observers=[];
const view={id:"view"},header={getBoundingClientRect:()=>({bottom:64})},recording={addEventListener(){}};
const select={options:[],value:"",disabled:false,title:"",onchange:null,insertAdjacentHTML(){}};
const chat={firstChild:null,replaceChildren(...nodes){this.firstChild=nodes[0]||null;}};
const box={
  id:"",hidden:false,dataset:{},style:{},offsetHeight:300,parentElement:null,
  setAttribute(){},removeAttribute(){},addEventListener(){},classList:{toggle(){}},
  getBoundingClientRect:()=>({left:0,top:0,width:300,height:300,right:300,bottom:300}),
  querySelector(sel){
    if(sel==="select")return select;
    if(sel===".fl-chat")return chat;
    if(sel===".fl-state")return {textContent:"",dataset:{}};
    if(sel===".fl-face")return {dataset:{},innerHTML:""};
    if(sel===".fl-last")return {firstElementChild:{textContent:""},classList:{toggle(){}},onclick:null};
    return null;
  }
};
let topicChildren=["topic-name","mini-wrap"],toFloating=null;
const inserted=[];
const miniWrap={
  insertAdjacentHTML(pos,html){
    inserted.push({pos,html});
    if(html.includes('id="toFloating"')){
      toFloating={onclick:null,html};
      const i=topicChildren.indexOf("mini-wrap");
      topicChildren.splice(pos==="afterend"?i+1:i,0,"toFloating");
    }
  }
};
const body={append(...nodes){for(const n of nodes)if(n)n.parentElement=body;}};
const doc={
  documentElement:{dataset:{hub:"agents"}},body,
  createElement:()=>box,
  addEventListener(){},
  querySelector(sel){
    if(sel==="#view")return view;
    if(sel==="body>header")return header;
    if(sel==="#recording"||sel==="#recording a")return recording;
    if(sel==="#topic .mini-wrap")return miniWrap;
    if(sel==="#topic #more")return null;
    if(sel==="#toFloating")return toFloating;
    return null;
  },
  querySelectorAll:()=>[]
};
set("document",doc);
set("localStorage",local);
set("sessionStorage",session);
set("innerWidth",1200);
set("matchMedia",()=>({matches:false,addEventListener(){}}));
set("addEventListener",()=>{});
set("requestAnimationFrame",fn=>{frames.push(fn);return frames.length;});
set("ResizeObserver",class{observe(){}disconnect(){}});
set("MutationObserver",class{constructor(cb){this.cb=cb;}observe(target){observers.push({target,cb:this.cb});}disconnect(){}});
const {startFloating}=await import("./floating.js");
const went=[],prepared=[];
const chatRoot=()=>({
  querySelector(sel){
    if(sel===".dialogue")return {scrollHeight:100,scrollTop:0,clientHeight:100};
    if(sel==="#mic")return {getAttribute:()=>"false"};
    if(sel===".composer")return {offsetHeight:50};
    if(sel===".composer textarea")return {value:""};
    if(sel===".chat-info")return {textContent:""};
    return null;
  },
  querySelectorAll:()=>[]
});
const floating=startFloating({
  prepare(id){prepared.push(id);return chatRoot();},
  portrait:()=>"<i></i>",wears:()=>"",quote:()=>true,toast(){},
  go(path){went.push(path);toFloating=null;topicChildren=["topic-name","mini-wrap"];floating.page(path,"host");}
});
const flush=()=>{for(const o of observers)if(o.target===view)o.cb();while(frames.length)frames.shift()();};
floating.page("tasks","host");
flush();
const onTasks=!!toFloating;
floating.page("chat/host","host");
flush();
const onChat=!!toFloating,order=[...topicChildren],positions=inserted.map(x=>x.pos);
if(toFloating?.onclick)toFloating.onclick();
flush();
console.log(JSON.stringify({
  onTasks,onChat,order,positions,went,prepared,
  boxHiddenAfterShrink:box.hidden,
  onReturnTasks:!!toFloating,
  live:JSON.parse(session.getItem("agents-floating")||"{}"),
  spot:JSON.parse(local.getItem("agents-floating")||"{}")
}));
"""

SWITCHER_RUN = """
const set=(k,v)=>Object.defineProperty(globalThis,k,{value:v,configurable:true,writable:true});
const store=()=>{const map=new Map();return {getItem:k=>map.has(k)?map.get(k):null,setItem:(k,v)=>map.set(k,String(v))};};
const makeEl=()=>{
  const attrs=new Map();
  return {
    dataset:{},children:[],written:"",innerHTML:"",className:"",type:"",
    get firstChild(){return this.children[0]||(this.children[0]={});},
    get lastChild(){return this.children[this.children.length-1];},
    appendChild(child){child.parent=this;this.children.push(child);return child;},
    remove(){const i=this.parent?.children.indexOf(this)??-1;if(i>=0)this.parent.children.splice(i,1);},
    setAttribute(k,v){attrs.set(k,String(v));},
    getAttribute(k){return attrs.has(k)?attrs.get(k):null;},
    toggleAttribute(k,on){if(on)attrs.set(k,"");else attrs.delete(k);},
    addEventListener(){},focus(){}
  };
};
const capsule=makeEl();
capsule.children.push(makeEl(),makeEl());
const row=makeEl(),list=makeEl(),addBtn=makeEl();
addBtn.children.push(makeEl(),{lastChild:makeEl()});
const panel={
  id:"",popover:"",innerHTML:"",setAttribute(){},addEventListener(){},showPopover(){},hidePopover(){},
  querySelector(sel){if(sel==="#spaceList")return list;if(sel===".sw-add")return addBtn;return null;}
};
const nav={innerHTML:"",querySelector(sel){if(sel==="#switch")return capsule;if(sel==="#recent")return row;return null;}};
const screen={width:375,coarse:true},queries=[];
const evalMedia=q=>q.split(",").some(part=>part.split(/\\band\\b/i).every(term=>{
  const m=/max-width\\s*:\\s*(\\d+)px/i.exec(term);
  if(m)return screen.width<=Number(m[1]);
  if(/pointer\\s*:\\s*coarse/i.test(term))return screen.coarse;
  if(/pointer\\s*:\\s*fine/i.test(term))return !screen.coarse;
  throw new Error("unexpected media term: "+term);
}));
set("matchMedia",q=>{
  const listeners=[],mql={
    media:q,get matches(){return evalMedia(q);},_last:evalMedia(q),
    addEventListener(k,fn){if(k==="change")listeners.push(fn);},
    _fire(){const cur=evalMedia(q);if(cur!==this._last){this._last=cur;for(const fn of listeners)fn({matches:cur});}}
  };
  queries.push(mql);
  return mql;
});
const setScreen=(width,coarse)=>{screen.width=width;screen.coarse=coarse;for(const q of queries)q._fire();};
set("document",{
  documentElement:{dataset:{hub:"agents"}},
  body:{append(){}},
  createElement:tag=>tag==="div"?panel:makeEl(),
  addEventListener(){},
  querySelector:()=>null
});
set("localStorage",store());
set("addEventListener",()=>{});
const {startSwitcher}=await import("./switcher.js");
const info={
  host:{state:"idle",asks:0,reports:0,fresh:false},
  weather:{state:"idle",asks:1,reports:0,fresh:false},
  pixel:{state:"idle",asks:0,reports:0,fresh:false}
};
const sw=startSwitcher({
  nav,spaces:["host","weather","pixel"],
  titles:{host:"Host",weather:"Weather",pixel:"Pixel"},short:{},
  face(){},about:id=>info[id],queue:()=>[],go(){}
});
sw.show("host");
const phone375Waits={faces:row.children.length,else:capsule.dataset.else,label:capsule.getAttribute("aria-label")};
info.weather={state:"idle",asks:0,reports:2,fresh:false};
sw.paint();
const phone375Reports=capsule.dataset.else;
info.weather={state:"idle",asks:0,reports:0,fresh:true};
sw.paint();
const phone375Fresh=capsule.dataset.else;
info.weather={state:"idle",asks:1,reports:0,fresh:false};
sw.paint();
setScreen(375,false);
const desktop375={faces:row.children.length,else:capsule.dataset.else};
setScreen(350,false);
const desktop350={faces:row.children.length,else:capsule.dataset.else};
setScreen(381,true);
const phone381={faces:row.children.length,else:capsule.dataset.else};
setScreen(380,true);
const phone380={faces:row.children.length,else:capsule.dataset.else};
setScreen(760,true);
sw.hideFaces(true);
const tucked=capsule.dataset.else;
info.weather={state:"idle",asks:0,reports:1,fresh:false};
sw.paint();
const tuckedNews=capsule.dataset.else;
sw.hideFaces(false);
const shownAgain=capsule.dataset.else;
console.log(JSON.stringify({phone375Waits,phone375Reports,phone375Fresh,desktop375,desktop350,phone381,phone380,tucked,tuckedNews,shownAgain}));
"""

ULTRA_RUN = """
import {readFileSync} from "node:fs";
const data=JSON.parse(readFileSync("data.json","utf8"));
const src=readFileSync("ultra.js","utf8");
const cut=head=>{
  const start=src.indexOf("\\n"+head);
  if(start<0)throw new Error("missing "+head);
  const end=src.indexOf("\\n}\\n",start);
  if(end<0)throw new Error("unterminated "+head);
  return src.slice(start+1,end+2);
};
const nodes=new Map();
const node=sel=>{
  if(sel==="#modelStates"||sel==="#hubRoom small")return null;
  if(!nodes.has(sel))nodes.set(sel,{innerHTML:"",textContent:"",title:"",hidden:false,classList:{toggle(){}},children:[],setAttribute(){},querySelectorAll:()=>[]});
  return nodes.get(sel);
};
let modalHtml="",controllerState="offline";
const make=new Function("env",`
  const {Date,AbortSignal,document,$,fill,words,tr,say,esc,when,age,isOld,plan,grokPlan,money,prompted,permits,tabTitle,accounts,makers,scopes,projects,store,agentFor,controllerStatus,newSession,gathered,liveMark,statusText,agentText,switcher,modal,sheet,panel,post,checkProviders,face,empty,propose,askNew}=env;
  const serverNow=Date.now,patience=()=>undefined;
  let dashboard=null,availability=null,space="host",undecided=0;
  const drawn=new WeakMap();
  ${cut("function providerState(key){")}
  const namedAs=(el,name)=>el.setAttribute("aria-label",name);
  ${cut("function labelButton(el,text){")}
  ${cut("function status(){")}
  ${cut("async function chooseAgent(){")}
  return {set(d,a){dashboard=d;availability=a;},providerState,status,chooseAgent};
`);
const api=make({
  Date:{now:()=>data.now*1000},
  AbortSignal:{timeout:()=>undefined},
  document:{querySelectorAll:()=>[]},
  $:node,
  fill(el,html){el.innerHTML=html;},
  words(el,text){el.textContent=String(text);},
  tr:(s,...v)=>String.raw({raw:s},...v),
  gathered:Promise.resolve(),
  say:x=>x,esc:x=>String(x),when:()=>"now",age:()=>"1m",isOld:()=>false,
  plan:(q,s)=>[s==="out"?"Signed out":"—","",false],
  grokPlan:()=>["—",""],money:()=>["—","",false],prompted:()=>"",permits:()=>0,tabTitle(){},
  accounts:{claude:"Claude",codex:"Codex",neon:"Gemini",grok:"Grok",deepseek:"DeepSeek"},
  makers:{claude:"Claude",codex:"Codex",neon:"Gemini",grok:"Grok",deepseek:"DeepSeek"},
  scopes:["host"],projects:{host:"Host"},store:{},
  agentFor:()=>"Claude",
  controllerStatus:()=>({state:controllerState}),
  newSession:()=>"",liveMark:()=>"",statusText:()=>"Connected",agentText:()=>"",
  switcher:{paint(){}},
  modal(_t,html){modalHtml=html;},
  sheet:{open:true},
  panel:{querySelectorAll:()=>[]},
  post:async()=>({models:[],private:false}),
  checkProviders:async()=>{},
  face:()=>"",empty:t=>t,propose(){},askNew(){}
});

const dots=html=>Object.fromEntries([...html.matchAll(/data-state="([^"]+)">([^<]+)<b\\b/g)].map(m=>[m[2],m[1]]));
const workers=html=>Object.fromEntries([...html.matchAll(/data-worker="([^"]+)"[\\s\\S]*?<small>([^<]+)<\\/small>/g)].map(m=>[m[1],m[2]]));

if(data.mode==="temps"){
  api.set({hardware:{monitor:data.noGpu,gpus:[]}},null);
  api.status();
  const noGpu=node("#hardware").innerHTML;
  api.set({hardware:{monitor:data.noGpu,gpus:[{memory:"24576"}]}},null);
  api.status();
  const missing=node("#hardware").innerHTML;
  api.set({hardware:{monitor:{latest:null},gpus:[]}},null);
  api.status();
  const bare=node("#hardware").innerHTML;
  api.set({hardware:{monitor:data.noCpuZeroGpu,gpus:[{memory:"24576"}]}},null);
  api.status();
  const noCpuZeroGpu=node("#hardware").innerHTML;
  console.log(JSON.stringify({noGpu,noCpuZeroGpu,missing,bare}));
}else{
  const runCase=async(at,providers,ctrl="offline",quota={},payer="")=>{
    controllerState=ctrl;
    api.set({hardware:{},quota,payer},{at,providers});
    api.status();
    await api.chooseAgent();
    return {
      states:{
        claude:api.providerState("claude").state,codex:api.providerState("codex").state,neon:api.providerState("neon").state,
        grok:api.providerState("grok").state,deepseek:api.providerState("deepseek").state
      },
      dots:dots(node("#connections").innerHTML),
      workers:workers(modalHtml)
    };
  };
  const renamed=await runCase(data.now,[{id:"claude",state:"Access confirmed",login:"ready"},{id:"codex",state:"Signed in yesterday",login:"out"}]);
  const missingAndApi=await runCase(
    data.now,
    [{id:"claude",state:"Client not found",login:"missing"},{id:"codex",state:"Set up · API",login:"ready"},{id:"neon",state:"Not checked"},{id:"grok",state:"Client not found",login:"missing"},{id:"deepseek",state:"Key not accepted",login:"rejected"}],
    "offline",{deepseek:{day:500}},"Weather"
  );
  const deepseekAndGrok=await runCase(
    data.now,
    [{id:"claude",state:"Signed in",login:"ready"},{id:"codex",state:"Signed in · ChatGPT",login:"ready"},{id:"neon",state:"Signed out",login:"out"},{id:"grok",state:"Check in the client"},{id:"deepseek",state:"Set up · API",login:"ready"}],
    "offline",{grok:{left:80,at:data.now,manual:false},deepseek:{day:0}}
  );
  const projectDeepseek=await runCase(
    data.now,
    [{id:"deepseek",state:"Client not found",login:"missing"},{id:"grok",state:"Check in the client"}],
    "offline",{deepseek:{day:120}},"Weather"
  );
  const fallback=await runCase(data.now-700,[{id:"claude",state:"Signed in",login:"ready"}],"idle");
  const disconnected=await runCase(data.now,[{id:"claude",state:"Disconnected"},{id:"codex",state:"Connected",login:"ready"},{id:"neon",state:"Not confirmed"}]);
  console.log(JSON.stringify({renamed,missingAndApi,deepseekAndGrok,projectDeepseek,fallback,disconnected}));
}
"""


class PageTests(unittest.TestCase):
    def run_node(self, files, entry="run.js"):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy(STATIC/"clock.js", root)
            (root/"package.json").write_text('{"type":"module"}')
            for name, content in files.items():
                if isinstance(content, Path):
                    shutil.copy(content, root/name)
                else:
                    (root/name).write_text(content)
            done = subprocess.run([shutil.which("node"), entry], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_switcher_alerts_when_recent_faces_hidden_on_small_phones(self):
        self.assertRegex((STATIC/"phone.css").read_text(), r"@media\(pointer:coarse\) and \(max-width:380px\)\s*\{[^}]*#recent \{display:none\}")
        out = self.run_node({
            "switcher.js": STATIC/"switcher.js",
            "lang.js": 'export const many=(n,a,b)=>Number(n)===1?a:b;export const tr=(s,...v)=>String.raw({raw:s},...v);',
            "ui.js": 'export const age=()=>"1m";export const esc=s=>String(s);',
            "run.js": SWITCHER_RUN,
        })
        self.assertEqual(out["phone375Waits"]["faces"], 0)
        self.assertEqual(out["phone375Waits"]["else"], "waits")
        self.assertIn("needs your decision", out["phone375Waits"]["label"])
        self.assertEqual(out["phone375Reports"], "new")
        self.assertEqual(out["phone375Fresh"], "new")
        self.assertEqual(out["desktop375"], {"faces": 1, "else": ""})
        self.assertEqual(out["desktop350"], {"faces": 0, "else": "waits"})
        self.assertEqual(out["phone381"], {"faces": 1, "else": ""})
        self.assertEqual(out["phone380"], {"faces": 0, "else": "waits"})
        self.assertEqual((out["tucked"], out["tuckedNews"], out["shownAgain"]), ("waits", "new", ""))
        self.assertIn("switcher.hideFaces(recent.contentRect.width===0)", (STATIC/"ultra.js").read_text())

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_monitor_stops_showing_the_temperature_after_a_minute(self):
        at = 1700000000
        sample = {"latest": {"at": at, "cpu_temp_c": 65}}
        out = self.run_node({"ultra.js": STATIC/"ultra.js", "run.js": ULTRA_RUN,
                             "data.json": json.dumps({"mode": "temps", "now": at+61, "noGpu": sample, "noCpuZeroGpu": sample})})
        self.assertNotIn("65°", out["noGpu"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_missing_temperatures_show_dash(self):
        at = system.timestamp("2026-01-02 10:00:00")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            header = ",".join(("utc", *system.METRICS)) + "\n"
            p1, p2 = root/"nogpu.csv", root/"nocpu.csv"
            p1.write_text(header + "2026-01-02 10:00:00,64.6,20,1.5,,,,,\n")
            p2.write_text(header + "2026-01-02 10:00:00,,20,1.5,0,10,0,1024,30\n")
            no_gpu = system.monitor(p1, at + 10)
            no_cpu = system.monitor(p2, at + 10)
        self.assertIsNone(no_gpu["latest"]["gpu_temp_c"])
        self.assertIsNone(no_cpu["latest"]["cpu_temp_c"])
        self.assertEqual(no_cpu["latest"]["gpu_temp_c"], 0.0)
        out = self.run_node({
            "ultra.js": STATIC/"ultra.js",
            "data.json": json.dumps({"mode": "temps", "now": at + 10, "noGpu": no_gpu, "noCpuZeroGpu": no_cpu}),
            "run.js": ULTRA_RUN,
        })
        self.assertEqual(out["noGpu"], '<span data-tone="">CPU<b>65°</b></span>')
        self.assertNotRegex(out["bare"], "CPU|GPU|VRAM")
        self.assertEqual(out["missing"], '<span data-tone="">CPU<b>65°</b></span><span data-tone="">GPU<b>—</b></span><span data-tone=""><i>Free</i> VRAM<b>—</b></span>')
        self.assertEqual(out["noCpuZeroGpu"], '<span data-tone="">CPU<b>—</b></span><span data-tone="">GPU<b>0°</b></span><span data-tone=""><i>Free</i> VRAM<b>23 G</b></span>')

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_provider_states_in_top_bar_and_new_agent_modal(self):
        out = self.run_node({
            "ultra.js": STATIC/"ultra.js",
            "data.json": json.dumps({"mode": "providers", "now": 1700000000}),
            "run.js": ULTRA_RUN,
        })
        ready, wait = "Ask the controller to check the model", "Waiting for a check. No work before that"
        self.assertIn(ready, out["renamed"]["workers"]["Claude"])
        self.assertIn(wait, out["renamed"]["workers"]["Codex"])
        self.assertEqual(out["missingAndApi"]["states"]["deepseek"], "Key not accepted")
        self.assertEqual(out["missingAndApi"]["states"]["grok"], "Client not found")
        self.assertEqual(out["missingAndApi"]["dots"], {"Claude": "wrong", "Codex": "online", "Gemini": "unknown", "Grok": "wrong", "DeepSeek": "wrong"})
        self.assertEqual(out["missingAndApi"]["workers"], {
            "Claude": f"Client not found · {wait}",
            "Codex": f"Set up · API · {ready}",
            "Gemini": f"Not checked · {wait}",
        })
        self.assertEqual(out["deepseekAndGrok"]["states"]["deepseek"], "Set up · API")
        self.assertEqual(out["deepseekAndGrok"]["states"]["grok"], "Signed in")
        self.assertEqual(out["deepseekAndGrok"]["dots"], {"Claude": "online", "Codex": "online", "Gemini": "wrong", "Grok": "online", "DeepSeek": "online"})
        self.assertEqual(out["projectDeepseek"]["states"]["deepseek"], "Connected · used by Weather")
        self.assertEqual(out["projectDeepseek"]["states"]["grok"], "Sign-in unknown")
        self.assertEqual(out["projectDeepseek"]["dots"], {"Claude": "unknown", "Codex": "unknown", "Gemini": "unknown", "Grok": "unknown", "DeepSeek": "online"})
        self.assertEqual(out["fallback"]["states"]["claude"], "Controller connected")
        self.assertEqual(out["fallback"]["dots"], {"Claude": "online", "Codex": "unknown", "Gemini": "unknown", "Grok": "unknown", "DeepSeek": "unknown"})
        self.assertEqual(out["fallback"]["workers"], {
            "Claude": f"Controller connected · {ready}",
            "Codex": f"Sign-in unknown · {wait}",
            "Gemini": f"Sign-in unknown · {wait}",
        })
        self.assertEqual(out["disconnected"]["dots"], {"Claude": "unknown", "Codex": "online", "Gemini": "unknown", "Grok": "unknown", "DeepSeek": "unknown"})
        self.assertEqual(out["disconnected"]["workers"], {
            "Claude": f"Disconnected · {wait}",
            "Codex": f"Connected · {ready}",
            "Gemini": f"Not confirmed · {wait}",
        })


if __name__ == "__main__":
    unittest.main()
