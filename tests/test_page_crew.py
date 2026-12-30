"""Client-side regressions in the Hub's plain JavaScript modules, executed directly in Node."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC


def extract_function(source, name):
    return re.search(rf"(?m)^function {name}\([^)]*\)\{{.*?\n\}}$", source, re.S)[0]


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageTests(unittest.TestCase):
    def run_module(self, real_files, stubs, script):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder/"package.json").write_text('{"type":"module"}')
        shutil.copy(STATIC/"clock.js", folder)
        for name in real_files:
            shutil.copy(STATIC/name, folder/name)
        for name, text in stubs.items():
            (folder/name).write_text(text)
        (folder/"check.js").write_text(script)
        done = subprocess.run([shutil.which("node"), "check.js"], cwd=folder, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_monitor_clock_and_missing_disk_are_visible(self):
        got = self.run_module(("lang.js", "ui.js", "views.js"),
            {"drafts.js": "export const formDraft=()=>{};", "shown.js": "export const toRead=x=>x;"},
            """
globalThis.document={documentElement:{lang:"en",classList:{remove(){}}}};
const {server,storage,projects}=await import("./views.js");
const {isOld,sampled,source}=await import("./ui.js");
const unknown=[0,1,true,1e300].map(source);
const almost=storage({storage:{disks:[{path:"/srv",pct:100,total:10000,free:1,used:9999}],devices:[]},projects:[]});
const now=1700000000;
Date.now=()=>now*1000;
const sample=at=>server({hardware:{monitor:{latest:{at},history:[]},boots:[],mem:{},gpus:[],at:now},services:[],queues:[],spool:{set:false}});
const disk=storage({storage:{disks:[{path:"/",pct:null}],devices:[]},projects:[]});
const parts=[{name:"slower",bytes:30,daily:2,at:now,folders:[]},{name:"faster",bytes:20,daily:4,at:now,folders:[{name:"<unsafe>",bytes:9}]}];
const split=storage({storage:{disks:[{path:"/",pct:60,total:100,free:40,used:60,parts,days:5,daily:8,at:now}],devices:[]},projects:[]});
parts[0].day=9;
parts[0].changes=[{name:"out/<run>",bytes:10,day:9,week:-4}];
const growth=storage({storage:{disks:[{path:"/",total:100,used:60,parts,at:now}],devices:[]},projects:[]});
const project={name:"map",title:"Map",at:now,git:{},proc_ok:false,panes_ok:false,processes:[],panes:[],units:[],claude:{},codex:{threads:[]}};
const detail=projects({projects:[project],unmatched:[]},"map").html;
const use=gpus=>projects({hardware:{gpus},projects:[],unmatched:[],resources:{at:now,threads:2,projects:{map:{cpu:0,gpu:0,rss:10,count:1,top:[]}}}}).html;
console.log(JSON.stringify({bare:use([]),card:use([{}]),old:sample(now-61),fresh:sample(now-59),ahead:isOld(sampled(now+31)),disk,detail,split,growth,almost,unknown}));
""")
        self.assertNotIn("GPU", got["bare"])
        self.assertIn("GPU", got["card"])
        self.assertNotIn("GPU", got["fresh"])
        self.assertIn('data-old', got["old"])
        self.assertNotIn('data-old', got["fresh"])
        self.assertTrue(got["ahead"])
        self.assertIn('aria-label="unknown"', got["disk"])
        self.assertIn("&gt;99%", got["almost"])
        self.assertEqual(got["unknown"], ["<time>time unknown</time>"]*4)
        self.assertIn("<rect", got["split"])
        self.assertLess(got["split"].index("faster"), got["split"].index("slower"))
        self.assertIn("&lt;unsafe&gt;", got["split"])
        for word in ("Since yesterday", "In seven days", "Missing day", "out/&lt;run&gt;", "+9 B", "−4 B"):
            self.assertIn(word, got["growth"])
        self.assertLess(got["growth"].index("slower"), got["growth"].index("faster"))
        self.assertGreaterEqual(got["detail"].count("Data unavailable. Content not updated. Reload later."), 3)

    def test_incomplete_or_unknown_work_never_claims_nobody_is_working(self):
        source = (STATIC/"overview.js").read_text()
        code = source[source.index("const efforts="):source.index("function observedHelpers")].replace("export ", "")
        got = self.run_module(("lang.js",), {}, """
