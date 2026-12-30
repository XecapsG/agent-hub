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
            shutil.copy(STATIC/"clock.js", root)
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

    def decisions(self, script):
        return self.run_js(("attention.js", "ui.js", "lang.js"), {
            "targets.js": "export const targets=[];",
            "shown.js": "export const chineseView=false,whenShown=(el,s,id,fn)=>fn(s);",
            "prompts.js": """export const promptSwitch=()=>[],tongue=({text})=>({
                words:()=>text.value,ready:()=>globalThis.translate()});""",
        }, '''
import {setup} from "./dom.js";
const env=setup(), pending=env.defer(), posts=[];
document.body.innerHTML='<button id="attention"></button><dialog id="decisions"><button id="close-decisions"></button><div id="requests"></div></dialog>';
const {decisions,decisionCounts}=await import("./attention.js");
const d=decisions("host","Host",{post:(op,data)=>{posts.push([op,data]);return pending.promise;}});
const add=(key,fields={})=>d.update({request:{key,kind:"command",title:"Check",...fields}});
const buttons=()=>document.querySelectorAll("details button"), count=()=>decisionCounts().host;
''' + script)

    def test_decline_is_sent_once_even_during_a_slow_reply(self):
        self.assertEqual(self.decisions('''
add("one");
const [no,yes]=buttons();
const first=no.onclick();
yes.onclick();
console.log(JSON.stringify([posts,no.disabled,yes.disabled,count()]));
'''), [[["answer", {"key": "one", "value": "decline"}]], True, True, 0])

    def test_unknown_answer_stays_visible_until_acknowledged(self):
        self.assertEqual(self.decisions('''
add("one");
const first=buttons()[1].onclick();
pending.reject(Error("offline"));await first;
const uncertain=count();
d.update({submitted:"one"});
console.log(JSON.stringify([uncertain,count(),buttons()[1].disabled]));
'''), [1, 0, True])

    def test_acknowledgment_wins_over_late_failure(self):
        self.assertEqual(self.decisions('''
add("one");
const first=buttons()[1].onclick();
d.update({submitted:"one"});
pending.reject(Error("offline"));await first;
console.log(JSON.stringify(count()));
'''), 0)

    def test_old_decision_button_cannot_answer_reused_key(self):
        self.assertEqual(self.decisions('''
add("one");
const old=buttons()[0];
d.update({resolved:"one"});add("one");
old.onclick();
console.log(JSON.stringify([posts,count()]));
'''), [[], 1])

    def test_decision_groups_keep_directory_command_and_owner_separate(self):
        self.assertEqual(self.decisions('''
const card={group:"same",cwd:"/srv/a",command:"check"};
add("one",card);add("two",card);
add("three",{...card,cwd:"/srv/b"});
add("four",{...card,command:"list"});
add("five",{...card,kind:"owner"});
console.log(JSON.stringify([count(),buttons().length,document.querySelectorAll("pre").map(p=>p.textContent)]));
'''), [4, 8, ["/srv/a\ncheck", "/srv/b\ncheck", "/srv/a\nlist", "/srv/a\ncheck"]])

    def test_decision_notices_and_group_labels(self):
        self.assertEqual(self.decisions('''
add("one",{group:"same"});
const tag=document.querySelector("#attention"),dialog=document.querySelector("#decisions");
tag.onclick();
const single=document.querySelector("summary").hidden;
add("two",{group:"same"});
add("admin",{kind:"owner",impact:"Offline"});
const notice=document.querySelectorAll(".decision-notices").at(-1);
console.log(JSON.stringify([dialog.open,single,document.querySelectorAll("summary").map(s=>s.hidden),
  notice.hidden,notice.textContent.includes("administrator"),notice.textContent.includes("paused")]));
'''), [True, True, [False, False], False, True, False])

    def test_detached_request_cannot_submit(self):
        self.assertEqual(self.decisions('''
add("one");
const button=buttons()[0];
document.querySelector("#requests").replaceChildren();
button.onclick();
console.log(JSON.stringify(posts));
'''), [])

    def test_account_check_can_retry_after_failure(self):
        out = self.run_js(("accounts.js", "lang.js", "ui.js"), {}, '''
import {setup} from "./dom.js";
const env=setup(),calls=[];
env.setFetch(async (_,opts)=>{
  calls.push(JSON.parse(opts.body).verify);
  return calls.length===2?env.json({},503):env.json({providers:[],start:[]});
});
const {accountsPage}=await import("./accounts.js");
const box=await accountsPage(),check=box.querySelector(".verify");
await env.flush();
const ready=!check.disabled;
await check.onclick();
console.log(JSON.stringify([ready,calls,check.disabled]));
''')
        self.assertEqual(out, [True, [False, True, True], False])

    def test_plugin_switch_locks_all_choices_until_cancel(self):
        out = self.run_js(("plugins.js", "lang.js", "ui.js"), {}, '''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer();
env.setFetch(async()=>env.json({plugins:[{id:"one",name:"One",about:"Test",parts:{},day:{tokens:0,dollars:0},
  limit:1,claude_only:[],as_is:[]}]}));
const {pluginsPanel}=await import("./plugins.js");
const panel=pluginsPanel(()=>gate.promise,()=>{throw Error("unexpected reload")});
await env.flush();
const fields=()=>panel.querySelectorAll("input");
const pending=fields()[0].onchange(),locked=fields().filter(x=>x.disabled).length;
gate.resolve(false);await pending;
console.log(JSON.stringify([locked,fields().some(x=>x.disabled)]));
''')
        self.assertEqual(out, [2, False])

    def test_mcp_refresh_replaces_cached_projects(self):
        out = self.run_js(("mcp.js", "lang.js", "ui.js"), {}, '''
import {setup} from "./dom.js";
const env=setup();
let n=0;
env.setFetch(async()=>env.json({reading:n++===0,projects:[{private:true,title:"Project "+n}]}));
const {mcpPage}=await import("./mcp.js");
const pending=mcpPage().then(root=>{document.body.append(root);return root;});
await env.flush();env.runTimers();
const root=await pending;
await env.flush();
const title=()=>root.querySelector("h3").textContent;
const first=title();
const slow=env.defer(),refresh=()=>root.onclick({target:root.querySelector("[data-again]")});
env.setFetch(()=>slow.promise);
await refresh();
env.setFetch(async()=>env.json({projects:[{private:true,title:"Project 3"}]}));
await refresh();await env.flush();
slow.reject(Error("offline"));await env.flush();
console.log(JSON.stringify([first,title()]));
''')
        self.assertEqual(out, ["Project 2", "Project 3"])

    def test_blocked_request_shows_status_without_action(self):
        self.assertEqual(self.decisions('''
add("one",{kind:"blocked"});
const tag=document.querySelector("#attention");
console.log(JSON.stringify([count(),buttons().length,tag.hidden,tag.classList.contains("status-only")]));
'''), [0, 0, False, True])

    def test_answers_cannot_change_while_translation_is_pending(self):
        self.assertEqual(self.decisions('''
globalThis.translate=()=>pending.promise;
add("q",{kind:"input",questions:[{title:"Why?",options:[],free:true},
  {title:"Next?",options:[{label:"Wait"},{label:"Stop"}]}]});
const pick=document.querySelector("select");
document.querySelector("input").value="Review";
pick.value="0";
const sent=buttons().at(-1).onclick();
if(!pick.disabled)pick.value="1";
pending.resolve({ok:true});await sent;
console.log(JSON.stringify(posts[0][1].value));
'''), ["Review", 0])

    def devices(self, script):
        return self.run_js(("devices.js", "ui.js", "lang.js"), {
            "targets.js": "export const targets=[];",
        }, '''
import {setup} from "./dom.js";
const env=setup({signIn:"device"}), pending=env.defer(), calls=[];
const devices=[{id:1,name:"Desk",here:true},{id:2,name:"Tablet"}];
env.setFetch(async (_,opts)=>{
  if(!opts)return env.json({devices});
  calls.push(JSON.parse(opts.body));return pending.promise;
});
const {devicesRow}=await import("./devices.js");
const [box]=devicesRow();document.body.append(box);await env.flush();
const remove=box.querySelectorAll("li").map(row=>row.querySelectorAll("button")[1]);
''' + script)

    def test_leaving_an_unchanged_device_name_does_not_write_it_back(self):
        self.assertEqual(self.devices('''
const row=box.querySelector("li");
row.querySelector("button").onclick();
row.querySelector("input").onblur();
await env.flush();
row.querySelector("button").onclick();
const field=row.querySelector("input");
field.value="Front desk";
field.onblur();
console.log(JSON.stringify(calls));
'''), [{"op":"name", "id":1, "name":"Front desk"}])

    def test_removing_another_device_does_not_sign_this_one_out(self):
        self.assertEqual(self.devices('''
await remove[1].onclick();
const first=calls.length;
const second=remove[1].onclick();
pending.resolve(env.json({devices:devices.slice(0,1)}));await second;
console.log(JSON.stringify([first,calls,location.replaced,box.querySelectorAll("li").length]));
'''), [0, [{"op": "remove", "id": 2}], [], 1])

    def test_revoked_device_returns_to_login_with_chat_route(self):
        self.assertEqual(self.devices('''
location.hash="#chat/map";
env.setFetch(async()=>env.json({},401));
await fetch("/api/contexts");
console.log(JSON.stringify(location.replaced));
'''), ["/login#chat/map"])

    def test_failed_sign_out_needs_fresh_confirmation(self):
        self.assertEqual(self.devices('''
const leave=box.querySelector("[data-do=leave]");
await leave.onclick();
if(!env.pendingTimers(t=>t.ms===4000).length)throw Error("wrong confirmation window");
const second=leave.onclick();
if(!leave.disabled)leave.onclick();
pending.reject(Error("offline"));await second;
await leave.onclick();
console.log(JSON.stringify([calls,leave.disabled,location.replaced]));
'''), [[{"op": "leave"}], False, []])

    def test_hide_key_while_confirmation_is_pending(self):
        out = self.run_js(("cloud.js", "lang.js", "ui.js"), {"targets.js": "export const targets=[];"}, '''
import {setup} from "./dom.js";
const env=setup(), gate=env.defer(), calls=[];
document.documentElement.dataset.cloud="1";
document.getElementById=()=>document.body;
env.setFetch(async (url,opts)=>{
  const {action}=JSON.parse(opts.body);
  calls.push([action,JSON.parse(opts.body).last,JSON.parse(opts.body).again]);
  return action==="confirm"?gate.promise:env.json(action==="show"?{key:"example"}:{});
});
const {backupPart}=await import("./cloud.js");
const [box]=backupPart();
document.body.append(box);await env.flush();
const panel=box.querySelector("div");
const click=op=>panel.onclick({target:panel.querySelector('[data-cloud-action="'+op+'"]')});
await click("show");await env.flush();
panel.querySelector("input").value="example";
await click("confirm");
await click("status");
const visible=!!panel.querySelector("code");
gate.resolve(env.json({fault:"key"}));await env.flush();
console.log(JSON.stringify([visible,box.querySelector("[role=status]").textContent,calls]));
''')
        self.assertEqual(out, [False, "", [["status", None, None], ["show", None, False], ["confirm", "example", None], ["status", None, None]]])

    def appearance(self, script):
        return self.run_js(("look.js", "ui.js", "lang.js"), {"targets.js": "export const targets=[];"}, '''
import {setup} from "./dom.js";
const env=setup(), pending=env.defer(), posts=[];
let index={},read=()=>env.json({choice:{shine:90}});
env.setFetch(async (url,opts)=>{
  if(!opts)return env.json(index);
  if(!opts.body)return read();
  posts.push(JSON.parse(opts.body));
  return posts.length===1?pending.promise:env.json({choice:posts.at(-1)});
});
const {startLook,save,look,onLook}=await import("./look.js");
await startLook();
const refresh=()=>document.dispatchEvent(new Event("visibilitychange"));
''' + script)

    def test_refresh_only_announces_new_choices(self):
        self.assertEqual(self.appearance("""
const changes=[];
onLook(()=>changes.push(look.shine));
refresh();await env.flush();
index={pictures:[{id:"new"}]};refresh();await env.flush();
read=()=>env.json({choice:{shine:65}});
refresh();await env.flush();
console.log(JSON.stringify(changes));
"""), [90, 65])

    def test_changes_during_save_reach_server_in_order(self):
        self.assertEqual(self.appearance('''
save({shine:70});save({shine:60});
const during=posts.length;
pending.resolve(env.json({choice:{shine:70}}));await env.flush();
console.log(JSON.stringify([during,posts,look.shine]));
'''), [1, [{"shine": 70}, {"shine": 60}], 60])

    def test_offline_choice_overrides_server_on_return(self):
        self.assertEqual(self.appearance('''
save({shine:70});pending.reject(Error("offline"));await env.flush();
refresh();await env.flush();
console.log(JSON.stringify([posts,look.shine]));
'''), [[{"shine": 70}, {"shine": 70}], 70])

    def test_refused_choice_is_dropped(self):
        self.assertEqual(self.appearance('''
save({shine:70});pending.resolve(env.json({},400));await env.flush();
console.log(JSON.stringify([posts,look.shine]));
'''), [[{"shine": 70}], 90])

    def test_old_refresh_cannot_undo_saved_choice(self):
        self.assertEqual(self.appearance('''
const old=env.defer();read=()=>old.promise;refresh();
save({shine:70});pending.resolve(env.json({choice:{shine:70}}));await env.flush();
old.resolve(env.json({choice:{shine:90}}));await env.flush();
console.log(JSON.stringify(look.shine));
'''), 70)

    def test_restart_keeps_both_pending_choices(self):
        self.assertEqual(self.appearance('''
save({rooms:{host:"a",map:"b"}});save({rooms:{map:null}});
console.log(JSON.stringify(JSON.parse(localStorage.getItem("hub-backgrounds")).unsent));
'''), {"rooms": {"host": "a", "map": None}})

    def attachments(self, script):
        return self.run_js(("uploads.js", "lang.js"), {"targets.js": "export const targets=[];"}, '''
import {setup} from "./dom.js";
const env=setup(), sent=[], pending=env.defer();
const {uploads,sender}=await import("./uploads.js");
const tray=uploads(file=>{sent.push(file.name);return pending.promise;},()=>{});
''' + script)

    def test_upload_keeps_exact_limit_and_skips_empty_and_oversize(self):
        self.assertEqual(self.attachments('''
const size=500*1024*1024;
tray.add([{name:"large",size:size+1},{name:"empty",size:0},{name:"fits",size}]);
console.log(JSON.stringify(sent));
'''), ["fits"])

    def test_upload_stops_at_ten_files(self):
        self.assertEqual(self.attachments('''
tray.add(Array.from({length:11},(_,i)=>({name:String(i),size:1})));
console.log(JSON.stringify(sent));
'''), list(map(str, range(10))))

    def test_removing_a_pending_file_aborts_its_upload(self):
        self.assertEqual(self.attachments("""
let signal;
const queue=uploads((file,s)=>{signal=s;return pending.promise;},()=>{});
queue.add([{name:"one",size:10}]);
queue.rows(false)[0].querySelector("button").onclick();
pending.resolve({id:"late",name:"one"});await env.flush();
console.log(JSON.stringify([signal.aborted,queue.ids()]));
"""), [True, []])

    def test_upload_null_reply_ends_wait(self):
        self.assertEqual(self.attachments('''
let xhr,state="waiting";
globalThis.XMLHttpRequest=class {
  upload={};open(){} setRequestHeader(){} send(){xhr=this;}
};
sender("host",()=>"ticket")({name:"a"},new AbortController().signal,()=>{})
  .then(()=>state="sent",()=>state="failed");
xhr.status=200;xhr.responseText="null";
try{xhr.onload();}finally{xhr.onloadend();}
await env.flush();
console.log(JSON.stringify(state));
'''), "failed")

    def test_created_plan_opens_on_the_current_board(self):
        self.assertEqual(self.plan('''
const sent=submit();
gate.resolve(env.json({id:7}));await sent;
console.log(JSON.stringify(location.hash));
''', create=True), "plan/7")

    def test_sidebar_uses_only_current_project_links_and_visible_sets(self):
        src = (STATIC/"ultra.js").read_text()
        helpers = src[src.index("const onShelf="):src.index("async function putAway")]
        out = self.run_js((), {}, '''
const targets=[{id:"host"},{id:"map",links:[{url:"/a",label:"First",zh:"Other"},{url:"/b",label:"Next"}]},
  {id:"old",shelf:false}];
const desks={map:{pictures:{away:true}},old:{pictures:{away:false}}};
let english=true;
''' + helpers + '''
const hidden=!!onDesk("map"), links=pagesOf("map");
desks.map.pictures.away=false;
console.log(JSON.stringify([hidden,!!onDesk("map"),!!onDesk("old"),pagesOf("host"),links]));
''')
        self.assertEqual(out, [False, True, False, [], [{"url": "/a", "name": "First"}, {"url": "/b", "name": "Next"}]])

    def test_storage_forecast_uses_recent_disk_history(self):
        for lang, free, span, estimate in (("en", "900.0 GiB free", "Disk readings span 7 days", "about 9 days"),):
            out = self.run_js(("views.js", "lang.js", "ui.js"), {
                "drafts.js": "export const formDraft=null;",
                "shown.js": "export const toRead=String;", "targets.js": "export const targets=[];",
            }, """
import {setup} from "./dom.js";
const env=setup({lang:LANG}),at=env.now()/1000,day=86400,gib=1024**3;
const {storage}=await import("./views.js"),{tick}=await import("./ui.js");
const daily=100*gib,rate_at=at-day,w={span:7*day,at:rate_at,daily,spread:20*gib};
const disk={path:"/",free:900*gib,total:2048*gib,used:1148*gib,pct:57,at,daily,rate_at,days:9,full_at:at+9*day,warning:true,disk_window:w};
const draw=d=>storage({storage:{devices:[],disks:[{...disk,...d}]},projects:[]});
const other=[{disk_window:{span:day,at:rate_at}}, {disk_window:{...w,spread:daily}},
  {disk_window:{...w,spread:0,daily:14500000},days:66600,warning:false},
  {disk_window:{...w,daily:0},days:null},{disk_window:null},{at:at-120},{at:at+31},{rate_at:at-2*day},
  {disk_window:{...w,at:at-2*day}},{free:0,days:0}].map(draw);
document.body.innerHTML=draw({});
const card=document.querySelector(".card"),hold=card.querySelectorAll("[data-until]");
for(const el of hold)el.toggleAttribute=(key,on)=>on?el.setAttribute(key,""):el.removeAttribute(key);
env.advance(120000);
tick();
const expired=hold.length===2&&hold.every(el=>el.hasAttribute("data-old"));
console.log(JSON.stringify([card.textContent,expired,other]));
""".replace("LANG", json.dumps(lang)))
            text, expired, others = out
            self.assertTrue(expired)
            for part in (free, "2.0 TiB", span, estimate, "2023-11-23"):
                self.assertIn(part, text)
            for card in others:
                self.assertNotIn("Could fill", card)
                self.assertNotIn("66600", card)
            if lang == "en":
                self.assertIn("Check space", text)
                self.assertIn("Daily project growth", others[0])
                self.assertIn("24 h", others[0])
                self.assertIn("varies", others[1])
                self.assertIn("Too far", others[2])
                self.assertIn("No sustained growth", others[3])

    def test_storage_ranks_and_advice_use_one_disk_and_period(self):
        out = self.run_js(("views.js", "lang.js", "ui.js"), {
            "drafts.js": "export const formDraft=null;",
            "shown.js": "export const toRead=String;", "targets.js": "export const targets=[];",
        }, """
import {setup} from "./dom.js";
const env=setup({lang:"en"}),at=env.now()/1000,day=86400,gib=1024**3;
const {storage}=await import("./views.js");
const w={span:7*day,week:true,at,daily:10*gib,spread:gib};
const disk={path:"/",free:90*gib,total:1000*gib,used:910*gib,pct:91,at,daily:w.daily,
 rate_at:at,days:9,full_at:at+9*day,warning:true,disk_window:w};
const part=(name,changes)=>({name,changes,bytes:500*gib,at,day:gib,week:7*gib});
const row=(name,day,week)=>({name,day,week,bytes:80*gib});
disk.parts=[part("lab",Array.from({length:6},(_,i)=>row("out"+i,i*gib,(6-i)*gib))),
 part("a&b",[row("<run>",6*gib,56*gib),row("gone",-gib,null)])];
const target={...disk,path:"/extra",free:900*gib,used:100*gib,pct:10,days:90,full_at:at+90*day,
 warning:false,parts:[part("a&b",[row("archive",9*gib,10*gib)])]};
function draw(other){
  document.body.innerHTML=storage({storage:{devices:[],disks:[disk,other]},projects:[]});
  const [one,two]=document.querySelectorAll(".card");
  return [one,two].map(card=>[...card.querySelectorAll("ol")].map(list=>
    [...list.querySelectorAll("li")].map(el=>el.textContent)).concat([card.textContent]));
}
const live=draw(target),low=draw({...target,free:10*gib}),old=draw({...target,at:at-121});
disk.warning=false;disk.full_at=null;disk.days=null;disk.disk_window=null;
const unknown=draw(target);
console.log(JSON.stringify([live,low,old,unknown]));
""")
        live, low, old, unknown = out
        daily, weekly, text = live[0]
        self.assertEqual([row.split(" · ")[0] for row in daily], ["a&b/<run>", "lab/out5", "lab/out4", "lab/out3", "lab/out2"])
        self.assertEqual([row.split(" · ")[0] for row in weekly], ["a&b/<run>", "lab/out0", "lab/out1", "lab/out2", "lab/out3"])
        self.assertIn("+6.0 GiB", daily[0])
        self.assertIn("+56.0 GiB", weekly[0])
        self.assertIn("archive", live[1][0][0])
        self.assertNotIn("archive", text)
        for words in ("2023-11-23", "7 days", "/extra", "8.0 GiB less per day"):
            self.assertIn(words, text)
        for result in (low, old):
            self.assertNotIn("/extra", result[0][-1])
        self.assertNotIn("Check space", unknown[0][-1])

    def test_storage_hides_opted_out_projects(self):
        out = self.run_js(("views.js", "lang.js", "ui.js"), {
            "drafts.js": "export const formDraft=()=>{};",
            "shown.js": "export const toRead=x=>x;",
            "targets.js": "export const targets=[];",
        }, '''
import {setup} from "./dom.js";
setup();
const {storage}=await import("./views.js");
const html=storage({storage:{disks:[],devices:[]},projects:[
  {name:"map",title:"Public map",storage_visible:true},
  {name:"other",title:"Hidden map",storage_visible:false}]});
console.log(JSON.stringify([html.includes("Public map"),html.includes("Hidden map")]));
''')
        self.assertEqual(out, [True, False])

    def sessions(self, script):
        return self.run_js(("rules.js", "lang.js", "ui.js"), {
            "drafts.js": "export const formDraft=()=>{};",
            "shown.js": "export const alsoCalled=()=>'',other=()=>'',toRead=x=>x;",
            "targets.js": 'export const targets=[{id:"map",ai:"claude"}],providers=[{maker:"claude",name:"Claude"}];',
        }, '''
import {setup} from "./dom.js";
const env=setup();
const {observeSession,controllerStatus,linkFor,agentFor}=await import("./rules.js");
const now=env.now()/1000;
''' + script)

    def test_rule_search_by_model_and_title(self):
        out = self.sessions("""
const {rulesPage}=await import("./rules.js");
const item={id:7,title:"Release check",body:"Tests",category:"Review",source:"Owner",
  profile:{model:"Model-2",effort:"high"},updated:now};
const root=rulesPage({items:[item],studios:[]},()=>{});
const search=root.querySelector("input");
console.log(JSON.stringify(["model-2","\uff2d\uff2f\uff24\uff25\uff2c-2 release","release absent"].map(q=>{
  search.value=q;
  search.oninput();
  return root.querySelectorAll(".rule-entry").length;
})));
""")
        self.assertEqual(out, [1,1,0])

    def test_agent_link_tolerates_only_small_clock_skew(self):
        self.assertEqual(self.sessions('''
console.log(JSON.stringify([-601,-600,30,31].map(offset=>{
  observeSession("map",{state:"idle",link:"idle",linkAt:now+offset});
  return linkFor("map").link;
})));
'''), ["unknown", "idle", "idle", "unknown"])

    def test_replacement_session_drops_old_agent_and_link(self):
        self.assertEqual(self.sessions('''
observeSession("map",{binding:"old",agent:"Codex",state:"idle",link:"idle",linkAt:now});
observeSession("map",{binding:"new",state:"idle"});
console.log(JSON.stringify([agentFor("map"),linkFor("map").link]));
'''), ["Claude", "unknown"])

    def test_context_settings_only_offer_allowed_sizes_and_send_default_as_null(self):
        out = self.contexts('''
const options=one.options.map(o=>o.value);
const saving=change(one,"300000");
pending.resolve(env.json(data));await saving;
console.log(JSON.stringify([options,posts]));
''')
        self.assertEqual(out, [["272000", "300000", "400000"],
                               [{"space": "host", "role": "manager", "provider": "claude", "size": None}]])

    def contexts(self, script):
        return self.run_js(("contexts.js", "ui.js", "lang.js"), {
            "targets.js": 'export const targets=[{id:"host",title:"Host",name:"Host"}];',
        }, '''
import {setup} from "./dom.js";
const env=setup(), pending=env.defer(), posts=[];
const data={live:{},items:["manager","worker"].map(role=>({role,space:"host",provider:"claude",
  min:272000,max:400000,size:272000,default:300000}))};
env.setFetch(async (_,opts)=>{
  if(!opts.body)return env.json(data);
  posts.push(JSON.parse(opts.body));return pending.promise;
});
const {contextsPage}=await import("./contexts.js");
const root=await contextsPage(), [one,two]=root.querySelectorAll("select");
const change=(target,value)=>{
  target.value=value;target.selectedOptions=[target.options[target.selectedIndex]];
  return root.onchange({target});
};
''' + script)

    def test_context_save_locks_sibling_until_full_redraw(self):
        self.assertEqual(self.contexts('''
const saving=change(one,"400000");
let second=false;
if(!two.disabled){
  second=true;
  env.setFetch(async()=>env.json({...data,items:data.items.map(row=>({...row,size:400000}))}));
  await change(two,"400000");
}
data.items[0].size=400000;
pending.resolve(env.json(data));await saving;
const rows=root.querySelectorAll("select");
console.log(JSON.stringify([rows.map(s=>s.value),rows.some(s=>s.disabled),second]));
'''), [["400000", "272000"], False, False])

    def test_restart_keeps_current_tab_and_route_over_saved_ones(self):
        out = self.run_js(("boot.js",), {}, '''
import {setup} from "./dom.js";
const env=setup(), routes=[];
globalThis.hubUpdate={};
globalThis.history={replaceState:(_,title,hash)=>routes.push(hash)};
sessionStorage.setItem("hub-window","current");
const saved={at:env.now()-590000,hash:"#chat/map",items:{"hub-window":"old","hub-floating":"open"}};
location.hash="#plan";
localStorage.setItem("hub-restart",JSON.stringify(saved));
await import("./boot.js?first");
const first=[sessionStorage.getItem("hub-window"),sessionStorage.getItem("hub-floating"),routes.length];
location.hash="";
localStorage.setItem("hub-restart",JSON.stringify(saved));
await import("./boot.js?second");
console.log(JSON.stringify([first,routes,localStorage.getItem("hub-restart")]));
''')
        self.assertEqual(out, [["current", "open", 0], ["#chat/map"], None])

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
const polls=[];
const formInfo = {model: "m1", effort: "medium", folders: [], models: {m1: "M1"}, efforts: ["medium"], items: []};
env.setFetch(async (url, opts) => {
  const body = opts?.body ? JSON.parse(opts.body) : {};
  if (body.op === "progress") { polls.push(opts.signal); return env.defer().promise; }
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
for(let n=0;n<3;n++)env.runTimers(t=>t.ms===4000);
const waitCloseVoice = submit(form);
await env.flush();
sheet.close();
await waitCloseVoice;
const released=polls.map(signal=>!!signal?.aborted);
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

console.log(JSON.stringify({released,afterFailedVoice, afterClosedVoice, restoredTitle, afterClosedTranslateOk, afterDetachedFail,
  submitted: submits, toasts: toasts.length, filedCount, errors: errors.length, afterReopenRetry}));
'''
        out = self.run_js(
            ("newproject.js", "prompts.js", "drafts.js", "ui.js", "lang.js", "shown.js"),
            {"targets.js": 'export const targets=[{id:"host",title:"Host",name:"Host controller",kind:"controller"}];export const providers=[];',
             "dictation.js": dictation_stub},
            script,
        )
        self.assertEqual(out["released"], [True])
        self.assertEqual(out["afterFailedVoice"], {"submits": 0, "hasField": True, "errors": 0})
        self.assertEqual(out["afterClosedVoice"], {"submits": 0, "errors": 0})
        self.assertEqual(out["restoredTitle"], "Star")
        self.assertEqual(out["afterClosedTranslateOk"], {"submits": 0, "errors": 0})
        self.assertEqual(out["afterDetachedFail"], {"submits": 0, "errors": 0, "savedTitle": "Moon"})
        self.assertEqual((len(out["submitted"]), out["toasts"], out["filedCount"], out["errors"]), (2, 2, 2, 0))
        self.assertEqual((out["submitted"][0]["title"], out["submitted"][0]["purpose"], out["submitted"][0]["said"]),
                         ("Moon", "Moon app", "\u6708\u4eae\u5e94\u7528"))
        self.assertEqual(out["afterReopenRetry"], {"savedFailed": "", "voiceCalls": 1, "purpose": "Test translation", "said": "\u6d4b\u8bd5\u7ffb\u8bd1"})

    def test_late_rule_save_keeps_newer_words(self):
        out = self.run_js(
            ("rules.js", "shown.js", "lang.js", "chinese.js", "ui.js", "drafts.js", "prompts.js"),
            {"targets.js": "export const targets=[],providers=[];"},
            r'''
import {setup} from "./dom.js";
const env=setup({lang:"en",hub:"hub"}), gate=env.defer();
const {rulesPage}=await import("./rules.js");
const {ready,read}=await import("./drafts.js");
await ready;
env.setFetch(()=>gate.promise);
const root=rulesPage({items:[],studios:[]},async()=>{});
document.body.append(root);
const open=()=>{
  root.querySelector(".primary").onclick();
  return document.querySelector("dialog form");
};
function type(form,text){
  form.elements.title.value=text;
  form.elements.title.dispatchEvent(new Event("input",{bubbles:true}));
}
const first=open();
for(const key of ["category","body","source","note"])first.elements[key].value="Example";
type(first,"First");
const sent=first.onsubmit({preventDefault(){}});
const locked=first.inert;
document.querySelector("dialog").close();
type(open(),"Next");
gate.resolve(env.json({id:7,version:1}));
await sent;
console.log(JSON.stringify([locked,read("rule/new")?.title]));
''')
        self.assertEqual(out, [True, "Next"])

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
card.open = true;
card.ontoggle();
env.runTimers(t => t.ms === 50);
await env.flush();
const [toggle, editBtn, historyBtn] = card.querySelectorAll("button");
const toggleHasOnclick = typeof toggle.onclick === "function";
const beforeToggleLabel = toggle.textContent;
toggle.dispatchEvent(new Event("click", {bubbles: true}));
await env.flush();
const afterToggle = {
  historyFetches: fetched.filter(u => u === "/api/rules/7").length,
  historyHidden: card.querySelector(".rule-history").hidden,
  labelChangedToOther: toggle.textContent !== beforeToggleLabel,
  titleBackToEnglish: card.querySelector("summary b").textContent === "Review changes before publish",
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
    if (mode === "bad") return env.json({error: "Name not saved. Enter 1 to 40 characters."}, 400);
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
        self.assertEqual(out["afterBad"], {"status": "Name not saved. Enter 1 to 40 characters.", "inputStays": True})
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
        self.assertEqual(out["afterFailedReAdd"], {"codeVisible": True, "code": "NEW2-CODE-2222", "status": "Action incomplete. Result unknown. Check the latest record.", "timers": 1})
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
nextA = () => Promise.resolve(env.json({error: "Project unavailable. Nothing loaded. Reload the page."}, 500));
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
        self.assertEqual(out["activeError"], "Project unavailable. Nothing loaded. Reload the page.")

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
            {"overview.js": "export const who=name=>name,relieve=()=>'';",
             "targets.js": "export const targets=[];export const providers=[];",
             "faces.js": 'export const face = () => \'<span class="portrait"></span>\';',
             "floating.js": 'export const sayThis = () => "";'},
            script,
        )
        self.assertEqual(out["before"], {"hasTickingTime": True, "at": "1699999995", "brief": True, "text": "5 s ago", "missingIsUnknown": True})
        self.assertIn("Session list unavailable. Status unknown.", out["after"].pop("initial"))
        self.assertIn("Data unavailable. Content not updated.", out["after"].pop("warning"))
        self.assertEqual(out["after"], {"polls": 2, "text": "1 min ago"})

    def plan(self, script, *, create=False, tags=()):
        return self.run_js(
            ("plan.js", "ui.js", "lang.js", "drafts.js"),
            {"shown.js": "export const alsoCalled=()=>'',toRead=s=>s;",
             "prompts.js": "", "targets.js": "export const targets=[];"},
            r'''
import {setup} from "./dom.js";
const env=setup({lang:"en",hub:"hub"});
const {planList,planEditor}=await import("./plan.js");
const {read,ready}=await import("./drafts.js");
await ready;
const data={projects:[],plans:[]}, calls=[], gate=env.defer();
const p={id:7,title:"One",version:3,tags:''' + json.dumps(tags) + r''',checklist:[0,0],history:[],updated:1000};
const $=s=>document.querySelector(s);
const creating=''' + json.dumps(create) + r''';
location.hash=creating?"#plan":"#plan/7";
const page=creating?planList(data):planEditor(p,data,()=>{});
document.body.innerHTML='<div id="notice"></div>'+page.html;
page.wire();
const form=$("form"), title=form.elements.title;
form.reportValidity=()=>true;
function edit(value){
  title.value=value;
  title.dispatchEvent(new Event("input",{bubbles:true}));
}
const submit=()=>form.onsubmit({target:form,preventDefault(){}});
env.setFetch(async (url,opts)=>{
  if(opts.body)calls.push(JSON.parse(opts.body));
  return gate.promise;
});
edit("First");
''' + script)

    def test_plan_search_across_title_and_tag(self):
        out = self.plan("""
const match={...p,status:(await import("./ui.js")).statuses[0],tags:["Blue-green"]};
data.plans.push(match,{...match,id:8,title:"Two"},{...match,id:9,title:"One more",tags:[]});
const search=$("#plan-search");
search.value="green \uff2f\uff2e\uff25";
search.oninput({target:search});
const results=$("#plan-results");
console.log(JSON.stringify([results.textContent.includes("One"),[...results.querySelectorAll("[data-plan]")].map(el=>el.dataset.plan)]));
""", create=True)
        self.assertEqual(out, [True, ["7"]])

    def test_plan_create_clears_restored_copy_after_return(self):
        out = self.plan('''
const sent=submit();
const back=planList(data);
document.body.innerHTML=back.html;
back.wire();
const restored=$("form").elements.title, before=restored.value;
gate.resolve(env.json({id:7}));
await sent;
console.log(JSON.stringify([before,restored.value,read("new-plan"),location.hash]));
''', create=True)
        self.assertEqual(out, ["First", "", None, "#plan"])

    def test_plan_create_preserves_new_title_during_post(self):
        out = self.plan('''
const list=$('[data-mode="list"]');
list.onclick();
if(list.getAttribute("aria-pressed")!=="true")throw Error("list not selected");
const sent=submit();
if(!form.querySelector("button").disabled)throw Error("can create twice");
edit("Next");
gate.resolve(env.json({id:7}));
await sent;
console.log(JSON.stringify([calls[0].fields.title,read("new-plan")?.title,location.hash,form.querySelector("button").disabled]));
''', create=True)
        self.assertEqual(out, ["First", "Next", "#plan", False])

    def test_plan_create_does_not_take_over_another_page(self):
        out = self.plan('''
const sent=submit();
document.body.innerHTML="";
location.hash="#files";
gate.resolve(env.json({id:7}));
await sent;
console.log(JSON.stringify([location.hash,read("new-plan")]));
''', create=True)
        self.assertEqual(out, ["#files", None])

    def test_plan_retry_after_reload_keeps_the_creation_key(self):
        out = self.plan('''
gate.reject(new TypeError("offline"));
await submit();
const fresh=await import("./plan.js?reload");
const page2=fresh.planList(data);
document.body.innerHTML='<div id="notice"></div>'+page2.html;
page2.wire();
await $("form").onsubmit({target:$("form"),preventDefault(){}});
console.log(JSON.stringify(calls.map(x=>x.key)));
''', create=True)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], out[1])

    def test_plan_create_retry_key_follows_title(self):
        out = self.plan('''
gate.reject(new TypeError("offline"));
await submit();
await submit();
edit("Other");
await submit();
const [a,b,c]=calls.map(x=>x.key);
console.log(JSON.stringify([!!a,a===b,b!==c]));
''', create=True)
        self.assertEqual(out, [True, True, True])

    def test_plan_rename_keeps_cli_tags(self):
        out = self.plan('''
const first=page.flush();
gate.resolve(env.json({...p,version:4}));
await first;
console.log(JSON.stringify(calls[0].fields.tags));
''', tags=["One, two", "Three"])
        self.assertEqual(out, ["One, two", "Three"])

    def test_plan_invalid_edit_blocks_archive(self):
        out = self.plan('''
form.reportValidity=()=>false;
gate.resolve(env.json({error:"unexpected"},400));
await $("#archive").onclick({currentTarget:$("#archive")});
console.log(JSON.stringify([calls.length,page.pending(),$("#reread").hidden]));
''')
        self.assertEqual(out, [0, True, False])

    def test_plan_newer_detail_blocks_overwrite(self):
        out = self.plan('''
let writes=0;
env.setFetch(async (_,opts)=>env.json(opts.body?{version:4+(writes++)}:{...p,version:5}));
const ok=await page.flush();
edit("Later");
console.log(JSON.stringify([ok,await page.flush(),writes,$("#reread").hidden]));
''')
        self.assertEqual(out, [False, False, 1, False])

    def test_plan_offline_retries_same_version(self):
        out = self.plan('''
gate.reject(new TypeError("offline"));
const ok=await page.flush();
env.setFetch(async (_,opts)=>{
  if(opts.body)calls.push(JSON.parse(opts.body));
  return env.json({...p,version:4});
});
env.runTimers();
await env.flush();
console.log(JSON.stringify([ok,calls.map(x=>x.version),page.pending()]));
''')
        self.assertEqual(out, [False, [3, 3], False])

    def test_plan_edits_share_flight_and_advance_version(self):
        out = self.plan('''
if(!env.pendingTimers(t=>t.ms>0&&t.ms<1000).length)throw Error("no pause for typing");
const first=page.flush();
edit("Second");
const second=page.flush();
env.setFetch(async (_,opts)=>{
  if(opts.body)calls.push(JSON.parse(opts.body));
  return env.json({...p,version:3+calls.length});
});
gate.resolve(env.json({version:4}));
console.log(JSON.stringify([first===second,await second,calls.map(x=>[x.version,x.fields.title])]));
''')
        self.assertEqual(out, [True, True, [[3, "First"], [4, "Second"]]])


    def files(self, script):
        return self.run_js(("files.js", "ui.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup(), slow=env.defer(), calls=[];
const projects=["alpha","beta"].map(space=>({space,key:space,title:space,folder:space,state:"open"}));
const files=["a","b"].map(id=>({id,path:id+".txt"}));
env.setFetch(async url=>{
  calls.push(url);
  if(url==="/api/files")return env.json({projects});
  if(url.endsWith("/a"))return slow.promise;
  if(url.endsWith("/b"))return env.json({kind:"text",text:"Second\n",size:7,at:10});
  return env.json({key:url.split("/").pop(),state:"open",files});
});
const {filesPage}=await import("./files.js");
document.body.className="workspace";
const root=await filesPage("beta",()=>{});
document.body.append(root);
env.runTimers(t=>!t.ms);
await env.flush();
const $=s=>root.querySelector(s), open=id=>root.onclick({target:$(`[data-id="${id}"]`)});
const pane=$(".fl-view");
''' + script)

    def test_broken_settings_lead_to_host(self):
        out = self.files('''
env.setFetch(async()=>env.json({key:"beta",state:"broken",files:[]}));
await root.onclick({target:$("[data-again]")});
await env.flush();
console.log(JSON.stringify([$(".fl-list [data-go]")?.dataset.go,!!$(".fl-file")]));
''')
        self.assertEqual(out, ["chat/host", False])

    def test_files_route_selects_requested_project(self):
        self.assertEqual(self.files('env.runTimers();await env.flush();console.log(JSON.stringify(calls));'), ["/api/files", "/api/files/beta"])

    def test_back_while_file_is_loading(self):
        out = self.files('''
await open("a");
const back=pane.querySelector(".fl-back");
if(back)await root.onclick({target:back});
slow.resolve(env.json({kind:"text",text:"First",size:5,at:10}));
await env.flush();
console.log(JSON.stringify([$(".fl-body").dataset.pane,!!pane.querySelector("pre")]));
''')
        self.assertEqual(out, ["list", False])

    def test_files_late_preview_cannot_replace_new_selection(self):
        out = self.files('''
await open("a");
await open("b");
await env.flush();
slow.resolve(env.json({kind:"text",text:"First",size:5,at:10}));
await env.flush();
console.log(JSON.stringify([pane.querySelector("code").textContent,...[...pane.querySelectorAll("pre")].map(p=>p.textContent)]));
''')
        self.assertEqual(out, ["b.txt", "1", "Second"])

    def test_files_active_preview_failure_shows_reason(self):
        out = self.files('''
await open("a");
slow.resolve(env.json({error:"File moved or changed. Nothing opened. Reload the file list."},404));
await env.flush();
console.log(JSON.stringify(pane.querySelector(".empty")?.textContent ?? null));
''')
        self.assertEqual(out, "File moved or changed. Nothing opened. Reload the file list.")

    def test_files_search_requires_every_word(self):
        out = self.files('''
const search=$("input");
const results=["TXT a","\uff34\uff38\uff34 \uff41"].map(q=>{search.value=q;search.oninput();return $(".fl-list").textContent;});
console.log(JSON.stringify(results));
''')
        self.assertEqual(out, ["a.txt","a.txt"])

    def test_copy_list_code(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"1. Run\n  ```python\n  if ok:\n      print('**yes**')\n  ```\n2. Check",[]);
console.log(JSON.stringify(["code","li"].map(tag=>document.querySelectorAll(tag).map(n=>n.textContent))));
""")
        self.assertEqual(out, [["if ok:\n    print('**yes**')"], ["Run", "Check"]])

    def test_list_item_starts_with_code(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"1. Run\n2. ```python\n   print('**yes**')\n   ```\n3. Check",[]);
console.log(JSON.stringify(["code","li"].map(tag=>document.querySelectorAll(tag).map(n=>n.textContent))));
""")
        self.assertEqual(out, [["print('**yes**')"], ["Run", "print('**yes**')", "Check"]])

    def test_copy_formula(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"**Distance** = (x**2 + y**2)**0.5, x**-2 + y**-2",[]);
