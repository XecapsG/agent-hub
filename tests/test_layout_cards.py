"""Layout, filter bars, resource meters and sidebar counts on narrow and tablet views."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub import server
from page_words import page_words

STATIC = Path(server.__file__).parent/"static"


def parse_css(text):
    """Flat list of (context, selector, declarations) from a stylesheet."""
    clean = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules = []

    def walk(src, pos, ctx):
        while pos < len(src):
            while pos < len(src) and src[pos].isspace():
                pos += 1
            if pos >= len(src) or src[pos] == "}":
                return pos+1
            head = []
            while pos < len(src) and src[pos] not in "{};":
                if src[pos] in "\"'":
                    quote, start = src[pos], pos
                    pos += 1
                    while pos < len(src) and src[pos] != quote:
                        pos += 2 if src[pos] == "\\" else 1
                    if pos < len(src):
                        pos += 1
                    head.append(src[start:pos])
                else:
                    head.append(src[pos])
                    pos += 1
            if pos >= len(src):
                break
            selector = " ".join("".join(head).split())
            if src[pos] == ";":
                pos += 1
                continue
            pos += 1
            if selector.startswith(("@media", "@container", "@supports")):
                pos = walk(src, pos, (*ctx, selector))
            else:
                depth, start = 1, pos
                while pos < len(src) and depth:
                    if src[pos] in "\"'":
                        quote = src[pos]
                        pos += 1
                        while pos < len(src) and src[pos] != quote:
                            pos += 2 if src[pos] == "\\" else 1
                    elif src[pos] == "{":
                        depth += 1
                    elif src[pos] == "}":
                        depth -= 1
                    if pos < len(src):
                        pos += 1
                decls = {}
                for part in src[start:pos-1].split(";"):
                    if ":" in part:
                        key, value = part.split(":", 1)
                        decls[key.strip()] = " ".join(value.split())
                rules.append((ctx, selector, decls))
        return pos

    walk(clean, 0, ())
    return rules


def decls_for(rules, selector, ctx=()):
    found = {}
    for where, sel, decls in rules:
        if where == ctx and sel == selector:
            found.update(decls)
    return found


def run_node(files, script):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"package.json").write_text('{"type":"module"}')
        for name, content in files.items():
            (root/name).write_text((STATIC/name).read_text() if content is None else content)
        page_words(root)
        (root/"check.js").write_text(script)
        run = subprocess.run([shutil.which("node"), "check.js"], cwd=root, capture_output=True, text=True, timeout=30)
        if run.returncode != 0:
            raise AssertionError(run.stderr)
        return json.loads(run.stdout)


class LayoutStyleTests(unittest.TestCase):
    def test_filter_and_sort_bar_styles(self):
        ultra = parse_css((STATIC/"ultra.css").read_text())
        ground = [sel for ctx, sel, d in ultra if ctx == () and d.get("background-image") == "linear-gradient(var(--ground) 0 0)" and ".ov-filter" in sel]
        self.assertEqual(len(ground), 1)
        self.assertIn(".hs-pick", ground[0])
        self.assertIn(".bf-filter", ground[0])
        pills = [(sel, d) for ctx, sel, d in ultra if ctx == () and sel.startswith(".look-tabs") and ".ov-filter" in sel]
        self.assertEqual(len(pills), 3)
        self.assertEqual(pills[0][1].get("flex-wrap"), "wrap")
        for sel, _ in pills:
            self.assertIn(".hs-pick", sel)
            self.assertIn(".bf-filter", sel)

        overview = parse_css((STATIC/"overview.css").read_text())
        strip = decls_for(overview, ".workspace .ov-filter")
        fade = decls_for(overview, '.workspace .ov-filter[data-fade]:not([data-fade=""])')
        self.assertIn("var(--fade-l,#000)", fade.get("mask-image", ""))
        self.assertIn("var(--fade-r,#000)", fade.get("mask-image", ""))
        fade_px = int(re.search(r"#000 (\d+)px", fade.get("mask-image", ""))[1])
        pad = re.fullmatch(r"(\d+)px", strip.get("scroll-padding-inline", ""))
        self.assertIsNotNone(pad)
        self.assertGreaterEqual(int(pad[1]), fade_px)
        self.assertEqual(decls_for(overview, ".workspace .ov-filter:is([data-fade=left],[data-fade=both])").get("--fade-l"), "transparent")
        self.assertEqual(decls_for(overview, ".workspace .ov-filter:is([data-fade=right],[data-fade=both])").get("--fade-r"), "transparent")
        narrow_btn = decls_for(overview, ".workspace .ov-filter button", ("@media(max-width:730px)",))
        self.assertEqual(narrow_btn.get("padding-inline"), "5px")
        self.assertEqual(narrow_btn.get("font-size"), "var(--t-1)")

    def test_sessions_styles(self):
        health = parse_css((STATIC/"health.css").read_text())
        who = decls_for(health, ".hs-who b")
        self.assertEqual((who.get("display"), who.get("flex-wrap"), who.get("align-items"), who.get("gap")), ("flex", "wrap", "center", "2px 8px"))
        role = decls_for(health, ".hs-role")
        self.assertNotIn("margin-left", role)
        self.assertNotIn("vertical-align", role)
        self.assertEqual(decls_for(health, ".hs-row dt").get("margin"), "0")
        self.assertEqual(decls_for(health, ".hs-row dd").get("line-height"), "1.4")
        self.assertEqual(decls_for(health, ".hs-row dl", ("@container(max-width:520px)",)).get("gap"), "10px 12px")

    def test_load_styles(self):
        load = parse_css((STATIC/"load.css").read_text())
        self.assertEqual(decls_for(load, ".load-card").get("container-type"), "inline-size")
        self.assertEqual(decls_for(load, ".load-bar"), {"display": "flex", "flex-direction": "column"})
        self.assertEqual(decls_for(load, ".load-bar-head").get("flex-wrap"), "wrap")
        self.assertEqual(decls_for(load, ".load-bar-head span").get("margin-left"), "auto")
        self.assertEqual(decls_for(load, ".load-track").get("margin-top"), "auto")
        part = decls_for(load, ".load-part")
        self.assertEqual((part.get("padding"), part.get("text-align")), ("0 5px", "center"))
        self.assertEqual(decls_for(load, ".load-part:empty").get("padding"), "0")
        self.assertEqual(decls_for(load, ".load-bars", ("@container(max-width:780px)",)).get("grid-template-columns"), "1fr")
        mid = ("@media(max-width:1100px)",)
        self.assertEqual(decls_for(load, ".load-row", mid).get("align-items"), "start")
        self.assertEqual(decls_for(load, ".load-value small:empty", mid).get("display"), "none")

    def test_brief_styles(self):
        brief = parse_css((STATIC/"brief.css").read_text())
        self.assertEqual(decls_for(brief, ".bf-cols summary span"), {})
        hint = decls_for(brief, ".bf-cols summary>span")
        self.assertEqual((hint.get("overflow"), hint.get("text-overflow")), ("hidden", "ellipsis"))
        pair = decls_for(brief, ".bf-cols summary>span:has(>.bf-cut)")
        self.assertEqual((pair.get("display"), pair.get("align-items")), ("flex", "center"))
        cut = decls_for(brief, ".bf-cols .bf-cut")
        self.assertEqual((cut.get("min-width"), cut.get("overflow"), cut.get("text-overflow")), ("0", "hidden", "ellipsis"))
        self.assertEqual(decls_for(brief, ".bf-cols .bf-at").get("flex"), "none")
        narrow = ("@media(max-width:730px)",)
        self.assertEqual(decls_for(brief, ".bf-page .full", narrow).get("display"), "none")
        self.assertEqual(decls_for(brief, ".bf-page .short", narrow).get("display"), "inline")

    def test_tasks_card_layout_styles(self):
        overview = parse_css((STATIC/"overview.css").read_text())
        self.assertEqual(decls_for(overview, ".ov-page .ov-card").get("container-type"), "inline-size")
        # Five numbers in one row, on a phone as well.
        self.assertEqual(decls_for(overview, ".ov-lanes", ("@media(max-width:730px)",)).get("grid-template-columns"), "repeat(5,minmax(0,1fr))")
        self.assertEqual(decls_for(overview, ".ov-line:has(.ov-decide)", ("@media(max-width:730px)",)).get("flex-wrap"), "wrap")


@unittest.skipUnless(shutil.which("node"), "needs node")
class LayoutBehaviorTests(unittest.TestCase):
    def test_scroll_strip_fades_overflow_and_scrolls_active_pill(self):
        out = run_node({"lang.js": None, "ui.js": None}, """
        globalThis.document={documentElement:{lang:"en",classList:{remove(){}}}};
        let observed=null,roCb=null,rafCb=null,onScroll=null;
        globalThis.ResizeObserver=class{constructor(cb){roCb=cb;}observe(el){observed=el;}};
        globalThis.requestAnimationFrame=cb=>{rafCb=cb;};
        const {scrollStrip}=await import("./ui.js");
        // Only the strip itself may move, never the page around it.
        const active={getBoundingClientRect:()=>({left:330,right:410})};
        const bar={dataset:{},scrollLeft:0,clientWidth:300,scrollWidth:420,getBoundingClientRect:()=>({left:0,right:300}),
          addEventListener(ev,fn){if(ev==="scroll")onScroll=fn;},
          querySelector(sel){return sel==="[aria-pressed=true]"?active:null;}};
        scrollStrip(bar);
        rafCb();
        const scrolled=bar.scrollLeft;
        bar.scrollLeft=0;onScroll();
        const atStart=bar.dataset.fade;
        bar.scrollLeft=50;onScroll();
        const atMid=bar.dataset.fade;
        bar.scrollLeft=120;onScroll();
        const atEnd=bar.dataset.fade;
        bar.scrollLeft=0;bar.scrollWidth=300;roCb([{target:bar}]);
        console.log(JSON.stringify({observed:observed===bar,scrolled,atStart,atMid,atEnd,fits:bar.dataset.fade}));
        """)
        self.assertEqual(out, {"observed": True, "scrolled": 110, "atStart": "right", "atMid": "both", "atEnd": "left", "fits": ""})

    def test_load_bar_percentages_phrases_and_fit(self):
        out = run_node({"lang.js": None, "ui.js": None, "load.js": None, "targets.js": 'export const targets=[{id:"pixel",fill:"#13b87b"},{id:"weather",fill:"#3491f1"}];'}, """
        class El{
          constructor(tag){this.tag=tag;this.className="";this.textContent="";this.children=[];this.childNodes=this.children;this.dataset={};this.style={};this.attrs={};}
          append(...nodes){for(const n of nodes)if(n&&typeof n==="object")this.children.push(n);}
          replaceChildren(...nodes){this.children=nodes.filter(n=>n&&typeof n==="object");this.childNodes=this.children;}
          setAttribute(k,v){this.attrs[k]=String(v);}
          toggleAttribute(){}
          contains(){return false;}
          insertAdjacentHTML(){}
          querySelectorAll(){return [];}
        }
        const observers=[];
        globalThis.ResizeObserver=class{constructor(cb){this.cb=cb;this.seen=new Set();observers.push(this);}observe(el){this.seen.add(el);}};
        const resize=target=>{for(const o of observers)if(o.seen.has(target))o.cb([{target}]);};
        globalThis.document={activeElement:null,documentElement:{lang:"en",classList:{remove(){}}},
          createElement:tag=>new El(tag),
          createRange(){let node=null;return {selectNodeContents(p){node=p;},getBoundingClientRect(){return {width:node._textWidth||0};}};}};
        const {draw}=await import("./load.js");
        const GB=2**30;
        const makeData=graphics=>({at:1700000000,every:20,threads:16,measured:true,memory:{used:11.4*GB,total:100*GB},video:{used:7885,total:24576},other:null,stuck:[],
          projects:[
            {space:"pixel",title:"Pixel Game",cpu:1.7,memory:11*GB,video:7885,share:{cpu:10.5,memory:11.0,graphics,video:32.0},hour:{cpu:[null],graphics:[null]},programs:[]},
            {space:"weather",title:"Weather Site",cpu:14.4,memory:0.4*GB,video:0,share:{cpu:90.2,memory:0.4,graphics:0,video:0},hour:{cpu:[null],graphics:[null]},programs:[]}
          ]});
        const root=new El("section");
        draw(root,makeData(26.5),()=>{});
        const bars=root.children[1].children[0].children;
        const heads=bars.map(b=>b.children[0].children[1].textContent);
        const memTrack=bars[1].children[1],part=memTrack.children[0];
        part.clientWidth=32;part.scrollWidth=32;part._textWidth=25;
        resize(memTrack);
        const cramped=part.textContent;
        part._textWidth=22;
        resize(memTrack);
        const roomy=part.textContent;
        const cases={};
        for(const g of [0,0.4,0.6,26.5,99.5]){
          draw(root,makeData(g),()=>{});
          cases[String(g)]=root.children[1].children[0].children[2].children[0].children[1].textContent;
        }
        console.log(JSON.stringify({heads,cramped,roomy,cases}));
        """)
        self.assertEqual(out["heads"][0], "100%\u00a0in\u00a0use · about\u00a016\u00a0/\u00a016\u00a0cores · 0%\u00a0free")
        self.assertEqual(out["heads"][2], "27%\u00a0in\u00a0use · 73%\u00a0free")
        self.assertEqual(out["heads"][3], "32%\u00a0in\u00a0use · 7.7\u00a0GB\u00a0/\u00a024\u00a0GB · 68%\u00a0free")
        self.assertEqual((out["cramped"], out["roomy"]), ("", "11%"))
        self.assertEqual(out["cases"], {
            "0": "0%\u00a0in\u00a0use · 100%\u00a0free",
            "0.4": "under\u00a01%\u00a0in\u00a0use · 99.6%\u00a0free",
            "0.6": "under\u00a01%\u00a0in\u00a0use · 99%\u00a0free",
            "26.5": "27%\u00a0in\u00a0use · 73%\u00a0free",
            "99.5": "99.5%\u00a0in\u00a0use · under\u00a01%\u00a0free",
        })

    def test_brief_page_short_labels_scroll_and_untruncated_summaries(self):
        out = run_node({
            "lang.js": None, "ui.js": None, "shown.js": None, "brief.js": None,
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Agent Hub",short:"Hub"},{id:"pixel",kind:"controller",title:"Pixel Game",short:"Game"},{id:"extra",kind:"controller",title:"Extra <Box>"}];export const providers=[{maker:"claude",name:"Claude"}];',
            "floating.js": 'export const sayThis=()=>"";',
            "places.js": 'export const reportLinks=()=>"";', "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";',
        }, """
        let queried=null;
        const bar={dataset:{},scrollLeft:0,clientWidth:300,scrollWidth:420,getBoundingClientRect:()=>({left:0,right:300}),addEventListener(){},
          querySelector(sel){return sel==="[aria-pressed=true]"?{getBoundingClientRect:()=>({left:330,right:410})}:null;}};
        globalThis.ResizeObserver=class{observe(){}};
        globalThis.requestAnimationFrame=cb=>cb();
        globalThis.document={documentElement:{lang:"en",dataset:{},classList:{remove(){}}},
          createElement:()=>({className:"",innerHTML:"",addEventListener(){},querySelector(sel){queried=sel;return sel===".bf-filter"?bar:null;}})};
        const fixture={space:"pixel",at:1700000000,running:"This brief was written yesterday.",behind:false,
          lines:{now:"Working",next:"Ship",from:""},questions:{total:0,items:[]},
          brief:{at:1700000000,checked:1700000000,goal:"Writing in the journal feels like paper, not a form",state:[],next:[],decided:[],holds:[],onward:[]},
          work:{total:0,counts:{working:0,yours:0,blocked:0,review:0,queued:0,paused:0,done:0},working:[]},
          reports:[{title:"Stickers can be dragged, turned and resized",at:1700000000}],
          answers:[],quota:{},git:{folder:"pixel-game",branch:"main",dirty:0,commit:1700000000,subject:"init",at:1700000000},
          session:{model:"claude",effort:"high",used:1000,size:10000,at:1700000000},versions:[]};
        globalThis.fetch=async()=>new Response(JSON.stringify(fixture),{status:200});
        const {briefPage}=await import("./brief.js");
        const root=await briefPage({space:"pixel",projects:{host:"Agent Hub",pixel:"Pixel Game",extra:"Extra <Box>"},toast(){}});
        console.log(JSON.stringify({html:root.innerHTML,queried,scrolled:bar.scrollLeft,fade:bar.dataset.fade}));
        """)
        self.assertIn('<span class="full">Pixel Game</span><span class="short">Game</span>', out["html"])
        self.assertIn('<span class="full">Extra &lt;Box&gt;</span><span class="short">Extra &lt;Box&gt;</span>', out["html"])
        self.assertEqual((out["queried"], out["scrolled"], out["fade"]), (".bf-filter", 110, "both"))
        self.assertIn("<b>Goal</b><span>Writing in the journal feels like paper, not a form</span>", out["html"])
        self.assertIn('<span class="bf-cut">Stickers can be dragged, turned and resized</span><span class="bf-at">· <time ', out["html"])

    def test_health_page_filter_bars_and_heading_counts(self):
        out = run_node({
            "lang.js": None, "ui.js": None, "shown.js": None, "health.js": None,
            "overview.js": "export const who=name=>name,relieve=()=>'';",
            "targets.js": "export const targets=[];",
            "faces.js": 'export const face=()=>"";',
            "floating.js": 'export const sayThis=()=>"";',
        }, """
        globalThis.setInterval=()=>0;
        const part=()=>({hidden:false,querySelector:()=>({textContent:""}),lastElementChild:{innerHTML:""}});
        const more=()=>({hidden:false,firstElementChild:{textContent:""},lastElementChild:{innerHTML:""}});
        globalThis.document={documentElement:{lang:"en",dataset:{},classList:{remove(){}}},
          createElement:()=>({className:"",innerHTML:"",addEventListener(){},
            querySelector:sel=>sel===".hs-pick"?{innerHTML:""}:{hidden:false},
            querySelectorAll:sel=>sel===".hs-part"?[part(),part()]:sel===".hs-more"?[more(),more()]:[]})};
        globalThis.fetch=async()=>new Response(JSON.stringify({sessions:[],limits:{}}),{status:200});
        const {healthPage}=await import("./health.js");
        const root=await healthPage({projects:{pixel:"Pixel Game"},agents:new Map()});
        console.log(JSON.stringify({html:root.innerHTML}));
        """)
        self.assertNotIn("ov-filter", out["html"])
        self.assertIn('<div class="hs-pick" role="group" aria-label="Show only"></div>', out["html"])
        self.assertIn('<div class="hs-pick" role="group" aria-label="Sort by">', out["html"])
        self.assertIn("<h2>Controllers and permanent agents&nbsp;<i></i></h2>", out["html"])
        self.assertIn("<h2>Workers and reviewers&nbsp;<i></i></h2>", out["html"])

    def test_overview_tasks_page_scrolls_active_filter(self):
        out = run_node({
            "lang.js": None, "ui.js": None, "shown.js": None, "overview.js": None,
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Agent Hub",short:"Hub"},{id:"pixel",kind:"controller",title:"Pixel Game",short:"Game"}];export const providers=[];',
            "attention.js": "export const decisionCounts=()=>({});",
            "faces.js": 'export const face=()=>"";',
            "floating.js": 'export const sayThis=()=>"";',
            "places.js": 'export const reportLinks=()=>"";', "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";',
            "rules.js": 'export const controllerStatus=()=>({state:"idle"});',
        }, """
        const bar={dataset:{},scrollLeft:0,clientWidth:300,scrollWidth:420,getBoundingClientRect:()=>({left:0,right:300}),addEventListener(){},
          querySelector(sel){return sel==="[aria-pressed=true]"?{getBoundingClientRect:()=>({left:330,right:410})}:null;}};
        const body={classList:{toggle(){}},parentElement:{scrollTop:0,getBoundingClientRect:()=>({top:0})},children:[],
          insertBefore(n){this.children.push(n);},querySelectorAll:()=>[],contains:()=>false};
        const find={value:""};
        globalThis.ResizeObserver=class{observe(){}};
        globalThis.requestAnimationFrame=cb=>cb();
        globalThis.document={hidden:true,activeElement:null,documentElement:{lang:"en",dataset:{hub:"hub"},classList:{remove(){}}},
          addEventListener(){},
          createElement:tag=>tag==="section"?{className:"",dataset:{},innerHTML:""}:{className:"",innerHTML:"",addEventListener(){},
            querySelector:sel=>sel===".ov-body"?body:sel==="input"?find:sel===".ov-filter"?bar:sel===".ov-sessions"?{}:null}};
        const {tasksPage}=await import("./overview.js");
        tasksPage("host",()=>"");
        console.log(JSON.stringify({scrolled:bar.scrollLeft,fade:bar.dataset.fade}));
        """)
        self.assertEqual(out, {"scrolled": 110, "fade": "both"})

    def test_search_drops_late_replies_and_groups_the_best_links_first(self):
        source = (STATIC/"ultra.js").read_text()
        search = source[source.index("function searchResults("):source.index("async function historyDialog(")]
        out = run_node({"lang.js": None, "ui.js": None}, """
