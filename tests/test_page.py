"""Browser-side UI regressions tested against the real modules in Node, without relying on wall-clock timers."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC
from page_words import page_words

DOM_JS = r'''
const VOID = new Set(["area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"]);
const UNESC = {"&amp;":"&","&lt;":"<","&gt;":">","&quot;":'"',"&#39;":"'","&emsp;":"\u2003"};
const unesc = s => s.replace(/&(?:amp|lt|gt|quot|#39|emsp);/g, m => UNESC[m] || m);
const escAttr = s => String(s).replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;");
const escText = s => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");

function splitTop(str, sep) {
  const out = [];
  let depth = 0, sq = 0, q = "", cur = "";
  for (let i = 0; i < str.length; i++) {
    const ch = str[i];
    if (q) { cur += ch; if (ch === q) q = ""; continue; }
    if (ch === '"' || ch === "'") { q = ch; cur += ch; continue; }
    if (ch === "(") depth++; else if (ch === ")") depth--;
    else if (ch === "[") sq++; else if (ch === "]") sq--;
    if (!depth && !sq && ch === sep) { out.push(cur); cur = ""; continue; }
    cur += ch;
  }
  out.push(cur);
  return out;
}

function splitChain(sel) {
  const tokens = [];
  let depth = 0, sq = 0, q = "", cur = "", i = 0;
  const s = sel.trim();
  while (i < s.length) {
    const ch = s[i];
    if (q) { cur += ch; if (ch === q) q = ""; i++; continue; }
    if (ch === '"' || ch === "'") { q = ch; cur += ch; i++; continue; }
    if (ch === "(") { depth++; cur += ch; i++; continue; }
    if (ch === ")") { depth--; cur += ch; i++; continue; }
    if (ch === "[") { sq++; cur += ch; i++; continue; }
    if (ch === "]") { sq--; cur += ch; i++; continue; }
    if (!depth && !sq && (ch === ">" || /\s/.test(ch))) {
      if (cur) { tokens.push(cur); cur = ""; }
      let comb = " ";
      while (i < s.length && (s[i] === ">" || /\s/.test(s[i]))) {
        if (s[i] === ">") comb = ">";
        i++;
      }
      if (tokens.length && i < s.length) tokens.push(comb);
      continue;
    }
    cur += ch; i++;
  }
  if (cur) tokens.push(cur);
  return tokens;
}

function matchSimple(el, compound) {
  if (!el || el.nodeType !== 1) return false;
  let i = 0;
  while (i < compound.length) {
    const ch = compound[i];
    if (ch === "*") { i++; continue; }
    if (ch === "#") {
      const m = /^#([a-zA-Z0-9_-]+)/.exec(compound.slice(i));
      if (!m || el.id !== m[1]) return false;
      i += m[0].length;
    } else if (ch === ".") {
      const m = /^\.([a-zA-Z0-9_-]+)/.exec(compound.slice(i));
      if (!m || !el.classList.contains(m[1])) return false;
      i += m[0].length;
    } else if (ch === "[") {
      const end = compound.indexOf("]", i);
      if (end < 0) return false;
      const inner = compound.slice(i + 1, end), eq = inner.indexOf("=");
      if (eq < 0) { if (!el.hasAttribute(inner.trim())) return false; }
      else {
        const name = inner.slice(0, eq).trim();
        let val = inner.slice(eq + 1).trim();
        if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) val = val.slice(1, -1);
        if (el.getAttribute(name) !== val) return false;
      }
      i = end + 1;
    } else if (ch === ":") {
      const m = /^:([a-zA-Z-]+)\(/.exec(compound.slice(i));
      if (m) {
        let d = 1, j = i + m[0].length;
        while (j < compound.length && d > 0) { if (compound[j] === "(") d++; else if (compound[j] === ")") d--; j++; }
        const inner = compound.slice(i + m[0].length, j - 1);
        if (m[1] === "is" && !matchSelector(el, inner)) return false;
        if (m[1] === "not" && matchSelector(el, inner)) return false;
        i = j;
      } else {
        const p = /^:([a-zA-Z-]+)/.exec(compound.slice(i));
        if (!p) return false;
        if (p[1] === "focus" && el !== el.ownerDocument?.activeElement) return false;
        i += p[0].length;
      }
    } else {
      const m = /^[a-zA-Z][a-zA-Z0-9-]*/.exec(compound.slice(i));
      if (!m || el.tagName !== m[0].toLowerCase()) return false;
      i += m[0].length;
    }
  }
  return true;
}

function matchChain(el, tokens, idx = tokens.length - 1) {
  if (!matchSimple(el, tokens[idx])) return false;
  if (idx === 0) return true;
  if (tokens[idx - 1] === ">") return !!el.parentElement && matchChain(el.parentElement, tokens, idx - 2);
  for (let p = el.parentElement; p; p = p.parentElement) if (matchChain(p, tokens, idx - 2)) return true;
  return false;
}

function matchSelector(el, sel) {
  return splitTop(sel, ",").some(part => {
    const chain = splitChain(part);
    return chain.length > 0 && matchChain(el, chain);
  });
}

function parseHTML(html, doc) {
  const root = new El("template", doc), stack = [root];
  const tagRe = /<(\/?)([a-zA-Z][a-zA-Z0-9-]*)((?:\s+(?:[^>"'\s/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?))*\s*)(\/?)>|([^<]+)/g;
  const attrRe = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m;
  while ((m = tagRe.exec(html))) {
    if (m[5] !== undefined) {
      stack.at(-1).childNodes.push({nodeType: 3, data: unesc(m[5]), parentElement: stack.at(-1)});
      continue;
    }
    const [, close, rawTag, rawAttrs, self] = m, tag = rawTag.toLowerCase();
    if (close) {
      for (let i = stack.length - 1; i > 0; i--) if (stack[i].tagName === tag) { stack.length = i; break; }
      continue;
    }
    const el = new El(tag, doc);
    if (rawAttrs) {
      let a;
      while ((a = attrRe.exec(rawAttrs))) el.attrs.set(a[1].toLowerCase(), unesc(a[2] ?? a[3] ?? a[4] ?? ""));
    }
    el.parentElement = stack.at(-1);
    stack.at(-1).childNodes.push(el);
    if (!self && !VOID.has(tag)) stack.push(el);
  }
  for (const n of root.childNodes) n.parentElement = null;
  return root.childNodes;
}

const dataAttr = prop => "data-" + String(prop).replace(/[A-Z]/g, m => "-" + m.toLowerCase());
const dataProp = attr => attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());

export class El {
  constructor(tag, doc) {
    this.nodeType = 1;
    this.tagName = tag.toLowerCase();
    this.nodeName = tag.toUpperCase();
    this.ownerDocument = doc;
    this.attrs = new Map();
    this.childNodes = [];
    this.parentElement = null;
    this._listeners = new Map();
    this._captured = new Set();
    this.scrollTop = 0; this.scrollHeight = 0; this.clientHeight = 0; this.offsetHeight = 60; this.offsetWidth = 100;
    this.readOnly = false;
    this.style = {_props: new Map(), setProperty(k, v) { this._props.set(k, v); }, removeProperty(k) { this._props.delete(k); }, getPropertyValue(k) { return this._props.get(k) || ""; }};
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); cs.forEach(c => c && s.add(c)); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); cs.forEach(c => s.delete(c)); this.className = [...s].join(" "); },
      contains: c => this.className.split(/\s+/).includes(c),
      toggle: (c, force) => { const on = force === undefined ? !this.classList.contains(c) : !!force; on ? this.classList.add(c) : this.classList.remove(c); return on; },
    };
    this.dataset = new Proxy({}, {
      get: (_, p) => this.attrs.get(dataAttr(p)),
      set: (_, p, v) => { this.attrs.set(dataAttr(p), String(v)); return true; },
      deleteProperty: (_, p) => { this.attrs.delete(dataAttr(p)); return true; },
      has: (_, p) => this.attrs.has(dataAttr(p)),
      ownKeys: () => [...this.attrs.keys()].filter(k => k.startsWith("data-")).map(dataProp),
      getOwnPropertyDescriptor: (_, p) => this.attrs.has(dataAttr(p)) ? {enumerable: true, configurable: true, value: this.attrs.get(dataAttr(p))} : undefined,
    });
  }
  get parentNode() { return this.parentElement; }
  get id() { return this.attrs.get("id") || ""; }
  set id(v) { this.attrs.set("id", String(v)); }
  get className() { return this.attrs.get("class") || ""; }
  set className(v) { this.attrs.set("class", String(v)); }
  get type() { return this.attrs.get("type") || ""; }
  set type(v) { this.attrs.set("type", String(v)); }
  get title() { return this.attrs.get("title") || ""; }
  set title(v) { this.attrs.set("title", String(v)); }
  get hidden() { return this.attrs.has("hidden"); }
  set hidden(v) { v ? this.attrs.set("hidden", "") : this.attrs.delete("hidden"); }
  get disabled() { return this.attrs.has("disabled"); }
  set disabled(v) { v ? this.attrs.set("disabled", "") : this.attrs.delete("disabled"); }
  get open() { return this.attrs.has("open"); }
  set open(v) { v ? this.attrs.set("open", "") : this.attrs.delete("open"); }
  get maxLength() { return this.attrs.has("maxlength") ? Number(this.attrs.get("maxlength")) : -1; }
  set maxLength(v) { this.attrs.set("maxlength", String(v)); }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tagName === "textarea") return this.textContent;
    if (this.tagName === "select") return (this.querySelector("option[selected]") || this.querySelector("option"))?.getAttribute("value") ?? "";
    return this.attrs.get("value") ?? "";
  }
  set value(v) { this._value = String(v); }
  get children() { return this.childNodes.filter(n => n.nodeType === 1); }
  get options() { return this.querySelectorAll("option"); }
  get firstChild() { return this.childNodes[0] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  get childElementCount() { return this.children.length; }
  get isConnected() { for (let p = this; p; p = p.parentElement) if (p === this.ownerDocument?.body || p === this.ownerDocument?.documentElement) return true; return false; }
  getAttribute(k) { const v = this.attrs.get(k.toLowerCase()); return v === undefined ? null : v; }
  setAttribute(k, v) { this.attrs.set(k.toLowerCase(), String(v)); }
  removeAttribute(k) { this.attrs.delete(k.toLowerCase()); if (k === "style") this.style._props.clear(); }
  hasAttribute(k) { return this.attrs.has(k.toLowerCase()); }
  toggleAttribute(k, force) { const on = force === undefined ? !this.hasAttribute(k) : !!force; on ? this.setAttribute(k, "") : this.removeAttribute(k); return on; }
  get textContent() { return this.childNodes.map(n => n.nodeType === 3 ? n.data : n.textContent).join(""); }
  set textContent(v) {
    for (const n of this.childNodes) n.parentElement = null;
    this.childNodes = String(v) ? [{nodeType: 3, data: String(v), parentElement: this}] : [];
  }
  get innerHTML() { return this.childNodes.map(n => n.nodeType === 3 ? escText(n.data) : n.outerHTML).join(""); }
  set innerHTML(html) { this.replaceChildren(...parseHTML(String(html), this.ownerDocument)); }
  get outerHTML() {
    let out = "<" + this.tagName;
    for (const [k, v] of this.attrs) out += v === "" ? " " + k : ` ${k}="${escAttr(v)}"`;
    out += ">";
    return VOID.has(this.tagName) ? out : out + this.innerHTML + `</${this.tagName}>`;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n == null) continue;
      if (typeof n !== "object") { this.childNodes.push({nodeType: 3, data: String(n), parentElement: this}); continue; }
      if (n.parentElement) n.remove();
      n.parentElement = this;
      this.childNodes.push(n);
    }
  }
  replaceChildren(...nodes) {
    for (const n of this.childNodes) n.parentElement = null;
    this.childNodes = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentElement) return;
    const list = this.parentElement.childNodes, i = list.indexOf(this);
    if (i >= 0) list.splice(i, 1);
    this.parentElement = null;
  }
  replaceWith(...nodes) {
    const p = this.parentElement;
    if (!p) return;
    const i = p.childNodes.indexOf(this);
    if (i < 0) return;
    const add = nodes.filter(n => n != null).map(n => {
      if (typeof n !== "object") return {nodeType: 3, data: String(n), parentElement: p};
      if (n.parentElement) n.remove();
      n.parentElement = p;
      return n;
    });
    this.parentElement = null;
    p.childNodes.splice(i, 1, ...add);
  }
  insertAdjacentHTML(pos, html) {
    const nodes = parseHTML(String(html), this.ownerDocument);
    if (pos === "beforeend") this.append(...nodes);
    else if (pos === "afterbegin") { for (const n of nodes) n.parentElement = this; this.childNodes.unshift(...nodes); }
    else if (this.parentElement) {
      const p = this.parentElement, i = p.childNodes.indexOf(this) + (pos === "afterend" ? 1 : 0);
      for (const n of nodes) n.parentElement = p;
      p.childNodes.splice(i, 0, ...nodes);
    }
  }
  contains(node) { for (let p = node; p; p = p.parentElement) if (p === this) return true; return false; }
  matches(sel) { return matchSelector(this, sel); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (n.matches(sel)) return n; return null; }
  querySelectorAll(sel) {
    const found = [];
    const walk = node => { for (const c of node.children) { if (matchSelector(c, sel)) found.push(c); walk(c); } };
    walk(this);
    return found;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  addEventListener(type, fn, opts) {
    const capture = typeof opts === "boolean" ? opts : !!opts?.capture;
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push({fn, capture});
  }
  dispatchEvent(ev) { return !dispatch(this, ev.type, {detail: ev.detail}).defaultPrevented; }
  getBoundingClientRect() { return {left: 0, top: 0, right: 100, bottom: 20, width: 100, height: 20}; }
  showModal() { this.open = true; }
  close() { if (!this.open) return; this.open = false; this.onclose?.(); }
  focus() {}
  blur() {}
  setSelectionRange() {}
  setPointerCapture(id) { this._captured.add(id); }
  hasPointerCapture(id) { return this._captured.has(id); }
  releasePointerCapture(id) { this._captured.delete(id); }
  getContext(kind, opts) { return this.ownerDocument?._getContext?.(this, kind, opts) || null; }
}

export function createDocument({lang = "en", dataset = {}} = {}) {
  const doc = {
    _listeners: new Map(),
    activeElement: null,
    hidden: false,
    documentElement: null,
    body: null,
    createElement(tag) { return new El(tag, doc); },
    createTextNode(text) { return {nodeType: 3, data: String(text), parentElement: null}; },
    createTreeWalker() { return {nextNode: () => null}; },
    querySelector(sel) { return doc.body.querySelector(sel); },
    querySelectorAll(sel) { return doc.body.querySelectorAll(sel); },
    addEventListener(type, fn, opts) {
      const capture = typeof opts === "boolean" ? opts : !!opts?.capture;
      if (!doc._listeners.has(type)) doc._listeners.set(type, []);
      doc._listeners.get(type).push({fn, capture});
    },
    dispatchEvent(ev) {
      for (const h of [...(doc._listeners.get(ev.type) || [])]) h.fn(ev);
      return !ev.defaultPrevented;
    },
  };
  doc.documentElement = new El("html", doc);
  doc.documentElement.lang = lang;
  for (const [k, v] of Object.entries(dataset)) doc.documentElement.dataset[k] = v;
  doc.body = new El("body", doc);
  doc.documentElement.append(doc.body);
  return doc;
}

export function dispatch(target, type, extra = {}) {
  const doc = target.ownerDocument || globalThis.document;
  const path = [];
  for (let n = target; n; n = n.parentElement) path.push(n);
  if (doc && path.at(-1) !== doc) path.push(doc);
  path.reverse();
  const ev = Object.assign({
    type, target, currentTarget: null, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra);
  for (const node of path) {
    if (ev.stopped) break;
    ev.currentTarget = node;
    for (const h of [...(node._listeners?.get(type) || [])]) if (h.capture) h.fn(ev);
  }
  for (const node of [...path].reverse()) {
    if (ev.stopped) break;
    ev.currentTarget = node;
    if (typeof node["on" + type] === "function") node["on" + type](ev);
    if (ev.stopped) break;
    for (const h of [...(node._listeners?.get(type) || [])]) if (!h.capture) h.fn(ev);
  }
  return ev;
}

export function fakeTimers() {
  let seq = 0;
  const pending = new Map();
  globalThis.setTimeout = (fn, ms = 0, ...args) => { const id = ++seq; pending.set(id, {id, fn, ms, args}); return id; };
  globalThis.clearTimeout = id => { pending.delete(id); };
  globalThis.setInterval = () => ++seq;
  globalThis.clearInterval = () => {};
  if (globalThis.AbortSignal) globalThis.AbortSignal.timeout = undefined;
  return {
    pending,
    flush(match = () => true) {
      const due = [...pending.values()].filter(match);
      for (const item of due) pending.delete(item.id);
      for (const item of due) item.fn(...item.args);
      return due.length;
    },
  };
}

export async function settle(ticks = 20) {
  for (let i = 0; i < ticks; i++) await Promise.resolve();
}

export function installGlobals(opts = {}) {
  const doc = createDocument(opts);
  const store = () => { const m = new Map(); return {getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k)}; };
  globalThis.document = doc;
  globalThis.innerWidth = 1200;
  globalThis.innerHeight = 800;
  globalThis.devicePixelRatio = 1;
  globalThis.NodeFilter = {SHOW_TEXT: 4};
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}});
  globalThis.addEventListener = () => {};
  globalThis.localStorage = store();
  globalThis.sessionStorage = store();
  globalThis.requestAnimationFrame = () => 0;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
  globalThis.Image = class { constructor() { this.onload = null; this.onerror = null; this.src = ""; } };
  return doc;
}
'''


def extract_function(source, name):
    """Extract a top-level JS function definition by balanced braces."""
    start = source.index(f"function {name}(")
    i = source.index("{", start)
    depth = 0
    while i < len(source):
        ch = source[i]
        if source.startswith("//", i):
            nl = source.find("\n", i)
            i = len(source) if nl < 0 else nl + 1
            continue
        if ch in "\"'`":
            q = ch
            i += 1
            while i < len(source) and source[i] != q:
                i += 2 if source[i] == "\\" else 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:i+1]
        i += 1
    raise ValueError(name)


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageTests(unittest.TestCase):
    def run_js(self, copy_files, stubs, script):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            page_words(root)
            (root/"dom.js").write_text(DOM_JS)
            for name in copy_files:
                shutil.copy(STATIC/name, root/name)
            for name, content in stubs.items():
                (root/name).write_text(content)
            (root/"run.js").write_text(script)
            done = subprocess.run([shutil.which("node"), "run.js"], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    def test_desktop_restart_recovers_written_draft(self):
        out = self.run_js(["desktop.js", "boot.js", "drafts.js", "lang.js"], {
            "prompts.js": "", "ui.js": "export const age=String, api=()=>{};",
        }, '''
            import {installGlobals,fakeTimers} from "./dom.js";
            const doc=installGlobals({dataset:{hub:"sample"}});
            fakeTimers();
            const storage=()=>Object.create({
                getItem(k){return this[k]??null;},setItem(k,v){this[k]=String(v);},removeItem(k){delete this[k];}
            });
            globalThis.window=globalThis;
            globalThis.localStorage=storage();
            globalThis.sessionStorage=storage();
            globalThis.location={hash:"#chat/map"};
            globalThis.history={replaceState:(_,title,hash)=>location.hash=hash};
            Object.defineProperty(globalThis,"navigator",{value:{language:"en",userAgent:"sample-desktop/1.0"}});
            globalThis.BroadcastChannel=class {};
            globalThis.sampleUpdate={read:async()=>null};
            doc.querySelector=()=>({before(){}});
            doc.createElement=()=>({firstChild:{},lastChild:{},setAttribute(){}});
            let leave;
            globalThis.addEventListener=(name,fn)=>{if(name==="beforeunload")leave=fn;};
            const draft=await import("./drafts.js");
            await draft.ready;
            draft.write("chat/map",{text:"first"});
            const {startDesktop}=await import("./desktop.js");
            startDesktop({keep:draft.kept});
            leave();
            sessionStorage=storage();
            location.hash="";
            await import("./boot.js");

            const back=await import("./drafts.js?new");
            await back.ready;
            console.log(JSON.stringify([location.hash,back.read("chat/map"),localStorage.getItem("sample-language")]));
        ''')
        # An existing private browser keeps Chinese. The public build defaults to English without saving a choice.
        self.assertEqual(out, ["#chat/map", {"text":"first"}, "zh" if (STATIC/"english.js").exists() else None])

    def test_small_paid_counts_in_the_top_bar(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const money="):source.index("const prompted=")]
        for lang in ("en", "zh-CN"):
            out = self.run_js(["lang.js"], {"targets.js": "export const targets=[];"}, '''
                import {installGlobals} from "./dom.js";
                installGlobals({lang:''' + json.dumps(lang) + '''});
                const {tr,large,english,many}=await import("./lang.js");
            ''' + code + '''
                console.log(JSON.stringify(money({tokens:421,day:123})[1]));
            ''')
            self.assertIn("421", out)
            self.assertIn("123", out)

    def test_top_bar_keeps_cents_and_counts_page_translations(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const money="):source.index("let heading=")]
        for lang in ("en", "zh-CN"):
            balances, title = self.run_js(["lang.js"], {"targets.js": "export const targets=[];"}, '''
                import {installGlobals} from "./dom.js";
                installGlobals({lang:''' + json.dumps(lang) + '''});
                const {tr,large,english}=await import("./lang.js");
                const age=String,isOld=()=>false,esc=String;
            ''' + code + '''
                const empty={calls:0,tokens:0};
                console.log(JSON.stringify([
                  [0.02,-0.02,0].map(total=>money({balance:{sign:"$",total}})[0]),
                  prompted({english:empty,polish:empty,shown:{calls:1,tokens:321},tokens:321,dollars:0.00002})
                ]));
            ''')
            with self.subTest(lang=lang, check="balance"):
                self.assertEqual(balances, ["$0.02", "$-0.02", "$0.0"])
            with self.subTest(lang=lang, check="page"):
                self.assertEqual(title.count("321"), 2)
                self.assertIn("into Chinese 1 / 321" if lang == "en" else "\u9875\u9762\u8f6c\u4e2d\u6587 1", title)
                self.assertIn("$0.00002", title)

    def test_back_navigation_keeps_pending_task_thumbnails(self):
        source = (STATIC/"ultra.js").read_text()
        hide = next(line for line in source.splitlines() if 'window.addEventListener("pagehide"' in line)
        out = self.run_js(["lang.js","ultra-viewer.js"], {
            "ui.js":"export const esc=String,opt=String;",
            "floating.js":"export const sayThis=String;",
            "shown.js":"export const toRead=String;",
        }, '''
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),view=doc.body,$=()=>({open:false}),leaving=()=>{};
            const {dispose,thumbnails}=await import("./ultra-viewer.js");
            const window={};let hide,seen,closed=0,asked=0;
            window.addEventListener=(type,fn)=>{if(type==="pagehide")hide=fn;};
            globalThis.IntersectionObserver=class {
                constructor(fn){seen=fn;}
                disconnect(){closed++;}
                observe(){} unobserve(){}
            };
            view.innerHTML='<span data-thumb="a/b/c"></span>';
            thumbnails(view,async()=>{asked++;return null;});
        ''' + hide + '''
            hide({persisted:true});
            seen([{target:view.querySelector("span"),isIntersecting:true}]);
            const cached=closed;
            hide({persisted:false});
            console.log(JSON.stringify({cached,closed,asked}));
        ''')
        self.assertEqual(out, {"cached": 0, "closed": 1, "asked": 1})

    def test_update_before_first_dashboard_and_while_send_waits(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("let loaded="):source.index('for(const kind of ["keydown"')]
        out = self.run_js([], {}, '''
let now=100000, reloads=0, queued=false;
Date.now=()=>now;
const button={classList:{toggle(_,value){button.old=value;}}};
const $=q=>q==="#refresh"?button:null, view={querySelector:()=>null};
const scopes=["host"], agents=new Map(), temps=new Map(), editor=null, replaced=new Set();
const panelOf=()=>({querySelector:q=>q===".chat-back:not([hidden])"&&queued?{}:null});
const attachmentsBlock=()=>false, kept=()=>true, location={reload(){reloads++;}};
const tr=s=>s[0], current="chat/host", READING=/never/, grow=async()=>true;
''' + code.replace("import.meta.url", '"https://example.com/v/aaaaaaaaaaaa/ultra.js"') + '''
const next={build:"bbbbbbbbbbbb",code:"new"};
await follow(next);
const results=[button.old];
queued=true;
now+=200000;
await follow(next);
results.push(button.old,reloads);
queued=false;
await follow(next);
console.log(JSON.stringify([...results,reloads]));
''')
        self.assertEqual(out, [True, True, 0, 1])

    def test_manual_refresh_waits_for_unsaved_work(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("function keepDrafts()"):source.index("const nothingLost=")]
        out = self.run_js(["lang.js"], {}, '''
import {installGlobals} from "./dom.js";
installGlobals();
const {tr,lower=s=>s}=await import("./lang.js");  // The public edition needs `lower`.
let reason="recording", saved=false, room=false, reloads=0;
const location={reload(){reloads++;}},temps=new Map(),confirm=()=>false,toast=()=>{};
const blocked=()=>reason,editor={flush:async()=>saved},kept=()=>room;
''' + code + '''
const attempt=async()=>{await reloadByHand();return reloads;};
saved=room=true;
const counts=[await attempt()];
reason="";
temps.set("chat",{messages:["draft"]});
counts.push(await attempt());
temps.clear();
saved=false;
counts.push(await attempt());
saved=true;room=false;
counts.push(await attempt());
room=true;
counts.push(await attempt());
console.log(JSON.stringify(counts));
''')
        self.assertEqual(out, [0, 0, 0, 0, 1])

    POLLS = """
        import {installGlobals,settle} from "./dom.js";
        installGlobals();
        const at=1700000000,json=data=>({ok:true,json:async()=>data});
        Date.now=()=>at*1000;
        let poll;
        globalThis.setInterval=(fn,ms)=>{if(ms===20000)poll=fn;};
    """

    def sessions(self, check):
        return self.run_js(
            ("health.js", "ui.js", "lang.js", "shown.js"),
            {"overview.js": "export const who=name=>name;",
             "targets.js": "export const targets=[];",
             "faces.js": 'export const face=()=>"";',
             "floating.js": 'export const sayThis=id=>`<button data-chat="${id}"></button>`;'},
            self.POLLS + """
            const {healthPage}=await import("./health.js");
            const seat={name:"Lead",role:"controller",space:"pixel",state:"busy",level:"fresh",worked:600};
            async function open(sessions){
              globalThis.fetch=async()=>json({sessions,at});
              const root=await healthPage({projects:{pixel:"Pixel"},agents:new Map()});
              document.body.append(root);
              return root;
            }
            """ + check)

    def test_late_sessions_cannot_clear_a_backup_warning(self):
        out = self.sessions("""
            const root=await open([]),first=Promise.withResolvers();
            globalThis.fetch=()=>first.promise;
            poll();
            globalThis.fetch=async()=>json({at,copy_late:true,sessions:[seat]});
            poll();await settle();
            first.resolve(json({at,sessions:[]}));await settle();
            console.log(JSON.stringify([root.querySelector(".hs-copy").hidden,root.querySelectorAll("article").length]));
        """)
        self.assertEqual(out, [False, 1])

    def test_only_live_permanent_seats_get_handover_buttons(self):
        out = self.sessions("""
            const root=await open([seat,{...seat,state:"gone"},{...seat,role:"worker",name:"Build"}]);
            console.log(JSON.stringify(root.querySelectorAll("article").map(a=>
              [a.dataset.role,a.dataset.level,a.querySelector("button")?.dataset.chat||""])));
        """)
        self.assertEqual(out, [["controller", "fresh", "pixel"], ["worker", "watch", ""], ["controller", "fresh", ""]])

    def test_session_warning_clock_tolerance(self):
        out = self.sessions("""
            const root=await open([]),flags=[];
            for(const age of [-31,-30,90,91]){
              globalThis.fetch=async()=>json({at:at-age,sessions:[]});
              poll();await settle();
              flags.push(root.querySelector(".hs-warning").hidden);
            }
            console.log(JSON.stringify(flags));
        """)
        self.assertEqual(out, [False, True, True, False])

    def load_panel(self, check):
        return self.run_js(("load.js", "ui.js", "lang.js"), {"targets.js": "export const targets=[];"}, self.POLLS + """
            const {loadPanel}=await import("./load.js");
            const sample=stuck=>json({at,every:20,threads:64,stuck});
            const job={what:"job",space:"pixel",title:"Pixel",name:"Render",state:"stuck",since:at-3600};
            const calls=[];
            globalThis.fetch=async()=>sample([job,{...job,name:"Build",state:"busy"}]);
            const root=await loadPanel(id=>calls.push(id));
            document.body.append(root);
            """ + check)

    def test_late_load_cannot_bring_back_a_stuck_job(self):
        out = self.load_panel("""
            const first=Promise.withResolvers();
            globalThis.fetch=()=>first.promise;poll();
            globalThis.fetch=async()=>sample([]);poll();await settle();
            first.resolve(sample([job]));await settle();
            console.log(JSON.stringify([root.querySelectorAll(".load-card").length,root.querySelectorAll(".load-suspect").length]));
        """)
        self.assertEqual(out, [1, 0])

    def test_only_stuck_jobs_offer_their_own_controller(self):
        out = self.load_panel("""
            const rows=root.querySelectorAll(".load-suspect");
            for(const b of root.querySelectorAll("button"))b.onclick();
            console.log(JSON.stringify([rows.map(r=>[r.dataset.state,!!r.querySelector("button")]),calls]));
        """)
        self.assertEqual(out, [[["stuck", True], ["busy", False]], ["pixel"]])

    def quota_timeline(self, times, carried=False):
        from hub.metering import parse_codex
        week = parse_codex({"rateLimits": {"primary": {"windowDurationMins": 10080, "usedPercent": 87}}})[0]["minutes"]
        return self.run_js(
            ["usage.js", "usage-sums.js", "ui.js", "lang.js"],
            {"rules.js": "export const paintSessions=()=>{};", "load.js": "export const fillOf=()=>'';",
             "targets.js": "export const targets=[];"},
            """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),timers=new Map();
            globalThis.setInterval=fn=>{timers.set(fn,fn);return fn;};
            globalThis.clearInterval=fn=>timers.delete(fn);
            let now=1800100000;
            Date.now=()=>now*1000;
            const {usagePage}=await import("./usage.js");
            const account=(used,reset)=>({at:now,windows:[{observedAt:CARRIED,label:"Weekly",minutes:WEEK_MINS,used,reset:now+reset,
              until:now+reset,baseAt:now-21600,baseUsed:10}]});
            const root=usagePage({now,at:now,providers:{},accounts:{codex:"Codex",claude:"Claude","grok-xai":"Grok"},
              sources:{claude:{at:now,since:1,samples:3,totals:{Maps:17}}},hours:{claude:{Maps:[[1800097200,17]]}},
              minutes:{},hide:["deepseek"],limits:{codex:account(90,900),claude:account(87,20000),"grok-xai":account(70,1800)}},()=>{});
            doc.body.append(root);
            const rows=TIMES.map(t=>{
              now=1800100000+t;
              for(const fn of timers.values())fn();
              return [[...root.querySelectorAll(".quota-grid .quota")].map(q=>q.querySelector("b").textContent),
                root.querySelector(".use-story").textContent.includes("13%"), root.querySelectorAll(".quota-grid .quota")[1].querySelector("time")?.getAttribute("data-at")];
            });
            console.log(JSON.stringify(rows));
            """.replace("WEEK_MINS", json.dumps(week)).replace("CARRIED", "1800098000" if carried else "undefined").replace("TIMES", json.dumps(times)))

    def test_carried_week_keeps_its_time_and_has_no_forecast(self):
        row = self.quota_timeline([0], carried=True)[0]
        self.assertEqual(row[1:], [False, "1800098000"])

    def test_each_quota_expires_at_its_own_reset(self):
        rows = self.quota_timeline([0, 900, 1800, 20000])
        self.assertEqual([r[0] for r in rows], [["10%", "13%", "30%"], ["—", "13%", "30%"],
                                               ["—", "13%", "—"], ["—", "—", "—"]])

    def test_offline_forecast_expires_before_the_week_resets(self):
        rows = self.quota_timeline([0, 600, 605])
        self.assertEqual([r[1] for r in rows], [True, True, False])

    def test_scrolled_pictures_wait_for_their_return(self):
        out = self.run_js(["thumbs.js", "lang.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),asked=[],watchers=[],watch=new Set();
            globalThis.IntersectionObserver=class {
              constructor(fn){watchers.push(fn);}
              observe(el){watch.add(el);}
              unobserve(el){watch.delete(el);}
            };
            const {thumbs}=await import("./thumbs.js");
            const view=thumbs(doc.body,async file=>{asked.push(file.id);return {status:415};});
            const tiles=[1,2,3,4,5].map(id=>view.tiny({id},"x"));
            doc.body.append(...tiles);
            const move=(list,isIntersecting)=>watchers[0](list.filter(t=>watch.has(t)).map(target=>({target,isIntersecting})));
            move(tiles,true);
            move([tiles[3]],false);
            await new Promise(done=>setImmediate(done));
            const first=asked.slice();
            move([tiles[3]],true);
            await new Promise(done=>setImmediate(done));
            console.log(JSON.stringify([first,asked]));
        """)
        self.assertEqual(out, [[1, 2, 3, 5], [1, 2, 3, 5, 4]])

    def test_hidden_face_choices_are_lazy(self):
        out = self.run_js(["faces.js", "lang.js", "look.js"], {
            "targets.js": 'export const targets=[{id:"host",kind:"controller"}];',
            "backgrounds.js": 'export const backgroundPanel=()=>document.createElement("section");',
            "ui.js": 'export const esc=String,api=()=>{};',
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            doc.adoptedStyleSheets=[];
            Object.defineProperty(Object.getPrototypeOf(doc.body),"lastChild",{get(){return this.children.at(-1);}});
            globalThis.CSSStyleSheet=class{replaceSync(){}};
            const {index}=await import("./look.js");
            index.faces={codex:{0:"a",1:"b"},claude:{0:"c"}};
            const {looksPanel}=await import("./faces.js");
            const panel=looksPanel("host","Hub",{id:"host",who:"Codex",title:"Hub"});
            console.log(JSON.stringify(panel.querySelectorAll("#faces img").map(i=>i.getAttribute("loading"))));
        """)
        self.assertEqual(out, ["lazy"]*5)

    def test_gallery_reuses_original_when_preview_failed(self):
        out = self.run_js(["pictures.js", "lang.js"], {
            "targets.js": 'export const targets=[];',
            "ui.js": 'export const ago=String,when=String,esc=String,api=()=>{};',
            "shown.js": 'export const inChinese=String,toRead=String;',
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),extra=[];
            globalThis.innerWidth=390;
            globalThis.Image=class{constructor(){extra.push(this);}};
            const {gallery}=await import("./pictures.js");
            const row=gallery("/asks/2","Choice","host",[{original:true},{}]);
            row.querySelector("button").onclick();
            console.log(JSON.stringify([...row.querySelectorAll("img").map(i=>i.src),
              doc.querySelector(".main img").src,...extra.map(i=>i.src)]));
        """)
        self.assertEqual(out, ["/asks/2/0", "/asks/2/1/small", "/asks/2/0"])

    def test_revised_review_versions_preview_and_original(self):
        out = self.run_js(["pictures.js", "lang.js"], {
            "targets.js": 'export const targets=[{id:"pixel",title:"Pixel"}];',
            "ui.js": 'export const ago=String,when=String,esc=String,api=()=>{};',
            "shown.js": 'export const inChinese=String,toRead=String;',
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),images=[];
            globalThis.innerWidth=390;
            globalThis.Image=class{constructor(){images.push(this);}};
            const {enlarge}=await import("./pictures.js");
            enlarge({id:"one",rows:["Front"],columns:[{label:"A"}],
              cells:[[{tag:"abcdef012345"}]]},"pixel",0,0,()=>{});
            console.log(JSON.stringify([doc.querySelector("dialog").querySelector(".main img").src,images[0].src]));
        """)
        self.assertEqual(out, ["/pictures/pixel/one/0-0"+part+"?v=abcdef012345" for part in ("/small", "")])

    def test_missing_original_marks_only_its_own_preview(self):
        out = self.run_js(["pictures.js", "lang.js"], {
            "targets.js": 'export const targets=[];',
            "ui.js": 'export const ago=String,when=String,esc=String,api=()=>{};',
            "shown.js": 'export const inChinese=String,toRead=String;',
        }, """
            import {installGlobals,dispatch} from "./dom.js";
            const doc=installGlobals({lang:"en"}),images=[];
            globalThis.innerWidth=390;
            globalThis.Image=class{constructor(){images.push(this);}};
            const {enlarge}=await import("./pictures.js");
            enlarge({id:"one",rows:["Front"],columns:[{label:"A"},{label:"B"}],
              cells:[[{},{}]]},"world",0,0,()=>{});
            const box=doc.querySelector("dialog"),caption=box.querySelector(".main figcaption");
            images[0].onerror();
            const first=caption.textContent;
            dispatch(box.querySelector('[data-step="0,1"]'),"click");
            images[0].onerror();
            console.log(JSON.stringify([first,caption.textContent]));
        """)
        self.assertEqual(out, ["A · Original unavailable", "B"])

    def test_late_original_cannot_replace_the_version_under_review(self):
        out = self.run_js(["pictures.js", "lang.js"], {
            "targets.js": 'export const targets=[{id:"pixel",title:"Pixel"}];',
            "ui.js": 'export const ago=String,when=String,esc=String,api=()=>{};',
            "shown.js": 'export const inChinese=String,toRead=String;',
        }, """
            import {installGlobals,dispatch} from "./dom.js";
            const doc=installGlobals(),images=[],votes=[];
            globalThis.innerWidth=390;
            globalThis.Image=class{constructor(){images.push(this);}};
            const {enlarge}=await import("./pictures.js");
            enlarge({id:"one",rows:["Front"],columns:["A","B","C"].map(label=>({label})),
              cells:[[{},null,{}]]},"pixel",0,0,(r,c)=>votes.push([r,c]));
            const box=doc.querySelector("dialog");
            dispatch(box.querySelector('[data-step="0,1"]'),"click");
            images[1].onload();images[0].onload();
            dispatch(box.querySelector("[data-verdict]"),"click");
            console.log(JSON.stringify([box.querySelector(".main img").src,votes]));
        """)
        self.assertEqual(out, ["/pictures/pixel/one/0-2", [[0, 2]]])

    def test_ring_finds_nearest_unread_chat_on_each_side(self):
        out = self.run_js(["ring.js", "lang.js"], {}, """
            import {installGlobals} from "./dom.js";
            installGlobals();
            const {news,beside}=await import("./ring.js");
            const ids=["a","b","c","d","e","f"];
            console.log(JSON.stringify([news(ids,"e",id=>"abcdf".includes(id)),
              news(ids,"e",id=>id==="b"),beside(ids,"f",1),beside(ids,"a",-1)]));
        """)
        self.assertEqual(out, [{"left": "d", "right": "f"}, {"left": "", "right": "b"}, "a", "f"])

    def test_quota_cards_drop_expired_percentages_even_on_an_open_page(self):
        from hub.metering import parse_codex
        week = parse_codex({"rateLimits": {"primary": {"windowDurationMins": 10080, "usedPercent": 87}}})[0]["minutes"]
        out = self.run_js(
            ["usage.js", "usage-sums.js", "ui.js", "lang.js"],
            {"rules.js": "export const paintSessions=()=>{};", "load.js": "export const fillOf=()=>'';",
             "targets.js": "export const targets=[{id:'host',title:'Host',kind:'controller'}];"},  # The public form of the page asks for it.
            """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),checks=[];
            globalThis.setInterval=fn=>checks.push(fn);
            let now=1000;
            Date.now=()=>now*1000;
            const {usagePage}=await import("./usage.js"),{tick}=await import("./ui.js");
            const account=reset=>({at:900,windows:[{label:"Week",used:87,reset,until:reset}]});
            const data={now,at:900,providers:{},accounts:{codex:"Codex",claude:"Claude","grok-xai":"Grok"},
              sources:{},hours:{},minutes:{},hide:["deepseek"],
              limits:{codex:account(1000),claude:account(1020),"grok-xai":account(1020)}};
            data.limits.claude.windows[0]={...account(1020).windows[0],label:"Weekly",minutes:WEEK_MINS,baseAt:-20000,baseUsed:10};
            data.sources.claude={at:900,since:-18000,samples:3,totals:{Maps:17}};
            data.hours.claude={Maps:[[0,17]]};
            const root=usagePage(data,()=>{});
            doc.body.append(root);
            const read=()=>[...root.querySelectorAll(".quota-grid .quota")].map(el=>el.querySelector("b").textContent);
            const forecast=()=>root.querySelector(".use-story").textContent.includes("13%");
            const before=read(),was=forecast();
            now=1020;tick();checks.forEach(fn=>fn());
            console.log(JSON.stringify([before,read(),root.querySelectorAll(".grok-reading").length,was,forecast()]));
            """.replace("WEEK_MINS", json.dumps(week)),
        )
        self.assertEqual(out, [["—", "13%", "13%"], ["—", "—", "—"], 1, True, False])

    def test_floating_chat_fits_between_landscape_insets(self):
        measure = extract_function((STATIC/"floating.js").read_text(), "measureBars")
        out = self.run_js([], {}, measure+"""
          const GAP=10,BARS="",high=()=>390,seenAt=()=>[],document={body:{}},box={parentElement:document.body};
          let innerWidth,inset;
          const header={getBoundingClientRect:()=>({bottom:46,left:inset,right:innerWidth-inset,width:innerWidth-2*inset})};
          const sizes=[[844,47],[932,59],[768,0],[1440,0],[2560,0]];
          console.log(JSON.stringify(sizes.map(size=>{
            [innerWidth,inset]=size;
            const area=measureBars()();
            return [area.left,area.left+area.width];
          })));
        """)
        self.assertEqual(out, [[57, 787], [69, 863], [10, 758], [10, 1430], [10, 2550]])

    def test_group_waits_for_lower_rows_and_stops_on_close(self):
        out = self.run_js(["ultra-viewer.js", "lang.js", "ui.js"], {
            "floating.js": "export const sayThis=()=>'';", "shown.js": "export const toRead=String;",
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),calls=[],waiting=new Set();
            doc.body.innerHTML='<dialog id="viewer"></dialog>';
            const dialog=doc.querySelector("#viewer");
            let see,closed=false;
            globalThis.innerWidth=390;
            globalThis.IntersectionObserver=class {
              constructor(fn){see=fn;}
              observe(node){waiting.add(node);}
              unobserve(node){waiting.delete(node);}
              disconnect(){closed=true;}
            };
            const {viewer}=await import("./ultra-viewer.js");
            const history=["old","new"].map(pin=>({pin,images:[0,1,2,3]}));
            viewer({history,title:"Check"},"new",async(_,row)=>{calls.push(row.pin+row.image);return new Blob();});
            calls.length=0;
            dialog.querySelector('[data-mode="group"]').onclick();
            const first=calls.slice(),rows=[...waiting].map(target=>({target,isIntersecting:true}));
            see?.(rows.slice(0,2));
            dialog.close();
            see?.(rows.slice(2));
            console.log(JSON.stringify([first,calls,closed]));
        """)
        first = ["old0", "new0", "old1", "new1"]
        self.assertEqual(out, [first, first+["old2", "new2"], True])

    def test_conflicting_delivery_viewer_can_close(self):
        out = self.run_js(
            ["ultra-viewer.js", "lang.js", "ui.js"],
            {"floating.js": "export const sayThis=()=>'';", "shown.js": "export const toRead=t=>String(t);"},
            """
            import {installGlobals} from "./dom.js";
            const doc = installGlobals();
            doc.body.innerHTML = '<dialog id="viewer"></dialog>';
            const dialog = doc.querySelector("#viewer");
            const {viewer} = await import("./ultra-viewer.js");
            const conflicting = {id: "T1", title: "Hero", space: "art", history: [{pin: "p1", conflict: true}]};

            viewer(conflicting, "p1", () => {}, null);
            const openAfterConflict = dialog.open;
            const dismiss = dialog.querySelector("#dismiss");
            const dismissLabel = dismiss?.textContent || "";
            const hasOnclose = typeof dialog.onclose === "function";
            const hasBackdropHandler = typeof dialog.onclick === "function";

            // Clicking inside content must not close via backdrop handler.
            const span = dialog.querySelector("span");
            dialog.onclick?.({target: span});
            const staysOpenOnChild = dialog.open;

            // Close button closes and runs onclose cleanup.
            dismiss?.onclick?.();
            const closedByButton = !dialog.open && dialog.innerHTML === "" && dialog.onclick === null;

            // Backdrop click closes and cleans up.
            viewer(conflicting, "p1", () => {}, null);
            dialog.onclick?.({target: dialog});
            const closedByBackdrop = !dialog.open && dialog.innerHTML === "" && dialog.onclick === null;

            // Subsequent non-conflict viewer does not inherit backdrop handler.
            viewer({id: "T1", title: "Hero", space: "art", history: [{pin: "p2", batch: "b1", version: "v1", images: [], models: [], views: []}]}, "p2", () => {}, null);
            const normalBackdropHandler = dialog.onclick;
            console.log(JSON.stringify({openAfterConflict, dismissLabel, hasOnclose, hasBackdropHandler, staysOpenOnChild, closedByButton, closedByBackdrop, normalBackdropHandler}));
            """,
        )
        self.assertEqual(out, {
            "openAfterConflict": True,
            "dismissLabel": "Close",
            "hasOnclose": True,
            "hasBackdropHandler": True,
            "staysOpenOnChild": True,
            "closedByButton": True,
            "closedByBackdrop": True,
            "normalBackdropHandler": None,
        })

    def test_lost_swipe_capture_releases_the_list_without_hiding_the_row(self):
        out = self.run_js(["putaway.js"], {}, """
import {pushable} from "./putaway.js";
globalThis.addEventListener=globalThis.setTimeout=()=>{};
const hooks={},busy=[],done=[];
const row={isConnected:true,clientWidth:200,dataset:{key:"one",set:"first"},setPointerCapture(){},
  classList:{add(){},remove(){}},style:{}};
const child={closest:s=>s===".putaway"?row:null};
pushable({addEventListener:(type,fn)=>hooks[type]=fn},{row:".putaway",busy:b=>busy.push(b),done:(k,id)=>done.push([k,id])});
const fire=(type,target=child,clientX=0,pointerId=1)=>hooks[type]?.({type,target,clientX,clientY:0,pointerId,isPrimary:true,button:0});
fire("pointermove",child,120);
fire("pointerdown");fire("pointermove",child,120,2);fire("pointerup",row);
fire("pointerdown");fire("pointermove",child,120);
fire("lostpointercapture",child); // Implicit capture moves from the child to the row.
const moving=row.style.transform;
fire("lostpointercapture",row);
const reset=[row.style.transform,row.style.opacity,busy.at(-1)];
fire("pointerup",row);
fire("pointerdown");fire("pointermove",child,120);fire("pointerup",row);
console.log(JSON.stringify({busy,done,moving,reset}));
""")
        self.assertEqual(out, {"busy": [True, False, True, False], "done": [["one", "first"]],
                               "moving": "translateX(120px)", "reset": ["", "", False]})

    def test_3d_model_rotates_with_touch_pointer_drag(self):
        out = self.run_js(
            ["ultra-viewer.js", "lang.js", "ui.js"],
            {"floating.js": "export const sayThis=()=>'';", "shown.js": "export const toRead=t=>String(t);"},
            """
            import {installGlobals, settle} from "./dom.js";
            const doc = installGlobals();
            doc.body.innerHTML = '<dialog id="viewer"></dialog>';
            const angles = [];
            doc._getContext = (_canvas, kind) => {
              if (kind !== "webgl2") return null;
              return {
                VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
                DEPTH_TEST: 5, ARRAY_BUFFER: 6, ELEMENT_ARRAY_BUFFER: 7, FLOAT: 8,
                STATIC_DRAW: 9, TRIANGLES: 10, COLOR_BUFFER_BIT: 11, DEPTH_BUFFER_BIT: 12,
                getExtension: () => ({loseContext() {}}),
                createProgram: () => ({}), createShader: () => ({}), shaderSource() {},
                compileShader() {}, getShaderParameter: () => true, attachShader() {},
                deleteShader() {}, linkProgram() {}, getProgramParameter: () => true,
                useProgram() {}, enable() {}, createVertexArray: () => ({}), bindVertexArray() {},
                createBuffer: () => ({}), bindBuffer() {}, bufferData() {},
                getAttribLocation: () => 0, enableVertexAttribArray() {}, vertexAttribPointer() {},
                clear() {}, getUniformLocation: (_p, name) => name,
                uniform4f() {}, uniform2f(loc, a, b) { if (loc === "angles") angles.push([Number(a.toFixed(4)), Number(b.toFixed(4))]); },
                drawArrays() {}, drawElements() {},
              };
            };
            function makeGLB() {
              let json = JSON.stringify({
                buffers: [{byteLength: 36}],
                bufferViews: [{buffer: 0, byteOffset: 0, byteLength: 36}],
                accessors: [{bufferView: 0, componentType: 5126, count: 3, type: "VEC3", min: [0, 0, 0], max: [1, 1, 0]}],
                meshes: [{primitives: [{attributes: {POSITION: 0}}]}],
              });
              while (json.length % 4) json += " ";
              const jBytes = new TextEncoder().encode(json), n = jBytes.byteLength, total = 28 + n + 36;
              const buf = new ArrayBuffer(total), v = new DataView(buf);
              v.setUint32(0, 0x46546c67, true); v.setUint32(4, 2, true); v.setUint32(8, total, true);
              v.setUint32(12, n, true); v.setUint32(16, 0x4e4f534a, true);
              new Uint8Array(buf, 20, n).set(jBytes);
              v.setUint32(20 + n, 36, true); v.setUint32(24 + n, 0x004e4942, true);
              new Float32Array(buf, 28 + n, 9).set([0, 0, 0, 1, 0, 0, 0, 1, 0]);
              return buf;
            }
            const {viewer} = await import("./ultra-viewer.js");
            const task = {id: "T1", title: "Cube", space: "art", history: [{pin: "p1", batch: "b1", version: "v1", images: [], models: [0], views: []}]};
            viewer(task, "p1", async () => makeGLB(), null);
            doc.querySelector('#viewer [data-mode="model"]').onclick();
            await settle();

            const stage = doc.querySelector("#stage"), canvas = stage.querySelector("canvas");
            const hint = stage.querySelector("p")?.textContent || "";
            const initial = angles.at(-1);

            // Touch pointermove has movementX === 0 and movementY === 0 on iOS Safari and Android Chrome.
            canvas.onpointerdown({isPrimary: true, button: 0, pointerId: 1, clientX: 100, clientY: 200});
            canvas.onpointermove({isPrimary: true, pointerId: 1, clientX: 150, clientY: 230, movementX: 0, movementY: 0});
            const afterTouch = angles.at(-1);

            // Secondary finger must not hijack rotation.
            canvas.onpointerdown({isPrimary: false, button: 0, pointerId: 2, clientX: 10, clientY: 10});
            canvas.onpointermove({isPrimary: false, pointerId: 2, clientX: 90, clientY: 90, movementX: 0, movementY: 0});
            const afterSecond = angles.at(-1);

            // Lifting primary finger stops rotation.
            canvas.onpointerup?.({pointerId: 1});
            canvas.onpointermove({isPrimary: true, pointerId: 1, clientX: 250, clientY: 330, movementX: 0, movementY: 0});
            const afterRelease = angles.at(-1);

            console.log(JSON.stringify({loaded: hint.startsWith("Drag to rotate"), initial, afterTouch, afterSecond, afterRelease}));
            """,
        )
        self.assertEqual(out, {
            "loaded": True,
            "initial": [0, 0],
            "afterTouch": [0.5, 0.3],
            "afterSecond": [0.5, 0.3],
            "afterRelease": [0.5, 0.3],
        })

    def test_task_match_keeps_a_fixed_date_on_a_page_left_open(self):
        source = (STATIC/"reports.js").read_text()
        align = source[source.index("const clock="):source.index("const go=")] + source[source.index("const FEW="):]
        out = self.run_js(["lang.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),body=doc.createElement("div");
            const {formats,tr,zh}=await import("./lang.js");
            const at=new Date(2026,11,31,23,59)/1000;
            globalThis.Date=class extends Date{constructor(...args){super(...(args.length?args:[at*1000]));}};
            const api=async()=>({messages:[{id:1,text:"Test",tasks:[],at}],others:{total:0}});
            const when=t=>formats.exact.format(t*1000),targets=[],esc=String,ownFirst=String;
            """ + align + """
            await alignment(body,["host"],{projects:{host:"Hub"}});
            console.log(JSON.stringify(body.querySelector("time").textContent));
        """)
        self.assertIn("2026", out)

    def test_usage_slot_separates_the_two_one_oclocks(self):
        slot = extract_function((STATIC/"usage.js").read_text(), "slot")
        out = self.run_js(["lang.js", "usage-sums.js"], {}, """
            process.env.TZ="America/Los_Angeles";
            const {clock}=await import("./usage-sums.js");
            const hourly=()=>true;
            """ + slot + """
            const marks=[8,9,10].map(h=>Date.UTC(2027,10,7,h)/1000);
            console.log(JSON.stringify(slot({key:"24h",marks,now:marks[2]},0).split("–")));
        """)
        self.assertEqual(len(out), 2)
        self.assertNotEqual(*out)

    def test_notes_and_answers_cross_new_year_together(self):
        stamps = self.run_js(["timeline.js", "lang.js"], {
            "ui.js": "export const explainTerms=()=>null;",
            "pieces.js": "export const pieces=()=>({arrange(){},note(){}});",
            "media.js": "export const words=String,richText=()=>{};",
            "shown.js": "export const other=String,ownFirst=String,ownRest=String,whenShown=()=>{};",
        }, """
            import {installGlobals,fakeTimers} from "./dom.js";
            const doc=installGlobals(),log=doc.createElement("div"),timers=fakeTimers();
            doc.body.append(log);
            log.innerHTML='<div class="welcome"></div>';
            log.insertBefore=node=>log.append(node);
            let now=new Date(2026,11,31,23,59).getTime();
            Date.now=()=>now;
            const {timeline}=await import("./timeline.js");
            const feed=timeline(log,doc.createElement("button"));
            feed.page({turns:[{id:"1",messages:[false,true].map((final,id)=>({
              id,role:"agent",text:"Update",at:now,final
            }))}]});
            const stamps=()=>Array.from(log.querySelectorAll("time"),t=>t.textContent);
            const before=stamps();
            now+=120000;
            timers.flush();
            console.log(JSON.stringify([before,stamps()]));
        """)
        self.assertEqual(stamps[0], ["23:59"]*2)
        self.assertEqual(len(stamps[1]), 2)
        for stamp in stamps[1]:
            self.assertIn("2026", stamp)

    def test_reconnect_replaces_changed_chat_thumbnail(self):
        out = self.run_js(["timeline.js", "lang.js"], {
            "ui.js": "export const explainTerms=()=>null;",
            "pieces.js": "export const pieces=()=>({arrange(){},note(){}});",
            "media.js": "export const words=String,richText=(_,text,[file])=>seen.push(file.id);",
            "shown.js": "export const other=String,ownFirst=String,ownRest=String,whenShown=()=>{};",
        }, """
            import {installGlobals,fakeTimers} from "./dom.js";
            const doc=installGlobals(),log=doc.createElement("div");
            fakeTimers();
            globalThis.seen=[];
            log.innerHTML='<div class="welcome"></div>';
            log.insertBefore=node=>log.append(node);
            const {timeline}=await import("./timeline.js");
            const feed=timeline(log,doc.createElement("button"));
            for(const change of [{revision:"a"},{revision:"a"},{revision:"b"},{gone:true},{revision:"c"}]){
              const files=[{name:"a.png",key:"same",image:true,...change}];
              feed.page({turns:[{id:"1",messages:[{id:"1",role:"agent",by:"hub",text:"Image",files}]}]});
            }
            console.log(JSON.stringify(seen));
        """)
        self.assertEqual(len(out), 4)
        self.assertEqual(len(set(out)), 4)

    def test_thumbnail_recovers_when_the_body_breaks_after_headers(self):
        out = self.run_js(["thumbs.js", "lang.js"], {}, r"""
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),watchers=[],errors=[];
            process.on("unhandledRejection",e=>errors.push(e.message));
            globalThis.IntersectionObserver=class{constructor(fn){watchers.push(fn);} observe(){} unobserve(){}};
            globalThis.setTimeout=fn=>queueMicrotask(fn);
            URL.createObjectURL=()=>"blob:ok";
            const {thumbs}=await import("./thumbs.js");
            let tries=0;
            const ask=async()=>({ok:true,blob:async()=>{if(!tries++)throw Error("reset");return new Blob(["image"]);}});
            const preview=thumbs(doc.body,ask),file={name:"a.png",id:"1"};
            const tiny=preview.tiny(file,"x");
            doc.body.append(tiny);
            watchers[0]([{target:tiny,isIntersecting:true}]);
            await new Promise(done=>setImmediate(done));
            console.log(JSON.stringify({tries,url:preview.known(file),errors}));
        """)
        self.assertEqual(out, {"tries": 2, "url": "blob:ok", "errors": []})

    def test_picture_marks_follow_the_set_on_screen(self):
        put = extract_function((STATIC/"ultra.js").read_text(), "putAway")
        out = self.run_js(["pictures.js", "lang.js"], {
            "targets.js": 'export const targets=[{id:"host",title:"Host"}];',
            "ui.js": 'export const ago=()=>"",when=()=>"",esc=String,api=(...args)=>globalThis.__api(...args);',
            "shown.js": 'export const inChinese=()=>null,toRead=t=>t;',
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),frames=[],posts=[],seen=[];
            globalThis.requestAnimationFrame=fn=>frames.push(fn);
            const first={id:"s1",title:"One",rows:["Front"],columns:[{label:"Ref"}],cells:[[{width:1,height:1}]]};
            const api=globalThis.__api=async (path,method,fields)=>{
              if(method==="POST"){posts.push([path,fields]);return {};}
              return path==="pictures/host"?{sets:[first]}:first;
            };
            const store={host:{pictures:first}},projects={host:"Host"},rail=()=>{},load=async()=>{};
            let undo;
            const toast=(_,fn)=>{undo=fn;};
            const {tr}=await import("./lang.js");
            async """+put+"""
            const {picturesPage}=await import("./pictures.js");
            const open=()=>picturesPage({space:"host",seen:id=>seen.push(id),
              home:{away:()=>false,put:(away,id)=>putAway("host",away,id)}});
            await open(); // This page lost a race and was never mounted.
            const page=await open();doc.body.append(page);
            for(const fn of frames)fn();
            await Promise.resolve();
            const keep=page.querySelector(".picture-home"),saving=keep.onclick();
            if(!keep.disabled)throw Error("can hide twice");
            await saving;
            store.host.pictures={id:"s2",away:true};
            await undo();
            await page.querySelector(".picture-home").onclick();
            console.log(JSON.stringify({seen,posts,newAway:store.host.pictures.away}));
        """)
        self.assertEqual(out["seen"], ["s1"])
        self.assertEqual(out["posts"][0], ["pictures/host/s1", {"seen": True}])
        self.assertEqual(out["posts"][1], ["pictures/host/s1", {"away": True}])
        self.assertTrue(all(path == "pictures/host/s1" for path, _ in out["posts"]))
        self.assertTrue(out["newAway"])

    def test_enlarged_picture_viewer_shows_verdict_feedback(self):
        toast_fn = extract_function((STATIC/"ultra.js").read_text(), "toast")
        out = self.run_js(
            ["pictures.js", "lang.js"],
            {
                "ui.js": "export const ago=()=>'now', esc=s=>String(s??''), when=()=>'today'; export const api=(...a)=>globalThis.__api(...a);",
                "targets.js": "export const targets=[{id:'host',title:'Host'},{id:'art',title:'Art'}];",
                "shown.js": "export const inChinese=()=>null, toRead=t=>String(t??'');",
            },
            f"""
            import {{dispatch, fakeTimers, installGlobals}} from "./dom.js";
            const timers = fakeTimers();
            const doc = installGlobals();
            doc.body.innerHTML = '<dialog id="sheet"><div id="problem"></div></dialog><div id="toast" hidden><span></span><button id="undo" hidden></button></div><div id="toastLive" role="status"></div>';
            const $ = s => doc.querySelector(s), sheet = $("#sheet");
            const {{tr}} = await import("./lang.js");
            let toastId,liveId;
            {toast_fn}

            const set = {{id: "s1", title: "Lighting", at: 1700000000, rows: ["Front"],
              columns: [{{label: "Ref"}}, {{label: "V2"}}],
              cells: [[{{width: 100, height: 100}}, {{width: 100, height: 100}}]]}};
            globalThis.__api = async path => path === "pictures/art" ? {{sets: [{{id: "s1", title: "Lighting", at: 1700000000}}]}} : set;
            const {{picturesPage}} = await import("./pictures.js");
            let accept = true;
            const toasts = [];
            const page = await picturesPage({{
              space: "art", id: "s1",
              quote: () => accept, go() {{}}, toast: msg => toasts.push(msg), seen() {{}},
              home: {{away: () => false, put: async () => {{}}}},
            }});
            doc.body.append(page);

            // Open the enlarged picture viewer from cell (0, 0).
            dispatch(page.querySelector('[data-at="0,0"]'), "click");
            const viewer = doc.querySelector("dialog.picture-viewer");
            const status = viewer.querySelector(".picture-steps .picture-status");
            const statusRole = status?.getAttribute("role") || "";

            // Clicking Choose this shows feedback inside the viewer, not behind it in #toast.
            dispatch(viewer.querySelector('[data-verdict="Choose this"]'), "click");
            const onSuccess = status?.textContent || "";
            const toastsDuringViewer = toasts.length;

            // Moving to the next version clears the status line.
            dispatch(viewer.querySelector('[data-step="0,1"]'), "click");
            const afterMove = status?.textContent || "";

            // A full draft error is also visible inside the viewer and clears after timeout.
            accept = false;
            dispatch(viewer.querySelector('[data-verdict="Send back for changes"]'), "click");
            const onFull = status?.textContent || "";
            timers.flush(t => t.ms === 5500);
            const afterTimeout = status?.textContent || "";

            // Page-level toast (e.g. Discuss error inside a viewer) also surfaces in .picture-status,
            // and an earlier verdict timer must not wipe the newer toast before its own timer expires.
            accept = true;
            dispatch(viewer.querySelector('[data-verdict="Choose this"]'), "click");
            const verdictTimer = [...timers.pending.keys()].at(-1);
            toast("There is no such workspace, or it was closed.");
            const fromPageToast = status?.textContent || "";
            timers.flush(t => t.id === verdictTimer);
            const afterEarlierVerdictTimer = status?.textContent || "";
            timers.flush(t => t.ms === 5500);
            const afterPageToastTimeout = status?.textContent || "";

            // Grid verdict outside the viewer still uses the default toast callback.
            dispatch(page.querySelector('[data-column="1"]'), "click");
            const gridToast = toasts[0] || "";

            console.log(JSON.stringify({{statusRole, onSuccess, toastsDuringViewer, afterMove, onFull, afterTimeout, fromPageToast, afterEarlierVerdictTimer, afterPageToastTimeout, gridToast}}));
            """,
        )
        self.assertEqual(out["statusRole"], "status")
        self.assertEqual(out["onSuccess"], "Noted: Choose this")
        self.assertEqual(out["toastsDuringViewer"], 0)
        self.assertEqual(out["afterMove"], "")
        self.assertIn("too long or being sent", out["onFull"])
        self.assertEqual(out["afterTimeout"], "")
        self.assertEqual(out["fromPageToast"], "There is no such workspace, or it was closed.")
        self.assertEqual(out["afterEarlierVerdictTimer"], "There is no such workspace, or it was closed.")
        self.assertEqual(out["afterPageToastTimeout"], "")
        self.assertEqual(out["gridToast"], "Noted: Choose")
        css = (STATIC/"ultra.css").read_text()
        self.assertIn(".picture-status {flex-basis:100%;text-align:center;", css)
        self.assertIn(".picture-status:empty {display:none}", css)

    def test_film_retries_after_switching_characters_during_cooldown(self):
        out = self.run_js(
            ["film.js"],
            {"phone.js": "export const quiet=Promise.resolve(), sparing=()=>false, onFilms=()=>{};"},
            """
            import {fakeTimers, installGlobals, settle} from "./dom.js";
            const timers = fakeTimers();
            installGlobals();
            const counts = {claude: 0, codex: 0};
            let failClaude = true;
            const sheet = {fps: 12, characters: {
              claude: {idle: {file: "claude_idle.webp", frames: 4, loop: true}},
              codex: {idle: {file: "codex_idle.webp", frames: 4, loop: true}},
            }};
            globalThis.fetch = async url => {
              if (url === "/img/pet/pet.json") return {ok: true, json: async () => sheet};
              if (url.includes("claude_idle.webp")) {
                counts.claude++;
                return failClaude ? {ok: false} : {ok: true, blob: async () => ({})};
              }
              if (url.includes("codex_idle.webp")) {
                counts.codex++;
                return {ok: true, blob: async () => ({})};
              }
              return {ok: false};
            };
            globalThis.createImageBitmap = async () => ({width: 512, height: 256, close() {}});
            const canvas = {width: 128, height: 128, getContext: () => ({imageSmoothingQuality: "", clearRect() {}, drawImage() {}}), classList: {toggle() {}}};

            const {film} = await import("./film.js");
            const p = film(canvas, {watched: () => true, shown() {}});

            // Case 1: claude fails, switch to codex within 20 s, timer fires on codex, switch back later.
            await p.use("claude");
            const failedKnows = p.knows("idle"), failedPlaying = p.playing();
            await p.use("codex");
            failClaude = false;
            timers.flush(t => t.ms === 20000);
            await settle();
            const fetchedWhileOnCodex = counts.claude;
            await p.use("claude");
            const recoveredAfterReturn = {knows: p.knows("idle"), playing: p.playing(), fetches: counts.claude};

            // Case 2: claude fails, switch to codex and back to claude before 20 s, then timer fires while back on claude.
            const p2 = film(canvas, {watched: () => true, shown() {}});
            failClaude = true;
            const before2 = counts.claude;
            await p2.use("claude");
            await p2.use("codex");
            await p2.use("claude");
            const duringCooldown = {knows: p2.knows("idle"), playing: p2.playing(), fetches: counts.claude - before2};
            failClaude = false;
            timers.flush(t => t.ms === 20000);
            await settle();
            const recoveredInPlace = {knows: p2.knows("idle"), playing: p2.playing(), fetches: counts.claude - before2};

            console.log(JSON.stringify({failedKnows, failedPlaying, fetchedWhileOnCodex, recoveredAfterReturn, duringCooldown, recoveredInPlace}));
            """,
        )
        self.assertEqual(out, {
            "failedKnows": False,
            "failedPlaying": "",
            "fetchedWhileOnCodex": 1,
            "recoveredAfterReturn": {"knows": True, "playing": "idle", "fetches": 2},
            "duringCooldown": {"knows": False, "playing": "", "fetches": 1},
            "recoveredInPlace": {"knows": True, "playing": "idle", "fetches": 2},
        })

    def test_closed_links_and_report_history(self):
        source = (STATIC/"ultra.js").read_text()
        code = "\n".join(("async " if name in ("route", "settingsHere") else "") + extract_function(source, name)
                         for name in ("normalize", "go", "settingsHere", "route"))
        out = self.run_js([], {}, """
          const entries=[{hash:"#chat/host"}],location={get hash(){return entries[i].hash}};
          let i=0,current="",space="host",editor=null,epoch=0,card,previous="chat/host",dialog=false,finish;
          const history={get state(){return entries[i].state},
            replaceState(state,_,hash){entries[i]={state,hash:hash||location.hash}},
            pushState(state,_,hash){entries.splice(++i,Infinity,{state,hash})}};
          const targets=[{id:"host"},{id:"map"}],scopes=["host","map"],agents=new Map(),positions=new Map();
          const gathered=Promise.resolve(),initial=new Promise(r=>finish=r),grow=async()=>true;
          const noop=()=>{},settings=()=>dialog=true,sheet={},sidebar=noop,former=noop,pages={},chatPath=s=>"chat/"+s;
          const tools={host:{},map:{}},projects={},store={},sessionStorage={setItem:noop},LAST="last";
          const $=()=>({insertAdjacentHTML:noop}),floating={page:noop},view={replaceChildren:noop,append:noop};
          const remember=noop,background=noop,rail=noop,topic=noop,dispose=noop,setTimeout=noop,toast=noop;
          const tr=noop,agentFor=noop,standingIn=noop,chat=noop,decorateComposer=noop,panelBrief=noop,diskNotice=noop;
          const tasksPage=noop,icon=noop,tabName=noop,jump=noop,reportsPage=noop,states={},dashboard={},post=noop,permits={},api=noop,link=noop,taskDetail=noop;
        """ + code + """
          await route();
          await go("briefing");await go("task/map/A");i--;await route();
          const back=[space,previous];
          const pending=go("settings");await Promise.resolve();await Promise.resolve();
          await go("briefing/decide");finish();await pending;
          const lateDialog=dialog;
          await go("task/map/A");await go("tasks");await go("settings");
          await go("chat/host");i--;await route();
          const viaSettings=space;
          const closed=[];
          for(const path of ["chat/ink","task/ink/A"]){
            const before=i;await go(path);await Promise.resolve();
            closed.push([i-before,location.hash,current]);
          }
          console.log(JSON.stringify({back,viaSettings,lateDialog,closed}));
        """)
        self.assertEqual(out["closed"], [[1, "#chat/host", "chat/host"]]*2)
        self.assertEqual(out["back"], ["host", "chat/host"])
        self.assertFalse(out["lateDialog"])
        self.assertEqual(out["viaSettings"], "map")

    def test_delivery_keeps_its_task_marked(self):
        source = (STATIC/"ultra.js").read_text()
        room = source[source.index("const room=(route"):source.index("const hosted=", source.index("const room=(route"))]
        out = self.run_js([], {}, """
          const current="task/map/A/P",face=()=>"",esc=x=>x;
        """ + room + """
          console.log(JSON.stringify(["task/map/A","task/map/AB","task/ink/A"].map(path=>
            room(path,"A","",null).includes('aria-current="true"'))));
        """)
        self.assertEqual(out, [True, False, False])

    def test_late_brief_cannot_replace_newer_card_or_cache(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const briefs="):source.index("function briefPanel(")]
        out = self.run_js([], {}, """
          const current="chat/map",space="map",card=null,drawn=[],requests=[];
          const briefCard=()=>new Promise(r=>requests.push(html=>r({html:()=>html,data:{lines:{next:"A"}}})));
          const $=()=>({set innerHTML(v){drawn.push(v)}}),dispose=()=>{},renew=dispose,starter=String,whenShown=dispose;
        """ + code + """
          const first=panelBrief(space),second=panelBrief(space);
          requests[1]("new");await second;requests[0]("old");await first;await panelBrief(space);
          console.log(JSON.stringify(drawn));
        """)
        self.assertEqual(out, ["new", "new"])

    def test_switch_from_agent_to_project_uses_each_chat(self):
        route = extract_function((STATIC/"ultra.js").read_text(), "route")
        out = self.run_js([], {}, """
          const opened=[],location={},targets=[{id:"map"},{id:"ink"}],scopes=["host","map"];
          const agents=new Map([["ink",{id:"ink",parent:"map",title:"Ink"}]]);
          const normalize=()=>location.hash.slice(1),gathered=Promise.resolve(),positions=new Map();
          const tools={map:{},host:{}},projects={map:"Map"},store={},sessionStorage={setItem(){}},LAST="last";
          let current="",space="host",editor=null,epoch=0,card,previous;
          const noop=()=>{},$=()=>({}),floating={page:noop},view={replaceChildren:noop,append:id=>opened.push([space,id])};
          const remember=noop,background=noop,rail=noop,topic=noop,dispose=noop,setTimeout=noop,whenShown=noop;
          const tr=noop,agentFor=noop,standingIn=noop,chat=id=>id,decorateComposer=noop,panelBrief=noop,diskNotice=noop;
          async """ + route + """
          for(const target of ["ink","map"]){location.hash="#chat/"+target;await route();}
          console.log(JSON.stringify(opened));
        """)
        self.assertEqual(out, [["map", "ink"], ["map", "map"]])

    def test_closed_workspace_discuss_and_stranded_draft_do_not_throw(self):
        ultra = (STATIC/"ultra.js").read_text()
        prepare_fn = extract_function(ultra, "prepare")
        quote_fn = extract_function(ultra, "quote")
        out = self.run_js(
            ["floating.js", "asks.js", "lang.js", "spring.js", "touch.js"],
            {
                "targets.js": "export const targets=[{id:'host',name:'Host controller',title:'Host',kind:'controller'}];",
                "helper.js": """
                    export function startHelper() {
                      const root = document.createElement("div"); root.hidden = true;
                      return {root, paint(){}, place(){return null;}, rest(){}, inChats(){return false;}, head(){}, show(){}, done(){}, plain(){return true;}, settings(){}};
                    }""",
                "rules.js": "export const controllerStatus=()=>({state:'idle'}), linkFor=()=>null;",
                "ui.js": "export const ago=()=>'now', esc=s=>String(s??''), when=()=>'today', opt=(v,l)=>`<option value=\"${v}\">${l}</option>`, api=async()=>({asked:[],boards:[],decided:[],unread:[],hold:10});",
                "phone.js": "export const high=()=>800;",
                "shown.js": "export const called=t=>t.title, inChinese=()=>null, other=()=>'', ownFirst=t=>t, ownFold=()=>'', toRead=t=>String(t??'');",
                "dictation.js": "export const dictation=()=>({current:()=>false,start(){},stop(){}});",
                "prompts.js": "export const unturned=s=>s, promptSwitch=()=>[], tongue=()=>{}, tongueOf=()=>({kept:{pairs:[]}}), gate=()=>({});",
                "pictures.js": "export const gallery=()=>document.createElement('div');",
                "drafts.js": """
                    export const ready = Promise.resolve();
                    export const write = () => {};
                    export const forget = () => {};
                    export const all = () => [
                      ["decide/1", {choice: null, words: "old note", about: {space: "gone", seat: "gone", question: "Old?"}, tongue: {pairs: []}}],
                      ["decide/2", {choice: null, words: "host note", about: {space: "host", seat: "host", question: "Host?"}, tongue: {pairs: []}}],
                      ["decide/3", {choice: null, words: "agent note", about: {space: "host", seat: "host-art", question: "Art?"}, tongue: {pairs: []}}],
                    ];""",
            },
            f"""
            import {{dispatch, fakeTimers, installGlobals}} from "./dom.js";
            fakeTimers();
            const doc = installGlobals({{dataset: {{hub: "test"}}}});
            doc.body.innerHTML = '<header></header><main><div id="view"></div></main><div id="recording" hidden><a href="#chat"></a></div>';

            const panels = new Map();
            const hostPanel = doc.createElement("div");
            hostPanel.innerHTML = '<div class="dialogue"></div><small class="chat-info"></small><form class="composer"><textarea maxlength="100"></textarea><button id="mic" aria-pressed="false"></button></form>';
            panels.set("host", hostPanel);
            const panelOf = s => panels.get(s);
            const chat = s => panels.get(s) || doc.createTextNode("Unknown controller.");
            const decorateComposer = root => {{ root.querySelector(".composer"); }};
            const toasts = [], talked = [];
            const toast = msg => toasts.push(msg);

            const {{startFloating}} = await import("./floating.js");
            const floating = startFloating({{
              prepare: s => prepare(s),
              portrait: () => "", wears: () => "",
              quote: (s, line, now) => quote(s, line, now),
              go() {{}}, toast,
            }});
            {prepare_fn}
            {quote_fn}

            // Direct quote() and floating.talk() on a closed workspace return cleanly without throwing.
            const quoteClosed = quote("gone", "Report: ", true);
            floating.talk("gone");
            const openAfterClosedTalk = !doc.querySelector("#floating").hidden;

            // Clicking Discuss on a closed project's report shows the closed-workspace toast.
            const btn = doc.createElement("button");
            btn.dataset.to = "gone"; btn.dataset.say = "Report: ";
            doc.body.append(btn);
            dispatch(btn, "click");
            const closedToast = toasts.at(-1) || "";

            // Valid workspace still quotes normally.
            const quoteOpen = quote("host", "Hello", false);
            const hostValue = hostPanel.querySelector("textarea").value;

            // Stranded drafts only render "Put it into the chat" for live projects or live agents.
            const {{asksPage}} = await import("./asks.js");
            const body = doc.createElement("div");
            doc.body.append(body);
            await asksPage(body, {{
              space: "", projects: {{host: "Host"}},
              name: id => id === "host" ? "Host" : id + " (closed)",
              agent: seat => seat === "host-art" ? " · Art" : "",
              link: () => "", post: async () => {{}}, toast, count() {{}}, native: () => 0, openNative() {{}},
              say: seat => {{ talked.push(seat); return true; }},
            }});
            const tellFor = key => !!body.querySelector(`[data-gone="${{key}}"] [data-tell]`);
            console.log(JSON.stringify({{
              quoteClosed, openAfterClosedTalk, closedToast, quoteOpen, hostValue,
              tellClosed: tellFor("1"), tellHost: tellFor("2"), tellAgent: tellFor("3"),
            }}));
            """,
        )
        self.assertEqual(out, {
            "quoteClosed": False,
            "openAfterClosedTalk": False,
            "closedToast": "There is no such workspace, or it was closed.",
            "quoteOpen": True,
            "hostValue": "Hello",
            "tellClosed": False,
            "tellHost": True,
            "tellAgent": True,
        })

    def test_shown_keeps_code_indent_and_separates_chats(self):
        calls = self.run_js(["shown.js", "lang.js"], {"ui.js": "export const esc=String;", "targets.js": "export const targets=[];"}, """
            import {fakeTimers, installGlobals, settle} from "./dom.js";
            const timers = fakeTimers(), calls = [];
            installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            globalThis.fetch = async (_,opts) => {
              const {about,texts} = JSON.parse(opts.body);
              calls.push([about,texts]);
              return {ok:true,json:async()=>({texts:texts.map(()=>"done")})};
            };
            const {inChinese} = await import("./shown.js");
            inChinese("    build local target\\n\\nRead the output below.", "private");
            inChinese("Read the next report.", "work");
            timers.flush(t=>t.ms===50);
            await settle();
            console.log(JSON.stringify(calls));
        """)
        self.assertCountEqual(calls, [["private", ["    build local target\n\nRead the output below."]], ["work", ["Read the next report."]]])

    def test_small_chat_reload_keeps_this_tabs_recipient(self):
        source = (STATIC/"floating.js").read_text()
        init = source[source.index("const spot="):source.index("const fresh=")]
        out = self.run_js([], {}, """
          const store=()=>({getItem(){return this.value},setItem(k,value){this.value=value}});
          const KEY="float",localStorage=store(),first=store(),second=store(),find=id=>["host","map"].includes(id);
          function tab(sessionStorage){
        """ + extract_function(source, "read") + init + extract_function(source, "keep") + extract_function(source, "open") + """
            function place(){}
            return {open,keep,recipient:()=>live.open?spot.target:""};
          }
          const a=tab(first),b=tab(second);
          a.open("map");
          b.keep();
          const afterPage=tab(first).recipient();
          b.open("host");
          console.log(JSON.stringify([afterPage,tab(first).recipient(),tab(second).recipient()]));
        """)
        self.assertEqual(out, ["map", "map", "host"])

    def test_original_chinese_toggle_works_in_mini_chat_over_viewer(self):
        out = self.run_js(
            ["shown.js", "lang.js", "floating.js", "spring.js", "touch.js"],
            {
                "targets.js": "export const targets=[{id:'host',name:'Host controller',title:'Host',kind:'controller'},{id:'map',name:'Map',kind:'controller'}];",
                "helper.js": """
                    export function startHelper() {
                      const root = document.createElement("div"); root.hidden = true;
                      return {root, paint(){}, place(){return null;}, rest(){}, inChats(){return false;}, head(){}, show(){}, done(){}, plain(){return true;}, settings(){}};
                    }""",
                "rules.js": "export const controllerStatus=()=>({state:'idle'}), linkFor=()=>null;",
                "ui.js": "export const esc=s=>String(s??''), opt=(v,l)=>`<option value=\"${v}\">${l}</option>`;",
                "phone.js": "export const high=()=>800;",
            },
            """
            import {dispatch, fakeTimers, installGlobals, settle} from "./dom.js";
            const timers = fakeTimers();
            const doc = installGlobals({lang: "zh-CN", dataset: {shown: "zh", hub: "test"}});
            globalThis.fetch = async url => {
              if (url === "/controller/shown") return {ok: true, json: async () => ({texts: ["translated reply"]})};
              return {ok: false};
            };

            const {whenShown, other} = await import("./shown.js");
            const {startFloating} = await import("./floating.js");

            doc.body.innerHTML = '<header></header><main><div id="view"></div></main><div id="recording" hidden><a href="#chat"></a></div>';
            const dialog = doc.createElement("dialog");
            dialog.className = "picture-viewer";
            doc.body.append(dialog);
            let dialogClicks = 0;
            dialog.onclick = () => { dialogClicks++; };
            dialog.showModal();

            const chatRoot = doc.createElement("div");
            chatRoot.innerHTML = '<div class="dialogue"><div class="bubble agent"><div class="body"></div></div></div><small class="chat-info"></small><form class="composer"><textarea></textarea><button id="mic" aria-pressed="false"></button></form>';
            const body = chatRoot.querySelector(".body");
            whenShown(body, "Hello world from agent", "host", text => { body.textContent = text; }, {item: "chat/host/m1", now: true});
            body.insertAdjacentHTML("afterend", other("chat/host/m1"));

            const floating = startFloating({
              prepare: () => chatRoot, portrait: () => "", wears: () => "", quote: () => true, go() {}, toast() {},
            });
            floating.talk("host");

            // Deliver translation from /controller/shown.
            timers.flush(t => t.ms === 50);
            await settle();

            const box = doc.querySelector("#floating");
            const reparented = box.parentElement === dialog;
            const turn = box.querySelector("[data-turn]");
            const before = body.textContent;
            const labelBefore = turn.textContent;

            // Clicking Original/Chinese toggles the reply without leaking the click to the viewer dialog.
            dispatch(turn, "click");
            const afterFirst = body.textContent;
            const labelSwitched = turn.textContent !== labelBefore;
            const clicksAfterFirst = dialogClicks;

            dispatch(turn, "click");
            const afterSecond = body.textContent;
            const labelRestored = turn.textContent === labelBefore;
            const clicksAfterSecond = dialogClicks;
            chatRoot.querySelector("#mic").setAttribute("aria-pressed","true");
            floating.talk("map");
            const recordingIn = box.dataset.space;

            console.log(JSON.stringify({recordingIn, reparented, before, afterFirst, labelSwitched, clicksAfterFirst, afterSecond, labelRestored, clicksAfterSecond}));
            """,
        )
        self.assertEqual(out, {
            "recordingIn": "host", "reparented": True,
            "before": "translated reply",
            "afterFirst": "Hello world from agent",
            "labelSwitched": True,
            "clicksAfterFirst": 0,
            "afterSecond": "translated reply",
            "labelRestored": True,
            "clicksAfterSecond": 0,
        })

    def test_find_room_handles_fractional_viewport_bounds_with_empty_walls(self):
        out = self.run_js(
            ["spring.js", "touch.js", "lang.js"],
            {},
            """
            import {installGlobals} from "./dom.js";
            installGlobals();
            const {findRoom} = await import("./spring.js");
            const size = {girl: {w: 96, h: 96}, top: 24};
            const cases = [
              [{x: 200, y: 600}, {l: 4, t: 4, r: 386, b: 679.67}],
              [{x: 0, y: 0}, {l: 4.3, t: 4.2, r: 385.7, b: 679.8}],
              [{x: 999, y: 999}, {l: 4.3, t: 4.2, r: 385.7, b: 679.8}],
              [{x: 10, y: 10}, {l: 4.3, t: 4.2, r: 50.2, b: 80.7}],
            ];
            console.log(JSON.stringify(cases.map(([want, area]) => findRoom(want, size, [], area))));
            """,
        )
        self.assertEqual([(r["x"], r["y"]) for r in out], [(200, 583), (5, 29), (289, 583), (5, 29)])


if __name__ == "__main__":
    unittest.main()
