"""UI checks for the Hub pages: tasks count, controller labels, sessions list, rules page, top bar and narrow styles."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub import rules, server
from page_words import page_words

STATIC = Path(server.__file__).parent/"static"


def run_node(files, entry, *args):
    node = shutil.which("node")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"package.json").write_text('{"type":"module"}', encoding="utf-8")
        for name, content in files.items():
            path = root/name
            if isinstance(content, Path):
                shutil.copy(content, path)
            else:
                path.write_text(content, encoding="utf-8")
        page_words(root)
        run = subprocess.run([node, entry, *args], cwd=root, capture_output=True, encoding="utf-8", timeout=60)
    if run.returncode != 0:
        raise AssertionError(run.stderr or run.stdout)
    return json.loads(run.stdout)


class PageTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_overview_includes_child_permissions(self):
        page = (STATIC/"overview.js").read_text()
        script = """
        const targets=[{id:"drawing",parent:"maps"}],decisionCounts=()=>({drawing:2,maps:1,other:4});
        const many=()=>"",tr=(s,...v)=>v.filter(x=>x!=="").join(" ")||"|",go=(url,text)=>text;
        """ + re.search(r"const spaceOf=.*", page)[0] + re.search(r"const calls=.*", page)[0] + """
        console.log(JSON.stringify([calls({space:"maps",questions:0}),calls({space:"maps",questions:1,waiting:2})]));
        """
        self.assertEqual(run_node({"try.js": script}, "try.js"), [3, 5])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sidebar_tasks_count_excludes_blocked_pinned_and_undecided(self):
        ultra = (STATIC/"ultra.js").read_text(encoding="utf-8")
        block = re.search(r"  const folder=\(t\)=>.*?(?=\n  const before=)", ultra, re.S)[0]
        block = "\n".join(row for row in block.splitlines() if not row.lstrip().startswith("const item="))
        sidebar = re.search(r'line\("tasks",.*?"task-box"\)', ultra)[0]
        strip = re.search(r"tab\('data-strip=\"tasks\"',.*?</small>`\)", ultra)[0]
        script = f"""
        globalThis.document={{documentElement:{{lang:"en"}}}};
        const {{tr}}=await import("./lang.js");
        const icon=name=>`<i:${{name}}>`;
        const line=(key,name,count)=>({{key,name,count}});
        const tab=(act,name,body)=>({{act,name,body}});
        function run(rows,pins=[],hidden={{}}){{
          const query="",space="weather",data={{rows}},offline={{}},shown=false;
          {block}
          return {{recent:recent.map(t=>t.id),sidebar:{sidebar},strip:{strip}}};
        }}
        const mixed=run([
          {{id:"W12",state:"active",startedAt:100,held:false}},
          {{id:"W11",state:"active",startedAt:100,held:false}},
          {{id:"W9",state:"blocked",startedAt:100,held:false}},
          {{id:"W10",state:"review",startedAt:100,held:false}},
          {{id:"W8",state:"done",startedAt:100,held:false}},
          {{id:"W7",state:"active",startedAt:null,held:false,decision:"pick"}},
          {{id:"W6",state:"active",startedAt:100,held:true,decision:"hold"}}
        ],["W8"]);
        const blockedOnly=run([{{id:"W9",state:"blocked",startedAt:100,held:false}}]);
        console.log(JSON.stringify({{mixed,blockedOnly}}));
        """
        out = run_node({"lang.js": STATIC/"lang.js", "try.js": script}, "try.js")
        self.assertEqual(out["mixed"]["recent"], ["W8", "W12", "W11", "W9", "W7", "W6"])
        self.assertEqual(out["mixed"]["sidebar"]["count"], "2 in progress")
        self.assertEqual(out["mixed"]["strip"]["name"], "Tasks · 2 in progress")
        self.assertEqual(out["mixed"]["strip"]["body"], "<i:list><small>2</small>")
        self.assertEqual(out["blockedOnly"]["recent"], ["W9"])
        self.assertEqual(out["blockedOnly"]["sidebar"]["count"], "None in progress")
        self.assertEqual(out["blockedOnly"]["strip"]["name"], "Tasks · None in progress")
        self.assertEqual(out["blockedOnly"]["strip"]["body"], "<i:list><small></small>")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_rules_standin_effort_labels_and_context_note(self):
        script = r"""
        const language=process.argv[2],profileSchema=JSON.parse(process.argv[3]);
        Date.now=()=>1797923000000;
        globalThis.setInterval=()=>0;
        globalThis.requestAnimationFrame=()=>0;
        globalThis.NodeFilter={SHOW_TEXT:4};
        globalThis.Event??=class Event{constructor(t){this.type=t;}};
        globalThis.Option=class Option{constructor(text,value=text){this.text=String(text);this.value=String(value);}};
        const dialogs=[];
        function el(tag,q={},qa={}){
          const node={
            tag,className:"",innerHTML:"",textContent:"",value:"",name:"",
            dataset:{},children:[],options:[],hidden:false,disabled:false,checked:false,required:false,selectedIndex:0,
            append(...xs){
              for(const x of xs){
                const n=typeof x==="string"?{textContent:x}:x;
                n.parentElement=node;
                node.children.push(n);
              }
            },
            replaceChildren(){node.children=[];},
            add(o){node.options.push(o);},
            showModal(){},
            remove(){},
            get firstChild(){return node.children[0];},
            get childElementCount(){return node.children.length;},
            querySelector(sel){return q[sel]||el("span");},
            querySelectorAll(sel){return qa[sel]||[];}
          };
          return node;
        }
        function createElement(tag){
          if(tag==="div"){
            return el("div",{"input[type=search]":el("input"),"[data-status]":el("select"),".toolbar":el("div"),".rule-list":el("div"),".primary":el("button")},
              {"button:not(.other)":[el("button"),el("button")]});
          }
          if(tag==="dialog"){
            const slot=el("div",{"input":el("input"),"fieldset":el("fieldset")});
            const form=el("form",{".rule-profile":slot,"button":el("button"),".primary":el("button"),"[role=status]":el("small")});
            form.elements={title:el("input"),category:el("input"),body:el("textarea"),source:el("input"),status:el("select")};
            return el("dialog",{"form":form});
          }
          return el(tag);
        }
        globalThis.document={
          documentElement:{lang:language,dataset:{},classList:{remove(){}}},
          body:{querySelectorAll:()=>[],append(...xs){dialogs.push(...xs);}},
          createTreeWalker:()=>({nextNode:()=>null}),
          createElement,
          addEventListener(){},
          dispatchEvent(){},
          querySelectorAll:()=>[]
        };
        const mod=await import("./rules.js");
        const [zhPage,zhAnswers]=(await import("./chinese.js")).default;
        const standin={};
        if(typeof mod.standingIn==="function"){
          standin.initial=mod.standingIn("journal");
          mod.observeSession("journal",{agent:"Codex",state:"active",duty:{holder:"codex",state:"on",offered:true}});
          standin.codexOn=[mod.standingIn("journal"),mod.agentFor("journal")];
          mod.observeSession("journal",{state:"offline"});
          standin.afterOffline=mod.standingIn("journal");
          mod.observeSession("journal",{agent:"Claude",state:"idle",duty:{holder:"claude",state:"on",offered:true}});
          standin.claudeBack=[mod.standingIn("journal"),mod.agentFor("journal")];
          mod.observeSession("legacy",{agent:"Codex",state:"idle"});
          standin.legacyCodex=mod.standingIn("legacy");
          mod.observeSession("off",{duty:{holder:"codex",state:"asked",offered:true}});
          standin.offlineDuty=mod.standingIn("off");
        }
        const item={
          id:1,version:1,category:"Assignment",title:"Release gate",status:"Confirmed",
          body:"Check everything.",source:"Owner",updated:1797920000,
          profile:{scope:"All projects",mode:"Final acceptance",provider:"Controller\u2019s choice",model:"",effort:"xhigh",context:"Material for an independent review",stop:"After release"}
        };
        const otherItem={
          id:2,version:1,category:"Assignment",title:"Routine patch",status:"Confirmed",
          body:"Normal change.",source:"Owner",updated:1797920000,
          profile:{scope:"All projects",mode:"Regular work",provider:"Controller\u2019s choice",model:"",effort:"medium",context:"Related files and tests",stop:""}
        };
        const root=mod.rulesPage({items:[item,otherItem],profiles:profileSchema,studios:[]},()=>{});
        const more=[...root.children].at(-1);more.open=true;more.ontoggle();
        const buttons=more.children[1].querySelector(".toolbar").children;
        const buttonTexts=buttons.map(b=>b.textContent);
        const list=root.querySelector(".rule-list");
        const initialCount=list.children.length;
        const first=list.children[0];first.open=true;first.ontoggle();
        const words=entry=>entry.children.map(part=>part.innerHTML).join("");
        const cardHtml=words(first);
        const search=root.querySelector("input[type=search]");
        search.value=language==="en"?"very high":zhPage["Very high"];
        search.oninput();
        const searchVeryHigh=list.children.map(words);
        search.value=language==="en"?"medium":zhPage.Medium;
        search.oninput();
        const searchMedium=list.children.map(words);
        buttons[3].onclick();
        const fields=dialogs[0].querySelector("form").querySelector(".rule-profile").querySelector("fieldset");
        const effortSelect=fields.children.map(l=>l.children[1]).find(s=>s&&s.name==="profile.effort");
        const effortOptions=effortSelect.options.map(o=>[o.value,o.text]);
        console.log(JSON.stringify({
          hasStandingIn:typeof mod.standingIn==="function",
          standin,rootHtml:root.innerHTML,buttonTexts,cardHtml,initialCount,searchVeryHigh,searchMedium,effortOptions,effortSelected:effortSelect.value,
          zh:{Low:zhPage.Low,Medium:zhPage.Medium,High:zhPage.High,VeryHigh:zhPage["Very high"],Max:zhPage.Max,script:zhPage.script,Default:zhAnswers.Default,ThinkingOff:zhAnswers["Thinking off"]}
        }));
        """
        files = {
            "lang.js": STATIC/"lang.js", "ui.js": STATIC/"ui.js", "rules.js": STATIC/"rules.js",
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Agent Hub",name:"Agent Hub controller"},{id:"journal",kind:"controller",title:"Journal App",name:"Journal App controller"}];export const providers=[{id:"claude",maker:"claude",name:"Claude"},{id:"codex",maker:"codex",name:"Codex"}];',
            "drafts.js": "export const formDraft=()=>({found:false,sent(){}});",
            "shown.js": 'export const alsoCalled=()=>"",other=()=>"",toRead=t=>String(t??"");',
            "try.js": script,
        }
        en = run_node(files, "try.js", "en", json.dumps(rules.PROFILE))
        zh = run_node(files, "try.js", "zh-CN", json.dumps(rules.PROFILE))
        self.assertTrue(en["hasStandingIn"])
        self.assertEqual(en["standin"], {"initial": False, "codexOn": [True, "Codex"], "afterOffline": True, "claudeBack": [False, "Claude"], "legacyCodex": False, "offlineDuty": True})
        for out in (en, zh):
            self.assertNotIn("Astra", out["rootHtml"])
            self.assertNotIn("380K", out["rootHtml"])
        self.assertNotIn("Astra", (STATIC/"rules.js").read_text(encoding="utf-8"))
        self.assertNotIn("Astra", (STATIC/"chinese.js").read_text(encoding="utf-8"))
        self.assertEqual(en["initialCount"], 2)
        self.assertEqual(len(en["searchVeryHigh"]), 1)
        self.assertIn("Release gate", en["searchVeryHigh"][0])
        self.assertEqual(len(en["searchMedium"]), 1)
        self.assertIn("Routine patch", en["searchMedium"][0])
        self.assertEqual(en["buttonTexts"], ["Bulk checks · script", "Regular work · Medium", "Hard debugging · High", "Final check of a major version · Very high"])
        self.assertIn("Very high", en["cardHtml"])
        self.assertNotIn("xhigh", en["cardHtml"])
        self.assertEqual(en["effortSelected"], "xhigh")
        self.assertEqual(en["effortOptions"], [["Default", "Default"], ["Thinking off", "Thinking off"], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Very high"], ["max", "Max"]])
        z = zh["zh"]
        self.assertEqual(len(zh["searchVeryHigh"]), 1)
        self.assertIn("Release gate", zh["searchVeryHigh"][0])
        self.assertEqual(len(zh["searchMedium"]), 1)
        self.assertIn("Routine patch", zh["searchMedium"][0])
        self.assertTrue(zh["buttonTexts"][0].endswith(" · "+z["script"]))
        self.assertTrue(zh["buttonTexts"][1].endswith(" · "+"Medium"))
        self.assertTrue(zh["buttonTexts"][2].endswith(" · "+"High"))
        self.assertTrue(zh["buttonTexts"][3].endswith(" · "+"Very high"))
        self.assertIn("Very high", zh["cardHtml"])
        self.assertNotIn("xhigh", " ".join(zh["buttonTexts"])+zh["cardHtml"])
        self.assertEqual(zh["effortOptions"], [["Default", z["Default"]], ["Thinking off", z["ThinkingOff"]], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Very high"], ["max", "Max"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_chat_subheading_names_the_controller_independently_of_scope(self):
        ultra = (STATIC/"ultra.js").read_text(encoding="utf-8")
        chat = (STATIC/"chat.js").read_text(encoding="utf-8")
        self.assertRegex(ultra, r'import \{[^}]*\bagentFor\b[^}]*\} from "\./rules\.js"')
        self.assertRegex(chat, r'import \{[^}]*\bstandingIn\b[^}]*\} from "\./rules\.js"')
        self.assertRegex(chat, r'function identify\(\)\{[^}]*standingIn\(target\)[^}]*new CustomEvent\("holder"')
        offline_duty = re.search(r'(if\(data\.duty\)\{[^\n]+?identify\(\);\})', chat)[1]
        route_call = re.search(r'else if\(key==="chat"\)\{\n\s*(topic\([^;\n]+\));', ultra)[1]
        holder_expr = re.search(r'\$\("#topic \.meta span"\)\.textContent=([^;\n]+);', ultra)[1]
        script = f"""
        Date.now=()=>1797923000000;
        globalThis.setInterval=()=>0;
        globalThis.NodeFilter={{SHOW_TEXT:4}};
        globalThis.Event??=class Event{{constructor(t){{this.type=t;}}}};
        globalThis.document={{documentElement:{{lang:"en",dataset:{{}},classList:{{remove(){{}}}}}},body:{{querySelectorAll:()=>[]}},createTreeWalker:()=>({{nextNode:()=>null}}),addEventListener(){{}},dispatchEvent(){{}},querySelectorAll:()=>[]}};
        const {{agentFor,observeSession,standingIn}}=await import("./rules.js");
        const {{tr}}=await import("./lang.js");
        const projects={{journal:"Journal App",weather:"Weather Site",legacy:"Legacy",off:"Offline"}};
        const summary="";
        observeSession("journal",{{agent:"Codex",state:"active",duty:{{holder:"codex",name:"Codex",state:"on",offered:true}}}});
        observeSession("weather",{{agent:"Claude",state:"idle",duty:{{holder:"claude",name:"Claude",state:"on",offered:true}}}});
        observeSession("legacy",{{agent:"Codex",state:"idle"}});
        function metaFor(s){{
          let got="";
          const topic=(title,meta)=>{{got=meta;}};
          {route_call};
          const who=agentFor(s);
          return [got,{holder_expr}];
        }}
        function offlineUpdate(target,data){{
          let identified=0;
          const identify=()=>{{identified++;}};
          {offline_duty}
          observeSession(target,{{state:"offline"}});
          return {{identified,agent:agentFor(target),standing:standingIn(target),meta:metaFor(target)}};
        }}
        const online={{journal:metaFor("journal"),weather:metaFor("weather"),legacy:metaFor("legacy")}};
        const full=offlineUpdate("off",{{duty:{{holder:"codex",full:true,name:"Codex",state:"on",offered:true}}}});
        const backToClaude=offlineUpdate("journal",{{duty:{{holder:"claude",name:"Claude",state:"asked",offered:true}}}});
        const offlineCodex=offlineUpdate("off",{{duty:{{holder:"codex",name:"Codex",state:"asked",offered:true}}}});
        const legacyOffline=offlineUpdate("legacy",{{duty:{{holder:"claude",name:"Claude",state:"on",offered:false}}}});
        console.log(JSON.stringify({{full,online,backToClaude,offlineCodex,legacyOffline}}));
        """
        files = {
            "lang.js": STATIC/"lang.js", "ui.js": STATIC/"ui.js", "rules.js": STATIC/"rules.js",
            "targets.js": 'export const targets=[{id:"journal",kind:"controller",title:"Journal App",name:"Journal App controller"},{id:"weather",kind:"controller",title:"Weather Site",name:"Weather Site controller"},{id:"legacy",kind:"controller",title:"Legacy",name:"Legacy controller"},{id:"off",kind:"controller",title:"Offline",name:"Offline controller"}];export const providers=[{id:"claude",maker:"claude",name:"Claude"},{id:"codex",maker:"codex",name:"Codex"}];',
            "drafts.js": "export const formDraft=()=>({found:false,sent(){}});",
            "shown.js": 'export const alsoCalled=()=>"",other=()=>"",toRead=t=>String(t??"");',
            "try.js": script,
        }
        out = run_node(files, "try.js")
        self.assertEqual(out["full"]["meta"], ["Controller · Codex"]*2)
        self.assertEqual(out["online"]["journal"], ["Controller · Codex", "Controller · Codex"])
        self.assertEqual(out["online"]["weather"], ["Controller · Claude", "Controller · Claude"])
        self.assertEqual(out["online"]["legacy"], ["Controller · Codex", "Controller · Codex"])
        self.assertEqual(out["backToClaude"], {"identified": 1, "agent": "Claude", "standing": False, "meta": ["Controller · Claude", "Controller · Claude"]})
        self.assertEqual(out["offlineCodex"], {"identified": 1, "agent": "Codex", "standing": True, "meta": ["Controller · Codex", "Controller · Codex"]})
        self.assertEqual(out["legacyOffline"], {"identified": 1, "agent": "Codex", "standing": False, "meta": ["Controller · Codex", "Controller · Codex"]})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sessions_page_formats_worker_handles_and_removes_ov_filter(self):
        script = r"""
        const language=process.argv[2];
        Date.now=()=>1797923000000;
        globalThis.setInterval=()=>0;
        globalThis.setTimeout=()=>0;
        globalThis.NodeFilter={SHOW_TEXT:4};
        globalThis.IntersectionObserver=class{observe(){}unobserve(){}};
        const payload={
          at:1797922990,
          limits:{unit:"share",watch:{worked:43200,compactions:3,used:null},fresh:{worked:null,compactions:10,used:null}},
          sessions:[
            {id:"c1",space:"pixel",chat:"paint",name:"Live: Agent",role:"agent",provider:"claude",model:null,task:null,started:1797900000,worked:2400,compactions:0,compacted:[],used:60000,size:500000,since:null,sign:1797922900,state:"idle",level:"fine",reasons:[]},
            {id:"c2",space:"pixel",chat:null,name:"Art: Helper",role:"agent",provider:"claude",model:null,task:null,started:1797890000,worked:3600,compactions:1,compacted:[],used:null,size:null,since:null,sign:1797922800,state:"idle",level:"fine",reasons:[]},
            {id:"c3",space:"pixel",chat:null,name:"Lab: Desk",role:"controller",provider:"claude",model:null,task:null,started:1797880000,worked:7200,compactions:2,compacted:[],used:null,size:null,since:null,sign:1797920000,state:"gone",level:"fine",reasons:[]},
            {id:"w1",space:"pixel",chat:null,name:"claude:scenes",role:"worker",provider:"claude",model:null,task:"P6",started:1797900000,worked:14400,compactions:3,compacted:[],used:null,size:null,since:null,sign:1797922900,state:"busy",level:"watch",reasons:["compactions"]},
            {id:"w2",space:"journal",chat:null,name:"codex:calendar",role:"worker",provider:"codex",model:"gpt-6.3-astra",task:"J8",started:1797900000,worked:18000,compactions:1,compacted:[],used:null,size:null,since:null,sign:1797922900,state:"busy",level:"fine",reasons:[]},
            {id:"w3",space:"pixel",chat:null,name:"P9",role:"worker",provider:"claude",model:null,task:"P9",started:1797900000,worked:600,compactions:0,compacted:[],used:null,size:null,since:null,sign:1797922900,state:"busy",level:"fine",reasons:[]}
          ]
        };
        globalThis.fetch=async path=>{
          if(path==="/api/health/sessions")return new Response(JSON.stringify(payload),{status:200,headers:{"Content-Type":"application/json"}});
          return new Response(JSON.stringify({texts:[]}),{status:200,headers:{"Content-Type":"application/json"}});
        };
        const makePart=()=>{const count={textContent:""},list={innerHTML:""};return {hidden:false,lastElementChild:list,querySelector:()=>count};};
        const makeMore=()=>({hidden:false,firstElementChild:{textContent:""},lastElementChild:{innerHTML:""}});
        const pick={innerHTML:""},parts=[makePart(),makePart()],empty={hidden:false},more=[makeMore(),makeMore()];
        globalThis.document={
          documentElement:{lang:language,dataset:{hub:"agents",shown:language.startsWith("zh")?"zh":""},classList:{remove(){}}},
          body:{querySelectorAll:()=>[]},
          createTreeWalker:()=>({nextNode:()=>null}),
          addEventListener(){},
          createElement(){
            return {
              className:"",innerHTML:"",addEventListener(){},
              querySelector(sel){return {".hs-pick":pick,".empty":empty,".hs-cloud":{hidden:true},".hs-copy":{hidden:true}}[sel];},
              querySelectorAll(sel){return {".hs-part":parts,".hs-more":more,"[data-order]":[]}[sel]||[];}
            };
          }
        };
        const {healthPage}=await import("./health.js");
        const root=await healthPage({
          projects:{host:"Agent Hub",pixel:"Pixel Game",journal:"Journal App"},
          agents:new Map([["paint",{id:"paint",parent:"pixel",title:"Art: Helper"}]])
        });
        more[1].open=true;more[1].ontoggle();
        console.log(JSON.stringify({rootHtml:root.innerHTML,permanent:parts[0].lastElementChild.innerHTML,workers:parts[1].lastElementChild.innerHTML,ended:more[1].lastElementChild.innerHTML}));
        """
        files = {
            "lang.js": STATIC/"lang.js", "ui.js": STATIC/"ui.js",
            "shown.js": STATIC/"shown.js", "overview.js": STATIC/"overview.js", "health.js": STATIC/"health.js",
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Agent Hub",name:"Agent Hub controller"},{id:"pixel",kind:"controller",title:"Pixel Game",name:"Pixel Game controller"},{id:"journal",kind:"controller",title:"Journal App",name:"Journal App controller"},{id:"paint",kind:"agent",title:"Art: Helper",name:"Art: Helper",parent:"pixel"}];export const providers=[{id:"claude",maker:"claude",name:"Claude"},{id:"codex",maker:"codex",name:"Codex"}];',
            "attention.js": "export const decisionCounts=()=>({});",
            "faces.js": 'export const face=()=>"<i></i>";',
            "floating.js": 'export const sayThis=()=>"";',
            "places.js": 'export const reportLinks=()=>"";', "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";',
            "rules.js": 'export const controllerStatus=()=>({state:"idle"});',
            "try.js": script,
        }
        en = run_node(files, "try.js", "en")
        zh = run_node(files, "try.js", "zh-CN")
        self.assertIn('class="hs-pick"', en["rootHtml"])
        self.assertNotIn("ov-filter", en["rootHtml"])
        for out in (en, zh):
            self.assertIn('data-go="settings/cloud"', out["rootHtml"])
            self.assertIn("Claude · scenes", out["workers"])
            self.assertIn("Codex · calendar", out["workers"])
            self.assertNotIn("claude:scenes", out["workers"])
            self.assertNotIn("codex:calendar", out["workers"])
            self.assertIn('class="hs-task"', out["workers"])
            self.assertIn("Live: Agent", out["permanent"])
            self.assertIn("Art: Helper", out["permanent"])
            self.assertIn("Lab: Desk", out["ended"])
            self.assertNotIn("Art · ", out["permanent"])
            self.assertNotIn("Lab · ", out["ended"])
        self.assertNotIn("data-sn=", zh["workers"])
        self.assertIn('data-sn="', zh["permanent"])
        self.assertRegex(zh["permanent"], r'<span data-sn="\d+">Art: Helper</span>')
        self.assertRegex(zh["ended"], r'<span data-sn="\d+">Lab: Desk</span>')

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_top_bar_wide_tries_words_all_before_dropping_decisions(self):
        ultra = (STATIC/"ultra.js").read_text(encoding="utf-8")
        forms_src = re.search(r"const forms=\{.*?\};", ultra, re.S)[0]
        script = f"""
        {forms_src}
        function pick(limit){{
          for(const form of forms.wide){{
            const parts=new Set(form.split(" ").filter(Boolean));
            const width=1060+(parts.has("words")?180:0)+(parts.has("all")?76:0)+(parts.has("brand")?130:0)+(parts.has("line")?220:0);
            if(width<=limit)return form;
          }}
          return "corner";
        }}
        console.log(JSON.stringify({{wide:forms.wide,at1440:pick(1440)}}));
        """
        out = run_node({"lang.js": STATIC/"lang.js", "try.js": script}, "try.js")
        self.assertIn("words all", out["wide"])
        self.assertLess(out["wide"].index("words all"), out["wide"].index("words brand"))
        self.assertEqual(out["at1440"], "words all")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sidebar_controller_card_omits_redundant_controller(self):
        ultra = (STATIC/"ultra.js").read_text(encoding="utf-8")
        hub_def = re.search(r"(?m)^const hubText=.*$", ultra)
        status_expr = re.search(r'if\(\$\("#hubRoom small"\)\)put\(\$\("#hubRoom small"\),space,([^\n]+)\);', ultra)[1]
        rail_expr = re.search(r'fill\(hosted,room\(chatPath\(space\),tr`\$\{projects\[space\]\} controller`,([^,]+),agentFor\(space\)', ultra)[1]
        script = f"""
        const tr=(s,...v)=>String.raw({{raw:s}},...v);
        let state="idle",fresh="",agent="Claude";
        const agentFor=()=>agent,newSession=()=>fresh,statusText=()=>({{idle:"Connected",active:"Busy",offline:"Disconnected"}})[state];
        {hub_def[0] if hub_def else ""}
        function both(s){{const space=s;return [{status_expr},{rail_expr}];}}
        const idle=both("weather");
        state="active";fresh="New session since 09:30";
        const renewed=both("weather");
        state="offline";fresh="";
        const off=both("weather");
        console.log(JSON.stringify({{idle,renewed,off}}));
        """
        out = run_node({"lang.js": STATIC/"lang.js", "try.js": script}, "try.js")
        self.assertEqual(out["idle"], ["Claude · Connected", "Claude · Connected"])
        self.assertEqual(out["renewed"], ["Claude · Busy · New session since 09:30", "Claude · Busy · New session since 09:30"])
        self.assertEqual(out["off"], ["Claude · Disconnected", "Claude · Disconnected"])

    def test_compact_top_bar_shows_low_quota_and_sessions_pickers_wrap(self):
        css = (STATIC/"ultra.css").read_text(encoding="utf-8")
        compact = re.search(r"@media\(min-width:731px\) and \(max-width:980px\) \{.*?\n\}", css, re.S)[0]
        compact = compact.replace('data-state="wrong"', "data-state=wrong").replace('data-state="online"', "data-state=online")
        self.assertRegex(compact, r"header #status\s*\{[^}]*gap:2px[^}]*padding-inline:0")
        self.assertRegex(compact, r"#status button\s*\{[^}]*padding-inline:3px")
        self.assertNotRegex(compact, r"header #hardware i\s*\{display:none\}")
        self.assertRegex(compact, r"header #hardware,header #connections\s*\{gap:5px\}")
        self.assertRegex(compact, r"\.signal:not\(\[data-state=wrong\]\):has\(>b\[data-left=some\]\)::before\s*\{[^}]*background:#f2c46d")
        self.assertRegex(compact, r"\.signal:not\(\[data-state=wrong\]\):has\(>b\[data-left=little\]\)::before\s*\{[^}]*background:#f1867a")
        self.assertNotIn("[data-state=online]:has(", compact)
        alert = r"\.signal:is\(\[data-state=wrong\],:has\(>b\[data-left=little\]\)\)"
        self.assertRegex(compact, r"header\[data-bar\] #connections "+alert+r"\s*\{[^}]*font-size:var\(--t-1\)[^}]*gap:4px[^}]*width:auto")
        self.assertNotRegex(compact, r"header\[data-bar\] #connections "+alert+r"\s*\{[^}]*padding-left")
        self.assertNotRegex(compact, r"header\[data-bar\] #connections "+alert+r"::?before\s*\{[^}]*position:absolute")
        self.assertRegex(compact, r"header\[data-bar\]:not\(\[data-bar~=line\],\[data-bar~=corner\]\) #connections "+alert+r"\s*\{[^}]*padding-left:10px")
        self.assertRegex(compact, r"header\[data-bar\]:not\(\[data-bar~=line\],\[data-bar~=corner\]\) #connections "+alert+r"::?before\s*\{[^}]*position:absolute")
        hide = re.search(r"#connections \.signal b\s*\{display:none!important\}", compact)
        show_low = re.search(r"header\[data-bar\] #connections \.signal b\[data-left=little\](?:,[^{}]+)?\s*\{[^}]*display:(?:block|inline)!important", compact)
        show_wrong = re.search(r"header\[data-bar\]:not\(\[data-bar~=corner\]\) #connections \.signal\[data-state=wrong\] b\s*\{[^}]*display:(?:block|inline)!important", compact)
        self.assertIsNotNone(hide)
        self.assertIsNotNone(show_low)
        self.assertIsNotNone(show_wrong)
        self.assertGreater(show_low.start(), hide.start())
        self.assertGreater(show_wrong.start(), hide.start())
        self.assertRegex(compact, r"header\[data-bar~=corner\] #status\s*\{[^}]*max-width:100%[^}]*min-width:0")
        self.assertIn("header[data-bar~=corner] #connections {flex:0 1 auto;min-width:0;overflow-x:auto", compact)
        self.assertIn("header[data-bar~=corner]:has(#connections :is([data-state=wrong],[data-left=little])) #recent {display:none}", compact)
        self.assertRegex(compact, r"header\[data-bar~=corner\] :is\(#hardware,#connections\)\s*\{gap:4px\}")
        self.assertRegex(compact, r"header\[data-bar~=corner\] #connections "+alert+r"\s*\{[^}]*display:inline-flex[^}]*gap:3px")
        self.assertRegex(compact, r"header\[data-bar~=corner\] #connections \.signal:has\(>b\[data-left=little\]\)\s*\{[^}]*font-size:0[^}]*gap:0")
        self.assertRegex(compact, r"header\[data-bar~=corner\] #connections \.signal:has\(>b\[data-left=little\]\)::?before\s*\{[^}]*margin-right:2px")
        self.assertRegex(compact, r"header\[data-bar~=corner\] #connections \.signal b\[data-left=little\]\s*\{[^}]*font-size:var\(--t-1\)")
        self.assertRegex(compact, r"header\[data-bar~=corner\] #connections \.signal\[data-state=wrong\]\s*\{[^}]*color:#f1867a")
        # Width budget at 731 px (220 px between workspaces and tools, plus two 36 px faces on alert) in landscape with multiple alerts.
        num = lambda pattern, default: int(m[1]) if (m := re.search(pattern, compact)) else default
        status_gap = num(r"header #status\s*\{[^}]*gap:(\d+)px", 9)
        status_pad = 2*num(r"header #status\s*\{[^}]*padding-inline:(\d+)(?:px)?", 5)
        btn_pad = 2*num(r"#status button\s*\{[^}]*padding-inline:(\d+)(?:px)?", 5)
        inner_gap = num(r"header\[data-bar~=corner\] :is\(#hardware,#connections\)\s*\{[^}]*gap:(\d+)px", num(r"header #hardware,header #connections\s*\{[^}]*gap:(\d+)px", 9))
        hw_free = 0 if re.search(r"header #hardware i\s*\{display:none\}", compact) else 28
        low_w = 30 if re.search(r"header\[data-bar~=corner\] #connections \.signal:has\(>b\[data-left=little\]\)\s*\{[^}]*font-size:0", compact) else 46
        wrong_w = 45 if (not re.search(r"header\[data-bar\] #connections \.signal\[data-state=wrong\] b\s*\{", compact) and show_wrong) else 72
        corner_width = lambda low, wrong: status_pad+status_gap+(btn_pad+24+inner_gap+25+inner_gap+33+hw_free)+(btn_pad+4*inner_gap+(5-low-wrong)*8+low*low_w+wrong*wrong_w)
        self.assertLessEqual(corner_width(3, 0) - 72, 220)
        self.assertLessEqual(corner_width(1, 1) - 72, 220)
        self.assertLessEqual(corner_width(0, 2) - 72, 220)
        with self.subTest("quota labels"):
            if not shutil.which("node"):
                self.skipTest("needs node")
            ultra = (STATIC/"ultra.js").read_text(encoding="utf-8")
            plan_src = re.search(r"const plan=\(q,login\)=>\{.*?\n\};", ultra, re.S)[0]
            signal_src = re.search(r'return `<span class="signal"[^\n]+`;', ultra)[0]
            script = f"""
            const {{serverNow}}=await import("./clock.js");
            Date.now=()=>1797923000000;
            globalThis.document={{documentElement:{{lang:"en"}}}};
            const {{tr,say,roundPercent}}=await import("./lang.js");
            const esc=s=>String(s),age=()=>"1m",renews=()=>"",isOld=q=>q.until<=Date.now()/1000;
            {plan_src}
            function render(name,q,login){{
              const [left,more,past]=plan(q,login);
              {signal_src}
            }}
            const q={{left:6,at:1797922900,reset:1797999000}};
            console.log(JSON.stringify({{
              signedOut:render("Claude",q,"out"),
              low:render("Claude",q,"ready"),
              unknownSome:render("Grok",{{...q,left:25}},"unknown")
            }}));
            """
            out = run_node({"lang.js": STATIC/"lang.js", "try.js": script}, "try.js")
            self.assertIn('data-state="wrong">Claude<b>Signed out</b>', out["signedOut"])
            self.assertNotIn("data-left=", out["signedOut"])
            self.assertIn('data-state="online">Claude<b data-left="little">6%</b>', out["low"])
            self.assertIn('data-state="unknown">Grok<b data-left="some">25%</b>', out["unknownSome"])
        # Sessions filter/sort bars wrap at fit-content and stay excluded from the floating feather background.
        self.assertRegex(css, r"\.workspace :is\([^)]*\.hs-pick[^)]*\)\s*\{[^}]*flex-wrap:wrap[^}]*width:fit-content")
        feather = next(line for line in css.splitlines() if line.startswith("#thread :is(.workspace,.stream) :is(h2,"))
        self.assertIn(".hs-pick", feather)
        self.assertNotIn("ov-filter", (STATIC/"health.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