globalThis.document={documentElement:{lang:"en",classList:{remove(){}}}};
const {tr,say,many,lower,upper}=await import("./lang.js");
const makers={};
""" + code + """
const card={total:0,ais:{},efforts:{}},people={working:0,waiting:0,done:0,failed:0,finished:0,free:null};
console.log(JSON.stringify([{}, {partial:true}, {other:2}, {unknown:3}, {omitted:4}].map(o=>{
  const s={crew:{...card,...o},people:{...people,unsure:o.unknown||0}};
  return tally(s)+(tiles(s).includes("<b>?</b>")?" ?":"");
})));
""")
        self.assertEqual(got[0], "Nobody is working")
        for i, text in enumerate(got[1:], 1):
            self.assertNotIn("Nobody", text)
            self.assertTrue(text.endswith(" ?"), text)
            self.assertTrue(text)
            if i > 1:
                self.assertIn(str(i), text)

    def test_quiet_helper_does_not_hide_codex_count(self):
        source = (STATIC/"overview.js").read_text()
        code = source[source.index("const efforts="):source.index("const total=")].replace("export ", "")
        result = self.run_module(("lang.js",), {}, """
globalThis.document={documentElement:{lang:"en",dataset:{},classList:{remove(){}}}};
const {tr,many}=await import("./lang.js"),makers={codex:"Codex"},esc=x=>x,OLD=600,seconds=()=>1000,fresh=()=>true,targets=[],opened=new Set(),staff=null;
const toRead=x=>x,inChinese=()=>"",past=()=>"5 minutes ago",when=()=>"08:00",who=x=>x,after={begin:x=>x,end:x=>x,sign:x=>x};
const crew={total:2,unknown:1,rows:[{key:"1",helper:true,seat:"maps",name:"Seen"},{key:"2",helper:true,seat:"maps",name:"Quiet",unknown:true},{key:"3",ai:"codex"}]};
const helpers={maps:{running:2,working:1,total:2,rows:[{title:"Quiet",since:10,sign:20,ended:null,tasks:[]},{title:"Seen",since:900,sign:990,ended:null,tasks:[]}]}};
const summary={at:1000,helpers,spaces:[{space:"maps",crew,people:{working:2}}]};
""" + code + """
console.log(JSON.stringify([crewLine("maps",()=>""),helpersBox("maps",()=>"")]));
""")
        self.assertEqual(result[0], "")  # The list below the controller says it.
        self.assertIn('class="push">2 people</span>', result[1])
        counted, rest = result[1].split('class="aide-rest"')
        self.assertEqual(re.findall(r'<b class="fade">([^<]*)<', counted), ["Codex", "Seen"])
        self.assertEqual(re.findall(r'<b class="fade">([^<]*)<', rest), ["Quiet"])

    def test_search_does_not_report_no_match_when_the_board_failed(self):
        source = (STATIC/"overview.js").read_text()
        code = source[source.index("  function drawList(){"):]
        code = code[:code.index("\n  }")+4]
        out = self.run_module(("lang.js","ui.js"), {}, """
globalThis.document={documentElement:{lang:"en",classList:{remove(){}}}};
const {tr,say}=await import("./lang.js");
const {searchFor}=await import("./ui.js"),other=()=>"",listItem="overview/list";
const space="map",query="x",titles={map:"Map"},summary={spaces:[]},esc=x=>x,ago=()=>"";
const midnight=()=>0,lanes=["now","yours","next","parked","done"].map(k=>[k,k]),groupOf=()=>"now",order=()=>0,latest=()=>0,opened=new Set();
const lists={map:{stamp:"good",tasks:[]}};
""" + code + """
const good=drawList();
lists.map={stamp:"bad",problem:"Board unreadable"};
const failure=drawList();
lists.map={stamp:"old",failed:"offline",tasks:[]};
console.log(JSON.stringify({good,failure,old:drawList()}));
""")
        self.assertEqual(out["good"][0]["key"], "none")
        self.assertEqual([p["key"] for p in out["failure"]], ["map/problem"])
        self.assertEqual([p["key"] for p in out["old"]], ["map/failed"])

    def test_search_matches_report_notes_and_excludes_other_reports(self):
        source = (STATIC/"overview.js").read_text()
        code = source[source.index("  function drawList(){"):]
        code = code[:code.index("\n  }")+4]
        out = self.run_module(("lang.js","ui.js"), {}, """
