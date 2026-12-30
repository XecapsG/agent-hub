"""Only temporary stores. Rules never modify provider or project settings."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import contextlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from controller import seat
from hub import contexts, health, rules, shifts
from hub.__main__ import main
from hub.server import STATIC, api
from hub.store import Problem,Store
from page_words import page_words, search_helper


class RulesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root/"data"/"hub.sqlite3")
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners": ["owner"], "sign_in": "tailscale"}')
        self.data={"category":"Working together","title":"Review changes","status":"On trial",
                   "body":"Check first, then publish.","source":"This meeting","note":"First version"}

    def call(self,method,path="",body=None):
        return api(self.store,{},"owner",method,"/api/rules"+path,body or {})

    def test_settings_project_rules(self):
        cfg = {"owners":["owner"]}
        def save(**data):
            return api(self.store,cfg,"owner","POST","/api/project-rules",{"space":"host",**data})
        def rows():
            return api(self.store,cfg,"owner","GET","/api/rules",{})["projectRules"]["host"]
        with self.assertRaises(Problem):
            save(space="unknown",action="add",body="example",key="id")
        with self.assertRaises(Problem):
            api(self.store,cfg,"guest","POST","/api/project-rules",{})
        first = save(action="add",body="Keep status short",key="trial")
        self.assertEqual(first, save(action="add",body="Keep status short",key="trial"))
        self.assertEqual(len(rows()),1)
        save(action="edit",version=1,body="Include dates",**first)
        self.assertEqual(rows()[0]["body"], "Include dates")
        with self.assertRaises(Problem):
            save(action="delete",version=1,**first)
        save(action="delete",version=2,**first)
        self.assertEqual(rows(),[])
        with self.store.db() as db:
            messages = list(db.execute("SELECT text FROM seat_messages WHERE seat='host' AND author='hub' ORDER BY id"))
            self.assertEqual(len(messages),3)
            self.assertNotIn("Include dates",messages[-1]["text"])
            self.assertEqual(rules.project_text(db,"host"),"")

    def test_server_and_cli_share_rules(self):
        count=len(self.call("GET")["items"])
        self.assertEqual(count,len(rules.DEFAULTS))
        item=self.call("POST",body=self.data)
        path="/"+str(item["id"])
        self.call("PATCH",path,{**self.data,"version":1,"status":"Confirmed","note":"Agreed"})
        history=self.call("GET",path)["history"]
        self.assertEqual([h["status"] for h in history],["Confirmed","On trial"])
        text=io.StringIO()
        with contextlib.redirect_stdout(text): self.assertEqual(main(["rules"],root=self.root),0)
        rows=json.loads(text.getvalue())
        self.assertEqual(len(rows),count+1)
        self.assertEqual(rows[-1],history[0])
        self.assertNotIn("actor",rows[-1])

    def test_links_name_the_repository_as_it_is_called_now(self):
        text=json.dumps([rules.DEFAULTS,rules.ROUTING,rules.REVIEW_SOURCE])
        self.assertNotIn("/Agent_Hub/",text)

    def test_conflicts_and_archive(self):
        key=self.call("POST",body=self.data)["id"]
        def update(_):
            try:return self.call("PATCH","/"+str(key),{**self.data,"status":"Archived","version":1})["version"]
            except Problem as e:return e.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(update,range(2))),[2,409])
        self.assertEqual(self.call("GET")["items"][-1]["status"],"Archived")

    def test_no_arbitrary_fields_or_empty_reason(self):
        for fields in ({"command":"x"},{"status":"Forced"},{"body":"  "},{"note":""},{"title":"x"*141}):
            with self.assertRaises(Problem):self.call("POST",body={**self.data,**fields})

    def test_the_rules_have_one_view_and_the_sizes_another(self):
        page = {name: (STATIC/name).read_text() for name in ("rules.js", "settings.js", "ultra-host.js", "usage.js", "ultra.js")}
        body = page["rules.js"].split("export function rulesPage", 1)[1].split("export function reportedSizes", 1)[0]
        self.assertNotIn("rule-session", body)
        self.assertIn("rule-session", page["rules.js"].split("export function reportedSizes", 1)[1])
        self.assertEqual([name for name, text in page.items() if "rulesPage(" in text], ["rules.js", "settings.js"])
        self.assertIn("reportedSizes()", page["ultra-host.js"])
        self.assertIn('href="#contexts"', page["usage.js"])
        self.assertNotIn("#rules", page["usage.js"])

    def test_a_page_drawn_again_stays_at_its_place(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        route_fn = ultra_js.split("async function route(", 1)[1].split("function again(", 1)[0]
        self.assertIn("stay=stay===true;", route_fn)
        self.assertIn("const rerender=()=>{if(current===next)return route(true);};", route_fn)
        self.assertIn("positions.has(next)", route_fn)

    def test_seat_reports_session_start_and_compactions(self):
        now = 1700000000.0
        started, cut1, cut2 = now-3600, now-1800, now-600
        pin = self.root/"pin"
        log = seat.Log(self.store, "host")
        contexts.observe(self.store, "host", 120000, 500000, False, now=now)
        with patch.object(seat, "pin", return_value=pin):
            first, = seat.serve(log, "seat-id", {}, {})
            self.assertIsNone(first["createdAt"])
            self.assertNotIn("observed", first["contextStats"])
            self.assertEqual((first["contextStats"]["reportedWindow"], first["contextStats"]["lastInput"]), (500000, 120000))

            pin.write_text("sid-1")
            ref1 = health.reference("claude", "sid-1")
            with self.store.db(True) as db:
                db.execute("INSERT INTO session_health(ref,space,chat,name,role,provider,started,compactions) VALUES(?,?,?,?,?,?,?,?)",
                           (ref1, "host", "host", "Agent Hub", "controller", "claude", started, 0))
            zero, = seat.serve(log, "seat-id", {}, {})
            self.assertEqual(zero["createdAt"], started)
            self.assertEqual(zero["contextStats"]["observed"], 0)
            self.assertNotIn("at", zero["contextStats"])

            with self.store.db(True) as db:
                health.compacted(db, "sid-1", 450000, 50000, now=cut1)
                health.compacted(db, "sid-1", 480000, 60000, now=cut2)
            two, = seat.serve(log, "seat-id", {}, {})
            self.assertEqual(two["createdAt"], started)
            self.assertEqual({k: two["contextStats"][k] for k in ("observed", "at", "before", "after")},
                             {"observed": 2, "at": cut2, "before": 480000, "after": 60000})

            # A resumed pinned session keeps its start and compactions even while ended is still set.
            with self.store.db(True) as db:
                db.execute("UPDATE session_health SET ended=? WHERE ref=?", (now-30, ref1))
            resumed, = seat.serve(log, "seat-id", {}, {})
            self.assertEqual(resumed["createdAt"], started)
            self.assertEqual({k: resumed["contextStats"][k] for k in ("observed", "at", "before", "after")},
                             {"observed": 2, "at": cut2, "before": 480000, "after": 60000})
            with self.store.db(True) as db:
                db.execute("UPDATE session_health SET ended=NULL WHERE ref=?", (ref1,))

            # A new pinned session must not inherit an older un-ended session's start or compactions, even before health.opened().
            pin.write_text("sid-2")
            untracked, = seat.serve(log, "seat-id", {}, {})
            self.assertIsNone(untracked["createdAt"])
            self.assertNotIn("observed", untracked["contextStats"])

            health.opened(self.store, "sid-2", None, True, chat="host", now=now)
            fresh, = seat.serve(log, "seat-id", {}, {})
            self.assertIsNone(fresh["createdAt"])
            self.assertEqual(fresh["contextStats"]["observed"], 0)
            self.assertNotIn("at", fresh["contextStats"])

            # Codex standing in reads its own thread row rather than Claude's.
            with self.store.db(True) as db:
                num = shifts.begin(db, "host", "codex", "owner", "owner", now=now-200)
                db.execute("UPDATE shifts SET state='on',thread='codex-t1' WHERE id=?", (num,))
                ref_c = health.reference("codex", "codex-t1")
                db.execute("INSERT INTO session_health(ref,space,chat,name,role,provider,started,compactions) VALUES(?,?,?,?,?,?,?,?)",
                           (ref_c, "host", None, "Codex session", "worker", "codex", started-100, 0))
                health.compacted(db, "codex-t1", 300000, None, provider="codex", now=cut2)
            codex, = seat.serve(log, "seat-id", {}, {})
            self.assertEqual(codex["createdAt"], started-100)
            self.assertEqual({k: codex["contextStats"][k] for k in ("observed", "at", "before", "after")},
                             {"observed": 1, "at": cut2, "before": 300000, "after": None})

    def test_codex_gauge_distinguishes_input_from_usage_without_inventing_a_plan(self):
        from controller import desk
        actor = desk.Desk("host", self.store)
        with self.store.db(True) as db:
            number = shifts.begin(db, "host", "codex", "owner", "owner")
            db.execute("UPDATE shifts SET state='on',thread='synthetic' WHERE id=?", (number,))
        actor.applied, actor.used = 828400, 54000
        actor.report()
        stats = seat.gauge(actor.log)["contextStats"]
        self.assertEqual((stats["reportedWindow"], stats["lastTotal"], stats["lastInput"]), (828400, 54000, 54000))
        self.assertTrue(stats["lastInputIsTotal"])
        self.assertFalse({"expectedWindow", "targetWindow", "compactTarget"} & stats.keys())
        # A second measurement can have the very same total but a different input count.
        for amount in (50000, 0, None):
            actor.last_input = amount
            actor.report()
            stats = seat.gauge(actor.log)["contextStats"]
            self.assertEqual(stats["lastTotal"], 54000)
            self.assertEqual(stats["lastInput"], 54000 if amount is None else amount)
            self.assertEqual(stats["lastInputIsTotal"], amount is None)
        for invalid in ("100", -1, True):
            with self.assertRaises(Problem):
                contexts.observe(self.store, "host", 54000, 828400, last_input=invalid)

    def test_controller_card_omits_missing_session_length_and_compactions(self):
        rules_js = (STATIC/"rules.js").read_text()
        self.assertNotIn("Compaction records are not available right now", rules_js)
        self.assertIn("ageEl.hidden=valid && !created;", rules_js)
        node = shutil.which("node")
        if not node:
            self.skipTest("needs node")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            shutil.copy(STATIC/"rules.js", base/"rules.js")
            (base/"package.json").write_text('{"type":"module"}')
            shutil.copy(STATIC/"lang.js", base/"lang.js")
            page_words(base)
            (base/"ui.js").write_text(search_helper()+
                'export const age=t=>"A"+t,api=()=>null,esc=s=>String(s),opt=()=>"",when=t=>t==null?"time unknown":"W"+t,notice=()=>{},fold=()=>{};\n')
            (base/"drafts.js").write_text('export const formDraft=()=>({found:false,sent(){}});\n')
            (base/"targets.js").write_text('export const providers=[],targets=[{id:"host",kind:"controller",name:"Agent Hub controller"},{id:"guest",ai:"guest"}];\n')
            (base/"shown.js").write_text('export const alsoCalled=()=>"",other=()=>"",toRead=s=>s;\n')
            (base/"check.js").write_text(
                'Date.now=()=>1700172800000;\n'
                'Object.defineProperty(globalThis,"performance",{value:{now:()=>0}});\n'
                'const {syncClock}=await import("./clock.js");\n'
                'syncClock({headers:new Headers({Date:new Date(1700000000000).toUTCString()})},Date.now());\n'
                'globalThis.setInterval=()=>{};\n'
                'globalThis.Event??=class{};\n'
                'const parts={b:{},small:{hidden:false},".window-size":{},".window-state":{},".context-stats":{}};\n'
                'const card={dataset:{context:"host"},classList:{contains:c=>c==="rule-session"},title:"",querySelector:s=>parts[s]};\n'
                'globalThis.document={documentElement:{lang:"en"},hidden:false,addEventListener(){},dispatchEvent(){},querySelectorAll:()=>[card]};\n'
                'const {observeSession,linkFor,newSession,sessionNote}=await import("./rules.js");\n'
                'const {default:assert}=await import("node:assert/strict");\n'
                'observeSession("guest",{state:"idle",link:"idle",linkAt:1700000000,newSince:1699999900000});\n'
                'assert.equal(linkFor("guest").link,"idle");assert.ok(newSession("guest"));\n'
                'const stats={reportedWindow:500000,expectedWindow:500000,targetWindow:500000,compactTarget:500000,lastInput:180000,reportedAt:1700000000};\n'
                'observeSession("host",{state:"idle",createdAt:null,contextStats:stats});\n'
                'assert.equal(card.dataset.windowState,"live");\n'
                'const missing={hidden:parts.small.hidden,age:parts.small.textContent,stats:parts[".context-stats"].textContent,title:card.title};\n'
                'observeSession("host",{state:"idle",createdAt:1699996400,contextStats:{...stats,observed:2,at:1699999000,before:480000,after:60000}});\n'
                'const full={hidden:parts.small.hidden,age:parts.small.textContent,stats:parts[".context-stats"].textContent,title:card.title};\n'
                'observeSession("host",{state:"idle",createdAt:1699996400,contextStats:{...stats,observed:0}});\n'
                'const zero={stats:parts[".context-stats"].textContent};\n'
                'observeSession("host",{state:"idle",createdAt:1699996400,contextStats:{...stats,observed:1,at:1699999000,before:null,after:null}});\n'
                'const bare={stats:parts[".context-stats"].textContent};\n'
                'assert.ok(full.stats.includes("Compaction planned at 500,000"));\n'
                'const total={reportedWindow:500000,lastTotal:54000,lastInput:54000,lastInputIsTotal:true,reportedAt:1700000000};\n'
                'observeSession("host",{state:"idle",contextStats:total});\n'
                'assert.ok(parts[".context-stats"].textContent.includes("Last total usage 54,000 (10.8%)"));\n'
                'assert.ok(sessionNote("host").includes("Last total usage 54,000"));\n'
                'assert.doesNotMatch(parts[".context-stats"].textContent,/Last read|Planned setting|Compaction planned/);\n'
                'observeSession("host",{state:"idle",contextStats:{...total,lastInput:50000,lastInputIsTotal:false}});\n'
                'assert.ok(parts[".context-stats"].textContent.includes("Last read 50,000 (10.0%)"));\n'
                'assert.ok(sessionNote("host").includes("Last read 50,000"));\n'
                'observeSession("host",{state:"idle",contextStats:{...total,lastInput:0,lastInputIsTotal:false,compactTarget:320000}});\n'
                'assert.ok(parts[".context-stats"].textContent.includes("Last read 0 (0.0%)"));\n'
                'assert.ok(parts[".context-stats"].textContent.includes("Compaction planned at 320,000"));\n'
                'console.log(JSON.stringify({missing,full,zero,bare}));\n')
            run = subprocess.run([node, "check.js"], cwd=base, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            out = json.loads(run.stdout)
            self.assertEqual((out["missing"]["hidden"], out["missing"]["age"]), (True, ""))
            self.assertNotIn("Compaction records", out["missing"]["stats"])
            self.assertNotIn("created", out["missing"]["title"])
            self.assertEqual(out["missing"]["title"], "last checked W1700000000")
            self.assertEqual((out["full"]["hidden"], out["full"]["age"]), (False, "Session length: 1 h 0 min"))
            self.assertIn("2 compactions seen · latest W1699999000", out["full"]["stats"])
            self.assertIn("Read before and after the last compaction: 480,000 → 60,000", out["full"]["stats"])
            self.assertEqual(out["full"]["title"], "created W1699996400 · last checked W1700000000")
            self.assertIn("No compaction seen yet", out["zero"]["stats"])
            self.assertIn("1 compaction seen · latest W1699999000", out["bare"]["stats"])
            self.assertNotIn("Read before and after", out["bare"]["stats"])

    def test_context_note_and_effort_labels_use_plain_words(self):
        static=Path(rules.__file__).parent/"static"
        source=(static/"rules.js").read_text()
        chinese=(static/"chinese.js").read_text()
        note="The context size is how much can be read at once. The percentage uses the last input count, or total usage if that is all the AI reported. The remaining space is unknown."
        self.assertNotIn("astra",source.lower())
        self.assertNotIn("astra",chinese.lower())
        self.assertIn(note,source)
        self.assertIn(json.dumps(note)+":",chinese)
        for code,label in (("low","Low"),("medium","Medium"),("high","High"),("xhigh","Very high"),("max","Max")):
            self.assertIn(f"{code}:tr`{label}`",source)
            self.assertIn(json.dumps(label)+":",chinese)
        self.assertIn("efforts[effort]||say(effort)",source)
        self.assertIn("efforts[profile.effort]||profile.effort",source)
        self.assertIn('key==="effort"?efforts[value]||say(value):say(value)',source)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_rules_page_renders_plain_effort_labels_in_both_languages(self):
        static=Path(rules.__file__).parent/"static"
        page,answers={},{}
        target=page
        for line in (static/"chinese.js").read_text().splitlines():
            if line.startswith("},{"):target=answers
            elif m:=re.match(r'^("(?:[^"\\]|\\.)*"):("(?:[^"\\]|\\.)*"),?$',line):
                target[json.loads(m[1])]=json.loads(m[2])
        item={"id":1,"version":1,"category":"Assignment","status":"On trial","title":"Release check","body":"Check",
              "source":"Owner","updated":1700000000,
              "profile":{"scope":"All projects","mode":"Final acceptance","provider":rules.PROFILE["provider"][0],
                         "model":"","effort":"xhigh","context":"Material for an independent review","stop":"done"}}
        script="""
        const mk=tag=>{
          const el={tag,className:"",innerHTML:"",textContent:"",value:"",hidden:false,disabled:false,
            checked:false,required:false,selectedIndex:0,dataset:{},children:[],options:[],
            append(...xs){
              for(const x of xs){if(x&&typeof x==="object")x.parentElement=el;el.children.push(x);}
              if(!el.firstChild&&xs.length)el.firstChild={textContent:""};
            },
            replaceChildren(){el.children=[];},
            add(o){el.options.push(o);},
            showModal(){},close(){},remove(){},
            get childElementCount(){return el.children.length;},
            querySelector(s){return el._q?.[s]||mk("div");},
            querySelectorAll(){return [mk("button"),mk("button")];}
          };
          return el;
        };
        const toolbar=mk("div"),list=mk("div"),fieldset=mk("fieldset"),slot=mk("div"),form=mk("form");
        slot._q={"input":mk("input"),"fieldset":fieldset};
        form.elements={title:mk("input"),category:mk("input"),body:mk("textarea"),source:mk("input"),status:mk("select")};
        form._q={".rule-profile":slot,"[role=status]":mk("small"),"button":mk("button")};
        globalThis.NodeFilter={SHOW_TEXT:4};
        globalThis.Option=class{constructor(text,value){this.text=text;this.value=value;}};
        globalThis.setInterval=()=>0;
        globalThis.requestAnimationFrame=()=>0;
        globalThis.document={
          documentElement:{lang:__LANG__,classList:{remove(){}},dataset:{}},
          body:{querySelectorAll:()=>[],append(){}},
          createTreeWalker:()=>({nextNode:()=>null}),
          addEventListener(){},
          querySelectorAll:()=>[],
          createElement(tag){
            const el=mk(tag);
            if(tag==="dialog")el._q={form};
            else if(tag==="div")el._q={".toolbar":toolbar,".rule-list":list,'input[type=search]':mk("input"),".primary":mk("button")};
            return el;
          }
        };
        const {missing}=await import("./lang.js");
        const {rulesPage}=await import("./rules.js");
        const root=rulesPage(__DATA__,()=>{});
        for(const box of [root.children.at(-1),list.children[0]]){box.open=true;box.ontoggle();}
        toolbar.children[3].onclick();
        const effort=fieldset.children.map(l=>l.children[1]).find(s=>s?.dataset?.field==="effort");
        console.log(JSON.stringify({
          page:root.innerHTML,
          starters:toolbar.children.map(b=>b.textContent),
          card:list.children[0].children.map(part=>part.innerHTML).join(""),
          options:effort.options.map(o=>[o.text,o.value]),
          selected:effort.value,
          missing:[...missing]
        }));
        """
        data={"items":[item],"profiles":rules.PROFILE,"studios":[]}
        cases=(
            ("en",["Bulk checks · script","Regular work · Medium","Hard debugging · High","Final check of a major version · Very high"],
             "Very high",[("Default","Default"),("Thinking off","Thinking off"),("Low","low"),("Medium","medium"),("High","high"),("Very high","xhigh"),("Max","max")]),
            ("zh-CN",[page["Bulk checks"]+" · "+page["script"],page["Regular work"]+" · "+"Medium",page["Hard debugging"]+" · "+"High",page["Final check of a major version"]+" · "+"Very high"],
             "Very high",[(answers["Default"],"Default"),(answers["Thinking off"],"Thinking off"),("Low","low"),("Medium","medium"),("High","high"),("Very high","xhigh"),("Max","max")]),
        )
        for lang,expected_starters,expected_pill,expected_options in cases:
            with self.subTest(lang), tempfile.TemporaryDirectory() as folder:
                for name in ("lang.js","ui.js","rules.js"):
                    shutil.copy(static/name,folder)
                (Path(folder)/"package.json").write_text('{"type":"module"}')
                page_words(Path(folder))
                (Path(folder)/"targets.js").write_text("export const providers=[];export const targets=[];")
                (Path(folder)/"drafts.js").write_text("export const formDraft=()=>({found:false,sent(){}});")
                (Path(folder)/"shown.js").write_text('export const alsoCalled=()=>"";export const other=()=>"";export const toRead=t=>t;')
                (Path(folder)/"try.js").write_text(script.replace("__LANG__",json.dumps(lang)).replace("__DATA__",json.dumps(data)))
                run=subprocess.run([shutil.which("node"),"try.js"],cwd=folder,capture_output=True,text=True,timeout=30)
                self.assertEqual(run.returncode,0,run.stderr)
                out=json.loads(run.stdout)
                self.assertNotIn("astra",out["page"].lower())
                self.assertEqual(out["starters"],expected_starters)
                self.assertIn(f'<span class="pill">{expected_pill}</span>',out["card"])
                self.assertNotIn('<span class="pill">xhigh</span>',out["card"])
                self.assertEqual([tuple(o) for o in out["options"]],expected_options)
                self.assertEqual(out["selected"],"xhigh")
                self.assertTrue({"low","medium","high","xhigh","max"}.isdisjoint(out["missing"]),out["missing"])

    def test_to_be_confirmed_status_can_be_saved(self):
        item=self.call("POST",body={**self.data,"status":"To be confirmed"})
        self.assertEqual(item["version"],1)
        path="/"+str(item["id"])
        self.call("PATCH",path,{**self.data,"version":1,"status":"On trial","note":"Tried"})
        self.call("PATCH",path,{**self.data,"version":2,"status":"To be confirmed","note":"Re-check"})
        history=self.call("GET",path)["history"]
        self.assertEqual([h["status"] for h in history],["To be confirmed","On trial","To be confirmed"])