globalThis.document={documentElement:{lang:"en"}};
const {tr}=await import("./lang.js"),{searchFor,esc}=await import("./ui.js");
const when=n=>"date "+n,projects={host:"Hub"},scopes=["host"],store={host:{}},offline={},tools={host:{}},temps=new Map();
const agents=new Map([["helper",{id:"helper",title:"Helper",parent:"host"}]]);
const chatPath=s=>"chat/"+s,agentFor=()=>"Codex",alsoCalled=()=>"",taskPath=t=>"task/"+t.space+"/"+t.id;
const tasks=[{space:"host",id:"T7",title:"Review tide",summary:"Next",at:20}],all=()=>tasks;
const box={},list={},nodes={"#find":box,"#list":list,"#hosted":{},"#shelves":{}};
const $=key=>nodes[key],fill=(node,html)=>node.html=html,rail=()=>fill(list,searchResults(box.value,box.lookup));
const jump=(path,title)=>path+" "+title;
const calls=[],timers=new Map();
globalThis.setTimeout=fn=>{timers.set(fn,fn);return fn;};
globalThis.clearTimeout=fn=>timers.delete(fn);
const run=()=>{const fn=timers.keys().next().value;timers.delete(fn);return fn();};
const api=(path,method,data,headers,signal)=>new Promise(resolve=>calls.push({path,method,data,signal,resolve}));
""" + search + """
box.value="start";findAll({isComposing:true});if(timers.size)throw Error("IME");
box.value="older";findAll();const older=run();
box.value="ti";findAll();box.value="tide";findAll();
if(timers.size!==1||calls.length!==1||!calls[0].signal.aborted)throw Error("typing");
const later=run();
const hit=(kind,id,rank,seat="host")=>({kind,seat,id,at:42,title:"tide",text:"<tag>",rank});
calls[1].resolve({items:[hit("message","4",2,"helper"),hit("report","3",5),hit("task","T7",3),
  hit("decision","1",2,"helper"),hit("message","7",1)]});