globalThis.document={documentElement:{lang:"en",classList:{remove(){}}}};
const {tr,say}=await import("./lang.js");
const {searchFor}=await import("./ui.js"),other=()=>"",listItem="overview/list";
const space="host",query="DISK",summary={spaces:[]},titles={},esc=x=>x;
const midnight=()=>0,lanes=["now","yours","next","parked","done"].map(k=>[k,k]),groupOf=()=>"now",order=()=>0,latest=()=>0,opened=new Set();
const lists={host:{stamp:"ok",items:[{id:"2",title:"One",note:"disk full"},{id:"1",title:"Two",note:"busy"}]}};
const item=i=>i.title,section=(key,name,rows)=>rows.map(r=>r[1]()),alsoCalled=()=>"",search={};
""" + code + """
console.log(JSON.stringify(drawList()));
""")
        self.assertEqual(out, [["One"]])

    def test_closed_project_discuss_does_not_render_or_throw(self):
        ultra = (STATIC/"ultra.js").read_text()
        funcs = "\n".join(extract_function(ultra, name) for name in ("decorateComposer", "prepare", "quote"))
        out = self.run_module(
            ("lang.js", "ui.js", "shown.js", "floating.js", "pictures.js"),
            {
                "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Hub",name:"Hub controller"},{id:"open",kind:"controller",title:"Open",name:"Open controller"}];export const providers=[];',
                "helper.js": "export const startHelper=()=>({root:{hidden:true},paint(){},place(){return null;},show(){},rest(){},done(){},inChats:()=>false,plain:()=>false,settings(){},head(){}});",
                "rules.js": 'export const controllerStatus=()=>({state:"idle"});export const linkFor=()=>undefined;',
                "phone.js": "export const high=()=>800;",
                "spring.js": "export const meets=()=>false;export const rect=(x,y,w,h)=>({l:x,t:y,r:x+w,b:y+h});export const within=(n,a,b)=>Math.max(a,Math.min(b,n));",
            },
            """
