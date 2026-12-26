"""Client-side page behaviour in Node with a small DOM and deterministic timers."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC

DOM_JS = r'''
const VOID = new Set(["input", "meta", "img", "br", "hr", "source", "link"]);
const decode = s => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
const encode = s => String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const toAttr = k => "data-" + k.replace(/[A-Z]/g, c => "-" + c.toLowerCase());

globalThis.Event = class Event {
  constructor(type, opts = {}) {
    this.type = type;
    this.bubbles = !!opts.bubbles;
    this.cancelable = !!opts.cancelable;
    this.defaultPrevented = false;
    this.stopped = false;
    this.target = null;
    this.currentTarget = null;
  }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this.stopped = true; }
};
globalThis.CustomEvent = class CustomEvent extends globalThis.Event {
  constructor(type, opts = {}) { super(type, opts); this.detail = opts.detail; }
};

function addListener(target, type, fn, opts) {
  const capture = typeof opts === "boolean" ? opts : !!opts?.capture;
  const once = typeof opts === "object" && !!opts?.once;
  (target._listeners ||= []).push({type, fn, capture, once});
}
function removeListener(target, type, fn, opts) {
  const capture = typeof opts === "boolean" ? opts : !!opts?.capture;
  if (!target._listeners) return;
  target._listeners = target._listeners.filter(l => !(l.type === type && l.fn === fn && l.capture === capture));
}
function fire(target, ev, phase) {
  ev.currentTarget = target;
  for (const l of (target._listeners || []).slice()) {
    if (l.type !== ev.type || l.capture !== (phase === "capture")) continue;
    if (l.once) removeListener(target, l.type, l.fn, l.capture);
    l.fn.call(target, ev);
  }
  if (phase === "bubble" && typeof target["on" + ev.type] === "function") target["on" + ev.type](ev);
}

function matchSimple(el, part, scope) {
  if (part === ":scope") return el === scope;
  let rest = part;
  while (true) {
    const m = rest.match(/:not\(([^()]+)\)/);
    if (!m) break;
    if (matchSimple(el, m[1].trim(), scope)) return false;
    rest = rest.slice(0, m.index) + rest.slice(m.index + m[0].length);
  }
  let i = 0;
  const tag = rest.match(/^[a-zA-Z0-9-]+/);
  if (tag) {
    if (el.tagName !== tag[0].toUpperCase()) return false;
    i = tag[0].length;
  }
  while (i < rest.length) {
    const ch = rest[i];
    if (ch === "#") {
      const m = rest.slice(i + 1).match(/^[a-zA-Z0-9_-]+/);
      if (!m || el.id !== m[0]) return false;
      i += 1 + m[0].length;
    } else if (ch === ".") {
      const m = rest.slice(i + 1).match(/^[a-zA-Z0-9_-]+/);
      if (!m || !el.classList.contains(m[0])) return false;
      i += 1 + m[0].length;
    } else if (ch === "[") {
      const end = rest.indexOf("]", i);
      if (end < 0) return false;
      const body = rest.slice(i + 1, end), eq = body.indexOf("=");
      if (eq < 0) {
        if (!el.attrs.has(body.trim().toLowerCase())) return false;
      } else {
        const k = body.slice(0, eq).trim().toLowerCase();
        let v = body.slice(eq + 1).trim();
        if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
        if (el.attrs.get(k) !== v) return false;
      }
      i = end + 1;
    } else if (ch === "*") {
      i++;
    } else {
      return false;
    }
  }
  return true;
}
function matchChain(el, tokens, idx, scope) {
  if (!matchSimple(el, tokens[idx], scope)) return false;
  if (idx === 0) return true;
  if (tokens[idx - 1] === ">") return !!el.parentNode && matchChain(el.parentNode, tokens, idx - 2, scope);
  for (let p = el.parentNode; p; p = p.parentNode) if (matchChain(p, tokens, idx - 2, scope)) return true;
  return false;
}
function matchesSelector(el, sel, scope = null) {
  for (const raw of sel.split(",")) {
    const s = raw.trim();
    if (!s) continue;
    const tokens = [];
    let cur = "", inBracket = 0, inParen = 0;
    for (const ch of s) {
      if (ch === "[") inBracket++;
      else if (ch === "]") inBracket--;
      else if (ch === "(") inParen++;
      else if (ch === ")") inParen--;
      if (!inBracket && !inParen && (ch === ">" || /\s/.test(ch))) {
        if (cur) { tokens.push(cur); cur = ""; }
        if (ch === ">") { if (tokens[tokens.length - 1] === " ") tokens.pop(); tokens.push(">"); }
        else if (tokens.length && tokens[tokens.length - 1] !== ">" && tokens[tokens.length - 1] !== " ") tokens.push(" ");
        continue;
      }
      cur += ch;
    }
    if (cur) tokens.push(cur);
    if (tokens.length && matchChain(el, tokens, tokens.length - 1, scope)) return true;
  }
  return false;
}

function parseHTML(html) {
  const root = new El("#root"), stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)((?:\s+[^\s=/>]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(html))) {
    const top = stack[stack.length - 1];
    if (m[1]) {
      const name = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === name) {
          if (name === "TEXTAREA") stack[i]._value = stack[i].textContent;
          stack.length = i;
          break;
        }
      }
    } else if (m[2]) {
      const el = new El(m[2]);
      const attrRe = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
      let a;
      while ((a = attrRe.exec(m[3] || ""))) el.attrs.set(a[1].toLowerCase(), decode(a[2] ?? a[3] ?? a[4] ?? ""));
      if (el.tagName === "INPUT") el._value = el.attrs.get("value") ?? "";
      top.append(el);
      if (!m[4] && !VOID.has(m[2].toLowerCase())) stack.push(el);
    } else if (m[5]) {
      top.childNodes.push(decode(m[5]));
    }
  }
  return root.childNodes;
}

export class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.childNodes = [];
    this.parentNode = null;
    this.scrollTop = 0;
    this.inert = false;
    this.readOnly = false;
    this.validity = {valid: true, valueMissing: false};
    this.dataset = new Proxy({}, {
      get: (_, k) => typeof k === "string" ? this.attrs.get(toAttr(k)) : undefined,
      set: (_, k, v) => { this.attrs.set(toAttr(k), String(v)); return true; },
      has: (_, k) => typeof k === "string" && this.attrs.has(toAttr(k)),
      deleteProperty: (_, k) => { this.attrs.delete(toAttr(k)); return true; },
      ownKeys: () => [...this.attrs.keys()].filter(k => k.startsWith("data-")).map(k => k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())),
      getOwnPropertyDescriptor: (_, k) => this.attrs.has(toAttr(k)) ? {enumerable: true, configurable: true, value: this.attrs.get(toAttr(k))} : undefined,
    });
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); cs.forEach(c => s.add(c)); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); cs.forEach(c => s.delete(c)); this.className = [...s].join(" "); },
      toggle: (c, force) => { const has = this.classList.contains(c), on = force === undefined ? !has : !!force; on ? this.classList.add(c) : this.classList.remove(c); return on; },
      contains: c => this.className.split(/\s+/).includes(c),
    };
  }
  get parentElement() { return this.parentNode; }
  get children() { return this.childNodes.filter(c => c instanceof El); }
  get firstChild() { return this.childNodes[0] ?? null; }
  get firstElementChild() { return this.children[0] ?? null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] ?? null; }
  get lastElementChild() { return this.children[this.children.length - 1] ?? null; }
  get isConnected() {
    for (let cur = this; cur; cur = cur.parentNode) if (cur === document.documentElement) return true;
    return false;
  }
  get id() { return this.attrs.get("id") ?? ""; }
  set id(v) { this.attrs.set("id", String(v)); }
  get className() { return this.attrs.get("class") ?? ""; }
  set className(v) { this.attrs.set("class", String(v)); }
  get name() { return this.attrs.get("name") ?? ""; }
  set name(v) { this.attrs.set("name", String(v)); }
  get type() { return this.attrs.get("type") ?? ""; }
  set type(v) { this.attrs.set("type", String(v)); }
  get title() { return this.attrs.get("title") ?? ""; }
  set title(v) { this.attrs.set("title", String(v)); }
  get content() { return this.attrs.get("content") ?? ""; }
  set content(v) { this.attrs.set("content", String(v)); }
  get lang() { return this.attrs.get("lang") ?? ""; }
  set lang(v) { this.attrs.set("lang", String(v)); }
  get hidden() { return this.attrs.has("hidden"); }
  set hidden(v) { if (v) this.attrs.set("hidden", ""); else this.attrs.delete("hidden"); }
  get open() { return this.attrs.has("open"); }
  set open(v) { if (v) this.attrs.set("open", ""); else this.attrs.delete("open"); }
  get disabled() { return this.attrs.has("disabled"); }
  set disabled(v) { if (v) this.attrs.set("disabled", ""); else this.attrs.delete("disabled"); }
  get required() { return this.attrs.has("required"); }
  set required(v) { if (v) this.attrs.set("required", ""); else this.attrs.delete("required"); }
  get checked() { return this._checked ?? this.attrs.has("checked"); }
  set checked(v) { this._checked = !!v; }
  get maxLength() { return this._maxLength ?? (this.attrs.has("maxlength") ? Number(this.attrs.get("maxlength")) : -1); }
  set maxLength(v) { this._maxLength = Number(v); }
  get options() { return this.querySelectorAll("option"); }
  get selectedIndex() {
    const opts = this.options;
    if (!opts.length) return -1;
    if (this._value !== undefined) { const i = opts.findIndex(o => o.value === this._value); if (i >= 0) return i; }
    const s = opts.findIndex(o => o.attrs.has("selected"));
    return s >= 0 ? s : 0;
  }
  get value() {
    if (this.tagName === "SELECT") { const opts = this.options, i = this.selectedIndex; return i >= 0 ? opts[i].value : (this._value ?? ""); }
    if (this.tagName === "OPTION") return this._value ?? this.attrs.get("value") ?? this.textContent;
    return this._value ?? this.attrs.get("value") ?? "";
  }
  set value(v) { this._value = String(v ?? ""); }
  get elements() {
    const controls = () => this.querySelectorAll("input,select,textarea,button,fieldset");
    return new Proxy({}, {
      get: (_, k) => {
        if (k === Symbol.iterator) return () => controls()[Symbol.iterator]();
        if (k === "length") return controls().length;
        if (typeof k === "string" && /^\d+$/.test(k)) return controls()[Number(k)];
        return controls().find(c => c.name === k);
      },
    });
  }
  getAttribute(k) { return this.attrs.has(k.toLowerCase()) ? this.attrs.get(k.toLowerCase()) : null; }
  setAttribute(k, v) { this.attrs.set(k.toLowerCase(), String(v)); }
  removeAttribute(k) { this.attrs.delete(k.toLowerCase()); }
  hasAttribute(k) { return this.attrs.has(k.toLowerCase()); }
  get textContent() { return this.childNodes.map(c => c instanceof El ? c.textContent : c).join(""); }
  set textContent(v) {
    for (const c of this.childNodes) if (c instanceof El) c.parentNode = null;
    this.childNodes = v === "" || v == null ? [] : [String(v)];
  }
  get outerHTML() {
    const tag = this.tagName.toLowerCase();
    const attrStr = [...this.attrs].map(([k, v]) => v === "" ? ` ${k}` : ` ${k}="${encode(v)}"`).join("");
    if (VOID.has(tag)) return `<${tag}${attrStr}>`;
    return `<${tag}${attrStr}>${this.childNodes.map(c => c instanceof El ? c.outerHTML : encode(c)).join("")}</${tag}>`;
  }
  set innerHTML(html) {
    for (const c of this.childNodes) if (c instanceof El) c.parentNode = null;
    this.childNodes = [];
    for (const c of parseHTML(String(html ?? ""))) {
      if (c instanceof El) c.parentNode = this;
      this.childNodes.push(c);
    }
  }
  insertAdjacentHTML(pos, html) {
    if (pos !== "beforeend") throw new Error("unsupported pos " + pos);
    for (const c of parseHTML(String(html ?? ""))) {
      if (c instanceof El) c.parentNode = this;
      this.childNodes.push(c);
    }
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n instanceof El) { n.remove(); n.parentNode = this; this.childNodes.push(n); }
      else this.childNodes.push(String(n));
    }
  }
  replaceChildren(...nodes) {
    for (const c of this.childNodes) if (c instanceof El) c.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }
  replaceWith(...nodes) {
    const p = this.parentNode;
    if (!p) return;
    const i = p.childNodes.indexOf(this);
    if (i < 0) return;
    this.parentNode = null;
    const add = nodes.map(n => {
      if (n instanceof El) { n.remove(); n.parentNode = p; return n; }
      return String(n);
    });
    p.childNodes.splice(i, 1, ...add);
  }
  remove() {
    const p = this.parentNode;
    if (!p) return;
    const i = p.childNodes.indexOf(this);
    if (i >= 0) p.childNodes.splice(i, 1);
    this.parentNode = null;
  }
  add(opt) { this.append(opt); }
  showModal() { this.open = true; }
  close() { if (!this.open) return; this.open = false; this.dispatchEvent(new Event("close")); }
  focus() {}
  select() {}
  scrollIntoView() {}
  setCustomValidity() {}
  getBoundingClientRect() { return {top: 0, bottom: 10, left: 0, right: 10, width: 10, height: 10}; }
  matches(sel) { return matchesSelector(this, sel, this); }
  closest(sel) { for (let cur = this; cur; cur = cur.parentNode) if (matchesSelector(cur, sel, cur)) return cur; return null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = node => {
      for (const c of node.childNodes) {
        if (!(c instanceof El)) continue;
        if (matchesSelector(c, sel, this)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  addEventListener(type, fn, opts) { addListener(this, type, fn, opts); }
  removeEventListener(type, fn, opts) { removeListener(this, type, fn, opts); }
  dispatchEvent(ev) {
    ev.target = this;
    const path = [];
    for (let p = this.parentNode; p; p = p.parentNode) path.push(p);
    if (this.isConnected) path.push(document);
    for (const node of [...path].reverse()) if (!ev.stopped) fire(node, ev, "capture");
    if (!ev.stopped) { fire(this, ev, "capture"); fire(this, ev, "bubble"); }
    if (ev.bubbles) for (const node of path) if (!ev.stopped) fire(node, ev, "bubble");
    return !ev.defaultPrevented;
  }
}

function makeStorage() {
  const proto = {
    getItem(k) { return Object.hasOwn(this, k) ? this[k] : null; },
    setItem(k, v) { this[k] = String(v); },
    removeItem(k) { delete this[k]; },
  };
  return Object.create(proto);
}

export function setup({lang = "en", hub = "hub", prompts = "", shown = "", signIn = ""} = {}) {
  let now = 1700000000000, nextTimer = 1;
  Date.now = () => now;
  const timers = new Map();
  globalThis.setTimeout = (fn, ms = 0, ...args) => { const id = nextTimer++; timers.set(id, {fn, args, ms, repeat: false}); return id; };
  globalThis.clearTimeout = id => { timers.delete(id); };
  globalThis.setInterval = (fn, ms = 0, ...args) => { const id = nextTimer++; timers.set(id, {fn, args, ms, repeat: true}); return id; };
  globalThis.clearInterval = id => { timers.delete(id); };
  globalThis.AbortSignal = {};
  globalThis.requestAnimationFrame = () => 0;
  globalThis.matchMedia = () => ({matches: false});
  globalThis.NodeFilter = {SHOW_TEXT: 4};
  globalThis.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
  globalThis.innerWidth = 1000;
  globalThis.innerHeight = 800;
  globalThis.localStorage = makeStorage();
  globalThis.sessionStorage = makeStorage();
  globalThis.location = {host: "hub.local", hash: "", pathname: "/ultra", replaced: [], replace(u) { this.replaced.push(u); }};
  Object.defineProperty(globalThis, "navigator", {value: {userAgent: "node", clipboard: {writeText: async () => {}}}, configurable: true});
  globalThis.Option = class { constructor(text = "", value = text) { const o = new El("option"); o.textContent = text; o.value = String(value); return o; } };
  globalThis.FormData = class {
    constructor(form) { this._form = form; }
    *[Symbol.iterator]() {
      for (const c of this._form.querySelectorAll("input,select,textarea")) {
        if (!c.name || c.disabled || (c.type === "checkbox" && !c.checked)) continue;
        yield [c.name, c.value];
      }
    }
  };

  const html = new El("html"), head = new El("head"), body = new El("body");
  html.lang = lang;
  html.dataset.hub = hub;
  if (prompts) html.dataset.prompts = prompts;
  if (shown) html.dataset.shown = shown;
  if (signIn) { const m = new El("meta"); m.name = "sign-in"; m.content = signIn; head.append(m); }
  html.append(head, body);

  globalThis.document = {
    documentElement: html, head, body, hidden: false,
    createElement: tag => new El(tag),
    createTreeWalker: () => ({nextNode: () => null}),
    querySelector: sel => html.querySelector(sel),
    querySelectorAll: sel => html.querySelectorAll(sel),
    addEventListener(type, fn, opts) { addListener(this, type, fn, opts); },
    removeEventListener(type, fn, opts) { removeListener(this, type, fn, opts); },
    dispatchEvent(ev) { ev.target = this; fire(this, ev, "capture"); fire(this, ev, "bubble"); return !ev.defaultPrevented; },
  };
  globalThis.window = globalThis;
  globalThis.addEventListener = (type, fn, opts) => addListener(globalThis, type, fn, opts);
  globalThis.removeEventListener = (type, fn, opts) => removeListener(globalThis, type, fn, opts);
  globalThis.dispatchEvent = ev => { ev.target = globalThis; fire(globalThis, ev, "capture"); fire(globalThis, ev, "bubble"); return !ev.defaultPrevented; };

  let onFetch = async () => { throw new Error("unexpected fetch"); };
  globalThis.fetch = (...args) => onFetch(...args);

  return {
    setFetch: fn => { onFetch = fn; },
    setNow: ms => { now = ms; },
    advance: ms => { now += ms; },
    now: () => now,
    json: (data, status = 200) => ({ok: status >= 200 && status < 300, status, headers: {get: () => null}, json: async () => data}),
    defer: () => { let resolve, reject; const promise = new Promise((res, rej) => { resolve = res; reject = rej; }); return {promise, resolve, reject}; },
    flush: async () => { for (let i = 0; i < 16; i++) await Promise.resolve(); },
    pendingTimers: (filter = () => true) => [...timers.values()].filter(filter),
    runTimers: (filter = () => true) => {
      for (const [id, t] of [...timers.entries()]) {
        if (!timers.has(id) || !filter(t)) continue;
        if (!t.repeat) timers.delete(id);
        t.fn(...t.args);
      }
    },
  };
}
'''


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageBehaviourTests(unittest.TestCase):
    def run_js(self, copy_files, stubs, script):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            (root/"dom.js").write_text(DOM_JS)
            for name in copy_files:
                shutil.copy(STATIC/name, root/name)
            for name, content in stubs.items():
                (root/name).write_text(content)
            (root/"run.js").write_text(script+"\nprocess.exit(0);\n")
            done = subprocess.run([shutil.which("node"), "run.js"], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
            return json.loads(done.stdout)

    def test_new_project_aborts_on_failed_dictation_or_closed_dialog(self):
        dictation_stub = r'''
export let lastVoice = null;
export function dictation({controls}) {
  let active = false, stopWait = null, nextResult = true;
  const api = {
    deferStop: false,
    current: () => active,
    listening: () => active,
    start() { active = true; },
    setNext(v) { nextResult = v; },
    stop(immediate = false) {
      if (!active) return Promise.resolve(false);
      if (immediate) {
        active = false;
        controls();
        if (stopWait) { const r = stopWait; stopWait = null; r(false); }
        return Promise.resolve(false);
      }
      if (api.deferStop) return new Promise(r => { stopWait = r; });
      active = false;
      controls();
      return Promise.resolve(nextResult);
    },
  };
  return lastVoice = api;
}
'''
        script = r'''
import {setup} from "./dom.js";
import {lastVoice} from "./dictation.js";
const env = setup({lang: "en", hub: "hub", prompts: "en"});
const submits = [], errors = [], toasts = [];
let filedCount = 0, voiceReply = null, voiceCalls = 0;
const formInfo = {model: "m1", effort: "medium", folders: [], models: {m1: "M1"}, efforts: ["medium"], items: []};
env.setFetch(async (url, opts) => {
  const body = opts?.body ? JSON.parse(opts.body) : {};
  if (url === "/controller/project" && body.op === "form") return env.json(formInfo);
  if (url === "/controller/project" && body.op === "submit") { submits.push(body); return env.json({online: true, items: []}); }
  if (url === "/controller/status") return env.json({ticket: "t1"});
  if (url === "/controller/voice") { voiceCalls++; return voiceReply ? voiceReply() : env.json({text: "Translated"}); }
  throw new Error("unexpected " + url);
});
const sheet = document.createElement("dialog"), panel = document.createElement("div");
sheet.append(panel);
document.body.append(sheet);
const modal = (_, html) => { panel.innerHTML = html; if (!sheet.open) sheet.showModal(); };
const guarded = action => async event => {
  const target = event.currentTarget;
  if (target.inert) return;
  target.inert = true;
  try { await action(event); }
  catch (err) { errors.push(err.message); }
  finally { target.inert = false; }
};
const {newProject} = await import("./newproject.js");
const open = async () => {
  await newProject({modal, sheet, panel, toast: m => toasts.push(m), guarded, filed: () => { filedCount++; }});
  return panel.querySelector("#projectForm");
};
const submit = form => { const ev = new Event("submit"); ev.currentTarget = form; return form.onsubmit(ev); };

// 1. Dictation times out or hits maxLength (voice.stop() resolves to false): must not submit or wipe form.
let form = await open();
form.elements.title.value = "Star";
form.elements.name.value = "star";
form.elements.purpose.value = "Build a game";
form.oninput();
lastVoice.start();
lastVoice.setNext(false);
await submit(form);
const afterFailedVoice = {submits: submits.length, hasField: !!form.querySelector("textarea"), errors: errors.length};

// 2. Dialog closes while voice.stop() is finishing: must not submit.
lastVoice.start();
lastVoice.deferStop = true;
const waitCloseVoice = submit(form);
await env.flush();
sheet.close();
await waitCloseVoice;
const afterClosedVoice = {submits: submits.length, errors: errors.length};

// 3. Dialog closes while own.ready() is translating Chinese text (translation resolves after close): must not submit.
form = await open();
const restoredTitle = form.elements.title.value;
form.elements.purpose.value = "\u4e2d\u6587\u9879\u76ee";
form.oninput();
let deferred = env.defer();
voiceReply = () => deferred.promise;
const waitTranslateOk = submit(form);
await env.flush();
sheet.close();
deferred.resolve(env.json({text: "Chinese project"}));
await waitTranslateOk;
const afterClosedTranslateOk = {submits: submits.length, errors: errors.length};

// 4. Dialog closes and reopens (detaching old form) while own.ready() rejects: must suppress late error and keep new draft.
form = await open();
form.elements.purpose.value = "\u53e6\u4e00\u4e2a\u9879\u76ee";
form.oninput();
deferred = env.defer();
voiceReply = () => deferred.promise;
const waitTranslateFail = submit(form);
await env.flush();
sheet.close();
const form2 = await open();
form2.elements.title.value = "Moon";
form2.elements.name.value = "moon";
form2.elements.purpose.value = "\u6708\u4eae\u5e94\u7528";
form2.oninput();
deferred.resolve(env.json({error: "Translator down"}, 500));
await waitTranslateFail;
window.dispatchEvent(new Event("pagehide"));
const savedKey = Object.keys(localStorage).find(k => k.endsWith("/new-project"));
const savedTitle = JSON.parse(localStorage.getItem(savedKey)).value.title;
const afterDetachedFail = {submits: submits.length, errors: errors.length, savedTitle};

// 5. Open dialog with successful dictation and translation submits normally.
lastVoice.deferStop = false;
lastVoice.start();
lastVoice.setNext(true);
voiceReply = () => Promise.resolve(env.json({text: "Moon app"}));
await submit(form2);

// 6. Closing during a translation failure clears draft.tongue.failed so reopening still translates on next submit.
sheet.close();
const form3 = await open();
form3.elements.title.value = "Sun";
form3.elements.name.value = "sun";
form3.elements.purpose.value = "\u6d4b\u8bd5\u7ffb\u8bd1";
form3.oninput();
deferred = env.defer();
voiceReply = () => deferred.promise;
const waitClosedFail = submit(form3);
await env.flush();
sheet.close();
deferred.resolve(env.json({error: "Translator down"}, 500));
await waitClosedFail;
window.dispatchEvent(new Event("pagehide"));
const savedKey2 = Object.keys(localStorage).find(k => k.endsWith("/new-project"));
const savedFailed = JSON.parse(localStorage.getItem(savedKey2)).value.tongue.failed;
const form4 = await open();
const voiceBeforeRetry = voiceCalls;
voiceReply = () => Promise.resolve(env.json({text: "Test translation"}));
await submit(form4);
const afterReopenRetry = {savedFailed, voiceCalls: voiceCalls - voiceBeforeRetry, purpose: submits.at(-1).purpose, said: submits.at(-1).said};

console.log(JSON.stringify({afterFailedVoice, afterClosedVoice, restoredTitle, afterClosedTranslateOk, afterDetachedFail,
  submitted: submits, toasts: toasts.length, filedCount, errors: errors.length, afterReopenRetry}));
'''
        out = self.run_js(
            ("newproject.js", "prompts.js", "drafts.js", "ui.js", "lang.js", "shown.js"),
            {"targets.js": 'export const targets=[{id:"host",title:"Host",name:"Host controller",kind:"controller"}];export const providers=[];',
             "dictation.js": dictation_stub},
            script,
        )
        self.assertEqual(out["afterFailedVoice"], {"submits": 0, "hasField": True, "errors": 0})
        self.assertEqual(out["afterClosedVoice"], {"submits": 0, "errors": 0})
        self.assertEqual(out["restoredTitle"], "Star")
        self.assertEqual(out["afterClosedTranslateOk"], {"submits": 0, "errors": 0})
        self.assertEqual(out["afterDetachedFail"], {"submits": 0, "errors": 0, "savedTitle": "Moon"})
        self.assertEqual((len(out["submitted"]), out["toasts"], out["filedCount"], out["errors"]), (2, 2, 2, 0))
        self.assertEqual((out["submitted"][0]["title"], out["submitted"][0]["purpose"], out["submitted"][0]["said"]),
                         ("Moon", "Moon app", "\u6708\u4eae\u5e94\u7528"))
        self.assertEqual(out["afterReopenRetry"], {"savedFailed": "", "voiceCalls": 1, "purpose": "Test translation", "said": "\u6d4b\u8bd5\u7ffb\u8bd1"})

    def test_chinese_rules_view_binds_action_buttons_not_language_toggle(self):
        script = r'''
import {setup} from "./dom.js";
const env = setup({lang: "zh-CN", hub: "hub", shown: "zh"});
const noticeEl = document.createElement("div");
noticeEl.id = "notice";
document.body.append(noticeEl);
const fetched = [];
env.setFetch(async (url, opts) => {
  fetched.push(url);
  if (url === "/controller/shown") {
    const body = JSON.parse(opts.body);
    return env.json({texts: body.texts.map((_, i) => "\u8bd1\u6587" + i)});
  }
  if (url === "/api/rules/7") {
    return env.json({history: [{version: 2, status: "Confirmed", title: "Review changes before publish",
      body: "Always run tests first.", updated: 1700000000, source: "Owner", note: "First entry"}]});
  }
  throw new Error("unexpected " + url);
});
const {rulesPage} = await import("./rules.js");
const root = rulesPage({
  items: [{id: 7, version: 2, category: "Handover", title: "Review changes before publish", status: "Confirmed",
    body: "Always run tests first.", source: "Owner", updated: 1700000000}],
  studios: [],
}, async () => {});
document.body.append(root);
env.runTimers(t => t.ms === 50);
await env.flush();

const card = root.querySelector(".rule-entry");
const [toggle, historyBtn, editBtn] = card.querySelectorAll("button");
const toggleHasOnclick = typeof toggle.onclick === "function";
const beforeToggleLabel = toggle.textContent;
toggle.dispatchEvent(new Event("click", {bubbles: true}));
await env.flush();
const afterToggle = {
  historyFetches: fetched.filter(u => u === "/api/rules/7").length,
  historyHidden: card.querySelector(".rule-history").hidden,
  labelChangedToOther: toggle.textContent !== beforeToggleLabel,
  titleBackToEnglish: card.querySelector("h3").textContent === "Review changes before publish",
};

await historyBtn.onclick();
const afterHistory = {
  historyFetches: fetched.filter(u => u === "/api/rules/7").length,
  historyHidden: card.querySelector(".rule-history").hidden,
  editorOpened: !!document.body.querySelector("dialog.rule-editor"),
};

editBtn.onclick();
const editor = document.body.querySelector("dialog.rule-editor");
const afterEdit = {
  editorOpened: !!editor && editor.open,
  titleValue: editor?.querySelector("form").elements.title.value || "",
};
console.log(JSON.stringify({buttonCount: card.querySelectorAll("button").length, toggleClass: toggle.className, toggleHasOnclick, afterToggle, afterHistory, afterEdit}));
'''
        out = self.run_js(
            ("rules.js", "shown.js", "lang.js", "chinese.js", "ui.js", "drafts.js", "prompts.js"),
            {"targets.js": 'export const targets=[{id:"host",title:"Host",name:"Host controller",kind:"controller"}];export const providers=[];'},
            script,
        )
        self.assertEqual((out["buttonCount"], out["toggleClass"], out["toggleHasOnclick"]), (3, "other", False))
        self.assertEqual(out["afterToggle"], {"historyFetches": 0, "historyHidden": True, "labelChangedToOther": True, "titleBackToEnglish": True})
        self.assertEqual(out["afterHistory"], {"historyFetches": 1, "historyHidden": False, "editorOpened": False})
        self.assertEqual(out["afterEdit"], {"editorOpened": True, "titleValue": "Review changes before publish"})

    def test_failed_device_rename_can_retry_and_cancel_offline(self):
        script = r'''
import {setup} from "./dom.js";
const env = setup({lang: "en", hub: "hub", signIn: "device"});
let calls = [], mode = "ok", currentName = "Laptop";
env.setFetch(async (url, opts) => {
  const body = opts?.body ? JSON.parse(opts.body) : null;
  calls.push({url, body});
  if (mode === "offline") throw new TypeError("offline");
  if (body?.op === "name") {
    if (mode === "bad") return env.json({error: "A name has 1 to 40 characters."}, 400);
    currentName = body.name;
  }
  return env.json({devices: [{id: 1, name: currentName, made: 1700000000, used: 1700000000, here: true}], waiting: false});
});
const {devicesRow} = await import("./devices.js");
const dialog = document.createElement("dialog");
dialog.open = true;
const [box] = devicesRow();
dialog.append(box);
document.body.append(dialog);
await env.flush();

// 1. Rename fails with 400; user fixes it and presses Enter to succeed.
box.querySelector(".dv-name").onclick();
const field = box.querySelector("li input");
mode = "bad";
field.value = "Bad\x07";
field.onkeydown({key: "Enter"});
await env.flush();
const afterBad = {status: box.querySelector("[role=status]").textContent, inputStays: box.querySelector("li input") === field};
mode = "ok";
field.value = "Desk";
field.onkeydown({key: "Enter"});
await env.flush();
const afterRetry = {name: box.querySelector(".dv-name")?.textContent || "", hasInput: !!box.querySelector("li input")};

// 2. Rename fails offline; Escape restores the button locally with zero network calls and clears the error.
box.querySelector(".dv-name").onclick();
const field2 = box.querySelector("li input");
mode = "offline";
field2.value = "Desk 2";
field2.onkeydown({key: "Enter"});
await env.flush();
const hadOfflineError = box.querySelector("[role=status]").textContent.length > 0;
const callsBeforeCancel = calls.length;
let prevented = false, stopped = false;
field2.onkeydown({key: "Escape", preventDefault() { prevented = true; }, stopPropagation() { stopped = true; }});
await env.flush();
const afterEscape = {hadOfflineError, prevented, stopped, name: box.querySelector(".dv-name")?.textContent || "", hasInput: !!box.querySelector("li input"), status: box.querySelector("[role=status]").textContent, extraCalls: calls.length - callsBeforeCancel};

// 3. Empty input after a failed rename restores the button locally offline and clears the error.
box.querySelector(".dv-name").onclick();
const field3 = box.querySelector("li input");
field3.value = "Desk 3";
field3.onkeydown({key: "Enter"});
await env.flush();
const hadEmptyError = box.querySelector("[role=status]").textContent.length > 0;
const callsBeforeEmpty = calls.length;
field3.value = "   ";
field3.onblur();
await env.flush();
const afterEmpty = {hadEmptyError, name: box.querySelector(".dv-name")?.textContent || "", hasInput: !!box.querySelector("li input"), status: box.querySelector("[role=status]").textContent, extraCalls: calls.length - callsBeforeEmpty};

console.log(JSON.stringify({afterBad, afterRetry, afterEscape, afterEmpty}));
'''
        out = self.run_js(
            ("devices.js", "ui.js", "lang.js"),
            {"targets.js": "export const targets=[];export const providers=[];"},
            script,
        )
        self.assertEqual(out["afterBad"], {"status": "A name has 1 to 40 characters.", "inputStays": True})
        self.assertEqual(out["afterRetry"], {"name": "Desk", "hasInput": False})
        self.assertEqual(out["afterEscape"], {"hadOfflineError": True, "prevented": True, "stopped": True, "name": "Desk", "hasInput": False, "status": "", "extraCalls": 0})
        self.assertEqual(out["afterEmpty"], {"hadEmptyError": True, "name": "Desk", "hasInput": False, "status": "", "extraCalls": 0})

    def test_device_polling_stops_on_close_pauses_when_hidden_and_replaces_old_poll(self):
        script = r'''
import {setup} from "./dom.js";
const env = setup({lang: "en", hub: "hub", signIn: "device"});
const devices = [{id: 1, name: "Laptop", made: 1700000000, used: 1700000000, here: true}];
let getCount = 0, addCount = 0, nextGet = null, nextAdd = null;
env.setFetch(async (url, opts) => {
  const body = opts?.body ? JSON.parse(opts.body) : null;
  if (body?.op === "add") {
    addCount++;
    if (nextAdd) { const fn = nextAdd; nextAdd = null; return fn(); }
    const code = "CODE-0000-000" + addCount;
    return env.json({code, link: "http://hub.local/login#" + code, minutes: 10, qr: null});
  }
  getCount++;
  if (nextGet) { const fn = nextGet; nextGet = null; return fn(); }
  return env.json({devices, waiting: true});
});
const {devicesRow} = await import("./devices.js");
const dialog = document.createElement("dialog");
dialog.open = true;
const [box] = devicesRow();
dialog.append(box);
document.body.append(dialog);
await env.flush();

// Start adding a device.
const addBtn = box.querySelector("[data-do=add]");
await addBtn.onclick();
const initialTimers = env.pendingTimers(t => t.ms === 3000).length;

// 1. Pauses network polling while the tab is hidden, then resumes when visible.
document.hidden = true;
const getsBeforeHidden = getCount;
env.runTimers(t => t.ms === 3000);
await env.flush();
const whileHidden = {gets: getCount - getsBeforeHidden, timers: env.pendingTimers(t => t.ms === 3000).length};
document.hidden = false;
env.runTimers(t => t.ms === 3000);
await env.flush();
const afterVisible = {gets: getCount - getsBeforeHidden, timers: env.pendingTimers(t => t.ms === 3000).length};

// 2. Re-clicking Add invalidates an in-flight poll immediately, even if the stale poll resolves BEFORE POST {op:"add"} completes.
const stalePoll = env.defer(), addWait = env.defer();
nextGet = () => stalePoll.promise;
env.runTimers(t => t.ms === 3000);
await env.flush();
nextAdd = () => addWait.promise;
const reAdding = addBtn.onclick();
await env.flush();
stalePoll.resolve(env.json({devices, waiting: false}));
await env.flush();
addWait.resolve(env.json({code: "DDDD-EEEE-FFFF", link: "http://hub.local/login#DDDD-EEEE-FFFF", minutes: 10, qr: null}));
await reAdding;
const afterReAdd = {
  codeVisible: !box.querySelector(".dv-new").hidden,
  code: box.querySelector(".dv-new strong")?.textContent || "",
  status: box.querySelector("[role=status]").textContent,
  timers: env.pendingTimers(t => t.ms === 3000).length,
};

// 3. Double-clicking Add ignores an older add response that finishes after a newer one.
const firstAdd = env.defer(), secondAdd = env.defer();
nextAdd = () => firstAdd.promise;
const click1 = addBtn.onclick();
await env.flush();
nextAdd = () => secondAdd.promise;
const click2 = addBtn.onclick();
await env.flush();
secondAdd.resolve(env.json({code: "NEW2-CODE-2222", link: "http://hub.local/login#NEW2-CODE-2222", minutes: 10, qr: null}));
await click2;
firstAdd.resolve(env.json({code: "OLD1-CODE-1111", link: "http://hub.local/login#OLD1-CODE-1111", minutes: 10, qr: null}));
await click1;
const afterDoubleAdd = {
  code: box.querySelector(".dv-new strong")?.textContent || "",
  timers: env.pendingTimers(t => t.ms === 3000).length,
};

// 4. Failing Add while an existing code is shown displays the error and keeps polling for the existing code.
nextAdd = () => Promise.resolve(env.json({error: "Busy"}, 503));
await addBtn.onclick();
const afterFailedReAdd = {
  codeVisible: !box.querySelector(".dv-new").hidden,
  code: box.querySelector(".dv-new strong")?.textContent || "",
  status: box.querySelector("[role=status]").textContent,
  timers: env.pendingTimers(t => t.ms === 3000).length,
};

// 5. Closing Settings during Add's initial GET aborts before POST {op:"add"}.
const addList = env.defer();
nextGet = () => addList.promise;
const addsBeforeClose = addCount;
const closingAdd = addBtn.onclick();
await env.flush();
dialog.open = false;
addList.resolve(env.json({devices, waiting: true}));
await closingAdd;
const afterCloseDuringAdd = {extraAdds: addCount - addsBeforeClose, timers: env.pendingTimers(t => t.ms === 3000).length};

// 6. Closing Settings (box stays connected inside closed dialog) stops polling.
dialog.open = true;
await addBtn.onclick();
dialog.open = false;
const connectedWhileClosed = box.isConnected;
const getsBeforeClosed = getCount;
env.runTimers(t => t.ms === 3000);
await env.flush();
const afterClose = {connectedWhileClosed, gets: getCount - getsBeforeClosed, timers: env.pendingTimers(t => t.ms === 3000).length};

// 7. Closing Settings while a poll is in flight and goes offline does not re-arm the timer.
dialog.open = true;
await addBtn.onclick();
const inflight = env.defer();
nextGet = () => inflight.promise;
env.runTimers(t => t.ms === 3000);
await env.flush();
dialog.open = false;
inflight.reject(new TypeError("offline"));
await env.flush();
const afterInflightClose = {timers: env.pendingTimers(t => t.ms === 3000).length};

console.log(JSON.stringify({initialTimers, whileHidden, afterVisible, afterReAdd, afterDoubleAdd, afterFailedReAdd, afterCloseDuringAdd, afterClose, afterInflightClose}));
'''
        out = self.run_js(
            ("devices.js", "ui.js", "lang.js"),
            {"targets.js": "export const targets=[];export const providers=[];"},
            script,
        )
        self.assertEqual(out["initialTimers"], 1)
        self.assertEqual(out["whileHidden"], {"gets": 0, "timers": 1})
        self.assertEqual(out["afterVisible"], {"gets": 1, "timers": 1})
        self.assertEqual(out["afterReAdd"], {"codeVisible": True, "code": "DDDD-EEEE-FFFF", "status": "", "timers": 1})
        self.assertEqual(out["afterDoubleAdd"], {"code": "NEW2-CODE-2222", "timers": 1})
        self.assertEqual(out["afterFailedReAdd"], {"codeVisible": True, "code": "NEW2-CODE-2222", "status": "Busy", "timers": 1})
        self.assertEqual(out["afterCloseDuringAdd"], {"extraAdds": 0, "timers": 0})
        self.assertEqual(out["afterClose"], {"connectedWhileClosed": True, "gets": 0, "timers": 0})
        self.assertEqual(out["afterInflightClose"], {"timers": 0})

    def test_stale_failed_project_load_does_not_overwrite_current_files(self):
        script = r'''
import {setup} from "./dom.js";
const env = setup({lang: "en", hub: "hub"});
const projects = [
  {key: "kA", folder: "alpha", title: "Alpha", space: "alpha", state: "open"},
  {key: "kB", folder: "beta", title: "Beta", space: "beta", state: "open"},
];
const betaPayload = {key: "kB", state: "open", files: [{id: "f1", path: "beta.txt"}], git: null, at: 1700000000, reading: false};
let indexCalls = 0, nextIndex = null, nextA = null;
env.setFetch(async url => {
  if (url === "/api/files") {
    indexCalls++;
    if (nextIndex) { const fn = nextIndex; nextIndex = null; return fn(); }
    return env.json({projects});
  }
  if (url === "/api/files/kA") {
    if (nextA) { const fn = nextA; nextA = null; return fn(); }
    return env.json({error: "Alpha error"}, 500);
  }
  if (url === "/api/files/kB") return env.json(betaPayload);
  throw new Error("unexpected " + url);
});
const {filesPage} = await import("./files.js");
const root = await filesPage("", () => {});
document.body.append(root);
const clickProject = key => root.onclick({target: root.querySelector(`[data-project="${key}"]`)});
const listText = () => root.querySelector(".fl-list").textContent;

// 1. Stale 500 error from Project A must not overwrite Project B.
let reqA = env.defer();
nextA = () => reqA.promise;
env.runTimers(t => t.ms === 0);
await env.flush();
clickProject("kB");
await env.flush();
const beforeStale500 = listText();
reqA.resolve(env.json({error: "Boom A"}, 500));
await env.flush();
const afterStale500 = listText();

// 2. Stale 404 error from Project A must neither re-fetch /api/files nor overwrite Project B.
reqA = env.defer();
nextA = () => reqA.promise;
clickProject("kA");
await env.flush();
clickProject("kB");
await env.flush();
const indexBefore404 = indexCalls;
reqA.resolve(env.json({error: "Gone A"}, 404));
await env.flush();
const afterStale404 = {text: listText(), extraIndexCalls: indexCalls - indexBefore404};

// 3. Project A gets 404 and starts /api/files; switching to B before /api/files rejects keeps B intact.
let reqIndex = env.defer();
nextA = () => Promise.resolve(env.json({error: "Gone A"}, 404));
nextIndex = () => reqIndex.promise;
clickProject("kA");
await env.flush();
clickProject("kB");
await env.flush();
reqIndex.reject(new TypeError("offline"));
await env.flush();
const afterStale404IndexReject = listText();

// 4. Same, when /api/files resolves after switching to B.
reqIndex = env.defer();
nextA = () => Promise.resolve(env.json({error: "Gone A"}, 404));
nextIndex = () => reqIndex.promise;
clickProject("kA");
await env.flush();
clickProject("kB");
await env.flush();
reqIndex.resolve(env.json({projects}));
await env.flush();
const afterStale404IndexResolve = listText();

// 5. Failing active project still displays its error.
nextA = () => Promise.resolve(env.json({error: "Active error"}, 500));
clickProject("kA");
await env.flush();
const activeError = listText();

console.log(JSON.stringify({beforeStale500, afterStale500, afterStale404, afterStale404IndexReject, afterStale404IndexResolve, activeError}));
'''
        out = self.run_js(
            ("files.js", "ui.js", "lang.js"),
            {"targets.js": "export const targets=[];export const providers=[];"},
            script,
        )
        self.assertEqual(out["beforeStale500"], "beta.txt")
        self.assertEqual(out["afterStale500"], "beta.txt")
        self.assertEqual(out["afterStale404"], {"text": "beta.txt", "extraIndexCalls": 0})
        self.assertEqual(out["afterStale404IndexReject"], "beta.txt")
        self.assertEqual(out["afterStale404IndexResolve"], "beta.txt")
        self.assertEqual(out["activeError"], "Active error")

    def test_health_last_active_ages_tick_while_offline(self):
        script = r'''
import {setup} from "./dom.js";
const env = setup({lang: "en", hub: "hub"});
const nowSec = env.now() / 1000;
let polls = 0;
env.setFetch(async url => {
  if (url !== "/api/health/sessions") throw new Error("unexpected " + url);
  if (++polls > 1) throw new TypeError("offline");
  return env.json({
    at: nowSec, codex_ok: false,
    limits: {unit: "ratio", watch: {}, fresh: {}},
    sessions: [
      {ref: "s1", space: "host", chat: "host", name: "Host controller", role: "controller", provider: "claude", model: "claude-opus-4-6",
        state: "idle", started: nowSec - 3600, worked: 600, compactions: 0, used: 1000, size: 100000, sign: nowSec - 5, level: "fine", reasons: []},
      {ref: "s2", space: "p1", chat: "p1", name: "P1 controller", role: "controller", provider: "codex",
        state: "idle", started: null, worked: 60, compactions: 0, used: 100, size: 100000, sign: null, level: "fine", reasons: []},
    ],
  });
});
const {healthPage} = await import("./health.js");
const {tick} = await import("./ui.js");
const root = await healthPage({projects: {host: "Host", p1: "P1"}, agents: new Map()});
document.body.append(root);

const hostCard = root.querySelector('article[data-space="host"]');
const p1Card = root.querySelector('article[data-space="p1"]');
const lastActive = hostCard.querySelector("time[data-at]");
const initial = root.querySelector(".hs-warning")?.textContent || "";
const before = {
  hasTickingTime: !!lastActive,
  at: lastActive?.dataset.at || "",
  brief: !!lastActive && "brief" in lastActive.dataset,
  text: lastActive?.textContent || "",
  missingIsUnknown: !!p1Card.querySelectorAll("dd")[4].querySelector(".hs-none") && !p1Card.querySelectorAll("dd")[4].querySelector("time"),
};

env.advance(65000);
env.runTimers(t => t.ms === 20000);
await env.flush();
tick();
const after = {polls, text: lastActive?.textContent || ""};
after.initial = initial;
after.warning = root.querySelector(".hs-warning")?.textContent || "";
console.log(JSON.stringify({before, after}));
'''
        out = self.run_js(
            ("health.js", "ui.js", "lang.js", "shown.js"),
            {"overview.js": "export const who=name=>name;",
             "targets.js": "export const targets=[];export const providers=[];",
             "faces.js": 'export const face = () => \'<span class="portrait"></span>\';',
             "floating.js": 'export const sayThis = () => "";'},
            script,
        )
        self.assertEqual(out["before"], {"hasTickingTime": True, "at": "1699999995", "brief": True, "text": "5 s ago", "missingIsUnknown": True})
        self.assertIn("Cannot read the Codex session list", out["after"].pop("initial"))
        self.assertIn("Cannot be read right now", out["after"].pop("warning"))
        self.assertEqual(out["after"], {"polls": 2, "text": "1 min ago"})


if __name__ == "__main__":
    unittest.main()