await later;
calls[0].resolve({items:[hit("report","12",5)]});await older;
const page=messagePage("helper",{id:4,at:42000,text:"<tag>",said:"Before",next:7,previous:3});
projects.pixel="Pixel";tasks.push({...tasks[0],space:"pixel",title:"tide"});
const many=searchResults("tide",{items:Array.from({length:12},(_,i)=>hit("task","T"+(i+1),3)),counts:{task:15}});
console.log(JSON.stringify({total:many.includes("Top 12 of 16"),shown:many.split('data-go="').length-1,
  calls:calls.map(c=>[c.path,c.method,c.data.query]),links:[...list.html.matchAll(/data-go="([^"]+)"/g)].map(m=>m[1]),
  dates:list.html.split("date 42").length-1,safe:[page,list.html].every(x=>x.includes("&lt;tag&gt;")&&!x.includes("<tag>")),
  opened:["message/helper/3","message/helper/7","chat/helper","Before","date 42"].every(x=>page.includes(x))}));
""")
        self.assertEqual(out["calls"], [["ultra/search","POST",q] for q in ("older","tide")])
        self.assertEqual(out["links"], ["briefing/reports/host/3","task/host/T7","message/helper/4","message/host/7","briefing/decide/host/1"])
        self.assertEqual([out["dates"],out["safe"],out["opened"]],[5,True,True])
        self.assertEqual([out["total"],out["shown"]],[True,12])

    def test_sidebar_counts_only_active_started_tasks(self):
        source = (STATIC/"ultra.js").read_text()
        match = re.search(r"function rail\(\)\{.*?\n\}(?=\n// Finished chats leave the list)", source, re.S)
        self.assertIsNotNone(match)
        out = run_node({"lang.js": None,"ui.js": None}, rf"""
        const box=()=>({{innerHTML:"",scrollTop:0,hidden:false,contains:()=>false,querySelectorAll:()=>[],querySelector:()=>null}});
        const nodes={{"#find":{{value:""}},"#hosted":box(),"#list":box(),"#shelves":box(),"#doneList":{{scrollTop:0}},"#archiveList":{{scrollTop:0}},"#strip":box()}};
        const $=sel=>nodes[sel]||null,pushing=false,current="chat/pixel",english=true,HUB="hub",offline={{}},temps=new Map(),agents=new Map(),unfolded=new Set(["tasks"]);
        const projects={{host:"Agent Hub",pixel:"Pixel Game",weather:"Weather Site"}},scopes=["host","pixel","weather"],pages={{host:{{}},pixel:{{}},weather:{{}}}},tools={{host:{{}},pixel:{{}},weather:{{}}}};
        const fill=(el,html)=>{{el.innerHTML=html;}},hubText=()=>"Claude · Connected",toRead=t=>String(t??""),icon=()=>"",face=()=>"",ago=()=>"",when=()=>"",alsoCalled=t=>t==="Blue-green Müller"?"\u6d77\u6d0b":"";
        const chatPath=s=>"chat/"+s,taskPath=t=>"task/"+t.space+"/"+t.id,toolPath=()=>"",jump=()=>"",label=t=>t.state,titleOf=a=>a.title;
        const agentFor=()=>"Claude",newSession=()=>"",statusText=()=>"Connected",liveMark=()=>"",crewLine=()=>"",helpersBox=()=>"",agentsOf=()=>[],removed=()=>[],agentFace=()=>"",agentText=()=>"",chatFace=()=>"",helping=()=>0,attached=()=>false,onDesk=()=>false,onShelf=()=>true,pagesOf=()=>[];
        const all=()=>scopes.flatMap(s=>store[s]?.rows||[]),seat=()=>{{}},tidyDialog=()=>{{}},keep=()=>{{}},search=()=>{{}},showHelpers=()=>{{}},switcher={{show(){{}}}};
        globalThis.document={{activeElement:null,body:{{dataset:{{}}}},documentElement:{{lang:"en"}}}};
        const {{tr}}=await import("./lang.js");
        const {{searchFor,esc}}=await import("./ui.js");
        const store={{
          pixel:{{prefs:{{pins:[],hidden:{{}},tools:[]}},rows:[
            {{id:"P6",space:"pixel",state:"active",startedAt:1700000000,held:false,title:"Level 2",owner:"claude:scenes",at:1700000000}},
            {{id:"P5",space:"pixel",state:"blocked",startedAt:null,held:false,title:"Put in hero",owner:"claude:scenes",at:1700000000}}
          ]}},
          weather:{{prefs:{{pins:["W10"],hidden:{{}},tools:[]}},rows:[
            {{id:"W9",space:"weather",state:"blocked",startedAt:null,held:false,title:"Weather data",owner:"data:deepseek",at:1700000000}},
            {{id:"W10",space:"weather",state:"queued",startedAt:null,held:false,title:"Pinned queued",owner:"",at:1700000000}},
            {{id:"W11",space:"weather",state:"active",startedAt:null,held:false,decision:"Pick one",title:"Unstarted decision",owner:"",at:1700000000}},
            {{id:"W12",space:"weather",state:"active",startedAt:1700000000,held:true,decision:"Paused",title:"Held active",owner:"",at:1700000000}}
          ]}}
        }};
        const desks={{}};
        let space="pixel";
        {match[0]}
        rail();
        const pixel={{list:nodes["#list"].innerHTML,strip:nodes["#strip"].innerHTML}};
        unfolded.add("pixelgroup");
        store.pixel.at=400000;
        store.pixel.group={{at:400000,rows:[{{number:1,title:"<img>",url:"https://github.com/sample/kit/pull/1",names:["Sam"],at:1,mine:true,checks:"failed"}}]}};
        rail();
        const shared=nodes["#list"].innerHTML;
        space="weather";
        rail();
        const weather={{list:nodes["#list"].innerHTML,strip:nodes["#strip"].innerHTML}};
        const find=q=>{{nodes["#find"].value=q;rail();return nodes["#list"].innerHTML;}};
        const loading=find("T207");
        store.host={{rows:[]}};
        for(const [s,id,day] of [["pixel","T207",8],["weather","T208",29]])store[s].rows.push({{
          id,space:s,state:"done",title:"Blue-green Müller",summary:"build_v3 #196",at:1700000000+day*86400
        }});
        const order=[...find("blue").matchAll(/data-go="task[/][a-z]+[/](T[0-9]+)"/g)].map(m=>m[1]);
        const queries=["T207","\uff03\uff11\uff19\uff16","\u6d77\u6d0b","\u6d77\u6d0b GREEN","MU\u0308LL blue-","v3 pixel","blue missing"];
        console.log(JSON.stringify({{pixel,weather,loading,order,shared,hits:queries.map(q=>find(q).includes("task/pixel/T207"))}}));
        """)
        self.assertEqual([out["hits"],out["order"],"Loading" in out["loading"]],
                         [[True]*6+[False],["T208","T207"],True])
        self.assertIn('<span class="push">1 in progress</span>', out["pixel"]["list"])
        self.assertIn("task/pixel/P6", out["pixel"]["list"])
        self.assertIn("task/pixel/P5", out["pixel"]["list"])
        self.assertIn('aria-label="Tasks · 1 in progress"', out["pixel"]["strip"])
        self.assertIn("<small>1</small>", out["pixel"]["strip"])
        self.assertIn('<span class="push">None in progress</span>', out["weather"]["list"])
        self.assertNotIn("Group", out["pixel"]["list"])
        for word in ("Group", "&lt;img&gt;", "Waiting for you", "Check failed. Result unknown.", "Over 3 days", "Sam", "github.com/sample/kit/pull/1"):
            self.assertIn(word, out["shared"])
        self.assertNotIn("<img>", out["shared"])
        for task in ("W9", "W10", "W11", "W12"):
            self.assertIn("task/weather/"+task, out["weather"]["list"])
        self.assertIn('aria-label="Tasks · None in progress"', out["weather"]["strip"])
        self.assertIn("<small></small>", out["weather"]["strip"])


if __name__ == "__main__":
    unittest.main()
