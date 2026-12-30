"""Run small page cases without the newer browser APIs."""
from pathlib import Path
import shutil
import subprocess
import unittest

STATIC = Path(__file__).resolve().parents[1]/"hub/static"


@unittest.skipUnless(shutil.which("node"), "needs node")
class WebView(unittest.TestCase):
    def run_js(self, code):
        result = subprocess.run(["node", "--input-type=module", "-e",
                                 'import assert from "node:assert/strict";\n'+code],
                                cwd=STATIC, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_old_boot(self):
        self.run_js("""
          import {readFileSync} from "node:fs";
          import {runInNewContext} from "node:vm";
          for(const language of ["en","zh"]){
            const notes=[],page={lang:readFileSync("ultra.html","utf8").match(/<html lang="([^"]+)"/)[1],dataset:{hub:"sample"},classList:{add(){},remove(){},contains(){return false}}};
            const document={documentElement:page,createElement:()=>({setAttribute(){}}),
              body:{append:n=>notes.push(n)},addEventListener:(event,fn)=>fn()};
            runInNewContext("delete Object.hasOwn;"+readFileSync("boot.js","utf8"),{
              document,window:{},localStorage:{getItem:()=>language},setTimeout:()=>assert.fail("reload loop")});
            assert.equal(notes.length,1);
            assert.match(notes[0].textContent,language==="en"?/Page not loaded.*secure link/:/\\u672a\\u52a0\\u8f7d\\u9875\\u9762/);
          }
        """)

    def test_paths_without_lookbehind(self):
        source = (STATIC/"shown.js").read_text()
        self.assertNotIn("(?<", source)
        self.run_js(source[source.index("const KEEP="):source.index("// Keep leading")] + """
          assert.equal(foreign("See /srv/two/words"),true);
          assert.equal(foreign("/srv/two/words"),false);
          assert.equal(foreign("and/or"),true);
          assert.equal(foreign("see /srv/one"),false);
        """)

    def test_styles_without_constructors(self):
        source = (STATIC/"faces.js").read_text()
        self.assertNotIn("new CSSStyleSheet()", (STATIC/"ultra.js").read_text())
        self.run_js("""
          function group(){
            return {cssRules:[],insertRule(text,i){this.cssRules.splice(i,0,text.startsWith("@media")?group():text);return i;},
              deleteRule(i){this.cssRules.splice(i,1);}};
          }
          const document={styleSheets:[group()]};
        """ + source[source.index("export function styleSheet"):source.index("const sheet=")] + """
          const faces=styleSheet(),spaces=styleSheet();
          faces.replaceSync("a{}\\nb{}\\n");spaces.replaceSync("c{}");faces.replaceSync("d{}");
          assert.deepEqual(document.styleSheets[0].cssRules.map(g=>g.cssRules),[["d{}"],["c{}"]]);
        """)

    def test_array_methods(self):
        ultra = (STATIC/"ultra.js").read_text()
        switch = (STATIC/"switcher.js").read_text()
        self.run_js("""
          delete Array.prototype.toSorted;
          delete Array.prototype.with;
          const providers=[{id:"b"},{id:"claude"}];
        """ + ultra[ultra.index("const accounts="):ultra.index(",makers=", ultra.index("const accounts="))] + ";\n"
                    + switch[switch.index("export function seats"):switch.index("// about")] + """
          assert.deepEqual(Object.keys(accounts),["claude","b"]);
          assert.equal(providers[0].id,"b");
          assert.deepEqual(seats(Object.freeze(["b"]),["a","b"],"b","a",1),["a"]);
        """)

    def test_workspace_menu(self):
        code = (STATIC/"switcher.js").read_text()
        self.run_js('const tr=s=>s[0],esc=String;\n' + code[code.index("const MANY="):] + """
          const node=()=>({children:[],style:{setProperty(){}},classList:{add(){}},
            removeAttribute(k){delete this[k];},setAttribute(k,v){this[k]=v;},getAttribute(k){return this[k];},
            addEventListener(k,f){this[k]=f;},contains(){return false;},focus(){this.focused=true;}});
          const panel=node(),button=node(),list=node(),nav=node();
          button.getBoundingClientRect=()=>({bottom:50,left:8});
          nav.querySelector=s=>s==="#switch"?button:node();
          panel.querySelector=s=>s==="input"?null:s==="#spaceList"?list:node();
          const document={...node(),documentElement:{dataset:{}},body:{append(){}},createElement:()=>panel};
          const matchMedia=node,addEventListener=()=>{};
          startSwitcher({nav,spaces:[]});
          assert.equal(panel.hidden,true);
          button.click();
          assert.equal(button["aria-expanded"],"true");
          assert.ok(!panel.hidden && list.focused);
          panel.keydown({key:"Escape",stopPropagation(){},preventDefault(){}});
          assert.ok(panel.hidden && button.focused);
          button.keydown({key:"ArrowDown",preventDefault(){}});
          assert.ok(!panel.hidden);
          document.pointerdown({target:node()});
          assert.ok(panel.hidden);
        """)

    def test_usage_without_popover(self):
        source = (STATIC/"usage.js").read_text()
        self.run_js(source[source.index("function hints("):source.index("// ---- exact")] + """
          const tip={matches(){throw Error("unknown selector");}};
          const hide=hints({querySelector:()=>tip},{channels:[]});
          hide();
          assert.ok(tip.hidden);
        """)

    def test_time_limits(self):
        source = (STATIC/"ui.js").read_text()
        self.run_js(source[source.index("export const patience="):source.index("export const reach=")] + """
          delete AbortSignal.timeout;
          let expire;
          const setTimeout=(fn,ms)=>{assert.equal(ms,12000);expire=fn;};
          const signal=patience(12000);
          assert.ok(!signal.aborted);
          expire();
          assert.equal(signal.reason.name,"TimeoutError");
        """)
        self.assertNotIn("AbortSignal.timeout(", (STATIC/"ultra.js").read_text())

    def test_search_timeout_without_signal_any(self):
        source = (STATIC/"ui.js").read_text()
        self.run_js(source[source.index("export const patience="):source.index("export const reach=")]
                    + source[source.index("export async function api("):source.index("export const statuses=")] + """
          delete AbortSignal.any;
          const tr=s=>s[0],fetch=(_,options)=>options.signal,answer=signal=>signal;
          for(const cancel of [false,true]){
            const query=new AbortController(),deadline=new AbortController();
            AbortSignal.timeout=ms=>{assert.equal(ms,30000);return deadline.signal;};
            const signal=await api("ultra/search","POST",{query:"tide"},{},query.signal);
            assert.ok(!signal.aborted);
            (cancel?query:deadline).abort();
            assert.ok(signal.aborted,cancel?"Search ignored cancellation":"Search ignored the timeout");
          }
        """)

    def test_send_shortcut(self):
        code = (STATIC/"ultra.js").read_text()
        self.run_js(next(line for line in code.splitlines() if line.startswith("const sendKeys=")) + """
          let presses=0;
          const form={querySelector:s=>s==="#send"?{click(){presses++;}}:null};
          sendKeys({form,addEventListener:(k,f)=>f({key:"Enter",metaKey:true,preventDefault(){}})});
          assert.equal(presses,1);
        """)

    def test_controls_without_new_css(self):
        css = (STATIC/"ultra.css").read_text()
        old = "\n".join(line for line in css.splitlines() if ":has(" not in line)
        with self.subTest("height"):
            self.assertIn("height:var(--full,100vh)", old)
        with self.subTest("popups"):
            self.assertIn("--plain-box:rgb(", old)
        with self.subTest("close"):
            self.assertRegex(old, r"#miniPanel *\{display:flex;flex-direction:column")
        with self.subTest("retry"):
            self.assertIn("#floating .chat-head:not([hidden])", (STATIC/"floating.css").read_text())
