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
    def test_phone_rail_and_header_actions(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const usualFold="):source.index('sunSwitch($("#sun")')]
        code += source[source.index('$("#shut").onclick'):source.index('$("#refresh").onclick=guarded')]
        out = self.run_js([], {}, """
          import {installGlobals} from "./dom.js";
          const doc=installGlobals(),events=[],narrow={matches:true},saved=null,space="map";
          const $=s=>doc.querySelector(s),record=v=>events.push(v);
          doc.body.innerHTML='<div class="find" hidden></div>'+["searchOpen","closeRail","cover","home",
            "briefs","pendingButton","manager","shut","pin","close","create"].map(id=>'<button id="'+id+'"></button>').join("");
          let pinned=false;
          globalThis.matchMedia=()=>({matches:true});
          const fold=record,go=record,sidebar=record,search=record,chatPath=s=>"chat/"+s,
            settings=()=>record("settings"),sheet={close:()=>record("closed"),addEventListener(){}},guarded=f=>f,
            chooseAgent=()=>record("choose"),tidyDialog=()=>{},briefPanel=visible=>record([visible,pinned]);
        """ + code + """
          for(const id of ["searchOpen","closeRail","cover","pendingButton","manager","pin","close","create"])$("#"+id).onclick();
          console.log(JSON.stringify(events));
        """)
        self.assertEqual(out, [False, True, False, False, "briefing/decide", "settings", [True, True], "closed", "choose"])

    def test_project_notices_survive_sleep_and_share_one_toast(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("let counted="):source.index("async function refreshBoards")]
        code += source[source.index("const WAITING="):source.index("async function settingsHere")]
        out = self.run_js([], {}, """
          import {installGlobals} from "./dom.js";
          installGlobals();
          let dashboard,ahead=0,stored="{}",visible="";
          const english=true,HUB="hub",projects={map:"Map"},tr=(s,v)=>v,say=String;
          const box={hidden:true},$=()=>box,toast=text=>{visible=text;box.hidden=false;};
          let modal=null;
          document.querySelector=s=>s==="#toast"?box:modal;
          const status=()=>{},diskNotice=status,awayNotice=status,follow=status,rail=status,arranged=0,arrange=()=>false;
          globalThis.localStorage={getItem:()=>stored,setItem:(k,v)=>stored=v};
          let opening=[{id:"map",state:"opening"}],stamp="one";
          const api=async(path,method,body,headers)=>headers["X-Have"]===stamp?{same:true}:{opening,stamp};
        """ + code + """
          await readDashboard();
          opening=[{id:"lake",title:"Lake",state:"failed",note:"Busy"}];stamp="two";
          document.hidden=true;
          await readDashboard();
          const shown=[visible];
          document.hidden=false;
          modal={open:true};
          await readDashboard();
          shown.push(visible);
          modal=null;
          for(let n=0;n<3;n++){
            visible="";box.hidden=true;
            await readDashboard();
            shown.push(visible);
          }
          console.log(JSON.stringify(shown));
        """)
        self.assertEqual(out, ["", "", "Lake", "Map", ""])

    def test_failed_project_does_not_repeat_without_storage(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const WAITING="):source.index("async function settingsHere")]
        out = self.run_js([], {}, """
          const english=true,HUB="hub",projects={},tr=String,say=String,document={querySelector:s=>s==="#toast"?{hidden:true}:null};
          let calls=0;
          const toast=()=>calls++;
        """ + code + """
          for(let i=0;i<3;i++)await opened([{id:"map",title:"Map",state:"failed",note:"Busy"}]);
          console.log(JSON.stringify(calls));
        """)
        self.assertEqual(out, 1)

    def test_project_retry_clears_only_its_failure(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const WAITING="):source.index("async function settingsHere")]
        out = self.run_js([], {}, """
          import {installGlobals,fakeTimers} from "./dom.js";
          fakeTimers();
          const doc=installGlobals(),english=true,HUB="hub",tr=String,say=String,sheet={};
          doc.body.innerHTML='<div id="toast" hidden><span></span><button id="undo"></button></div><div id="toastLive"></div>';
          const $=s=>doc.querySelector(s);
          let toastId,liveId;
        """ + extract_function(source,"toast") + code + """
          const row={id:"map",title:"Map",note:"Busy"};
          const fail=()=>opened([{...row,state:"failed"}]),retry=()=>opened([{...row,state:"opening"}]);
          await fail();
          const before=$("#toast").hidden;
          await retry();
          const after=$("#toast").hidden;
          await fail();
          toast("Other");
          await retry();
          console.log(JSON.stringify([before,after,$("#toast").hidden]));
        """)
        self.assertEqual(out, [False, True, False])

    def test_other_tab_announced_the_project_while_targets_loaded(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const WAITING="):source.index("async function settingsHere")]
        out = self.run_js([], {}, """
          const HUB="hub",projects={},tr=String,dashboard={opening:[]},document={querySelector:()=>null};
          let calls=0,stored=JSON.stringify({map:"opening"});
          const localStorage={getItem:()=>stored,setItem:(k,v)=>stored=v};
          const toast=()=>calls++,grow=async()=>{projects.map="Map";stored="{}";};
        """ + code + """
          await opened(dashboard.opening);
          console.log(JSON.stringify(calls));
        """)
        self.assertEqual(out, 0)

    def test_dashboard_clock_counts_and_first_project_failure(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("let counted="):source.index("async function refreshBoards")]
        code += source[source.index("const WAITING="):source.index("async function settingsHere")]
        out = self.run_js([], {}, """
          import {installGlobals} from "./dom.js";
          installGlobals();
          let dashboard,ahead=180;
          const english=true,HUB="hub",events=[],projects={},tr=s=>s[0],say=String,toast=()=>events.push(ahead);
          const api=async()=>({spaces:{host:{asks:1},map:{asks:2}},opening:[{state:"failed",id:"new",title:"New"}]});
          const status=()=>{},diskNotice=status,awayNotice=status,follow=status,rail=status,arranged=0,arrange=()=>false;
        """ + code + """
          for(ahead of [180,180,-181,-181,-181])await readDashboard();
          recount("asks",2,{map:2});
          console.log(JSON.stringify([events,dashboard.spaces]));
        """)
        self.assertEqual(out, [[180,-181],{"host":{"asks":0},"map":{"asks":2}}])

    def test_board_refresh_only_updates_open_controller_brief(self):
        source = (STATIC/"ultra.js").read_text()
        code = next(line for line in source.splitlines() if line.startswith("const liveMark="))
        out = self.run_js([], {}, """
          const store={},loads={},offline={},seen=[],card=null,space="host",current="chat/host";
          const chatPath=s=>"chat/"+s,panelBrief=s=>seen.push(s),rail=()=>draws++,status=()=>{};
          let draws=0;const $=()=>({value:"map"});
          const api=async()=>({rows:[],prefs:{}}),linkFor=s=>s==="host"?{link:"busy"}:null;
          const controllerStatus=()=>({state:"offline"}),desks={host:{},map:{}},readAt={},registering=()=>{};
        """ + code + "\nasync " + extract_function(source,"load") + """
          await load("map");await load("host");
          console.log(JSON.stringify([draws,seen,liveMark("host"),liveMark("map")]));
        """)
        self.assertEqual(out, [2,["host"],"working","off"])

    def test_explicit_host_chat_opens_accounts_when_alone(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const plain=!location.hash"):source.index("setInterval(()=>{if(!document.hidden)checkProviders()")]
        out = self.run_js([], {}, """
          const routes=[],current="chat/host",checkProviders=async()=>{},availability={alone:true};
          for(const hash of ["#chat/host","#tasks"]){
            const location={hash},go=path=>routes.push([hash,path]);
        """ + code + """
            await Promise.resolve();
          }
          console.log(JSON.stringify(routes));
        """)
        self.assertEqual(out, [["#chat/host","accounts"]])

    def test_ring_keyboard_and_reduced_motion(self):
        out = self.run_js(["ring.js", "sparks.js", "lang.js"], {}, """
          import {installGlobals,dispatch,fakeTimers,El} from "./dom.js";
          const doc=installGlobals(),girl=doc.createElement("button"),calm={matches:true};
          El.prototype.focus=function(){doc.activeElement=this;};
          fakeTimers();
          Object.defineProperty(El.prototype,"lastChild",{get(){return this.children.at(-1);}});
          globalThis.matchMedia=()=>calm;
          const {ring}=await import("./ring.js"),{burst}=await import("./sparks.js");
          const menu=ring({girl,face(){},opened(){},out:()=>20});
          doc.body.append(girl,menu.all);
          menu.paint([{id:"a",title:"A"},{id:"b",title:"B"}],"b");
          dispatch(girl,"keydown",{key:"ContextMenu"});
          const open=[menu.all.hidden,doc.activeElement.dataset.target];
          menu.unfold(false);
          burst("codex",1,1,3,50);
          console.log(JSON.stringify([...open,menu.all.hidden,doc.querySelectorAll("s").length]));
        """)
        self.assertEqual(out, [False, "b", True, 0])

    def test_scene_counts_only_playing_frames_and_ignores_old_errors(self):
        out = self.run_js(["scenes.js"], {
            "actor.js": "export const start=()=>({pause(){},resume(){},stop(){},stats:()=>({fps:30})});"
        }, """
          import {installGlobals} from "./dom.js";
          const doc=installGlobals(),box=doc.body;
          const {films,live}=await import("./scenes.js");
          let faults=0,ready;
          const loaded=new Promise(r=>ready=r);
          const events={shown:ready,failed:()=>faults++};
          const scene=live(box,{file:"./actor.js"},events);
          await loaded;
          const paused=scene.frames();
          scene.play();
          const playing=scene.frames();
          scene.stop();
          box.prepend=node=>box.append(node);
          const film=films(box,{file:"one"},events),video=box.querySelector("video");
          Object.assign(video,{pause(){},load(){},getVideoPlaybackQuality:()=>({})});
          video.onerror();
          const current=faults;
          film.stop();
          video.onerror();
          console.log(JSON.stringify([paused,playing,current,faults]));
        """)
        self.assertEqual(out, [None, [0, 1], 1, 1])

    def test_picture_only_lines_share_a_gallery(self):
        out = self.run_js(["media.js", "lang.js"], {"uploads.js":"export const uploads=null,readable=String;"}, r"""
          import {installGlobals} from "./dom.js";
          const doc=installGlobals(),rows=[];
          doc.createDocumentFragment=()=>doc.createElement("div");
          const {richText}=await import("./media.js");
          const files=["a","b"].map(key=>({key,image:true,link:key,name:key+".png"}));
          richText(doc.body,"![Front](a)\n![Back](b)",files,null,true,{
            row:items=>{rows.push(items.map(([file,label])=>[file.key,label]));return "row";}
          });
          console.log(JSON.stringify(rows));
        """)
        self.assertEqual(out, [[["a", "Front"], ["b", "Back"]]])

    def test_old_notices_keep_the_impact_and_action(self):
        from test_reports_dates import STUBS
        notice = self.run_js(["reports.js", "lang.js"], STUBS, """
          import {installGlobals,fakeTimers} from "./dom.js";
          installGlobals();
          fakeTimers();
          const {reportsPage}=await import("./reports.js"),{setApi}=await import("./ui.js");
          setApi(async()=>({items:[],unread:{}}));
          const issues=[{key:"spool",title:"Render jobs failed",impact:"Some output is missing",action:"Check the records"},
                        {key:"service/test",title:"N".repeat(300)+" failed",impact:"Work may stop",action:"Check the log"}];
          const root=await reportsPage({tab:"reports",projects:{host:"Hub"},issues,unread(){}});
          console.log(JSON.stringify([...root.querySelectorAll(".rp-old p")].map(p=>p.textContent)));
        """)
        self.assertIn("Some output is missing", notice[0])
        self.assertIn("Check the records", notice[0])
        self.assertIn("failed", notice[1])
        self.assertIn("Work may stop", notice[1])
        self.assertIn("Check the log", notice[1])
        self.assertLess(max(map(len, notice)), 140)

    def test_host_tasks_in_reports_and_task_menu(self):
        from test_reports_dates import STUBS
        menu = extract_function((STATIC/"ultra.js").read_text(), "taskMenu")
        out = self.run_js(["reports.js","lang.js"], STUBS, """
          import {installGlobals,fakeTimers} from "./dom.js";
          const doc=installGlobals();
          fakeTimers();
          const {reportsPage}=await import("./reports.js"),{setApi}=await import("./ui.js");
          const ids=["T207","196","Named work"];
          setApi(async()=>({items:[{id:7,space:"host",at:100,title:"Build",summary:"OK",pictures:[],
            tasks:ids.map(id=>({id,title:id}))}],unread:{}}));
          const root=await reportsPage({tab:"reports",projects:{host:"Hub"},issues:[],unread(){}});
          const paths=[...root.querySelectorAll(".rp-links [data-go]")].map(b=>b.dataset.go);
          const store={},guarded=f=>f,tr=()=>"",jump=path=>path;
          const menu=(_,html)=>({html,querySelector:()=>({})});
        """ + menu + """
          console.log(JSON.stringify([paths,ids.slice(0,2).map(id=>taskMenu({id,space:"host"}).html.includes("plan/"+id))]));
        """)
        self.assertEqual(out, [["task/host/T207","plan/196"],[False,True]])

    def test_old_report_and_mark_addresses(self):
        from test_reports_dates import STUBS
        out = self.run_js(["reports.js","lang.js"], STUBS, """
          import {installGlobals,fakeTimers,settle,El} from "./dom.js";
          const doc=installGlobals(), frames=[], notices=[];
          fakeTimers();
          globalThis.requestAnimationFrame=fn=>frames.push(fn);
          El.prototype.scrollIntoView=()=>{};
          El.prototype.getBoundingClientRect=function(){
            return {top:(this.dataset.report||this.dataset.message)==="196"?312:0};
          };
          const {reportsPage}=await import("./reports.js"),{setApi}=await import("./ui.js");
          setApi(async path=>{
            const id=path.includes("before")?196:207,next=id===196?null:id;
            return {items:[{id,space:"host",at:100,title:"Build",summary:"OK",tasks:[],pictures:[]}],
              messages:[{id,at:100,text:"Review",tasks:[]}],others:{total:0},next,unread:{}};
          });
          const tops=[], opened=[];
          for(const [tab,entry,only="host"] of [["reports","196"],["tasks","196"],["reports","195"],["reports","196","past"]]){
            const root=await reportsPage({tab,entry,only,projects:{host:"Hub"},issues:[],
              unread(){},toast:s=>notices.push(s)});
            doc.body.append(root);
            for(const fn of frames.splice(0))fn();
            await settle();
            tops.push(root.scrollTop);
            opened.push(!!root.querySelector(".rp-details")?.open);
          }
          console.log(JSON.stringify([tops,notices,opened]));
        """)
        self.assertEqual(out, [[300,300,0,0],["Nothing found","past (closed)"],[True,False,False,False]])

    def test_short_morning_and_result_first(self):
        from test_reports_dates import STUBS
        stubs = {**STUBS, "shown.js": """export const other=()=>"",ownFirst=s=>s,toRead=(s,a,h)=>h.kind?"":s,
          whenShown=(el,text,about,draw)=>{draw(text);if(about==="child")draw("Translated "+text);};""",
                 "media.js": 'export const preview=()=>{},richText=(el,text)=>{el.textContent=text;};'}
        out = self.run_js(["reports.js","lang.js"], stubs, r"""
          import {installGlobals,fakeTimers,El} from "./dom.js";
          const doc=installGlobals();
          fakeTimers();
          Object.defineProperty(El.prototype,"outerHTML",{set(v){this.insertAdjacentHTML("afterend",v);this.remove();}});
          const {reportsPage}=await import("./reports.js"),{placeOf,backTo}=await import("./places.js"),{setApi}=await import("./ui.js");
          const long="word ".repeat(100)+"end", part=p=>({kind:"part",part:p});
          const line=words=>({kind:"line",space:"host",words});
          const rows=[{kind:"name",space:"host",words:String.fromCodePoint(0x4e00).repeat(24)},part("done"),line("Printed "+long),
             {kind:"more",number:"12"},part("running"),line("Testing "+long),part("today"),line("Plan only"),
             part("waits"),{kind:"ask",number:"8",seat:"child",space:"host",words:"Which "+long},
             part("stuck"),line("No ink "+long),part("tried"),line("Earlier trial")];
          const item={space:"host",at:10,summary:"Three checks passed.\nProof is here.",title:"Press is ready",tasks:[],pictures:[]};
          setApi(async()=>({items:[{...item,id:9,morning:{day:"2026-02-03",rows}},
              {...item,id:8,tasks:[{id:"T1",title:"Press"}],links:[{name:"Open",kind:"page",to:"chat/host"}]},
              {...item,id:7,morning:{day:"2026-02-02",rows:[]}},
              {...item,id:6,morning:{day:"2026-02-01",rows:[part("quota"),
                {kind:"left",name:"Old",left:"0",old:true},{kind:"left",name:"Current",left:"3"}]}}],unread:{}}));
          const root=await reportsPage({tab:"reports",projects:{host:"Hub"},issues:[],unread(){}});
          doc.body.append(root);
          const [day,card,empty,low]=root.querySelectorAll("[data-report]");
          const short=day.querySelector(".rp-short"),details=day.querySelector("details"),body=card.querySelector("details");
          const first=short?.textContent||day.textContent;
          const before=!!details&&!details.open&&!!details.querySelector("summary")&&details.textContent.includes("Earlier trial");
          let restored=false;
          if(details){
            details.open=true;
            const saved=placeOf(root);
            details.open=false;
            await backTo(root,saved);
            restored=details.open;
          }
          console.log(JSON.stringify({first,before,restored,empty:empty.querySelector(".rp-short")?.textContent||"",
            risk:low.querySelector(".rp-short")?.textContent||"",
            ask:short?.querySelector("[data-go]")?.dataset.go,lead:card.firstElementChild.textContent,
            links:card.querySelectorAll("[data-go]").map(el=>el.dataset.go),
            order:card.children.map(c=>c.tagName),closed:!!body&&!body.open&&body.textContent.includes(item.summary)}));
        """)
        with self.subTest("morning"):
            self.assertLessEqual(len(out["first"].split()), 120)
            for words in ("Finished", "Running", "Waiting for you", "At risk"):
                self.assertIn(words, out["first"])
                self.assertIn(words, out["empty"])
            for words in ("Printed", "Testing", "12 more", "Translated Which", "No ink"):
                self.assertIn(words, out["first"])
            self.assertNotIn("Plan only", out["first"])
            self.assertIn("Current", out["risk"])
            self.assertNotIn("Old", out["risk"])
            self.assertEqual(out["ask"], "briefing/decide/host/8")
            self.assertTrue(out["before"] and out["restored"])
        with self.subTest("milestone"):
            self.assertEqual(out["lead"], "Press is ready")
            self.assertEqual(out["links"], ["chat/host", "task/host/T1"])
            self.assertEqual(out["order"][:4], ["h3", "div", "div", "details"])
            self.assertTrue(out["closed"])

    def test_return_to_the_same_task_after_rows_move(self):
        from test_reports_dates import STUBS
        out = self.run_js(["reports.js", "lang.js"], STUBS, """
          import {installGlobals} from "./dom.js";
          const doc=installGlobals(),root=doc.createElement("div");
          const {placeOf,backTo}=await import("./places.js");
          doc.body.append(root);
          root.className="workspace ov-page";
          root.innerHTML='<button class="ov-task" data-key="list/work/a"></button><button class="ov-task" data-key="list/work/b"></button>';
          root.getBoundingClientRect=()=>({top:50,bottom:450});
          const [a,b]=root.querySelectorAll("[data-key]");
          a.getBoundingClientRect=()=>({top:-30,bottom:40});
          b.getBoundingClientRect=()=>({top:40,bottom:110});
          root.scrollTop=200;
          const saved=placeOf(root);
          root.scrollTop=0;
          b.getBoundingClientRect=()=>({top:310,bottom:380});
          await backTo(root,saved);
          const after=root.scrollTop;
          b.remove();
          await backTo(root,saved);
          console.log(JSON.stringify([after,root.scrollTop]));
        """)
        self.assertEqual(out, [270, 200])

    def test_report_tab_summary_and_return_to_older_row(self):
        from test_reports_dates import STUBS
        out = self.run_js(["reports.js","lang.js"], STUBS, """
          import {installGlobals,fakeTimers} from "./dom.js";
          const doc=installGlobals();
          fakeTimers();
          const {reportsPage}=await import("./reports.js"),{backTo}=await import("./places.js"),{setApi}=await import("./ui.js");
          const calls=[];
          setApi(async path=>{
            calls.push(path);
            const id=calls.length===1?2:1;
            return {items:[{id,title:"Work",summary:"Done",at:100,space:"host",tasks:[],pictures:[]}],
              unread:{},next:id===2?2:null};
          });
          const root=await reportsPage({tab:"reports",projects:{host:"Host"},issues:[],unread(){}});
          doc.body.append(root);
          const tab=root.querySelector('.rp-tabs [aria-pressed="true"]').dataset.go;
          const summary=root.querySelector(".rp-gist").textContent;
          await backTo(root,{row:'[data-report="2"]',top:0,off:0,opened:[]});
          const first=calls.length;
          await backTo(root,{row:'[data-report="1"]',top:0,off:0,opened:[]});
          await backTo(root,{row:"",top:42,opened:[]});
          console.log(JSON.stringify([tab,summary,first,calls,root.scrollTop]));
        """)
        self.assertEqual(out, ["briefing/reports","Done",1,["reports","reports/before/2"],42])

    def test_weekly_pace_stays_within_one_week(self):
        pace = extract_function((STATIC/"usage.js").read_text(), "pace")
        out = self.run_js([], {}, """
          const forecast=()=>null,tr=s=>s[0],roundPercent=Math.round;
        """ + pace + """
          console.log(JSON.stringify([604801,604800,1,-1].map(reset=>!!pace({minutes:10080,used:25,reset},0))));
        """)
        self.assertEqual(out, [False, True, True, False])

    def test_host_projects_and_optional_render_queue(self):
        host = extract_function((STATIC/"ultra-host.js").read_text(), "hostView")
        out = self.run_js(["views.js","ui.js","lang.js","repos.js"], {
            "drafts.js":"export const formDraft=null;", "shown.js":"export const toRead=String;",
            "targets.js":"export const targets=[];"
        }, """
          import {installGlobals} from "./dom.js";
          installGlobals();
          const {server}=await import("./views.js");
          const {reposPage,wireRepos}=await import("./repos.js");
          const data={hardware:{mem:{},at:10,monitor:{set:false},boots:[],gpus:[]},queues:[],services:[]};
          const calls=[],usagePage=()=>document.createElement("div"),projects=(_,id)=>({html:id});
          const api=async(path,method,body,headers)=>{if(path==="usage")calls.push(headers);return data;};
          async """ + host + """
          for(const zone of ["America/Los_Angeles","Asia/Kathmandu"]){
            process.env.TZ=zone;
            await hostView("usage");
          }
          const result=await hostView("projects","New%20Map");
          const queues=[false,true].map(set=>server({...data,spool:{set,name:"Images",incoming:3,running:2,failed:1}}).includes("3 / 2 / 1"));
          console.log(JSON.stringify([result.root.textContent,queues,calls]));
        """)
        self.assertEqual(out, ["New Map",[False,True],[{"X-Short":"1"},{}]])

    def run_js(self, copy_files, stubs, script):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            page_words(root)
            (root/"dom.js").write_text(DOM_JS)
            for name in copy_files:
                shutil.copy(STATIC/name, root/name)
            if "reports.js" in copy_files:  # The links and the places of its rows.
                shutil.copy(STATIC/"places.js", root/"places.js")
            for name, content in stubs.items():
                (root/name).write_text(content)
            (root/"run.js").write_text(script)
            done = subprocess.run([shutil.which("node"), "run.js"], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    def test_owner_controls(self):
        out = self.run_js(["timeline.js", "chatlist.js", "lang.js"], {
            "ui.js": "export const answer=r=>r,patience=()=>null,ago=String,explainTerms=()=>null;",
            "pieces.js": "export const pieces=()=>({arrange(){},note(){}});",
            "media.js": "export const words=String,richText=(el,text)=>{el.textContent=text;};",
            "targets.js": 'export const targets=[{id:"first",kind:"controller",title:"First"}];',
            "shown.js": "export const toRead=String,other=String,ownFirst=String,ownRest=String,whenShown=()=>{};",
        }, """
            import {El,installGlobals,fakeTimers,settle} from "./dom.js";
            const doc=installGlobals(),log=doc.createElement("div"),calls=[];
            fakeTimers();
            El.prototype.after=function(el){this.parentNode.append(el);};
            globalThis.CustomEvent=class extends Event{constructor(name,options){super(name);this.detail=options.detail;}};
            globalThis.fetch=async(path,{body})=>{calls.push([path,JSON.parse(body)]);return {};};
            doc.body.append(log);log.innerHTML='<div class="welcome"></div>';log.insertBefore=node=>log.append(node);
            const {timeline}=await import("./timeline.js"),{askRemoval,bringBack}=await import("./chatlist.js");
            const feed=timeline(log,doc.createElement("button"),null,"Writer",null,"first");
            const owner={role:"owner",at:Date.now(),text:"sent to controller"};
            feed.page({turns:[{id:"m2",messages:[
                {...owner,id:"2",passed:{to:[{space:"host",title:"Hub",state:"there"}]}},
                {...owner,id:"3",takenBack:true,said:"Short receipt"}
            ]}]});
            await log.querySelector(".passed-on button").onclick();
            const box=doc.createElement("div"),remove=askRemoval(box,{name:"Reader",id:"reader",space:"first"});
            await settle();await box.querySelector("[data-leave]").onclick();
            if(await remove)await bringBack("reader");
            console.log(JSON.stringify([calls,!!log.querySelector(".passed-on button"),log.textContent.includes("Short receipt")]));
        """)
        self.assertEqual(out, [[["/controller/back", {"target":"first", "message":2, "to":"host"}],
                                *[["/controller/chats", {"target":"reader", "op":op}] for op in ("look", "remove", "back")]], False, True])

    def test_wallpaper_group_returns_with_its_only_picture(self):
        out = self.run_js(["backgrounds.js", "lang.js", "look.js"], {
            "ui.js": "export const esc=String,fold=(_,make)=>{globalThis.parts.push(make);return document.createElement('div');},api=async()=>({});",
            "motion.js": "export const moving=()=>{},allowed=()=>true;",
            "glass.js": "export const through=()=>({});",
            "phone.js": "export const askFilms=()=>{},onSun=()=>{},small=false,sunny=()=>false,wantsFilms=()=>true;",
        }, """
            import {installGlobals} from "./dom.js";
            installGlobals();
            globalThis.parts=[];
            const {index,save}=await import("./look.js");
            const picture=(id,who)=>({id,who,title:id,l:{v:1,x:50,y:50,ratio:1.5}});
            Object.assign(index,{pictures:[picture("sea",[]),picture("star",["Grok"])],defaults:{host:"sea"}});
            const {backgroundPanel}=await import("./backgrounds.js");
            const panel=backgroundPanel("host","Hub"),gallery=parts[0](),tabs=gallery.firstElementChild;
            const visible=()=>gallery.querySelector("[data-id]").dataset.id;
            tabs.onclick({target:tabs.querySelector('[data-group="Grok"]')});
            const picked=visible();
            save({gone:{star:true}});panel.sync();
            const fallback=visible();
            save({gone:{star:null}});panel.sync();
            console.log(JSON.stringify([picked,fallback,visible()]));
        """)
        self.assertEqual(out, ["star", "sea", "star"])

    def test_wallpaper_refresh_uses_new_drawing_and_ignores_old_fade(self):
        out = self.run_js(["backgrounds.js", "lang.js", "look.js"], {
            "ui.js": "export const esc=String,fold=()=>{},api=async()=>({choice:{}});",
            "motion.js": "export const moving=()=>{},allowed=()=>true;",
            "glass.js": "export const through=()=>({share:()=>0,strong:1});",
            "phone.js": "export const askFilms=()=>{},onSun=()=>{},small=false,sunny=()=>false,wantsFilms=()=>true;",
        }, """
            import {installGlobals,fakeTimers,settle} from "./dom.js";
            const doc=installGlobals(), timers=fakeTimers();
            doc.body.innerHTML='<div id="wall"></div>';
            const wall=doc.querySelector("#wall");
            wall.appendChild=node=>{wall.append(node);return node;};
            globalThis.getComputedStyle=()=>({fontSize:"16px",getPropertyValue:()=>"0",backgroundSize:"0",backgroundPosition:"0"});
            globalThis.Image=class {async decode(){}};
            const gallery=v=>({pictures:["sky","sea","hill"].map(id=>({id,l:{v}})),defaults:{host:"sky",a:"sea",b:"hill"}});
            globalThis.fetch=async()=>({ok:true,json:async()=>gallery(2)});
            const {index}=await import("./look.js");
            Object.assign(index,gallery(1));
            const {background,startBackgrounds}=await import("./backgrounds.js");
            const picture=()=>wall.style.getPropertyValue("--picture");
            background("host");await settle();
            const cached=picture();
            startBackgrounds(["host","a","b"]);await settle();
            timers.flush();await settle();
            const updated=picture();
            background("a");await settle();
            background("b");await settle();
            timers.flush();await settle();
            console.log(JSON.stringify([cached,updated,picture()]));
        """)
        for url, file in zip(out, ["sky-l.webp?v=1", "sky-l.webp?v=2", "hill-l.webp?v=2"], strict=True):
            self.assertIn(file, url)

    def test_workspace_shortcuts_title_and_unread_report(self):
        out = self.run_js(["switcher.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals(),nav=doc.body;
            nav.appendChild=function(node){this.append(node);return node;};
            const {startSwitcher}=await import("./switcher.js");
            const spaces=Array.from({length:10},(_,n)=>"map"+n);
            const titles=Object.fromEntries(spaces.map(id=>[id,id.toUpperCase()]));
            const bar=startSwitcher({nav,spaces,titles,short:{},face(){},about:id=>({reports:+(id==="map1"),fresh:false})});
            const row=doc.querySelector("#recent");
            row.appendChild=nav.appendChild;
            bar.show("map0");
            console.log(JSON.stringify([doc.querySelector("#switch b .full")?.textContent,row.firstChild.hasAttribute("data-new"),
                ...[8,9].map(i=>doc.querySelector("#space-map"+i).getAttribute("aria-keyshortcuts"))]));
        """)
        self.assertEqual(out, ["MAP0", True, "Alt+9", None])

    def test_codex_controller_label(self):
        out = self.run_js(["shift.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            const {dutyLine,writer}=await import("./shift.js");
            const show=dutyLine("map",{before:node=>doc.body.append(node)},()=>{},()=>{});
            const duty={holder:"codex",number:1,state:"on",offered:true,full:true};
            const draw=more=>{
              show({...duty,...more});
              const [,status,button]=doc.body.firstChild.children;
              return [status.textContent,button.textContent];
            };
            const history=["claude","codex"].map(by=>writer(by,"Map controller",true));
            console.log(JSON.stringify([draw({}),draw({full:false}),
              draw({holder:"claude",number:2}),history,writer("hub","Map controller",true)]));
        """)
        self.assertEqual(out[0], ["Controller · Codex · Full access", "Switch to Claude"])
        self.assertEqual(out[1], ["Controller · Codex · Current permissions not verified yet", "Switch to Claude"])
        self.assertEqual(out[2], ["Controller · Claude", "Switch to Codex"])
        self.assertEqual(out[3], ["Map controller · Claude", "Map controller · Codex"])
        self.assertNotIn("controller",out[4].lower())

    def test_shift_start_time_follows_the_holder(self):
        out = self.run_js(["shift.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            const {dutyLine}=await import("./shift.js"),{formats}=await import("./lang.js");
            const show=dutyLine("map",{before:node=>doc.body.append(node)},()=>{},()=>{});
            console.log(JSON.stringify(["codex","claude"].map((holder,i)=>{
                const since=1700000000+i*7200;
                show({holder,number:i+1,state:"on",offered:true,since});
                return doc.body.firstChild.children[1].textContent.includes(formats.day.format(since*1000));
            })));
        """)
        self.assertEqual(out, [True, True])

    def test_duty_line_appears_for_offered_chats_and_tracks_return(self):
        out = self.run_js(["shift.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            const {dutyLine}=await import("./shift.js");
            const show=dutyLine("map",{before:node=>doc.body.append(node)},()=>{},()=>{});
            const line=doc.body.firstChild;
            const step=(state,offered=true)=>{
                show({holder:"claude",number:2,state,offered});
                return line.hidden?null:line.children[1].textContent;
            };
            console.log(JSON.stringify([step("asked",false),step("asked"),step("on"),step("asked")]));
        """)
        self.assertIsNone(out[0])
        self.assertIn("…", out[1])
        self.assertNotIn("…", out[2])
        self.assertEqual(out[2], out[3])

    def test_git_tap(self):
        out = self.run_js(["repos.js", "lang.js", "ui.js"], {}, r"""
            import {installGlobals,dispatch,settle} from "./dom.js";
            const doc=installGlobals(),calls=[];
            const {reposPage,wireRepos}=await import("./repos.js");
            const row={title:"Map",files:["<img>"],marks:["one"],commits:[{id:"abcdef01",mark:"two",subject:"Next"}]};
            doc.body.innerHTML=reposPage({at:1,rest:[],rows:[row]});
            wireRepos(doc.body,async key=>{
              calls.push(key);
              if(key==="git/one")return {state:"unavailable"};
              return key==="git/two"?{files:["test"],marks:["three"]}:{text:"--- before\n+++ after\n-old\n+<img>\n",left:5,bytes:66};
            });
            for(const key of ["one","two","two/three"]){
              const box=doc.querySelector('[data-change="'+key+'"]');
              box.open=true;dispatch(box,"toggle");await settle();
            }
            console.log(JSON.stringify([calls,doc.querySelectorAll("img").length,doc.querySelector(".repo-add").textContent,
              doc.querySelector(".repo-del").textContent,doc.body.textContent.includes("66"),
              doc.querySelector(".repo-result").textContent.includes("repository")]));
        """)
        self.assertEqual(out, [["git/one","git/two","git/two/three"],0,"+<img>","-old",True,True])

    def test_git_hidden_count_without_filenames(self):
        out = self.run_js(["repos.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            const {reposPage}=await import("./repos.js");
            doc.body.innerHTML=reposPage({at:1,rest:[],rows:[{title:"Map",files:[],hidden:7,commits:[]}]});
            console.log(JSON.stringify(doc.querySelector(".repo-files")?.textContent||""));
        """)
        self.assertIn("7", out)

    def test_phone_starts_films_after_quiet_chat_or_timeout(self):
        out = self.run_js(["phone.js"], {}, """
            import {installGlobals,fakeTimers,settle} from "./dom.js";
            const doc=installGlobals(),timers=fakeTimers();
            globalThis.window=globalThis;
            let now=2000;
            globalThis.performance={now:()=>now,getEntriesByType:()=>[]};
            doc.documentElement.dataset.ready="1";
            doc.body.innerHTML='<div id="view"><div class="conversation"></div></div>';
            let ready=false;
            (await import("./phone.js")).quiet.then(()=>ready=true);
            await settle();
            const empty=ready;
            doc.querySelector(".conversation").innerHTML='<div class="bubble"></div>';
            timers.flush();await settle();
            const chat=ready;
            now=31000;delete doc.documentElement.dataset.ready;
            let late=false;
            (await import("./phone.js?late")).quiet.then(()=>late=true);
            await settle();
            console.log(JSON.stringify([empty,chat,late]));
        """)
        self.assertEqual(out, [False, True, True])

    def test_lane_leaving_one_chat_and_broken_direct_reader(self):
        out = self.run_js(["lane.js"], {}, """
            import {fakeTimers,settle} from "./dom.js";
            const timers=fakeTimers(),drops=[];
            let pipe;
            globalThis.fetch=async (url,options)=>{
                const body=JSON.parse(options.body);
                if(body.drop){drops.push(body.drop);return {};}
                if(body.lane)return new Response(new ReadableStream({start(c){pipe=c;c.enqueue(new TextEncoder().encode("\\n"));}}));
                return {status:202};
            };
            const {stream}=await import("./lane.js");
            const first=new AbortController(),second=new AbortController();
            const watch=owner=>stream("/watch",{body:"{}",signal:owner.signal}).catch(e=>e.name);
            const a=watch(first),b=watch(second);
            await settle();
            first.abort();timers.flush(t=>t.ms===50);
            second.abort();pipe.close();
            const direct=await import("./lane.js?direct");
            globalThis.fetch=async url=>url==="/controller/lane"?{ok:false}:new Response(new ReadableStream({
                start(c){c.error(new Error("broken"));}}));
            const reply=await direct.stream("/watch",{near:()=>false});
            let error="";
            reply.body.getReader().read().catch(e=>error=e.message);
            await settle();
            console.log(JSON.stringify([await a,await b,drops,error,timers.pending.size]));
        """)
        self.assertEqual(out, ["AbortError", "AbortError", [1], "broken", 0])

    def test_failed_wave_does_not_hide_work(self):
        out = self.run_js(["film.js"], {
            "phone.js": "export const quiet=Promise.resolve(),sparing=()=>false,onFilms=()=>{};",
        }, """
            import {fakeTimers,installGlobals,settle} from "./dom.js";
            installGlobals();fakeTimers();
            const {film}=await import("./film.js");
            const states=Object.fromEntries(["idle","working","wave"].map(file=>[file,{file,frames:2,loop:file!=="wave"}]));
            globalThis.fetch=async url=>({ok:!url.includes("/wave?"),json:async()=>({characters:{codex:states}}),blob:async()=>({})});
            globalThis.createImageBitmap=async()=>({width:256,height:256,close(){}});
            const canvas={classList:{toggle(){}},getContext:()=>({clearRect(){},drawImage(){}})};
            const player=film(canvas,{watched:()=>true,shown(){}});
            // The greeting can end while a phone waits for the chat to load.
            const slow=film(canvas,{watched:()=>true,shown(){}});
            slow.show("wave");
            const loading=slow.use("codex");
            slow.show("working");
            await loading;
            await player.use("codex");
            const seen=[slow.playing()];
            for(const state of ["wave","working","idle","wave","working"]){
                player.show(state);await settle();seen.push(player.playing());
            }
            console.log(JSON.stringify(seen));
        """)
        self.assertEqual(out, ["working", "", "working", "idle", "", "working"])

    def test_small_window_blocks_restart_when_storage_is_full(self):
        out = self.run_js(["desktop.js", "lang.js", "ui.js"], {}, """
            import {installGlobals} from "./dom.js";
            installGlobals({dataset:{hub:"sample"}});
            globalThis.window=globalThis;
            Object.defineProperty(globalThis,"navigator",{value:{userAgent:"sample-desktop/1.0"}});
            let line;
            const replies=[];
            globalThis.BroadcastChannel=class{constructor(){line=this;} postMessage(data){replies.push(!!data.reason);}};
            const {startDesktop}=await import("./desktop.js");
            startDesktop({waits:()=>"",keep:()=>true});
            line.onmessage({data:"leaving"});
            localStorage.setItem=()=>{throw Error("full");};
            line.onmessage({data:"leaving"});
            console.log(JSON.stringify(replies));
        """)
        self.assertEqual(out, [True])

    def test_new_controller_keeps_a_distinct_face_from_its_agent(self):
        out = self.run_js(["faces.js", "lang.js"], {
            "targets.js": 'export const targets=[{id:"host",kind:"controller"}];',
            "backgrounds.js": "export const backgroundPanel=()=>{};",
            "ui.js": "export const esc=String,fold=()=>{};",
            "look.js": """
                export const index={faces:{claude:{0:"a",1:"b",2:"c"}}},look={lead:{},leads:{},off:{},seats:{}};
                export const onLook=()=>{},answered=()=>true,save=change=>Object.assign(look.seats,change.seats);
            """,
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            doc.adoptedStyleSheets=[];
            globalThis.CSSStyleSheet=class{replaceSync(){}};
            const {targets}=await import("./targets.js"),{look}=await import("./look.js");
            const {face}=await import("./faces.js");
            for(const item of [{id:"map",kind:"controller"},{id:"pen",parent:"map",kind:"agent"}]){
                targets.push(item);doc.dispatchEvent({type:"joined",detail:item});
            }
            console.log(JSON.stringify([look.seats,face("Claude","chat/map"),face("Claude","chat/pen")]));
        """)
        self.assertEqual(out[0], {"apart/map/claude": 2})
        self.assertIn(" f2", out[1])
        self.assertIn(" f1", out[2])

    def test_helper_taps_badges_and_walk_on_a_slow_line(self):
        out = self.run_js(["helper.js", "spring.js", "ring.js", "manner.js", "touch.js", "lang.js", "ui.js"], {
            "rules.js": 'export const controllerStatus=id=>({state:id==="map"?"active":"idle"});',
            "shown.js": "export const called=t=>t.id,toRead=String;",
            "desktop.js": "export const DESKTOP=false;",
            "phone.js": "export const high=()=>innerHeight;",
            "sparks.js": "export const burst=()=>globalThis.bursts++;",
            "film.js": """export const film=()=>({use(){},show(){},face(){},answer:()=>"",knows:()=>true,
                playing:()=>"",listed:async()=>true});""",
        }, """
            import {installGlobals,dispatch,fakeTimers,settle} from "./dom.js";
            const doc=installGlobals({dataset:{hub:"test"}});fakeTimers();
            Object.defineProperty(Object.getPrototypeOf(doc.body),"lastChild",{get(){return this.childNodes.at(-1);}});
            globalThis.Image=class{set src(url){this.onload();}};
            globalThis.getComputedStyle=()=>({});
            globalThis.bursts=0;
            let time=2000000,taps=0,poll,step;
            Date.now=()=>time;globalThis.performance={now:()=>time};
            globalThis.setInterval=fn=>poll=fn;
            globalThis.requestAnimationFrame=fn=>{step=fn;return 1;};
            const events={};
            globalThis.addEventListener=(k,fn)=>events[k]=fn;
            const blank=doc.createElement("div");
            doc.elementsFromPoint=()=>[blank];
            const {startHelper}=await import("./helper.js");
            const helper=startHelper({targets:[{id:"host"},{id:"map"}],name:String,portrait:()=>"",wears:()=>"",
                tap:()=>taps++,quiet:()=>true,switched(){}});
            const root=helper.root,girl=root.querySelector("#floatingOpen"),line=root.querySelector(".hp-line");
            doc.body.append(root);
            helper.show(false);
            if(root.dataset.pose)throw Error("hidden greeting");
            helper.show(true);helper.place([]);helper.rest();
            await settle();
            const saved=JSON.parse(localStorage.getItem("test-helper"))?.at;
            const busy=root.querySelectorAll(".ring-all button")[1].dataset.dot;
            if(!saved||root.querySelector("img").hidden||busy!=="busy")throw Error("missing place, picture or status");
            dispatch(girl,"pointerdown",{pointerId:3,isPrimary:true,button:0});
            if(!girl.hasPointerCapture(3))throw Error("lost drag");
            dispatch(girl,"pointerup",{pointerId:3});
            for(let i=0;i<40&&root.classList.contains("moving");i++)step(time+=32);
            time+=3000;helper.paint();
            dispatch(girl,"click",{detail:1,clientY:750});
            if(!girl.classList.contains("hop")||bursts!==1)throw Error("missing tap feedback");
            time+=3000;helper.paint({open:true});
            dispatch(girl,"click",{detail:0});
            if(bursts!==1||root.dataset.pose!=="idle")throw Error("keyboard close waved");
            helper.paint({open:false});
            events.pointermove();
            if(!line.hidden)throw Error("greeting too soon");
            // With touch effects off, a pointer still holds her in place.
            const settings=helper.settings("host"),more=settings.querySelector("details");
            more.open=true;more.ontoggle();
            const feel=settings.querySelector('[data-set="feel"]');
            feel.value="off";feel.onchange();
            dispatch(girl,"pointerdown",{pointerId:4,isPrimary:true,button:0});
            time+=160000;
            poll();
            if(root.dataset.pose==="walk")throw Error("walked under a finger");
            dispatch(girl,"pointercancel",{pointerId:4});
            poll();
            if(root.dataset.pose!=="walk")throw Error("did not start walk");
            time+=16001;step(time);
            if(root.dataset.pose!=="idle")throw Error("stuck waiting for walk");
            time+=910000;events.pointermove();
            if(line.hidden)throw Error("missing welcome");
            helper.paint({fresh:new Set(["host"])});
            if(line.hidden||girl.classList.contains("fresh"))throw Error("wrong character badge");
            const where=settings.querySelector('[data-set="where"]');
            where.value="none";where.onchange({target:where});
            console.log(JSON.stringify([taps,line.hidden,girl.classList.contains("fresh"),root.querySelector("img").hidden]));
        """)
        self.assertEqual(out, [2, True, True, True])

    def test_small_chat_drag_keyboard_expand_and_full_page(self):
        out = self.run_js(["floating.js", "lang.js", "spring.js", "touch.js", "ui.js"], {
            "targets.js": 'export const targets=[{id:"host",name:"Hub"},{id:"map",name:"Map"}];',
            "shown.js": "export const called=t=>t.name;",
            "rules.js": "export const controllerStatus=()=>({state:'idle'}),linkFor=()=>null;",
            "phone.js": "export const high=()=>800;",
            "helper.js": """
                export function startHelper(actions){
                    globalThis.turn=actions.turn;
                    const root=document.createElement("div");
                    root.innerHTML='<button id="floatingOpen"></button>';
                    return {root,show(){},inChats:()=>true,plain:()=>false,paint({id}){root.dataset.id=id;},
                        place(){return {l:750,r:850,t:660,b:760,off:12};},rest(){}};
                }
            """,
        }, """
            import {installGlobals,dispatch,fakeTimers} from "./dom.js";
            const doc=installGlobals({dataset:{hub:"test"}});
            fakeTimers();
            doc.body.innerHTML='<header></header><main><div id="view"><div id="dock"></div></div></main><div id="recording" hidden><a></a></div>';
            doc.querySelector("header").getBoundingClientRect=()=>({bottom:50,left:0,width:1200});
            doc.querySelector("#dock").getBoundingClientRect=()=>({top:780,bottom:780,left:0,right:1200,width:1200,height:0});
            const chat=doc.createElement("div"),paths=[];
            chat.innerHTML='<div class="dialogue"></div><small class="chat-info"></small><form class="composer"><textarea></textarea><button id="mic"></button></form>';
            const {startFloating}=await import("./floating.js");
            const small=startFloating({prepare:()=>chat,portrait:()=>"",go:p=>paths.push(p)});
            small.page("tasks/map","map");
            small.page("chat/host","host");
            const back=JSON.parse(sessionStorage.getItem("test-floating")).back;
            const head=doc.querySelector("#floatingOpen").parentElement;
            if(head.dataset.id!=="host")throw Error("wrong page chat");
            turn("map");
            const target=head.dataset.id;
            small.talk("map");
            const box=doc.querySelector("#floating"),last=box.querySelector(".fl-last");
            const bounds=[box.style.left,box.style.top];
            dispatch(box.querySelector('[data-act="line"]'),"click");
            const pointer={pointerId:1,button:0,isPrimary:true,clientX:800,clientY:220};
            dispatch(last,"pointerdown",pointer);
            dispatch(box,"pointermove",{...pointer,clientX:600});
            dispatch(box,"pointerup",pointer);
            dispatch(last,"click",{detail:1});
            const slid=box.classList.contains("line");
            dispatch(last,"click",{detail:0});
            const expanded=!box.classList.contains("line");
            dispatch(box.querySelector('[data-act="full"]'),"click");
            console.log(JSON.stringify([back,target,bounds,slid,expanded,paths]));
        """)
        self.assertEqual(out, ["tasks/map", "map", ["300px", "170px"], True, True, ["chat/map"]])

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
const panelOf=()=>({querySelector:q=>q===".chat-back"?{hidden:!queued}:null});
const attachmentsBlock=()=>false, kept=()=>true, location={reload(){reloads++;}};
let grows=0;
const tr=s=>s[0], lower=s=>s.toLowerCase(), current="chat/host", READING=/never/, grow=async()=>++grows;
''' + code.replace("import.meta.url", '"https://example.com/v/aaaaaaaaaaaa/ultra.js"') + '''
const next={build:"bbbbbbbbbbbb",code:"new"};
await follow(next);
const results=[button.old];
queued=true;
now+=200000;
await follow(next);
// Neither the update button nor a native reload can keep this pending send.
results.push(button.old,reloads,!!blocked("update"),!!blocked("update",true));
queued=false;
results.push(!!blocked("update"));
await follow(next);
await follow({build:"aaaaaaaaaaaa",code:"base"});
await follow({build:"aaaaaaaaaaaa",code:"base"});
if(grows)throw Error("unchanged build");
await follow({build:"cccccccccccc",code:"base"});
if(grows!==1)throw Error("missed workspace update");
console.log(JSON.stringify([...results,reloads]));
''')
        self.assertEqual(out, [True, True, 0, True, True, False, 1])

    def test_manual_refresh_waits_for_unsaved_work(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("function keepDrafts()"):source.index("const nothingLost=")]
        out = self.run_js(["lang.js"], {}, '''
import {installGlobals} from "./dom.js";
installGlobals();
const {tr,lower=s=>s}=await import("./lang.js");  // The public edition needs `lower`.
let reason="recording", saved=false, room=false, reloads=0;
const location={reload(){reloads++;}},temps=new Map(),confirm=()=>false,toast=()=>{};
let checks=0;
const blocked=()=>reason,editor={flush:async()=>saved},kept=()=>{checks++;return room;};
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
if(checks!==1)throw Error("repeated storage write");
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
            {"overview.js": "export const who=name=>name,relieve=({chat})=>`<button data-chat='${chat||''}'></button>`;",
             "targets.js": "export const targets=[];",
             "faces.js": 'export const face=(_,key)=>`<i data-face="${key}"></i>`;',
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

    def test_context_meter_distinguishes_zero_from_missing(self):
        out = self.run_js(("contexts.js", "ui.js", "lang.js"), {
            "targets.js": 'export const targets=[{id:"host",name:"Host",title:"Host"}];',
        }, self.POLLS + """
            const {contextsPage}=await import("./contexts.js"),values=[];
            for(const used of [null,0,72500]){
              globalThis.fetch=async()=>json({live:{host:{used,size:500000,at}},items:[]});
              values.push((await contextsPage()).querySelector("meter")?.getAttribute("value")??null);
            }
            console.log(JSON.stringify(values));
        """)
        self.assertEqual(out, [None, "0", "72500"])

    def test_unchanged_open_history_keeps_its_buttons(self):
        out = self.sessions("""
            const data={at,sessions:[{...seat,state:"gone",task:"P8"}]};
            const root=await open(data.sessions),gone=root.querySelectorAll(".hs-more")[1];
            gone.open=true;gone.ontoggle();
            const task=gone.querySelector(".hs-task");
            globalThis.fetch=async()=>json(data);await poll();
            console.log(JSON.stringify(!!task&&gone.querySelector(".hs-task")===task));
        """)
        self.assertTrue(out)

    def test_folded_sessions_wait_until_opened(self):
        out = self.sessions("""
            const root=await open([{...seat,effort:"xhigh",model:"gpt-6"},...Array(700).fill({...seat,state:"gone"})]);
            const gone=root.querySelectorAll(".hs-more")[1],count=()=>gone.querySelectorAll("article").length;
            const before=count();
            gone.open=true;gone.ontoggle?.();
            console.log(JSON.stringify([before,count(),root.querySelector("article").textContent.includes("xhigh")]));
        """)
        self.assertEqual(out, [0, 700, True])

    def test_session_context_matches_brief_at_half_percent(self):
        out = self.sessions("""
            const root=await open([{...seat,used:72500,size:500000,reasons:["used"]}]);
            console.log(JSON.stringify(root.querySelector("article").textContent.match(/[0-9.]+%/g)));
        """)
        self.assertEqual(out, ["15%", "15%"])

    def test_only_older_chats_show_a_program_note(self):
        out = self.sessions("""
            const states=["same","older","older than this check","unknown",null];
            const root=await open(states.map((state,i)=>({...seat,chat:"p"+i,program:state&&{state,started:i===1?at:null}})));
            console.log(JSON.stringify(root.querySelectorAll(".hs-program").map(n=>n.textContent)));
        """)
        self.assertEqual(len(out), 2)
        self.assertIn("has run since", out[0])
        self.assertIn("predates this check", out[1])

    def test_session_faces_follow_the_controller_chat_only(self):
        out = self.sessions("""
            const root=await open([seat,{...seat,role:"worker",name:"Map"}]);
            console.log(JSON.stringify(root.querySelectorAll("[data-face]").map(i=>i.dataset.face)));
        """)
        self.assertEqual(out, ["chat/pixel", ""])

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
            const gone=root.querySelectorAll(".hs-more")[1];gone.open=true;gone.ontoggle();
            console.log(JSON.stringify(root.querySelectorAll("article").map(a=>
              [a.dataset.role,a.dataset.level,a.querySelector("button")?.dataset.chat||""])));
        """)
        self.assertEqual(out, [["controller", "fresh", "pixel"], ["worker", "fresh", ""], ["controller", "fresh", ""]])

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

    def test_load_without_graphics(self):
        out = self.load_panel("""
            console.log(JSON.stringify(root.querySelector(".load-bars").children.length));
        """)
        self.assertEqual(out, 2)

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

    def test_usage_summary_follows_the_local_day_and_each_window(self):
        rows = self.run_js(
            ["usage.js", "usage-sums.js", "ui.js", "lang.js"],
            {"rules.js": "export const paintSessions=()=>{};", "load.js": "export const fillOf=()=>'';",
             "targets.js": "export const targets=[];"},
            """
            import {installGlobals} from "./dom.js";
            process.env.TZ="America/Los_Angeles";
            const doc=installGlobals(),checks=[];
            globalThis.setInterval=fn=>checks.push(fn);
            // The day has 25 hours. Include midnight and both 01:00 hours.
            const start=1793516400,at=start+24.5*3600;
            let now=at;
            Date.now=()=>now*1000;
            const {usagePage}=await import("./usage.js");
            const w=(used,delay,label)=>({used,label,until:at+delay,reset:at+delay});
            const source={at,since:start-3600,samples:2,totals:{}};
            const root=usagePage({now,at,hide:["openai"],accounts:{"grok-xai":"Grok"},providers:{},projects:[],
              balance:{sign:"$",total:7.2,at,until:at+60},
              limits:{claude:{at,windows:[w(86,300,"Short"),w(40,900,"Week")]},
                codex:{at,windows:[{...w(70,600,"Week"),until:0}]},
                gemini:{at,windows:[{...w(99,600,"Mixed"),family:"mixed"},{...w(10,600,"Gemini"),family:"gemini"}]},
                "grok-xai":{at,manual:true,windows:[w(15,600,"Week")]}},
              spaces:{B:{title:"Maps & UI"}},sources:{claude:{...source,again:{}},deepseek:source},
              hours:{claude:{A:[[start-3600,900,0],[start+3600,1000,990]],B:[[start,60,0],[start+3600,40,0],[start+7200,60,0]]},
                     deepseek:{Site:[[start+3600,73]]}},minutes:{}},()=>{});
            doc.body.append(root);
            const snapshot=()=>root.querySelectorAll(".usage-summary tbody tr").map(row=>row.querySelectorAll("td").map(td=>td.textContent));
            const read=[snapshot()];
            for(const delta of [310,605,1800]){
              now=at+delta;checks.forEach(fn=>fn());read.push(snapshot());
            }
            console.log(JSON.stringify(read));
            """)
        initial, renewed, stale, midnight = rows
        self.assertEqual(len(initial), 5)
        self.assertIn("Short", initial[0][0])
        self.assertEqual(initial[0][1:3], ["86%", "14%"])
        self.assertIn("23:35", initial[0][3])
        self.assertIn("Maps & UI", initial[0][4])
        self.assertIn("160", initial[0][4])
        self.assertIn("old reading", " ".join(initial[1]))
        self.assertIn("by hand", " ".join(initial[2]))
        self.assertEqual(initial[3][1:3], ["10%", "90%"])
        self.assertIn("73", initial[4][1])
        self.assertEqual(initial[4][2], "$7.20")
        self.assertEqual(renewed[0][1:3], ["40%", "60%"])
        self.assertIn("old reading", " ".join(renewed[4]))
        self.assertIn("old reading", stale[0][4])
        self.assertEqual(midnight[0][1:], ["—"]*4)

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
              shares:{Maps:15},points:{Maps:18},editUntil:now+600,
              until:now+reset,baseAt:now-21600,baseUsed:10}]});
            const codex=account(90,900);
            codex.windows[0].estimated={Maps:80};
            const root=usagePage({now,at:now,providers:{},accounts:{codex:"Codex",claude:"Claude","grok-xai":"Grok"},
              sources:{claude:{at:now,since:1,samples:3,totals:{Maps:17}},codex:{at:now,since:1,samples:3,totals:{Maps:13}}},
              hours:{claude:{Maps:[[1800097200,17]]},codex:{Maps:[[1800097200,13]]}},
              projects:["Maps"],minutes:{},hide:["deepseek"],limits:{codex,claude:account(87,20000),"grok-xai":account(70,1800)}},()=>{});
            doc.body.append(root);
            const rows=TIMES.map(t=>{
              now=1800100000+t;
              for(const fn of timers.values())fn();
              const mark=root.querySelector(".share-mark");
              if(t===0 && (mark?.style.left!=="15%" || !root.querySelector(".share-edit") || !root.textContent.includes("used about 18 points, over its share of 15.")))throw Error("missing weekly share");
              if(t===0 && root.querySelector("[data-wish]")?.parentElement!==root.querySelector(".share-edit").parentElement)throw Error("split quota controls");
              if(t>=600 && root.querySelector("[data-wish]"))throw Error("expired goal editor");
              if(t>=20000 && mark)throw Error("expired share");
              return [[...root.querySelectorAll(".quota-grid .quota")].map(q=>q.querySelector("b").textContent),
                root.querySelector(".use-story").textContent.includes("13%"), root.querySelectorAll(".quota-grid .quota")[1].querySelector("time")?.getAttribute("data-at"),
                root.querySelector(".use-story").textContent.includes("The numbers stop at"),
                root.querySelector(".quota").textContent.includes("used about 18 points"),
                !!root.querySelector(".quota details")];
            });
            console.log(JSON.stringify(rows));
            """.replace("WEEK_MINS", json.dumps(week)).replace("CARRIED", "1800098000" if carried else "undefined").replace("TIMES", json.dumps(times)))

    def test_carried_week_keeps_its_time_and_has_no_forecast(self):
        row = self.quota_timeline([0], carried=True)[0]
        self.assertEqual(row[1:3], [False, "1800098000"])

    def test_each_quota_expires_at_its_own_reset(self):
        rows = self.quota_timeline([0, 900, 1800, 20000])
        self.assertEqual([r[0] for r in rows], [["10%", "13%", "30%"], ["—", "13%", "30%"],
                                               ["—", "13%", "—"], ["—", "—", "—"]])

    def test_offline_forecast_expires_before_the_week_resets(self):
        rows = self.quota_timeline([0, 600, 605])
        self.assertEqual([r[1] for r in rows], [True, True, False])
        self.assertEqual(rows[1][3:], [False, True, True])
        self.assertEqual(rows[2][3:], [True, False, False])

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
            if(view.tile({id:7,name:"map.png"},"Plan").title!=="Plan" ||
               view.tile({id:8,name:"map.png"},"").title!=="map.png")throw Error("picture name");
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
            "ui.js": 'export const esc=String,api=()=>{},fold=(name,build)=>Object.assign(document.createElement("details"),{build});',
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
            if(panel.querySelector("#faces"))throw Error("built before it was opened");
            panel.firstChild.onclick({target:panel.querySelector('[data-part="faces"]')});
            const faces=panel.querySelector("#faces");
            const labels=faces.querySelectorAll("[data-give]").map(b=>b.getAttribute("aria-label").includes("in use"));
            if(String(labels)!=="true,false")throw Error("wrong face announced");
            const first=faces.querySelectorAll("img").length,fold=faces.querySelector("details");
            fold.append(fold.build());
            console.log(JSON.stringify([first,faces.querySelectorAll("img").map(i=>i.getAttribute("loading"))]));
        """)
        self.assertEqual(out, [2, ["lazy"]*5])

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
            enlarge({id:"one",rows:["Front"],columns:[{label:"A"},{label:"B"},{label:"C"}],
              cells:[[{}, {}, {original:true}]],source:(_,n)=>"/reports/1/"+n},"meadow",0,0);
            const box=doc.querySelector("dialog"),caption=box.querySelector(".main figcaption");
            images[0].onerror();
            const first=caption.textContent;
            dispatch(box.querySelector('[data-step="0,1"]'),"click");
            images[0].onerror();
            const second=caption.textContent;
            dispatch(box.querySelector('[data-step="0,1"]'),"click");
            images[1].onerror();
            const third=caption.textContent;
            box.querySelector(".main img").onerror?.();
            console.log(JSON.stringify([first,second,third,caption.textContent]));
        """)
        self.assertEqual(out, ["A · Original unavailable. No preview. Check the file location.", "B", "C", "C · Original unavailable. No preview. Check the file location."])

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
            const when=t=>formats.exact.format(t*1000),targets=[],esc=String,ownFirst=String,other=()=>"";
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
            "shown.js": "export const other=String,ownFirst=String,ownRest=String,whenShown=()=>globalThis.shown++;",
        }, """
            import {installGlobals,fakeTimers} from "./dom.js";
            const doc=installGlobals(),log=doc.createElement("div"),timers=fakeTimers();
            doc.body.append(log);
            log.innerHTML='<div class="welcome"></div>';
            log.insertBefore=node=>log.append(node);
            process.env.TZ="Asia/Kathmandu";
            let now=new Date(2026,11,31,23,59).getTime();
            Date.now=()=>now;
            const {timeline}=await import("./timeline.js");
            globalThis.shown=0;
            const older=doc.createElement("button"),feed=timeline(log,older,null,"Writer");
            feed.page({turns:[{id:"1",messages:[false,true].map((final,id)=>({
              id,role:"agent",text:"Update",at:now,final
            }))}]});
            if(globalThis.shown!==2)throw Error("translation");
            if(!older.hidden)throw Error("no older page");
            if(log.querySelector(".note .who").textContent || !log.querySelector(".bubble .who").textContent.includes("·"))
              throw Error("speaker separator");
            const stamps=()=>Array.from(log.querySelectorAll("time"),t=>t.textContent);
            const before=stamps();
            process.env.TZ="America/Los_Angeles";
            doc.dispatchEvent(new Event("visibilitychange"));
            const away=stamps();
            process.env.TZ="Asia/Kathmandu";
            doc.dispatchEvent(new Event("visibilitychange"));
            now+=120000;
            timers.flush();
            console.log(JSON.stringify([before,stamps(),away]));
        """)
        self.assertEqual(stamps[0], ["23:59"]*2)
        self.assertEqual(stamps[2], ["10:14"]*2)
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
            const desks={host:{pictures:first}},projects={host:"Host"},rail=()=>{};let arranged=0;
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
            desks.host.pictures={id:"s2",away:true};
            await undo();
            await page.querySelector(".picture-home").onclick();
            console.log(JSON.stringify({seen,posts,newAway:desks.host.pictures.away}));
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
            if(viewer.querySelector(".reference").hidden)throw Error("missing reference");
            dispatch(viewer.querySelector('[data-act="pair"]'), "click");
            if(!viewer.querySelector(".reference").hidden)throw Error("reference stayed");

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
            toast("There is no such open workspace. Nothing loaded. Check the workspace list.");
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
        self.assertEqual(out["fromPageToast"], "There is no such open workspace. Nothing loaded. Check the workspace list.")
        self.assertEqual(out["afterEarlierVerdictTimer"], "There is no such open workspace. Nothing loaded. Check the workspace list.")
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
        out = self.run_js([], {"ultra-host.js":"export const hostView=async()=>({});"}, """
          const entries=[{hash:"#chat/host"}],location={get hash(){return entries[i].hash}};
          let lastSearch,i=0,current="",space="host",editor=null,epoch=0,card,previous="chat/host",dialog=false,finish;
          const history={get state(){return entries[i].state},
            replaceState(state,_,hash){entries[i]={state,hash:hash||location.hash}},
            pushState(state,_,hash){entries.splice(++i,Infinity,{state,hash})}};
          const targets=[{id:"host"},{id:"map"}],scopes=["host","map"],agents=new Map(),positions=new Map();
          const gathered=Promise.resolve(),initial=new Promise(r=>finish=r),grow=async()=>true;
          const noop=()=>{},guarded=fn=>fn,settings=(part,project)=>dialog=[part,project],sheet={},settingsPath=hash=>{const [root,part="",project=""]=hash.split("/");return root==="#settings"?[{cloud:"backup",locks:"access"}[part]||part,project]:null;},sidebar=noop,former=noop,pages={},chatPath=s=>"chat/"+s;
          const tools={host:{storage:"Storage",plan:"Plan"},map:{}},projects={host:"Home"},store={},sessionStorage={setItem:noop},LAST="last";
          const $=()=>({insertAdjacentHTML:noop}),floating={page:noop},view={replaceChildren:noop,append:noop};
          const titles=[],topic=title=>titles.push(title),propose=noop;
          const remember=noop,background=noop,rail=noop,dispose=noop,setTimeout=noop,toast=noop;
          const tr=noop,exportable=noop,agentFor=noop,standingIn=noop,chat=noop,decorateComposer=noop,panelBrief=noop,diskNotice=noop,awayNotice=noop;
          let complete;const chatFirst=async()=>{},board=async()=>{},registering=noop,later={reports:async()=>({reportsPage:noop})};
          const tasksPage=noop,icon=noop,tabName=noop,jump=noop,states={},dashboard={},post=noop,permits={},api=noop,link=noop,taskDetail=noop;
        """ + code + """
          await route();
          await go("storage");
          if(titles.at(-1)!=="Storage")throw Error("host tool title");
          await go("collaboration/map/A");
          if(current!=="task/map/A")throw Error("old board link");
          await go("chat/host");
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
          await go("plan/1");
          dialog=false;
          // An editor with unsaved words stays open below the settings.
          editor={flush:async()=>false};
          const parts=[];
          for(const path of ["settings/cloud","settings/locks/map","rules"]){await go(path);parts.push([current,location.hash,dialog]);}
          await go("rules/context");
          console.log(JSON.stringify({back,viaSettings,lateDialog,closed,parts,sizes:location.hash}));
        """)
        self.assertEqual(out["closed"], [[1, "#chat/host", "chat/host"]]*2)
        self.assertEqual(out["back"], ["host", "chat/host"])
        self.assertFalse(out["lateDialog"])
        self.assertEqual(out["viaSettings"], "map")
        self.assertEqual(out["parts"], [["plan/1", "#plan/1", part] for part in (["backup", ""], ["access", "map"], ["rules", ""])])
        self.assertEqual(out["sizes"], "#plan/1")  # The editor could not save, so the page stays.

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
          const briefCard=()=>new Promise(r=>requests.push(html=>r({html:()=>html,data:{lines:{now:"current"}}}))),later={brief:async()=>({briefCard})};
          const $=()=>({set innerHTML(v){drawn.push(v)}}),dispose=()=>{},renew=dispose,starter=String,whenShown=(_,text)=>drawn.push(text);
        """ + code + """
          const first=panelBrief(space),second=panelBrief(space);
          await new Promise(r=>setTimeout(r));
          requests[1]("new");await second;requests[0]("old");await first;await panelBrief(space);
          console.log(JSON.stringify(drawn));
        """)
        self.assertEqual(out, ["new", "current", "new", "current"])

    def test_switch_from_agent_to_project_uses_each_chat(self):
        source = (STATIC/"ultra.js").read_text()
        route = extract_function(source, "route")
        index = source[source.index("const projects=Object.fromEntries(targets"):source.index("const agentsOf=")]
        out = self.run_js([], {}, """
          const opened=[],location={},targets=[{kind:"controller",id:"map",title:"Map"},{kind:"agent",id:"ink",parent:"map",title:"Ink"}],scopes=["host","map"];
          """ + index + """
          const normalize=()=>location.hash.slice(1),gathered=Promise.resolve(),positions=new Map();
          const tools={map:{},host:{}},store={},sessionStorage={setItem(){}},LAST="last";
          let current="",space="host",editor=null,epoch=0,card,previous;
          const noop=()=>{},sheet={},icon=noop,guarded=fn=>fn,$=()=>({insertAdjacentHTML:noop});
          const floating={page:noop},view={replaceChildren:noop,append:id=>opened.push([space,id])};
          const backgrounds=[],titles=[],briefs=[],former=noop,registering=noop,chatFirst=async()=>{},board=async()=>{};let complete;
          const background=(_,path)=>backgrounds.push(path),topic=title=>titles.push(title);
          const remember=noop,rail=noop,dispose=noop,setTimeout=noop,whenShown=noop;
          const tr=noop,settingsPath=noop,exportable=noop,agentFor=noop,standingIn=noop,chat=id=>id,decorateComposer=noop,panelBrief=s=>briefs.push(s),diskNotice=()=>opened.push("disk"),awayNotice=()=>{};
          async """ + route + """
          for(const target of ["ink","map"]){location.hash="#chat/"+target;await route();}
          console.log(JSON.stringify([opened,backgrounds,titles[0],briefs]));
        """)
        self.assertEqual(out, [[["map","ink"],"disk",["map","map"],"disk"],["chat/ink","chat/map"],"Map",["map"]])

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
                "shown.js": "export const called=t=>t.title, inChinese=()=>null, other=()=>'', ownFirst=t=>t, ownFold=()=>'', toRead=t=>String(t??''), whenShown=()=>{};",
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
            "closedToast": "There is no such open workspace. Nothing loaded. Check the workspace list.",
            "quoteOpen": True,
            "hostValue": "Hello",
            "tellClosed": False,
            "tellHost": True,
            "tellAgent": True,
        })

    def test_controller_notes_keep_headers_local_and_translate_only_verified_bodies(self):
        out = self.run_js(["timeline.js", "shown.js", "lang.js"], {
            "ui.js": "export const esc=String,explainTerms=()=>null;",
            "targets.js": 'export const targets=["host","work","kept"].map(id=>({id,kind:"controller",title:id}));',
            "pieces.js": "export const pieces=()=>({arrange(){},note(){}});",
            "clock.js": "export const serverNow=()=>1700000000000;",
            "media.js": "export const words=String,richText=(el,text)=>{el.textContent=text;};",
        }, r"""
            import assert from "node:assert/strict";
            import {dispatch,fakeTimers,installGlobals,settle} from "./dom.js";
            const doc=installGlobals({lang:"zh-CN",dataset:{hub:"test",shown:"zh",asIs:"kept"}}),timers=fakeTimers();
            let observe;
            globalThis.IntersectionObserver=class{constructor(run){observe=run;}observe(){} unobserve(){}};
            let calls=[];
            globalThis.fetch=async(url,options)=>{
              assert.equal(url,"/controller/shown");calls.push(JSON.parse(options.body));
              return {ok:true,json:async()=>({texts:["Translated body"]})};
            };
            const {timeline}=await import("./timeline.js"),{readingPanel}=await import("./shown.js");
            const log=doc.createElement("div");doc.body.append(log);
            log.innerHTML='<div class="welcome"></div>';log.insertBefore=node=>log.append(node);
            const feed=timeline(log,doc.createElement("button"),null,"Hub",null,"host");
            const original="Complete note delivered to the controller.";
            const note={sender:"work",target:"host",body:"Checked 35 files in /srv/data.",translatable:true};
            const add=(id,info,extra={})=>{
              const message=Object.freeze({role:"agent",by:"hub",final:false,complete:true,id:String(id),
                text:original,controllerNote:info,...extra});
              feed.live({turn:"m"+id,message});
              assert.equal(message.text,original);
              return log.children.at(-1);
            };
            const good=add(1,note);
            const hidden=add(2,{...note,translatable:false,body:"Keep this local."});
            const unknown=add(3,{...note,sender:"unknown",body:"Sender not verified."});
            const absent=add(4,{...note,sender:"missing",body:"Not in this project."});
            const kept=add(5,{...note,sender:"kept",body:"Excluded workspace."});
            const spoof=add(6,note,{role:"owner",by:undefined,final:undefined});
            const plain=add(7,undefined);
            const local=add(8,{...note,sender:"unknown",translatable:false,localized:"Local rendering",
              body:"Unverified text with <a href='https://example.com'>a tag</a> and a path /file.png"});
            for(const one of [hidden,unknown,absent,kept,spoof,plain])assert(!one.querySelector("[data-turn]"));
            assert(good.textContent.includes("work")&&good.textContent.includes("host"));
            assert(unknown.textContent.includes("unknown"));
            assert(spoof.textContent.includes(original)&&plain.textContent.includes(original));
            assert(local.textContent.includes("Local rendering")&&local.textContent.includes("unknown"));
            dispatch(local.querySelector("[data-turn]"),"click");assert(local.textContent.includes("https://example.com"));
            assert(!local.querySelector("a,img,code"));
            const activate=()=>observe(doc.querySelectorAll("[data-sn]").map(target=>({target,isIntersecting:true})));
            activate();timers.flush(t=>t.ms===50);await settle();
            assert.equal(calls.length,1);assert.deepEqual(calls[0],{about:"host",kind:"text",texts:[note.body],quick:true});
            assert(good.textContent.includes("Translated body"));assert(!good.textContent.includes(original));
            const switcher=readingPanel("host");
            switcher.onclick({target:{dataset:{reading:"original"}}});
            assert(local.textContent.includes("https://example.com")&&good.textContent.includes(note.body));
            switcher.onclick({target:{dataset:{reading:"auto"}}});
            assert(local.textContent.includes("Local rendering")&&good.textContent.includes("Translated body"));
            activate();timers.flush(t=>t.ms===50);await settle();
            console.log(JSON.stringify(calls.length));
        """)
        self.assertEqual(out,1)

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
            const {inChinese,other,toRead} = await import("./shown.js");
            inChinese("    build local target\\n\\nRead the output below.", "private");
            inChinese("Read the next report.", "work");
            toRead("Read the next report.", "work",{item:"report/1"});
            if(!other("report/1")||other("report/1").includes("hidden"))throw Error("missing translation control");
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

    def test_failed_translation_leaves_the_original_in_place(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, """
            import {fakeTimers, installGlobals, settle} from "./dom.js";
            const timers=fakeTimers(), doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            const {whenShown}=await import("./shown.js");
            let calls=0;
            globalThis.fetch=async()=>({ok:++calls===2,json:async()=>({texts:["Translated"]})});
            doc.body.innerHTML='<div class="workspace"><div></div></div>';
            const spot=doc.body.querySelector(".workspace div"),draws=[];
            whenShown(spot,"Read this report","host",t=>{draws.push(t);spot.textContent=t;},{now:true});
            for(const ms of [50,15000,50]){timers.flush(t=>t.ms===ms);await settle();}
            console.log(JSON.stringify(draws));
        """)
        self.assertEqual(out, ["Read this report", "Translated"])

    def test_visible_translation_retry_statuses_and_stale_replies(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, r"""
            import assert from "node:assert/strict";
            import {dispatch,fakeTimers,installGlobals,settle} from "./dom.js";
            const WORDS={quiet:"\u4e2d\u6587",busy:"\u6b63\u5728\u7ffb\u8bd1\u2026",refused:"\u7ffb\u8bd1\u5931\u8d25\uff0c\u539f\u6587\u4fdd\u7559\u3002\u8bf7\u518d\u70b9\u4e00\u6b21\u3002",silent:"\u7ffb\u8bd1\u670d\u52a1\u672a\u5e94\u7b54\uff0c\u539f\u6587\u4fdd\u7559\u3002\u8bf7\u70b9\u6b64\u91cd\u8bd5\u3002",spent:"\u5df2\u8fbe\u7ffb\u8bd1\u9650\u989d\uff0c\u539f\u6587\u4fdd\u7559\u3002\u8bf7\u7b49\u989d\u5ea6\u6062\u590d\u3002"};
            const timers=fakeTimers(),doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh",asIs:"secret"}});
            const {whenShown,other}=await import("./shown.js");
            const sent=[],flush=async ms=>{timers.flush(t=>t.ms===ms);await settle();};
            let result;
            globalThis.fetch=async (url,options)=>{
              assert.equal(url,"/controller/shown");
              sent.push(JSON.parse(options.body));
              return {ok:true,json:async()=>result};
            };
            const mount=(item,word,about="host")=>{
              const root=doc.createElement("div"),body=doc.createElement("p");
              doc.body.append(root);root.append(body);
              whenShown(body,word,about,text=>{body.textContent=text;},{item,now:true});
              body.insertAdjacentHTML("afterend",other(item));
              return {root,body,button:root.querySelector("[data-turn]")};
            };
            assert(!mount("chat/secret/1","Secret project message","secret").button);
            const old=mount("chat/host/3","The old report is complete.");
            result={texts:["Translated old report"],status:["ok"]};await flush(50);
            old.root.remove();
            // Even a retained DOM object for an older message must not hijack its successor.
            const english="Checked 35 files under /srv/data, 2 remain.",item="chat/host/3";
            const {root,body,button}=mount(item,english);
            const mirror=mount(item,english);
            result={texts:[null],status:["kept"],retryAfter:[0]};await flush(50);
            // Refused twice: the English stays without a complaint, and nobody asks again by himself.
            assert.equal(body.textContent,english);assert(!button.disabled&&!button.hidden);
            assert.equal(button.textContent,WORDS.quiet);
            whenShown(body,english,"host",t=>{body.textContent=t;},{item,now:true});
            for(const ms of [15000,50])await flush(ms);
            assert.equal(sent.length,2);
            // A tap on one of the two and a second one right after it are one try, and it says how it went.
            dispatch(mirror.button,"click");dispatch(button,"click");
            assert(button.disabled&&mirror.button.disabled);assert.equal(button.textContent,WORDS.busy);
            await flush(50);
            assert.deepEqual(sent.at(-1),{about:"host",kind:"text",texts:[english],retry:true});
            assert.equal(sent.length,3);assert(!button.disabled);
            assert.equal(mirror.button.textContent,WORDS.refused);
            // Nobody answered: the next tap goes out at once, whatever pause the server named.
            dispatch(button,"click");result={texts:[null],status:["wait"],retryAfter:[900]};await flush(50);
            assert.equal(button.textContent,WORDS.silent);
            dispatch(button,"click");
            result={texts:["Verified 35 files. Two remain."],status:["ok"]};await flush(50);
            assert.equal(sent.length,5);assert.equal(sent.at(-1).retry,true);
            await flush(900000);await flush(50);assert.equal(sent.length,5);
            assert.equal(mirror.body.textContent,result.texts[0]);assert(!button.disabled);
            dispatch(button,"click");assert.equal(body.textContent,english);
            dispatch(mirror.button,"click");assert.equal(body.textContent,result.texts[0]);
            const restricted=mount("chat/host/4","Read the next note.");
            const capped=mount("chat/host/5","Wait for the report.");
            const same=mount("chat/host/6","One title");
            result={texts:[null,null,null],status:["excluded","limit","unchanged"]};await flush(50);
            assert(restricted.button.hidden&&same.button.hidden);
            assert(!capped.button.hidden);assert.equal(capped.button.textContent,WORDS.spent);
            await flush(15000);await flush(50);
            assert.equal(sent.length,6);
            console.log(JSON.stringify([sent.length,old.body.textContent]));
        """)
        self.assertEqual(out,[6,"Translated old report"])

    def test_progress_controls_follow_requests_across_chat_switches(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, r"""
            import assert from "node:assert/strict";
            import {dispatch,fakeTimers,installGlobals,settle} from "./dom.js";
            const timers=fakeTimers(),doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            let near,reply;
            globalThis.IntersectionObserver=class{constructor(run){near=run;}observe(){}unobserve(){}};
            const {whenShown,other}=await import("./shown.js");
            const calls=[],item="chat/maps/13",text="Checking 35 items in total.";
            const flush=async ms=>{timers.flush(t=>t.ms===ms);await settle();};
            globalThis.fetch=async(_,options)=>{
              calls.push(JSON.parse(options.body));
              return {ok:true,json:async()=>reply};
            };
            const log=doc.createElement("div");
            doc.body.append(log);
            for(const tag of ["span","p"]){
              const el=doc.createElement(tag);log.append(el);
              whenShown(el,text,"maps",s=>{el.textContent=s;},{item});
              el.insertAdjacentHTML("afterend",other(item));
            }
            const buttons=log.querySelectorAll("[data-turn]"),preview=log.querySelector("span");
            const show=()=>near([{target:preview,isIntersecting:true}]);
            show();
            assert(buttons.every(b=>b.disabled),"a visible progress line should show its open request");
            const busy=buttons[0].textContent;
            reply={texts:[null],status:["kept"]};
            await flush(50);
            dispatch(buttons[0],"click");
            assert(buttons.every(b=>b.disabled));
            log.remove();
            reply={texts:[null],status:["wait"],retryAfter:[15]};
            await flush(50);await flush(15000);await flush(50);
            assert.equal(calls.length,2,"nobody looks at this chat, so nobody asks");
            doc.body.append(log);show();
            assert(buttons.every(b=>b.disabled&&b.textContent===busy),"back in sight it is asked for again");
            reply={texts:["Verified result"],status:["ok"]};
            await flush(50);
            assert.equal(preview.textContent,"Verified result");
            assert.equal(log.querySelector("p").textContent,preview.textContent);
            assert(calls.every(c=>c.texts.length===1&&c.texts[0]===text&&c.about==="maps"));
            console.log(JSON.stringify(calls.map(c=>!!c.retry)));
        """)
        self.assertEqual(out, [False, True, False])

    def test_translation_looks_again_for_a_while_and_a_tap_ends_in_a_sentence(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, r"""
            import assert from "node:assert/strict";
            import {dispatch,fakeTimers,installGlobals,settle} from "./dom.js";
            const WORDS={silent:"\u7ffb\u8bd1\u670d\u52a1\u672a\u5e94\u7b54\uff0c\u539f\u6587\u4fdd\u7559\u3002\u8bf7\u70b9\u6b64\u91cd\u8bd5\u3002",soon:"\u8fd8\u5728\u7ffb\u8bd1\uff0c\u597d\u4e86\u4f1a\u81ea\u52a8\u663e\u793a",noNet:"\u7f51\u7edc\u5df2\u65ad\u5f00\uff0c\u539f\u6587\u4fdd\u7559\u3002\u8bf7\u7b49\u5f85\u81ea\u52a8\u91cd\u8bd5\u3002",original:"\u539f\u6587"};
            const timers=fakeTimers(),doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            const heard={};globalThis.addEventListener=(type,fn)=>{heard[type]=fn;};
            const {whenShown,other}=await import("./shown.js"),calls=[];
            const flush=async ms=>{timers.flush(t=>t.ms===ms);await settle();};
            const check=async()=>{await flush(3000);await flush(50);};
            const pending={texts:[null],status:["pending"],retryAfter:[3]};
            let reply=pending;
            globalThis.fetch=async(_,options)=>{
              calls.push(JSON.parse(options.body));
              if(reply==="silent")return new Promise((_,no)=>options.signal.addEventListener("abort",()=>no(Error("abort"))));
              if(!reply)throw Error("no network");
              const all=list=>list&&calls.at(-1).texts.map(()=>list[0]);
              return {ok:true,json:async()=>({texts:all(reply.texts),status:all(reply.status),retryAfter:all(reply.retryAfter)})};
            };
            const mount=id=>{
              const el=doc.createElement("p"),item="chat/host/"+id;
              doc.body.append(el);
              whenShown(el,"A long original reply ".repeat(200)+id,"host",s=>{el.textContent=s;},{item,now:true});
              el.insertAdjacentHTML("afterend",other(item));
              return [el,doc.querySelectorAll("[data-turn]").at(-1)];
            };
            const [first,button]=mount(1);
            await flush(50);assert(button.disabled);
            reply={texts:["Completed translation"],status:["ok"]};
            await check();assert.equal(first.textContent,"Completed translation");
            reply={texts:[null],status:["kept"]};
            const [second,next]=mount(2);
            await flush(50);dispatch(next,"click");
            reply=pending;await flush(50);
            assert(!next.disabled);assert.equal(next.textContent,WORDS.soon);
            for(let k=0;k<9;k++)await check();
            assert.equal(calls.filter(c=>!c.quick).length,2+1+5,"a page looks again five times and then stops");
            assert(second.textContent.startsWith("A long original"));assert.equal(next.textContent,WORDS.silent);
            const [third]=mount(3);
            await flush(50);third.remove();const sent=calls.length;await check();assert.equal(calls.length,sent);
            // A tap that nobody answers ends after twenty seconds, and does not wait for the requests of the page.
            reply="silent";
            for(const id of [4,5,6])mount(id);
            await flush(50);const before=calls.length;
            dispatch(next,"click");await flush(50);assert.equal(calls.length,before+1);assert(next.disabled);
            await flush(20000);assert(!next.disabled);assert.equal(next.textContent,WORDS.silent);
            // Three requests that never end do not stop the translation of everything else.
            await flush(45000);reply={texts:["Later"],status:["ok"]};
            const [last]=mount(7);await flush(50);assert.equal(last.textContent,"Later");
            // Without a network it says so, and goes on by itself when there is one.
            Object.defineProperty(globalThis,"navigator",{value:{onLine:false},configurable:true});
            reply=null;const [away,off]=mount(8);await flush(50);
            assert.equal(off.textContent,WORDS.noNet);
            navigator.onLine=true;reply={texts:["Back"],status:["ok"]};
            heard.online();await flush(50);assert.equal(away.textContent,"Back");
            // A part is there already. The rest comes without a tap.
            reply={texts:["One part. The rest."],status:["partial"],retryAfter:[3]};
            const [part,turn]=mount(9);await flush(50);
            assert.equal(part.textContent,"One part. The rest.");assert.equal(turn.textContent,WORDS.original);
            reply={texts:["All parts."],status:["ok"]};await check();assert.equal(part.textContent,"All parts.");
            console.log(JSON.stringify("done"));
        """)
        self.assertEqual(out, "done")

    def test_visible_progress_does_not_wait_for_long_replies(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, r"""
            import assert from "node:assert/strict";
            import {fakeTimers,installGlobals,settle} from "./dom.js";
            const timers=fakeTimers(),doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            const {whenShown}=await import("./shown.js"),calls=[];
            const short="Checking the next item.",long="Original long reply. ".repeat(200).trim();
            let finish;
            globalThis.fetch=async(_,options)=>{
              const {texts,quick}=JSON.parse(options.body);calls.push(texts);
              // The first look never waits. Neither of the two is there yet.
              if(quick)return {ok:true,json:async()=>({texts:texts.map(()=>null),status:texts.map(()=>"pending")})};
              if(texts.includes(long))await new Promise(done=>{finish=done;});
              return {ok:true,json:async()=>({texts:texts.map(t=>t===short?"Quick result":"Long result")})};
            };
            const mount=text=>{
              const el=doc.createElement("div");doc.body.append(el);
              whenShown(el,text,"host",s=>{el.textContent=s;},{item:"chat/host/"+doc.body.children.length,now:true});
              return el;
            };
            const answer=mount(long),progress=mount(short);
            timers.flush(t=>t.ms===50);await settle();
            timers.flush(t=>t.ms===50);await settle();
            assert.equal(progress.textContent,"Quick result");
            assert.equal(answer.textContent,long);
            finish();await settle();
            assert.equal(answer.textContent,"Long result");
            console.log(JSON.stringify(calls.map(texts=>texts.length)));
        """)
        self.assertEqual(out, [2, 1, 1])

    def test_partial_translation_retries_only_missing_parts(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, r"""
            import assert from "node:assert/strict";
            import {dispatch,fakeTimers,installGlobals,settle} from "./dom.js";
            const WORDS={original:"\u539f\u6587"};
            const timers=fakeTimers(),doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            const {toRead,other}=await import("./shown.js"),item="report/3",calls=[];
            globalThis.fetch=async (url,options)=>{
              const body=JSON.parse(options.body);calls.push(body);
              const good=body.kind==="text"||body.retry;
              return {ok:true,json:async()=>({texts:[good?"Translated "+body.kind:null],status:[good?"ok":calls.length>3?"kept":"wait"]})};
            };
            doc.body.innerHTML=toRead("Report title","host",{item})+toRead("Report body","host",{item,kind:"gist"})+other(item);
            const flush=async()=>{timers.flush(t=>t.ms===50);await settle();};
            await flush();const button=doc.querySelector("[data-turn]");
            dispatch(button,"click");await flush();
            assert.deepEqual(calls.at(-1),{about:"host",kind:"gist",texts:["Report body"],retry:true});
            assert(doc.body.textContent.includes("Translated textTranslated gist"));
            dispatch(button,"click");assert(doc.body.textContent.startsWith("Report title"));
            dispatch(button,"click");await flush();
            assert.equal(calls.length,3);
            // A summary that was refused leaves no complaint beside the title, and switching to and fro costs nothing.
            const next="report/4";
            doc.body.innerHTML=toRead("Another title","host",{item:next})+toRead("Another body","host",{item:next,kind:"gist"})+other(next);
            await flush();const turn=doc.querySelector("[data-turn]");
            assert.equal(turn.textContent,WORDS.original);
            for(let k=0;k<4;k++){dispatch(turn,"click");await flush();}
            console.log(JSON.stringify(calls.length));
        """)
        self.assertEqual(out,5)

    def test_translation_repaint_visits_each_live_item_once_per_pass(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, """
            import assert from "node:assert/strict";
            import {dispatch, fakeTimers, installGlobals, settle} from "./dom.js";
            const timers=fakeTimers(), doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            let reads=0,rects=0;
            const Native=WeakMap;
            globalThis.WeakMap=class extends Native{get(key){reads++;return super.get(key);}};
            const {whenShown,other,renew}=await import("./shown.js");
            globalThis.WeakMap=Native;
            const calls=[];
            globalThis.fetch=async (path,options)=>{
              assert.equal(path,"/controller/shown");
              const texts=JSON.parse(options.body).texts;
              calls.push(texts);
              return {ok:true,json:async()=>({texts:texts.map(t=>"Translated "+t)})};
            };
            function add(i,local=true,top=0){
              const item="chat/host/"+i,el=doc.createElement("p");
              doc.body.append(el);
              el.getBoundingClientRect=()=>{rects++;return {top,bottom:top+20,left:1,right:200,height:20};};
              whenShown(el,"Original item "+i,"host",t=>{el.textContent=t;},{item,localized:local?"Local "+i:"",now:true});
              el.insertAdjacentHTML("afterend",other(item));
              return el;
            }
            const rows=Array.from({length:128},(_,i)=>add(i)),mirror=add(7);
            const buttons=doc.querySelectorAll("[data-turn]");
            reads=0;renew(doc.body);
            // One pass for changed keys, one for currently visible groups, one for drawing.
            assert(reads<=4*(rows.length+1),"translation controls rescanned the page "+reads+" times");
            assert.equal(buttons.length,129);
            dispatch(buttons.at(-1),"click");
            assert.equal(rows[7].textContent,"Original item 7");
            assert.equal(mirror.textContent,rows[7].textContent);
            assert.equal(rows[8].textContent,"Local 8");
            assert.equal(buttons[7].ariaPressed,"false");
            assert.equal(buttons[8].ariaPressed,"true");
            const flush=async()=>{timers.flush(t=>t.ms===50);await settle();};
            rects=0;add(128,false);await flush();
            assert.equal(rects,0,"a single request needs no priority sort");
            rects=0;add(129,false,-100);add(130,false);add(131,false,-100);add(131,false);await flush();
            assert(rects<=4,"only waiting texts should be measured");
            console.log(JSON.stringify(calls));
        """)
        self.assertEqual(out,[["Original item 128"],["Original item 130","Original item 131","Original item 129"]])

    def test_translation_keeps_the_reading_place_including_new_buttons(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, """
            import {fakeTimers, installGlobals, settle} from "./dom.js";
            const timers=fakeTimers(), doc=installGlobals({lang:"zh-CN",dataset:{shown:"zh"}});
            const {whenShown,other}=await import("./shown.js");
            globalThis.fetch=async (_,req)=>({ok:true,json:async()=>({
              texts:JSON.parse(req.body).texts.map(t=>"Translated "+t)
            })});
            async function read(id,oldPitch,newPitch,offset,end=false,view=400){
              doc.body.innerHTML='<div class="dialogue"><div></div><div></div></div>';
              const log=doc.body.firstElementChild,[above,here]=log.children;
              log.clientHeight=view;
              log.getBoundingClientRect=()=>({top:60,bottom:60+view});
              let height,pitch,scroll=0;
              const start=()=>height+(log.children[1].hidden?0:41);
              Object.defineProperty(log,"scrollHeight",{get:()=>start()+pitch*2+500+(log.children[3].hidden?0:41)});
              Object.defineProperty(log,"scrollTop",{get:()=>scroll,
                set:y=>scroll=Math.max(0,Math.min(y,log.scrollHeight-log.clientHeight))});
              const rect=(y,h)=>({top:y+60-log.scrollTop,bottom:y+60-log.scrollTop+h,height:h});
              above.getBoundingClientRect=()=>rect(0,height);
              here.getBoundingClientRect=()=>rect(start(),pitch*2);
              function bind(el,draw){
                const item=id+(el===above?" first":" second");
                whenShown(el,item,"host",t=>draw(t.startsWith("Translated")),{item,now:true});
                el.insertAdjacentHTML("afterend",other(item));
              }
              bind(above,translated=>{
                height=translated?550:850;
                above.innerHTML="<p></p>";
                above.firstElementChild.getBoundingClientRect=()=>rect(0,height);
              });
              bind(here,translated=>{
                pitch=translated?newPitch:oldPitch;
                here.innerHTML="<p>129</p><p>130</p>";
                [...here.children].forEach((p,i)=>p.getBoundingClientRect=()=>rect(start()+pitch*i,pitch-10));
              });
              for(const b of log.querySelectorAll("button"))b.getBoundingClientRect=()=>b.hidden?rect(-1,0):
                rect(b===log.children[1]?height:start()+pitch*2,41);
              timers.flush(t=>t.ms===50);
              // Move by hand while both replies are in flight.
              log.scrollTop=end?log.scrollHeight-log.clientHeight:start()+pitch-offset;
              await settle();
              if(end)return log.scrollHeight-log.clientHeight-log.scrollTop;
              if(id==="Top")return log.scrollTop;
              return [...here.children].map(p=>p.getBoundingClientRect().top-60);
            }
            console.log(JSON.stringify([await read("Narrow answer",270,236,199),
              await read("Short answer",180,260,50),await read("Long answer",610,910,510),
              await read("At the end",200,120,0,true),await read("Fits",50,610,0,true,1500),
              await read("Top",50,610,900,false,1400),await read("Shrinks",610,130,510)]));
        """)
        self.assertEqual(out, [[-37, 199], [-210, 50], [-150, 760], 0, 0, 0, [-20, 110]])

    def test_what_lies_in_a_closed_fold_is_known_without_a_layout(self):
        out = self.run_js(["shown.js", "lang.js"], {
            "ui.js": "export const esc=String;", "targets.js": "export const targets=[];",
        }, """
            import {installGlobals} from "./dom.js";
            const doc=installGlobals();
            const {folded}=await import("./shown.js");
            doc.body.innerHTML='<p></p><details><summary><b></b></summary><i></i><details><summary><s></s></summary><u></u></details></details>';
            const [outer,inner]=doc.querySelectorAll("details"),look=()=>["p","b","i","s","u"].filter(tag=>folded(doc.body.querySelector(tag))).join("");
            const states=[];
            for(const [a,b] of [[false,false],[true,false],[false,true],[true,true]]){outer.open=a;inner.open=b;states.push(look());}
            console.log(JSON.stringify(states));
        """)
        self.assertEqual(out, ["isu", "u", "isu", ""])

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
            const sent=[];
            globalThis.fetch = async (url,options) => {
              if (url === "/controller/shown") {
                sent.push(...JSON.parse(options.body).texts);
                return {ok: true, json: async () => ({texts: ["translated reply"]})};
              }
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
            // A collapsed chat hides the dialogue. Its own observer never fires.
            const feed=chatRoot.querySelector(".dialogue"),draft=chatRoot.querySelector("textarea");
            const progress=doc.createElement("div");
            progress.className="piece";progress.dataset.state="busy";
            const preview=doc.createElement("span");
            preview.className="piece-now";progress.append(preview);feed.append(progress);
            const item="chat/host/m2";
            whenShown(preview,"Checking the next 35 files.","host",s=>{preview.textContent=s;},{item});
            preview.insertAdjacentHTML("afterend",other(item));
            progress.querySelector("[data-turn]").cloneNode=()=>{
              const copy=doc.createElement("button");copy.dataset.turn=item;return copy;
            };
            box.querySelector(".fl-last").after=el=>box.append(el);
            draft.value="An unsent draft";
            dispatch(box.querySelector("[data-act=line]"),"click");
            timers.flush(t=>t.ms===50);await settle();
            const sentWithDraft=sent.length;
            draft.value="";
            floating.page("tasks","host");
            timers.flush(t=>t.ms===50);await settle();
            floating.page("tasks","host");
            const compact=box.querySelector(".fl-last").textContent;
            chatRoot.querySelector("#mic").setAttribute("aria-pressed","true");
            floating.talk("map");
            const recordingIn = box.dataset.space;

            console.log(JSON.stringify({sent,sentWithDraft,compact:compact.includes("translated reply"),recordingIn, reparented, before, afterFirst, labelSwitched, clicksAfterFirst, afterSecond, labelRestored, clicksAfterSecond}));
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
            "sentWithDraft": 1, "compact": True,
            "sent": ["Hello world from agent", "Checking the next 35 files."],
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