const events=new EventTarget();
globalThis.CustomEvent??=class extends Event{constructor(t,o={}){super(t,o);this.detail=o.detail;}};
const el=(tag="")=>{
  const node={tag,className:"",dataset:{},style:{setProperty(){}},textContent:"",innerHTML:"",hidden:false,disabled:false,src:"",
    classList:{toggle(){},add(){},remove(){}},setAttribute(){},getAttribute(){},append(){},remove(){},showModal(){},
    querySelector(s){return node._q[s]??=el(s);},querySelectorAll(){return [];},_q:{}};
  return node;
};
const dialogs=[];
globalThis.innerWidth=1000;
globalThis.Image=class{set src(_){}};
globalThis.ResizeObserver=class{observe(){}};
globalThis.document={
  documentElement:{lang:"en",dataset:{hub:"test"},classList:{remove(){}}},
  body:{append(n){dialogs.push(n);}},
  addEventListener:(k,fn)=>events.addEventListener(k,fn),
  dispatchEvent:e=>events.dispatchEvent(e),
  createElement:tag=>el(tag),
  createTextNode:t=>({nodeType:3,data:t}),
};
const {targets}=await import("./targets.js");
const {sayThis}=await import("./floating.js");
const {enlarge}=await import("./pictures.js");
const closedBtn=sayThis("closed","Report: ");
const openBtn=sayThis("open","Report: ");
const late={id:"late",kind:"controller",title:"Late",name:"Late controller"};
targets.push(late);
document.dispatchEvent(new CustomEvent("joined",{detail:late}));
const lateBtn=sayThis("late","Report: ");
const set={id:"/reports/1",rows:["Old report"],cells:[[{width:10,height:10}]],columns:[{label:"Picture 1 of 1"}],source:()=>"/reports/1/0"};
enlarge(set,"closed",0,0);
enlarge(set,"open",0,0);
enlarge(set,"late",0,0);
const picHidden=dialogs.map(d=>d.querySelector("[data-say]").hidden);
const {tr}=await import("./lang.js");
const {esc}=await import("./ui.js");
const projects={host:"Hub",open:"Open"},agents=new Map(),icon=()=>"",chatFace=()=>"",titleOf=a=>a.title,promptSwitch=()=>[];
const textarea={value:"",maxLength:16000,readOnly:false,style:{},rows:1,selectionStart:0,scrollHeight:36,scrollTop:0,addEventListener(){},dispatchEvent(){return true;}};
const form={dataset:{},querySelector(s){return ({".choices":{remove(){}},".compose-actions":{},"#mic":{setAttribute(){}},".stop":{},"[type=submit]":{setAttribute(){}},"textarea":textarea,".choose-image":{click(){}}})[s]||el(s);},prepend(){},append(){}};
const openPanel={querySelector(s){return s===".composer"?form:s===".composer textarea"?textarea:null;}};
const chats=new Map([["open",openPanel]]);
const panelOf=s=>chats.get(s);
const chat=s=>chats.get(s)||document.createTextNode("Unknown controller.");
const talked=[],floating={talk:s=>talked.push(s)};
""" + funcs + """
const closedQuote=quote("closed","Report: ",true);
const openQuote=quote("open","Report: ",true);
process.stdout.write(JSON.stringify({closedBtn,openBtn:openBtn.includes('data-to="open"'),lateBtn:lateBtn.includes('data-to="late"'),picHidden,closedQuote,openQuote,talked,draft:textarea.value})+"\\n",()=>process.exit(0));
""",
        )
        self.assertEqual(out["closedBtn"], "")
        self.assertTrue(out["openBtn"])
        self.assertTrue(out["lateBtn"])
        self.assertEqual(out["picHidden"], [True, False, False])
        self.assertFalse(out["closedQuote"])
        self.assertTrue(out["openQuote"])
        self.assertEqual((out["talked"], out["draft"]), (["open"], "Report: "))

    def test_permanent_agent_helper_links_to_parent_workspace(self):
        out = self.run_module(
            ("lang.js", "ui.js", "shown.js", "overview.js"),
            {
                "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Hub",parent:null},{id:"pixel",kind:"controller",title:"Pixel",parent:null},{id:"paint",kind:"agent",title:"Paint",parent:"pixel"}];export const providers=[];',
                "attention.js": "export const decisionCounts=()=>({});",
                "faces.js": 'export const face=()=>"";',
                "floating.js": 'export const sayThis=()=>"";',
                "places.js": 'export const reportLinks=()=>"";', "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";',
                "rules.js": 'export const controllerStatus=()=>({state:"idle"});',
            },
            """
