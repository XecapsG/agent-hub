"""Accessibility, focus management, live regions, and pressed states on the ultra page."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC
from page_words import page_words, search_helper


def slice_between(source, start, end):
    begin = source.index(start)
    stop = source.index(end, begin)
    return source[begin:stop]


def top_level_rules(css):
    """Return top-level (unlayered, outside @media/@supports) CSS rules as (selector, body) pairs."""
    text = re.sub(r"/\*[\s\S]*?\*/", "", css)
    rules, pos, length = [], 0, len(text)
    while pos < length:
        while pos < length and text[pos].isspace():
            pos += 1
        if pos >= length:
            break
        if text[pos] == "@":
            semi = text.find(";", pos)
            brace = text.find("{", pos)
            if semi != -1 and (brace == -1 or semi < brace):
                pos = semi + 1
                continue
            if brace == -1:
                break
            depth, pos = 1, brace + 1
            while pos < length and depth:
                depth += (text[pos] == "{") - (text[pos] == "}")
                pos += 1
            continue
        brace = text.find("{", pos)
        if brace == -1:
            break
        selector = " ".join(text[pos:brace].split())
        depth, pos, body_start = 1, brace + 1, brace + 1
        while pos < length and depth:
            depth += (text[pos] == "{") - (text[pos] == "}")
            pos += 1
        rules.append((selector, text[body_start:pos - 1]))
    return rules


# Minimal deterministic DOM for running extracted frontend functions in Node without a browser.
FAKE_DOM = r'''
const VOID = new Set(["area","base","br","col","embed","hr","img","input","link","meta","param","path","source","track","wbr"]);
const camel = k => k.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const decode = s => s.replace(/&amp;|&lt;|&gt;|&quot;|&#39;/g, m => ({"&amp;":"&","&lt;":"<","&gt;":">","&quot;":'"',"&#39;":"'"}[m]));

function matchCompound(el, part) {
  const tokens = part.match(/#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[^\]]+\]|[a-zA-Z][a-zA-Z0-9-]*/g);
  if (!tokens || tokens.join("") !== part) throw new Error("Unsupported selector: " + part);
  for (const t of tokens) {
    if (t[0] === "#") { if (el.id !== t.slice(1)) return false; }
    else if (t[0] === ".") { if (!el.classList.contains(t.slice(1))) return false; }
    else if (t[0] === "[") {
      const m = /^\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]$/.exec(t);
      if (!m) throw new Error("Unsupported attribute selector: " + t);
      const name = m[1], want = m[2] ?? m[3] ?? m[4];
      if (!el.attrs.has(name)) return false;
      if (want !== undefined && el.attrs.get(name) !== want) return false;
    } else if (el.tag !== t.toLowerCase()) return false;
  }
  return true;
}

function matchSelector(el, sel) {
  return sel.split(",").some(branch => {
    const parts = branch.trim().split(/\s+/);
    if (!matchCompound(el, parts[parts.length - 1])) return false;
    let cur = el.parentElement;
    for (let i = parts.length - 2; i >= 0; i--) {
      while (cur && !matchCompound(cur, parts[i])) cur = cur.parentElement;
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  });
}

function parseHTML(html, doc) {
  const root = new El("#frag", doc), stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)((?:\s+[^<>]*?)?)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(html))) {
    const parent = stack[stack.length - 1];
    if (m[1]) {
      const tag = m[1].toLowerCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tag === tag) { stack.length = i; break; }
      }
    } else if (m[2]) {
      const tag = m[2].toLowerCase(), el = doc.createElement(tag);
      const ar = /([a-zA-Z0-9:_-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
      let a;
      while ((a = ar.exec(m[3] || ""))) el.setAttribute(a[1], decode(a[2] ?? a[3] ?? a[4] ?? ""));
      parent.append(el);
      if (!m[4] && !VOID.has(tag)) stack.push(el);
    } else if (m[5]) {
      parent._text.push(decode(m[5]));
    }
  }
  return [...root.children];
}

class El {
  constructor(tag, doc) {
    this.tag = tag.toLowerCase();
    this.doc = doc;
    this.attrs = new Map();
    this.dataset = {};
    this._classes = new Set();
    this.children = [];
    this._text = [];
    this.parentElement = null;
    this._inert = false;
    this._value = undefined;
    this.selected = false;
    this.title = "";
    this.scrollTop = 0;
    this.style = {props: {}, setProperty(k, v) { this.props[k] = String(v); }};
    this.classList = {
      add: (...cs) => cs.forEach(c => this._classes.add(c)),
      remove: (...cs) => cs.forEach(c => this._classes.delete(c)),
      contains: c => this._classes.has(c),
      toggle: (c, force) => {
        const on = force === undefined ? !this._classes.has(c) : !!force;
        if (on) this._classes.add(c); else this._classes.delete(c);
        return on;
      }
    };
  }
  get id() { return this.attrs.get("id") || ""; }
  set id(v) { this.attrs.set("id", String(v)); }
  get hidden() { return this.attrs.has("hidden"); }
  set hidden(v) {
    if (v) {
      this.attrs.set("hidden", "");
      if (this.doc && this.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
    } else this.attrs.delete("hidden");
  }
  get disabled() { return this.attrs.has("disabled"); }
  set disabled(v) {
    if (v) {
      this.attrs.set("disabled", "");
      if (this.doc && this.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
    } else this.attrs.delete("disabled");
  }
  get inert() { return this._inert; }
  set inert(v) {
    this._inert = !!v;
    if (this._inert && this.doc && this.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
  }
  get open() { return this.attrs.has("open"); }
  set open(v) { if (v) this.attrs.set("open", ""); else this.attrs.delete("open"); }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tag === "select") {
      const sel = this.children.find(c => c.selected) || this.children[0];
      return sel ? (sel.attrs.get("value") ?? "") : "";
    }
    return "";
  }
  set value(v) { this._value = String(v); }
  get isConnected() {
    let cur = this;
    while (cur) { if (cur === this.doc.root) return true; cur = cur.parentElement; }
    return false;
  }
  get textContent() { return this._text.join("") + this.children.map(c => c.textContent).join(""); }
  set textContent(v) {
    if (this.doc && this.contains(this.doc.activeElement) && this.doc.activeElement !== this) this.doc.activeElement = this.doc.body;
    for (const c of this.children) c.parentElement = null;
    this.children = [];
    this._text = [String(v ?? "")];
  }
  set innerHTML(html) {
    if (this.doc && this.contains(this.doc.activeElement) && this.doc.activeElement !== this) this.doc.activeElement = this.doc.body;
    for (const c of this.children) c.parentElement = null;
    this.children = [];
    this._text = [];
    this.append(...parseHTML(String(html), this.doc));
  }
  getAttribute(name) { const k = name.toLowerCase(); return this.attrs.has(k) ? this.attrs.get(k) : null; }
  setAttribute(name, value) {
    const k = name.toLowerCase(), v = String(value);
    this.attrs.set(k, v);
    if (k === "class") this._classes = new Set(v.trim().split(/\s+/).filter(Boolean));
    else if (k === "title") this.title = v;
    else if (k === "selected") this.selected = true;
    else if (k.startsWith("data-")) this.dataset[camel(k.slice(5))] = v;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (!n) continue;
      if (n.parentElement) n.parentElement.children = n.parentElement.children.filter(c => c !== n);
      n.parentElement = this;
      this.children.push(n);
    }
  }
  prepend(...nodes) {
    const items = nodes.filter(Boolean);
    for (const n of items) {
      if (n.parentElement) n.parentElement.children = n.parentElement.children.filter(c => c !== n);
      n.parentElement = this;
    }
    this.children.unshift(...items);
  }
  replaceChildren(...nodes) {
    if (this.doc && this.contains(this.doc.activeElement) && this.doc.activeElement !== this) this.doc.activeElement = this.doc.body;
    for (const c of this.children) c.parentElement = null;
    this.children = [];
    this._text = [];
    this.append(...nodes);
  }
  replaceWith(next) {
    if (!this.parentElement) return;
    const list = this.parentElement.children, at = list.indexOf(this);
    if (at < 0) return;
    if (this.doc && this.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
    if (next.parentElement) next.parentElement.children = next.parentElement.children.filter(c => c !== next);
    next.parentElement = this.parentElement;
    this.parentElement = null;
    list.splice(at, 1, next);
  }
  contains(other) {
    let cur = other;
    while (cur) { if (cur === this) return true; cur = cur.parentElement; }
    return false;
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (cur.tag !== "#root" && cur.tag !== "#frag" && matchSelector(cur, sel)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = node => {
      for (const c of node.children) {
        if (matchSelector(c, sel)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  focus() {
    if (!this.isConnected || this.disabled) return;
    for (let cur = this; cur; cur = cur.parentElement) {
      if (cur._inert || cur.hidden) return;
    }
    this.doc.activeElement = this;
  }
  select() {}
  showModal() {
    this.open = true;
    const first = this.querySelector("button,input,select,textarea");
    if (first && !first.disabled) first.focus();
  }
  close() {
    this.open = false;
    if (this.doc && this.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
    this.onclose?.();
  }
}

function makeDoc(html) {
  const doc = {
    listeners: {},
    createElement(tag) { return new El(tag, doc); },
    addEventListener(type, fn) { (doc.listeners[type] ||= []).push(fn); },
    querySelector(sel) { return doc.root.querySelector(sel); },
    querySelectorAll(sel) { return doc.root.querySelectorAll(sel); },
  };
  doc.root = new El("#root", doc);
  doc.body = doc.createElement("body");
  doc.root.append(doc.body);
  doc.activeElement = doc.body;
  doc.body.innerHTML = html;
  return doc;
}
'''


def run_node(script, cwd=None):
    if cwd is None:
        with tempfile.TemporaryDirectory() as folder:
            return run_node(script, folder)
    root = Path(cwd)
    (root/"package.json").write_text('{"type":"module"}')
    (root/"lang.js").write_text("export const tr=(s,...v)=>String.raw({raw:s},...v);\n")
    page_words(root)
    script = ('globalThis.document={documentElement:{lang:"en"}};\n'
              'const {tr}=await import("./lang.js");\n') + script
    run = subprocess.run([shutil.which("node"), "--input-type=module", "-"], input=script,
                         cwd=cwd, capture_output=True, text=True, timeout=30)
    if run.returncode != 0:
        raise AssertionError(f"node exited {run.returncode}:\n{run.stderr}\n{run.stdout}")
    return json.loads(run.stdout)


class UltraAccessibilityTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_viewer_conflict_modal_has_close_button_and_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy(STATIC/"ultra-viewer.js", root/"ultra-viewer.js")
            (root/"ui.js").write_text("export const esc=v=>String(v??'');export const opt=()=>'';\n")
            (root/"floating.js").write_text("export const sayThis=()=>'';\n")
            (root/"shown.js").write_text("export const toRead=t=>t;\n")
            script = FAKE_DOM + """
            globalThis.document = makeDoc('<dialog id="viewer" aria-label="Delivery viewer"></dialog>');
            const {viewer} = await import("./ultra-viewer.js");
            const dialog = document.querySelector("#viewer");
            viewer({id:"T1", title:"Task", space:"proj", history:[{pin:"bad", conflict:true}]}, "bad", async () => {}, null);
            const openAfter = dialog.open;
            const dismiss = dialog.querySelector("#dismiss");
            const focusedDismiss = !!dismiss && document.activeElement === dismiss;
            const hasOnClose = typeof dialog.onclose === "function";
            const message = dialog.textContent;
            if (dismiss && typeof dismiss.onclick === "function") dismiss.onclick();
            console.log(JSON.stringify({
              openAfter,
              hasDismiss: !!dismiss,
              dismissTag: dismiss?.tag || null,
              focusedDismiss,
              hasOnClose,
              message,
              closedAfterClick: !dialog.open,
              clearedAfterClose: dialog.children.length === 0 && dialog.textContent === ""
            }));
            """
            out = run_node(script, cwd=folder)
        self.assertTrue(out["openAfter"])
        self.assertTrue(out["hasDismiss"])
        self.assertEqual(out["dismissTag"], "button")
        self.assertTrue(out["focusedDismiss"])
        self.assertTrue(out["hasOnClose"])
        self.assertIn("The versions do not match, so there is no preview.", out["message"])
        self.assertTrue(out["closedAfterClick"])
        self.assertTrue(out["clearedAfterClose"])

    def test_status_live_regions_stay_in_accessibility_tree_when_empty(self):
        html = (STATIC/"ultra.html").read_text()
        ultra_css = (STATIC/"ultra.css").read_text()
        floating_css = (STATIC/"floating.css").read_text()
        app_css = (STATIC/"app.css").read_text()
        chat_js = (STATIC/"chat.js").read_text()

        # #toast itself must not carry role="status" while hidden; a persistent visually hidden node announces it.
        toast_tag = re.search(r'<div id="toast"[^>]*>', html)
        self.assertIsNotNone(toast_tag)
        self.assertNotIn('role="status"', toast_tag[0])
        live_tag = re.search(r'<div id="toastLive"[^>]*>', html)
        self.assertIsNotNone(live_tag)
        self.assertIn('role="status"', live_tag[0])
        self.assertNotIn("hidden", live_tag[0])
        self.assertRegex(ultra_css, r"\.use-spoken \{[^}]*clip-path:inset\(50%\)")

        # Chat status live regions must not start with [hidden].
        away_tag = re.search(r'<p class="chat-away"[^>]*>', chat_js)
        self.assertIsNotNone(away_tag)
        self.assertIn('role="status"', away_tag[0])
        self.assertNotIn("hidden", away_tag[0])
        wait_tag = re.search(r'<small class="chat-wait"[^>]*>', chat_js)
        self.assertIsNotNone(wait_tag)
        self.assertIn('role="status"', wait_tag[0])
        self.assertNotIn("hidden", wait_tag[0])

        # None of the status live regions or their wrappers may collapse via display:none.
        for css, pattern in (
            (ultra_css, r"#thread #notice:empty\s*\{([^}]*)\}"),
            (ultra_css, r"\.chat-away:empty\s*\{([^}]*)\}"),
            (ultra_css, r"#view \.chat-tip:not\(:has\(:not\(\[hidden\]\):not\(:empty\)\)\)\s*\{([^}]*)\}"),
            (ultra_css, r"\.c-under:not\(:has\(:not\(\[hidden\]\):not\(:empty\)\)\)\s*\{([^}]*)\}"),
            (floating_css, r"#floating \.chat-tip:not\(:has\(:not\(\[hidden\]\):not\(:empty\)\)\)\s*\{([^}]*)\}"),
            (app_css, r"\.decision-item \[role=status\]:empty\s*\{([^}]*)\}"),
        ):
            match = re.search(pattern, css)
            self.assertIsNotNone(match, pattern)
            self.assertNotIn("display:none", match[1].replace(" ", ""), pattern)
        self.assertNotRegex(floating_css, r"#floating \.chat-away\s*\{")
        self.assertRegex(floating_css, r"#floating \.chat-away:not\(:empty\)\s*\{")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_toast_and_chat_live_regions_update_persistent_nodes(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        chat_js = (STATIC/"chat.js").read_text()
        toast_src = slice_between(ultra_js, "const LONG_AWAY=300000;\n", "\n// A field takes only")
        presence_src = slice_between(chat_js, "function presence(){", '\ndocument.addEventListener("workstatus",presence);')
        forgo_src = slice_between(chat_js, "function forgo(){", "\n$(")
        hold_src = slice_between(chat_js, "function hold(tries,sent=false){", "\n  if(gone && !stale")
        script = FAKE_DOM + f"""
        const document = makeDoc(
          '<dialog id="sheet"><div id="problem" role="alert"></div></dialog>' +
          '<div id="toast" hidden><span></span><button id="undo" hidden>Undo</button></div>' +
          '<div id="toastLive" class="use-spoken" role="status"></div>' +
          '<div id="chat"><p class="chat-away" role="status"></p>' +
          '<div class="chat-tip"><small class="chat-info" role="status"></small><small class="chat-wait" role="status"></small><button class="chat-back" hidden></button></div></div>'
        );
        const $ = s => document.querySelector(s);
        const sheet = $("#sheet");
        const timers = new Map();
        let nextTimer = 0;
        const clearTimeout = id => {{ timers.delete(id); }};
        const setTimeout = (fn, ms) => {{ const id = ++nextTimer; timers.set(id, {{fn, ms}}); return id; }};
        const flushZero = () => {{
          for (const [id, t] of [...timers]) if (t.ms === 0) {{ timers.delete(id); t.fn(); }}
        }};
        const flushAll = () => {{
          for (const [id, t] of [...timers]) {{ timers.delete(id); t.fn(); }}
        }};
        {toast_src}
        // Timed Undo toast clears live region first, then announces text + Undo button label asynchronously.
        toast("Discarded.", () => {{}}, "Undo", 9000);
        const liveSync = $("#toastLive").textContent;
        flushZero();
        const liveShown = $("#toastLive").textContent;
        const liveHidden = $("#toastLive").hidden;
        // Repeated identical toast resets to empty before the next turn so screen readers re-announce it.
        toast("Discarded.", () => {{}}, "Undo", 9000);
        const repeatClearedSync = $("#toastLive").textContent;
        flushZero();
        const repeatShown = $("#toastLive").textContent;
        // Action button label is included unless already in the message text.
        toast("The controller is busy.", () => {{}}, "Put it into the chat", 30000);
        flushZero();
        const customActionShown = $("#toastLive").textContent;
        toast("1 sent. You can undo it for 9 seconds.", () => {{}}, "Undo", 9000);
        flushZero();
        const alreadyMentionedShown = $("#toastLive").textContent;
        // Clicking Undo before the 0ms live timer fires cancels it so stale text is not spoken after hide.
        toast("Removed.", () => {{}}, "Undo", 9000);
        $("#undo").onclick();
        flushZero();
        const afterEarlyUndo = $("#toastLive").textContent;
        // Normal dismiss clears the live region.
        toast("Path copied");
        flushZero();
        const plainShown = $("#toastLive").textContent;
        flushAll();
        const liveCleared = $("#toastLive").textContent;

        const ai = true, target = "a1", TRIES = 3, expectedTurn = "", offline = "offline", sending = false;
        let ticket = "t1", linkState = {{there: false, link: "offline"}}, later = null;
        const linkFor = () => linkState, away = () => ai && !linkFor(target).there;
        const knows = () => true, written = () => "draft", hint = () => {{}};
        {presence_src}
        {forgo_src}
        {hold_src}
        presence();
        const awayText = $(".chat-away").textContent;
        const awayHidden = $(".chat-away").hidden;
        linkState = {{there: true, link: "online"}};
        presence();
        const awayBack = $(".chat-away").textContent;
        hold(0, false);
        const waitText = $(".chat-wait").textContent;
        const waitHidden = $(".chat-wait").hidden;
        forgo();
        const waitCleared = $(".chat-wait").textContent;
        console.log(JSON.stringify({{
          liveSync, liveShown, liveHidden, repeatClearedSync, repeatShown, customActionShown,
          alreadyMentionedShown, afterEarlyUndo, plainShown, liveCleared,
          awayText, awayHidden, awayBack, waitText, waitHidden, waitCleared
        }}));
        """
        out = run_node(script)
        self.assertEqual(out["liveSync"], "")
        self.assertEqual(out["liveShown"], "Discarded. · Undo")
        self.assertFalse(out["liveHidden"])
        self.assertEqual(out["repeatClearedSync"], "")
        self.assertEqual(out["repeatShown"], "Discarded. · Undo")
        self.assertEqual(out["customActionShown"], "The controller is busy. · Put it into the chat")
        self.assertEqual(out["alreadyMentionedShown"], "1 sent. You can undo it for 9 seconds.")
        self.assertEqual(out["afterEarlyUndo"], "")
        self.assertEqual(out["plainShown"], "Path copied")
        self.assertEqual(out["liveCleared"], "")
        self.assertIn("offline", out["awayText"])
        self.assertFalse(out["awayHidden"])
        self.assertEqual(out["awayBack"], "")
        self.assertIn("No network", out["waitText"])
        self.assertFalse(out["waitHidden"])
        self.assertEqual(out["waitCleared"], "")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_rail_preserves_focus_across_toggles_polls_and_strip_shortcut(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        rail_src = slice_between(ultra_js, "let pushing=false;", "\nfunction settings(){")
        script = FAKE_DOM + f"""
        const document = makeDoc(
          '<main><div id="strip"></div><section id="rail">' +
          '<label class="find" hidden><input id="find"></label>' +
          '<div id="hosted"></div><div id="list"></div><div id="shelves"></div></section></main>'
        );
        const $ = s => document.querySelector(s), main = $("main"), fill = (el, html) => {{ el.innerHTML = html; }};
        const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
        const toRead = t => esc(t), face = () => "", icon = () => "", ago = () => "";
        const chatPath = s => "chat/" + s, taskPath = t => "task/" + t.space + "/" + t.id;
        const toolPath = (s, k) => s === "host" ? k : "tool/" + s + "/" + k;
        const jump = (path, text, cls = "soft") => `<button type="button" class="${{cls}}" data-go="${{esc(path)}}">${{text}}</button>`;
        const scopes = ["host", "p1", "p2"];
        const projects = {{host: "Host", p1: "One", p2: "Two"}};
        const pages = {{host: {{}}, p1: {{}}, p2: {{}}}};
        const tools = {{host: {{plan: "Plan"}}, p1: {{plan: "Plan"}}, p2: {{}}}};
        const store = {{
          host: {{prefs: {{pins: [], hidden: {{}}, tools: []}}, rows: [], at: 1}},
          p1: {{
            prefs: {{pins: [], hidden: {{T3: 1}}, tools: []}},
            rows: [
              {{id: "T1", space: "p1", title: "Active", state: "active", startedAt: 1, at: 1, owner: "Codex"}},
              {{id: "T2", space: "p1", title: "Done", state: "done", at: 1, owner: "Codex"}},
              {{id: "T3", space: "p1", title: "Old", state: "done", at: 1, owner: "Codex"}},
              {{id: "T4", space: "p1", title: "Queued", state: "queued", at: 1, owner: "Codex"}}
            ],
            pictures: {{id: "pic1", title: "One pic", at: 1, fresh: false, away: false}},
            at: 1
          }},
          p2: {{prefs: {{pins: [], hidden: {{}}, tools: []}}, rows: [], pictures: {{id: "pic2", title: "Two pic", at: 1, fresh: false, away: false}}, at: 1}}
        }};
        const onDesk = s => store[s]?.pictures && !store[s].pictures.away;
        const onShelf = () => true, pagesOf = () => [];
        const all = () => scopes.flatMap(s => store[s]?.rows || []);
        const offline = {{}}, temps = new Map(), agents = new Map(), unfolded = new Set();
        const agentsOf = () => [], agentFace = () => "", agentText = () => "", chatFace = () => "";
        const hubText = () => "Claude · Connected";
        const agentFor = () => "Claude", newSession = () => "", statusText = () => "Connected", liveMark = () => "";
        const crewLine = () => "", alsoCalled = () => "", label = t => t.state, seat = () => {{}}, when = () => "now";
        const titleOf = a => a.title, english = true, HUB = "hub", localStorage = {{setItem() {{}}}};
        let opened = 0;
        const settings = () => opened++, showHelpers = () => {{}}, helping = () => 0;
        const search = open => {{ $(".find").hidden = !open; if (!open && $("#find").value) {{ $("#find").value = ""; rail(); }} }};
        const switcher = {{show() {{}}, paint() {{}}}};
        let aideState = "working";
        const helpersBox = s => s === "p1" ? (
          `<div class="aides" data-aides="p1"><button type="button" class="aide" data-state="${{aideState}}" data-go="task/p1/T1">Active</button></div>` +
          `<div class="aides ended" data-aides="older/p1"><button type="button" class="aide" data-state="done" data-go="task/p1/T1">Ended same</button>` +
          `<button type="button" class="aide" data-state="done" data-go="tasks/p1">Multi 1</button>` +
          `<button type="button" class="aide" data-state="done" data-go="tasks/p1">Multi 2</button></div>`
        ) : "";
        const keep = shut => main.classList.toggle("noList", shut);
        let space = "p1", current = "chat/p1";
        {search_helper()}
        {rail_src}

        rail();
        // 1. Toggling Tasks fold in #list keeps focus on it.
        const tasksBtn = $("#list [data-fold='tasks']");
        tasksBtn.focus();
        tasksBtn.onclick();
        const afterTasks = document.activeElement.dataset.fold;
        const tasksExpanded = document.activeElement.getAttribute("aria-expanded");

        // 2. Toggling Other tasks fold keeps focus on it.
        const moreBtn = $("#list [data-fold='more']");
        moreBtn.focus();
        moreBtn.onclick();
        const afterMore = document.activeElement.dataset.fold;

        // 3. Toggling Recently finished in #shelves keeps focus on #finished.
        const finBtn = $("#finished");
        finBtn.focus();
        finBtn.onclick();
        const afterFinished = document.activeElement.id;
        const finishedExpanded = document.activeElement.getAttribute("aria-expanded");

        // 4. Background poll keeps focus on #organize, active helper across state change, ended helper with same data-go, and duplicate multi-task helper.
        $("#organize").focus();
        $("#organize").onclick();
        if(opened!==1)throw Error("settings");
        rail();
        const afterOrganize = document.activeElement.id;
        $("#hosted [data-aides='p1'] .aide").focus();
        aideState = "quiet";
        rail();
        const afterAidePoll = [document.activeElement.closest("[data-aides]")?.dataset.aides, document.activeElement.dataset.go];
        $("#hosted [data-aides='older/p1'] [data-go='task/p1/T1']").focus();
        rail();
        const afterEndedAide = [document.activeElement.closest("[data-aides]")?.dataset.aides, document.activeElement.textContent];
        $("#hosted [data-aides='older/p1']").querySelectorAll("[data-go='tasks/p1']")[1].focus();
        rail();
        const afterSecondMulti = document.activeElement.textContent;

        // 5. Collapsed #strip keeps focus on poll, and activating Tasks clears stale search and moves focus to #list [data-fold="tasks"].
        unfolded.delete("tasks");
        $(".find").hidden = false;
        $("#find").value = "stale";
        main.classList.add("noList");
        rail();
        $("#strip [data-strip='tasks']").focus();
        rail();
        const afterStripPoll = document.activeElement.dataset.strip;
        document.activeElement.onclick();
        const afterStripActivate = document.activeElement.dataset.fold;
        const stripUnfolded = unfolded.has("tasks");
        const stripClearedSearch = $(".find").hidden && $("#find").value === "";

        // 6. Two putaway close buttons in #hosted are distinguished by ancestor [data-key].
        space = "host";
        current = "chat/host";
        rail();
        if($("#list [data-fold=tasks]"))throw Error("empty host tasks");
        const p2Away = $("#hosted .putaway[data-key='p2'] [data-away]");
        p2Away.focus();
        rail();
        const afterPutawayKey = document.activeElement.closest("[data-key]")?.dataset.key || null;

        console.log(JSON.stringify({{
          afterTasks, tasksExpanded, afterMore, afterFinished, finishedExpanded,
          afterOrganize, afterAidePoll, afterEndedAide, afterSecondMulti,
          afterStripPoll, afterStripActivate, stripUnfolded, stripClearedSearch, afterPutawayKey
        }}));
        """
        out = run_node(script)
        self.assertEqual(out["afterTasks"], "tasks")
        self.assertEqual(out["tasksExpanded"], "true")
        self.assertEqual(out["afterMore"], "more")
        self.assertEqual(out["afterFinished"], "finished")
        self.assertEqual(out["finishedExpanded"], "true")
        self.assertEqual(out["afterOrganize"], "organize")
        self.assertEqual(out["afterAidePoll"], ["p1", "task/p1/T1"])
        self.assertEqual(out["afterEndedAide"], ["older/p1", "Ended same"])
        self.assertEqual(out["afterSecondMulti"], "Multi 2")
        self.assertEqual(out["afterStripPoll"], "tasks")
        self.assertEqual(out["afterStripActivate"], "tasks")
        self.assertTrue(out["stripUnfolded"])
        self.assertTrue(out["stripClearedSearch"])
        self.assertEqual(out["afterPutawayKey"], "p2")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_drawer_brief_search_and_escape_manage_inert_and_focus(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        nav_src = slice_between(ultra_js, "function search(open){", "\n// The host shows each project's newest pictures")
        brief_src = slice_between(ultra_js, "function briefPanel(visible){", "\nfunction thumb(t){")
        narrow_line = next(line for line in ultra_js.splitlines() if line.startswith("narrow.onchange="))
        key_src = slice_between(ultra_js, 'document.addEventListener("keydown",e=>{', '\ndocument.addEventListener("workstatus",status);')
        script = FAKE_DOM + f"""
        const document = makeDoc(
          '<header><button id="menu" aria-expanded="false"></button></header>' +
          '<main><section id="rail"><button id="searchOpen" aria-expanded="false"></button>' +
          '<button id="closeRail"></button><label class="find" hidden><input id="find"></label><div id="list"></div></section>' +
          '<section id="thread"><button id="details" aria-expanded="false"></button>' +
          '<aside id="miniPanel" hidden><button id="pin"></button><button id="shut"></button></aside></section>' +
          '<button id="cover" tabindex="-1"></button></main><dialog id="sheet"></dialog>'
        );
        const $ = s => document.querySelector(s), main = $("main");
        const narrow = {{matches: true, onchange: null}};
        let pinned = false, railCalls = 0;
        const rail = () => {{ railCalls++; }};
        const fold = () => {{}};
        const usualFold = () => {{}};
        {nav_src}
        {brief_src}
        {narrow_line}
        {key_src}
        const esc = () => {{
          const e = {{key: "Escape", defaultPrevented: false, isComposing: false, preventDefault() {{ this.defaultPrevented = true; }}}};
          for (const fn of document.listeners.keydown || []) fn(e);
        }};

        // 1. Opening narrow drawer makes header & #thread inert and moves focus to #closeRail.
        $("#menu").focus();
        sidebar(true);
        const drawerInertOpen = [$("header").inert, $("#thread").inert];
        const drawerFocusOpen = document.activeElement.id;

        // 2. Closing drawer returns focus to #menu and clears inert.
        sidebar(false);
        const drawerInertClose = [$("header").inert, $("#thread").inert];
        const drawerFocusClose = document.activeElement.id;

        // 3. Widening viewport clears showList and inert so background cannot stay stranded inert.
        sidebar(true);
        narrow.matches = false;
        narrow.onchange();
        const wideCleared = [!main.classList.contains("showList"), !$("header").inert, !$("#thread").inert];

        // 4. Closing #miniPanel while focused returns focus to #details.
        briefPanel(true);
        $("#shut").focus();
        briefPanel(false);
        const briefFocusClose = document.activeElement.id;

        // 5. Pressing Escape in #find closes search and returns focus to #searchOpen.
        search(true);
        const findFocused = document.activeElement.id;
        esc();
        const searchClosed = $(".find").hidden;
        const searchFocusClose = document.activeElement.id;

        // 6. Escape ignores open dialogs, then closes only one layer per press.
        narrow.matches = true;
        briefPanel(true);
        sidebar(true);
        search(true);
        $("#sheet").showModal();
        esc();
        const whileDialogOpen = [!$(".find").hidden, main.classList.contains("showList"), !$("#miniPanel").hidden];
        $("#sheet").close();
        $("#find").focus();
        esc();
        const afterEsc1 = [$(".find").hidden, main.classList.contains("showList"), !$("#miniPanel").hidden, document.activeElement.id];
        esc();
        const afterEsc2 = [main.classList.contains("showList"), !$("#miniPanel").hidden, document.activeElement.id, $("header").inert];
        esc();
        const afterEsc3 = [$("#miniPanel").hidden];

        // 7. Escape closes #miniPanel even if .find was left open inside a hidden narrow drawer or folded sidebar.
        narrow.matches = true;
        sidebar(true);
        search(true);
        sidebar(false);
        briefPanel(true);
        $("#details").focus();
        esc();
        const hiddenNarrowRail = [$("#miniPanel").hidden, !$(".find").hidden];

        narrow.matches = false;
        main.classList.add("noList");
        $(".find").hidden = false;
        briefPanel(true);
        $("#details").focus();
        esc();
        const hiddenFoldedRail = [$("#miniPanel").hidden, !$(".find").hidden];

        // 8. On wide screen with open sidebar search and open brief (focus on #details), Escape closes brief first, then search.
        main.classList.remove("noList");
        $(".find").hidden = false;
        $("#find").value = "keep";
        briefPanel(true);
        $("#details").focus();
        esc();
        const wideBriefFirst = [$("#miniPanel").hidden, !$(".find").hidden, $("#find").value];
        esc();
        const wideSearchNext = [$(".find").hidden, $("#find").value];

        console.log(JSON.stringify({{
          drawerInertOpen, drawerFocusOpen, drawerInertClose, drawerFocusClose, wideCleared,
          briefFocusClose, findFocused, searchClosed, searchFocusClose,
          whileDialogOpen, afterEsc1, afterEsc2, afterEsc3,
          hiddenNarrowRail, hiddenFoldedRail, wideBriefFirst, wideSearchNext
        }}));
        """
        out = run_node(script)
        self.assertEqual(out["drawerInertOpen"], [True, True])
        self.assertEqual(out["drawerFocusOpen"], "closeRail")
        self.assertEqual(out["drawerInertClose"], [False, False])
        self.assertEqual(out["drawerFocusClose"], "menu")
        self.assertEqual(out["wideCleared"], [True, True, True])
        self.assertEqual(out["briefFocusClose"], "details")
        self.assertEqual(out["findFocused"], "find")
        self.assertTrue(out["searchClosed"])
        self.assertEqual(out["searchFocusClose"], "searchOpen")
        self.assertEqual(out["whileDialogOpen"], [True, True, True])
        self.assertEqual(out["afterEsc1"], [True, True, True, "searchOpen"])
        self.assertEqual(out["afterEsc2"], [False, True, "menu", False])
        self.assertEqual(out["afterEsc3"], [True])
        self.assertEqual(out["hiddenNarrowRail"], [True, True])
        self.assertEqual(out["hiddenFoldedRail"], [True, True])
        self.assertEqual(out["wideBriefFirst"], [True, True, "keep"])
        self.assertEqual(out["wideSearchNext"], [True, ""])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_status_updates_accessible_names_with_live_counts_and_readings(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        status_src = slice_between(ultra_js, "const drawn=new WeakMap(),", "\nasync function load(")
        script = FAKE_DOM + f"""
        const document = makeDoc(
          '<header>' +
          '<button id="hardware" aria-label="Temperatures and GPU memory. Click for Hardware and services"></button>' +
          '<button id="connections" aria-label="Quota left per model. Click for Usage and quota"></button>' +
          '<button id="pendingButton" title="Decisions" aria-label="Decisions"><span id="decisionCount"></span></button>' +
          '<button id="briefs" title="Reports" aria-label="Reports"><span id="reportCount" hidden></span></button>' +
          '</header><div id="quotaRow"><small></small></div><div id="hosted"></div>'
        );
        const $ = s => document.querySelector(s);
        const esc = v => String(v ?? ""), say = v => v, when = () => "now", prompted = () => "";
        Date.now = () => 1700000000000;
        const serverNow = Date.now;
        const accounts = {{claude: "Claude", codex: "Codex"}};
        const providerState = () => "Signed in";
        const plan = q => [q ? Math.round(q.left) + "%" : "—", "", false];
        const money = () => ["—", "", false], grokPlan = () => ["—", ""];
        const scopes = ["host"], projects = {{host: "Host"}}, store = {{}}, availability = null;
        const statusText = () => "Connected", agentFor = () => "Claude", newSession = () => "", liveMark = () => "", agentText = () => "";
        const switcher = {{paint() {{}}}}, tabTitle = () => {{}};
        let space = "host", undecided = 0, permitCount = 1;
        const permits = () => permitCount;
        let dashboard = {{
          hardware: {{monitor: {{latest: {{at: 1700000000, cpu_temp_c: 54, gpu_temp_c: 61, gpu_mem_mib: 6144}}}}, gpus: [{{memory: 24576}}]}},
          quota: {{claude: {{left: 82}}, codex: {{left: 45}}}},
          asks: 2,
          reports: 1
        }};
        {status_src}
        status();
        const pendingWith = [$("#pendingButton").getAttribute("aria-label"), $("#pendingButton").title];
        const hardwareLabel = $("#hardware").getAttribute("aria-label");
        const connectionsLabel = $("#connections").getAttribute("aria-label");
        dashboard.asks = 0; permitCount = 0;
        status();
        const pendingZero = [$("#pendingButton").getAttribute("aria-label"), $("#pendingButton").title];
        console.log(JSON.stringify({{pendingWith, hardwareLabel, connectionsLabel, pendingZero}}));
        """
        out = run_node(script)
        self.assertIn("3", out["pendingWith"][0])
        self.assertEqual(out["pendingWith"][0], out["pendingWith"][1])
        self.assertEqual(out["pendingZero"], ["Decisions", "Decisions"])
        for part in ("54°", "61°", "18 G", "Free VRAM"):
            self.assertIn(part, out["hardwareLabel"])
        self.assertNotIn("<i>", out["hardwareLabel"])
        for part in ("Claude 82%", "Codex 45%"):
            self.assertIn(part, out["connectionsLabel"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_settings_labels_controls_and_keeps_focus_and_scroll(self):
        ultra_js = (STATIC/"ultra.js").read_text()
        guarded_src = slice_between(ultra_js, "function guarded(", "\nasync function post(")
        settings_src = slice_between(ultra_js, "function settings(){", "\n// Both languages under their own names.")
        script = FAKE_DOM + f"""
        const document = makeDoc('<dialog id="sheet"><h2 id="heading"></h2><div id="panel"></div><div id="problem"></div></dialog>');
        const $ = s => document.querySelector(s), sheet = $("#sheet"), panel = $("#panel");
        const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
        const opt = (v, label, sel) => `<option value="${{esc(v)}}"${{sel ? " selected" : ""}}>${{esc(label)}}</option>`;
        const when = at => at ? "t=" + at : "none", icon = () => '<svg aria-hidden="true"></svg>';
        const toolPath = (s, k) => k, jump = (p, text, cls) => `<button type="button" class="${{cls}}" data-go="${{p}}">${{text}}</button>`;
        const projects = {{host: "Host"}}, tools = {{host: {{plan: "Plan", files: "Files"}}}};
        const agents = new Map(), temps = new Map(), titleOf = a => a.title, avatar = () => "", agentFor = () => "Claude";
        const store = {{host: {{prefs: {{tools: ["plan"], frequency: 24, last: 100, hidden: {{T1: "r1"}}, undo: {{T1: "r1"}}}}}}}};
        const space = "host", REOPEN = "hub-settings";
        let current = "task/host/T1";
        let own = () => {{
          const s = document.createElement("section");
          const hidden = Object.hasOwn(store.host.prefs.hidden, "T1");
          s.innerHTML = `<button type="button" class="option" id="move" data-op="${{hidden ? "restore" : "organize"}}">${{hidden ? "Back to recently finished" : "Move to archive"}}</button>`;
          return s;
        }};
        const floating = {{settings: () => document.createElement("section")}};
        const languagePanel = () => {{ const s = document.createElement("section"); s.id = "language"; return s; }};
        const looksPanel = () => document.createElement("section");
        const pluginsPanel = () => document.createElement("section");
        const devicesRow = () => [], cloudRow = () => [], desktopRow = () => [], settle = async () => true, route = () => {{}};
        const release = async t => {{ t.archived = t.closed = true; t.status = "Ended"; }};
        const report = err => {{ $("#problem").textContent = err.message; }};
        let modalCalls = 0, resumePrefs = null;
        function modal(title, html) {{
          modalCalls++;
          $("#heading").textContent = title;
          $("#problem").textContent = "";
          panel.innerHTML = html;
          if (!sheet.open) sheet.showModal();
        }}
        async function prefs(s, op, val) {{
          if (resumePrefs) {{
            const wait = resumePrefs;
            resumePrefs = null;
            await wait;
          }}
          const p = store[s].prefs;
          if (op === "tool") p.tools = p.tools.includes(val) ? p.tools.filter(k => k !== val) : [...p.tools, val];
          else if (op === "frequency") p.frequency = val;
          else if (op === "undo") {{ for (const k of Object.keys(p.undo)) delete p.hidden[k]; p.undo = {{}}; p.last = 200; }}
          else if (op === "organize") {{ p.hidden.T1 = "r1"; p.undo = {{T1: "r1"}}; p.last = 300; }}
        }}
        {guarded_src}
        {settings_src}

        settings();
        const root = $("#settings"), lang = $("#language");
        const pinLabels = [...panel.querySelectorAll("[data-tool]")].map(b => [b.dataset.tool, b.getAttribute("aria-label")]);
        const freqLabel = $("#frequency").getAttribute("aria-label");

        // Toggling a tool pin keeps dialog DOM, scroll position, and focus on the same button.
        panel.scrollTop = 420;
        const filesPin = panel.querySelector("[data-tool='files']");
        filesPin.focus();
        await filesPin.onclick({{currentTarget: filesPin}});
        const afterPin = {{
          modalCalls,
          sameRoot: $("#settings") === root && lang.isConnected,
          scrollTop: panel.scrollTop,
          pressed: filesPin.getAttribute("aria-pressed"),
          focusedTool: document.activeElement.dataset.tool || null
        }};

        // Changing #frequency keeps scroll and focus on #frequency.
        const freq = $("#frequency");
        freq.focus();
        freq.value = "12";
        await freq.onchange({{currentTarget: freq, target: freq}});
        const afterFreq = {{
          modalCalls,
          scrollTop: panel.scrollTop,
          focusedId: document.activeElement.id
        }};

        // Activating #restore updates prepended own() taskMenu, disables #restore, and moves focus to #tidyNow.
        const restore = $("#restore");
        restore.focus();
        await restore.onclick({{currentTarget: restore}});
        const afterRestore = {{
          modalCalls,
          restoreDisabled: restore.disabled,
          scrollTop: panel.scrollTop,
          focusedId: document.activeElement.id,
          moveAfterUndo: [$("#move").textContent, $("#move").dataset.op]
        }};

        // Activating #tidyNow refreshes own() taskMenu, re-enables #restore, and keeps focus on #tidyNow.
        const tidyNow = $("#tidyNow");
        tidyNow.focus();
        await tidyNow.onclick({{currentTarget: tidyNow}});
        const afterTidy = {{
          modalCalls,
          restoreDisabled: restore.disabled,
          scrollTop: panel.scrollTop,
          focusedId: document.activeElement.id,
          moveAfterTidy: [$("#move").textContent, $("#move").dataset.op]
        }};

        // Slow #restore does not yank focus away if the user moves focus while prefs() is in flight.
        let finishUndo;
        resumePrefs = new Promise(resolve => {{ finishUndo = resolve; }});
        restore.focus();
        const pendingUndo = restore.onclick({{currentTarget: restore}});
        freq.focus();
        finishUndo();
        await pendingUndo;
        const afterMovedDuringUndo = {{
          restoreDisabled: restore.disabled,
          focusedId: document.activeElement.id
        }};

        // On a consult page, #tidyNow releases the idle question and refreshes own() to show Put back into the list.
        const q = {{id: "q1", space: "host", archived: false, closed: false, busy: false, uncertain: false, status: "Answered"}};
        temps.set("q1", q);
        current = "consult/host/q1";
        own = () => {{
          const s = document.createElement("section");
          s.innerHTML = `<small>${{q.status}}</small><button type="button" class="option" id="archiveTemp">${{q.archived ? "Put back into the list" : "Archive and end"}}</button>`;
          return s;
        }};
        settings();
        const consultTidy = $("#tidyNow");
        consultTidy.focus();
        await consultTidy.onclick({{currentTarget: consultTidy}});
        const afterConsultTidy = {{
          archiveLabel: $("#archiveTemp").textContent,
          archived: q.archived,
          focusedId: document.activeElement.id
        }};

        console.log(JSON.stringify({{
          pinLabels, freqLabel, afterPin, afterFreq, afterRestore, afterTidy, afterMovedDuringUndo, afterConsultTidy
        }}));
        """
        out = run_node(script)
        self.assertEqual(out["pinLabels"], [["plan", "Pin tool: Plan"], ["files", "Pin tool: Files"]])
        self.assertEqual(out["freqLabel"], "Tidy up finished chats")
        self.assertEqual(out["afterPin"], {"modalCalls": 1, "sameRoot": True, "scrollTop": 420, "pressed": "true", "focusedTool": "files"})
        self.assertEqual(out["afterFreq"], {"modalCalls": 1, "scrollTop": 420, "focusedId": "frequency"})
        self.assertEqual(out["afterRestore"], {"modalCalls": 1, "restoreDisabled": True, "scrollTop": 420, "focusedId": "tidyNow", "moveAfterUndo": ["Move to archive", "organize"]})
        self.assertEqual(out["afterTidy"], {"modalCalls": 1, "restoreDisabled": False, "scrollTop": 420, "focusedId": "tidyNow", "moveAfterTidy": ["Back to recently finished", "restore"]})
        self.assertEqual(out["afterMovedDuringUndo"], {"restoreDisabled": True, "focusedId": "frequency"})
        self.assertEqual(out["afterConsultTidy"], {"archiveLabel": "Put back into the list", "archived": True, "focusedId": "tidyNow"})

    def test_unlayered_pressed_styles_override_button_reset(self):
        css = (STATIC/"ultra.css").read_text()
        self.assertIn('@import url("app.css") layer(host);', css)
        rules = dict(top_level_rules(css))
        pin = rules.get("#settings [data-tool][aria-pressed=true]", "")
        self.assertTrue(pin, "missing unlayered pressed rule for Settings pin buttons")
        for prop in ("background:", "box-shadow:", "color:"):
            self.assertIn(prop, pin)
        picked = rules.get(".picked-image button[aria-pressed=true]", "")
        self.assertTrue(picked, "missing unlayered pressed rule for duplicate image choice buttons")
        for prop in ("background:", "color:", "font-weight:"):
            self.assertIn(prop, picked)


if __name__ == "__main__":
    unittest.main()
