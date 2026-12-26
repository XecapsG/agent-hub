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

    def test_quota_cards_drop_expired_percentages_even_on_an_open_page(self):
        from hub.metering import parse_codex
        week = parse_codex({"rateLimits": {"primary": {"windowDurationMins": 10080, "usedPercent": 87}}})[0]["label"]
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
            data.limits.claude.windows[0]={...account(1020).windows[0],label:WEEK_LABEL,baseAt:-20000,baseUsed:10};
            data.sources.claude={at:900,since:-18000,samples:3,totals:{Maps:17}};
            data.hours.claude={Maps:[[0,17]]};
            const root=usagePage(data,()=>{});
            doc.body.append(root);
            const read=()=>[...root.querySelectorAll(".quota-grid .quota")].map(el=>el.querySelector("b").textContent);
            const forecast=()=>root.querySelector(".use-story").textContent.includes("13%");
            const before=read(),was=forecast();
            now=1020;tick();checks.forEach(fn=>fn());
            console.log(JSON.stringify([before,read(),root.querySelectorAll(".grok-reading").length,was,forecast()]));
            """.replace("WEEK_LABEL", json.dumps(week)),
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
const fire=(type,target=child,clientX=0)=>hooks[type]?.({type,target,clientX,clientY:0,pointerId:1,isPrimary:true,button:0});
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
            await page.querySelector(".picture-home").onclick();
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

    def test_original_chinese_toggle_works_in_mini_chat_over_viewer(self):
        out = self.run_js(
            ["shown.js", "lang.js", "floating.js", "spring.js", "touch.js"],
            {
                "targets.js": "export const targets=[{id:'host',name:'Host controller',title:'Host',kind:'controller'}];",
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

            console.log(JSON.stringify({reparented, before, afterFirst, labelSwitched, clicksAfterFirst, afterSecond, labelRestored, clicksAfterSecond}));
            """,
        )
        self.assertEqual(out, {
            "reparented": True,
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