const NOW=1700000000;
Date.now=()=>NOW*1000;
const events=new EventTarget();
const stub=()=>({textContent:"",title:"",onclick:null,setAttribute(){},addEventListener(){}});
const nodes={"#tasksCount":stub(),"#tasksButton":stub(),"#hosted":stub()};
globalThis.setInterval=()=>{};
globalThis.localStorage={getItem:()=>null,setItem(){}};
globalThis.document={
  documentElement:{lang:"en",dataset:{hub:"test"},classList:{remove(){}}},hidden:false,
  querySelector:s=>nodes[s]||stub(),
  addEventListener:(k,fn,o)=>events.addEventListener(k,fn,o),
  dispatchEvent:e=>events.dispatchEvent(e),
};
const payload={at:NOW,working:1,agents:3,spaces:[{space:"pixel",counts:{working:1}}],helpers:{
  past:{running:0,total:1,rows:[{title:"Earlier",since:NOW-84000,ended:NOW-82800,tasks:[]}]},
  paint:{running:2,total:2,rows:[
    {model:"Sonnet 5.6",effort:"high",title:"Helper one",since:NOW-30,sign:NOW-5,ended:null,tasks:[{id:"P6",title:"Hero"}]},
    {title:"Helper two",since:NOW-30,sign:NOW-5,ended:null,tasks:[{id:"P6",title:"Hero"},{id:"P7",title:"Map"}]}
  ]},
  pixel:{running:1,total:1,rows:[
    {title:"Controller helper",since:NOW-30,sign:NOW-5,ended:null,tasks:[{id:"P6",title:"Hero"}]}
  ]}
}};
globalThis.fetch=async()=>new Response(JSON.stringify(payload),{status:200,headers:{"Content-Type":"application/json"}});
const {helpersBox,startOverview}=await import("./overview.js");
const ready=new Promise(done=>events.addEventListener("helpers",done,{once:true}));
startOverview(()=>{});
await ready;
const agent=helpersBox("paint",()=>""),controller=helpersBox("pixel",()=>"");
const helpersPast=helpersBox("past",()=>"");
let redraws=0;
events.addEventListener("helpers",()=>redraws++);
globalThis.fetch=async()=>{throw new Error("offline");};
const again=async()=>{events.dispatchEvent(new Event("visibilitychange"));await new Promise(done=>setImmediate(done));return [redraws,helpersBox("pixel",()=>"")!=="",nodes["#tasksCount"].textContent];};
const lost=await again();
Date.now=()=>(NOW+9)*1000;
const late=await again();
Date.now=()=>(NOW+10)*1000;
const boundary=await again();
Date.now=()=>(NOW+11)*1000;
const old=await again();
process.stdout.write(JSON.stringify({agent,controller,lost,late,boundary,old,past:helpersPast})+"\\n",()=>process.exit(0));
""",
        )
        self.assertEqual((out["lost"], out["late"], out["old"]), ([0, True, 3], [0, True, 3], [1, False, "–"]))
        self.assertIn("Sonnet 5.6", re.sub("<[^>]*>", "", out["agent"]))
        self.assertNotIn("model not reported", re.sub("<[^>]*>", "", out["agent"]))
        self.assertIn("model not reported", out["agent"])
        self.assertIn("last 24 hours", out["past"])
        self.assertEqual(out["boundary"], [1, False, "–"])
        self.assertEqual(re.findall(r'data-go="([^"]+)"', out["agent"]), ["task/pixel/P6", "tasks/pixel"])
        self.assertEqual(re.findall(r'data-go="([^"]+)"', out["controller"]), ["task/pixel/P6"])

    def test_joined_workspace_and_bridged_agent_get_chat_face_rules(self):
        out = self.run_module(
            ("lang.js", "ui.js", "look.js", "faces.js"),
            {
                "backgrounds.js": "export const backgroundPanel=()=>null;",
                "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Hub",ai:""}];export const providers=[];',
            },
            """