console.log(JSON.stringify([document.body.textContent,document.querySelector("strong").textContent]));
""")
        self.assertEqual(out, ["Distance = (x**2 + y**2)**0.5, x**-2 + y**-2", "Distance"])

    def test_copy_linked_names(self):
        out = self.run_js(("thumbs.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
const {thumbs}=await import("./thumbs.js"),view=thumbs(document.body);
const names=["CON.mp4","cut|2.mp4","final mix.mp4"];
console.log(JSON.stringify(names.map((name,id)=>view.player({id,name,play:"video",src:"/plays/host/1/"+id},"").querySelector("a").download)));
""")
        self.assertEqual(out, ["_CON.mp4", "cut_2.mp4", "final mix.mp4"])

    def test_copy_unplayable(self):
        out = self.run_js(("thumbs.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
const {thumbs}=await import("./thumbs.js"),view=thumbs(document.body);
const saves=[];
for(const status of [206,404]){
  globalThis.fetch=async()=>({ok:status===206,status,json:async()=>({})});
  const file={id:String(status),play:"video",src:"/plays/host/1/0/"+status,name:"clip.mp4"};
  document.body.replaceChildren(view.player(file,""));
  const video=document.querySelector("video");
  for(let i=0;i<3&&video.isConnected;i++)await video.onerror();
  const link=view.player(file,"").querySelector("a");
  saves.push(link?[link.download,link.href]:null);
}
console.log(JSON.stringify(saves));
""")
        self.assertEqual(out, [["clip.mp4", "/plays/host/1/0/206"], None])

    def test_chat_keeps_extra_cells_and_code_around_fences(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"a|b\n--|--\nx|y|z\n```one```\n```js\n```two\n~~~\n````\nend",[]);
console.log(JSON.stringify(["td","code","p"].map(tag=>document.querySelectorAll(tag).map(n=>n.textContent))));
""")
        self.assertEqual(out, [["x", "y", "z"], ["one", "```two\n~~~"], ["one", "end"]])

    def test_chat_long_gaps_in_headings_and_table_rules(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js"),gap=" ".repeat(30000);
richText(document.body,"# x"+gap+"z ###  \na|b\n"+gap+"-z\na|b\n | -- | -- |  ",[]);
console.log(JSON.stringify([document.querySelector("h3").textContent==="x"+gap+"z",document.querySelectorAll("th").length]));
""")
        self.assertEqual(out, [True, 2])

    def test_chat_code_and_heading_keep_their_text(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"# C#\nTest `  x  `\n| a | b |\n|--|--|\n| ``a|b`` | $42 |",[]);
console.log(JSON.stringify(["h3","code","td"].map(tag=>document.querySelectorAll(tag).map(n=>n.textContent))));
""")
        self.assertEqual(out, [["C#"], [" x ", "a|b"], ["a|b", "$42"]])

    def test_chat_link_boundaries(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r"""
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"(https://example.com/a(b)).\r\nhttps://example.com/a\rnext\n[x](https:example.com) [y](https://example.com/a\\b)",[]);
console.log(JSON.stringify([document.querySelectorAll("a").map(a=>a.href),document.body.textContent]));
""")
        self.assertEqual(out, [["https://example.com/a(b)", "https://example.com/a"],
                               "(https://example.com/a(b)).https://example.com/anext[x](https:example.com) [y](https://example.com/a\\b)"])

    def test_chat_links_keep_only_plain_web_addresses(self):
        out = self.run_js(("media.js", "uploads.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
setup();
document.createDocumentFragment=()=>document.createElement("div");
const {richText}=await import("./media.js");
richText(document.body,"Left | right\nKeep this line",[]);
if(!document.body.textContent.includes("Keep this line")||document.querySelector("table"))throw Error("plain text became a table");
richText(document.body,"[open](https://example.com) [local](file:///srv/doc) [named](https://user@example.com)",[]);
console.log(JSON.stringify([...document.querySelectorAll("a")].map(a=>[a.href,a.rel])));
''')
        self.assertEqual(out, [["https://example.com/", "noopener noreferrer"]])

    def viewer(self, script):
        return self.run_js(("ultra-viewer.js", "lang.js", "ui.js"),
                           {"floating.js": "export const sayThis=()=>'';", "shown.js": "export const toRead=s=>s;"}, '''
import {setup} from "./dom.js";
const env=setup(), calls=[];
const {viewer,thumbnails,dispose}=await import("./ultra-viewer.js");
const dialog=document.createElement("dialog");
dialog.id="viewer";
document.body.append(dialog);
const post=async (space,{pin,image})=>{calls.push([pin,image]);return new Blob(["sample"]);};
const history=[{pin:"old",images:["a"]},{pin:"new",images:["b","c"]}];
globalThis.Image=class {constructor(){return document.createElement("img");}};
URL.createObjectURL=()=>"blob:sample";
''' + script)

    def test_viewer_only_current_delivery_can_request_review(self):
        out = self.viewer('''
viewer({history,title:"Check",delivery:history[1]},"old",post,()=>{});
const available=()=>!!dialog.querySelector("#nominate");
const before=available();
if(!dialog.querySelector("#against")||!dialog.querySelector('[data-mode="model"]').disabled||dialog.querySelector("#divider"))throw Error("wrong comparison controls");
dialog.querySelector("#version").onchange({target:{value:"1"}});
console.log(JSON.stringify([before,available()]));
''')
        self.assertEqual(out, [False, True])

    def test_viewer_group_keeps_unpaired_image(self):
        out = self.viewer('''
viewer({history,title:"Check"},"new",post);
dialog.querySelector('[data-mode="group"]').onclick();
await env.flush();
console.log(JSON.stringify([calls,dialog.querySelectorAll("img").length]));
''')
        self.assertEqual(out, [[["new", "b"], ["old", "a"], ["new", "b"], ["new", "c"]], 3])

    def test_bad_chat_thumbnail_releases_shared_url_once(self):
        self.assertEqual(self.run_js(("thumbs.js", "lang.js"), {"targets.js": "export const targets=[];"}, '''
import {setup} from "./dom.js";
const env=setup(), revoked=[], observers=[];
Object.assign(Object.getPrototypeOf(document.body),{style:{setProperty(){}},getBoundingClientRect:()=>({top:0,bottom:0})});
globalThis.IntersectionObserver=class {constructor(fn){observers.push(fn);} observe(){} unobserve(){}};
globalThis.Image=class {constructor(){return document.createElement("img");}};
URL.createObjectURL=()=>"blob:bad";
URL.revokeObjectURL=url=>revoked.push(url);
const {thumbs}=await import("./thumbs.js");
const file={id:"a",name:"sample.png"};
const cache=thumbs(document.body,async()=>({ok:true,blob:async()=>new Blob(["bad"])}),()=>document.createElement("span"));
const tile=cache.tile(file,"",()=>{});
document.body.append(tile);
observers[0]([{target:tile,isIntersecting:true}]);
await env.flush();
const other=cache.tile(file,"",()=>{});
tile.querySelector("img").onerror();
other.querySelector("img").onerror();
console.log(JSON.stringify([revoked,cache.known(file)]));
'''), [["blob:bad"], ""])

    def test_viewer_closed_before_thumbnail_reply_releases_request(self):
        out = self.viewer('''
let see,signal;
globalThis.IntersectionObserver=class {
  constructor(fn){see=fn;}
  observe(){} unobserve(){} disconnect(){}
};
dialog.innerHTML='<div data-thumb="map/1/new"></div>';
const target=dialog.firstChild, gate=env.defer();
thumbnails(dialog,(_,row,action,s)=>{signal=s;return gate.promise;});
see([{target,isIntersecting:true}]);
dispose(dialog);
gate.resolve(new Blob(["sample"]));
await env.flush();
console.log(JSON.stringify([signal?.aborted,target.childNodes.length]));
''')
        self.assertEqual(out, [True, 0])


if __name__ == "__main__":
    unittest.main()