const events=new EventTarget();
globalThis.CustomEvent??=class extends Event{constructor(t,o={}){super(t,o);this.detail=o.detail;}};
globalThis.CSSStyleSheet=class{constructor(){this.text="";}replaceSync(t){this.text=t;}};
const storage=new Map();
globalThis.localStorage={getItem:k=>storage.get(k)??null,setItem(k,v){storage.set(k,String(v));}};
globalThis.document={
  adoptedStyleSheets:[],hidden:false,
  documentElement:{lang:"en",dataset:{hub:"test"},classList:{remove(){}},style:{props:{},setProperty(k,v){this.props[k]=v;}}},
  addEventListener:(k,fn)=>events.addEventListener(k,fn),
  dispatchEvent:e=>events.dispatchEvent(e),
  querySelectorAll:()=>[],
};
const facesIndex={defaults:{},pictures:[],faces:{claude:{0:"c0",2:"c2",4:"c4"},codex:{0:"x0",1:"x1",2:"x2"},gemini:{0:"g0",1:"g1"},grok:{0:"k0"},deepseek:{0:"d0"}}};
let choice={shine:100,open:85,daily:false,motion:true,picks:{},rooms:{},gone:{},off:{},lead:{},leads:{},seats:{}};
globalThis.fetch=async(url,opts={})=>{
  if(url==="/img/bg/index.json")return new Response(JSON.stringify(facesIndex),{status:200});
  if(url==="/api/look"){
    if(opts.method==="POST"){
      const body=JSON.parse(opts.body);
      for(const [k,v] of Object.entries(body))choice[k]=typeof v==="object"&&v?{...choice[k],...v}:v;
    }
    return new Response(JSON.stringify({choice}),{status:200});
  }
  return new Response("{}",{status:404});
};
const {targets}=await import("./targets.js");
const {startLook}=await import("./look.js");
const {seat}=await import("./faces.js");
await startLook();
const books={id:"books",kind:"controller",title:"Books",ai:""};
targets.push(books);
document.dispatchEvent(new CustomEvent("joined",{detail:books}));
const gem={id:"gem",kind:"agent",parent:"books",title:"Gem",ai:"gemini"};
targets.push(gem);
document.dispatchEvent(new CustomEvent("joined",{detail:gem}));
seat([],[],"books");
process.stdout.write(JSON.stringify({css:document.adoptedStyleSheets[0].text})+"\\n",()=>process.exit(0));
""",
        )
        css = out["css"]
        books = re.search(r'\.conversation\[data-chat="books"\]\{([^}]+)\}', css)
        gem = re.search(r'\.conversation\[data-chat="gem"\]\{([^}]+)\}', css)
        self.assertIsNotNone(books, css)
        self.assertIsNotNone(gem, css)
        self.assertIn("face_claude_2.webp", books[1])
        self.assertNotIn("face_codex_0.webp", books[1])
        self.assertRegex(gem[1], r"--face-codex:url\(\"/img/face_gemini_\d+\.webp\?v=g\d+\"\);--face-claude:url\(\"/img/face_gemini_\d+\.webp\?v=g\d+\"\)")

    def test_decorate_composer_escapes_translated_agent_title(self):
        fn = extract_function((STATIC/"ultra.js").read_text(), "decorateComposer")
        out = self.run_module(
            ("lang.js", "ui.js"),
            {"targets.js": "export const targets=[];export const providers=[];"},
            """
const {tr}=await import("./lang.js");
const {esc}=await import("./ui.js");
globalThis.ResizeObserver=class{observe(){}};
const rows=[];
const el=()=>{const n={className:"",innerHTML:"",hidden:false,setAttribute(){},append(){},prepend(){},querySelector(){return el();}};return n;};
globalThis.document={
  documentElement:{lang:"en",classList:{remove(){}}},
  createElement(){const n=el();rows.push(n);return n;},
};
const projects={host:'Hub" data-way="x'},agents=new Map([["paint",{id:"paint",parent:"host",title:"Painter",ai:""}]]);
const icon=()=>"",chatFace=()=>"",promptSwitch=()=>[];
const titleOf=()=>'Evil" data-go="accounts" x="><button data-go="settings">x';
""" + fn + """
const makeRoot=()=>{
  const textarea={rows:1,placeholder:"",style:{},selectionStart:0,value:"",scrollHeight:36,scrollTop:0,addEventListener(){}};
  const form={dataset:{},prepend(){},append(){},querySelector(s){return ({".choices":{remove(){}},".compose-actions":{},"#mic":{setAttribute(){}},".stop":{},"[type=submit]":{setAttribute(){}},"textarea":textarea,".choose-image":{click(){}}})[s]||el();}};
  return {querySelector:s=>s===".composer"?form:null};
};
decorateComposer(makeRoot(),"paint");
const agentHtml=rows.find(r=>r.className==="u-input").innerHTML;
rows.length=0;
decorateComposer(makeRoot(),"host");
const hostHtml=rows.find(r=>r.className==="u-input").innerHTML;
process.stdout.write(JSON.stringify({agentHtml,hostHtml})+"\\n",()=>process.exit(0));
""",
        )
        self.assertEqual(out["agentHtml"].count("<button"), 2)
        self.assertIn('aria-label="Evil&quot; data-go=&quot;accounts&quot; x=&quot;&gt;&lt;button data-go=&quot;settings&quot;&gt;x, open input options"', out["agentHtml"])
        self.assertNotIn(' data-go="', out["agentHtml"])
        self.assertIn('aria-label="Hub&quot; data-way=&quot;x controller, open input options"', out["hostHtml"])
        self.assertNotIn(' data-way="', out["hostHtml"])


if __name__ == "__main__":
    unittest.main()
