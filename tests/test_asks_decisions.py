"""Decisions (hub/asks.py, controller/chinese.py, hub/static/asks.js, newproject.js, ultra.js):
server rules and browser behavior without clocks or timing."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from controller import bridge, chinese
from hub import asks, briefs, overview, plugins, reports, targets
from hub.extras import extra
from hub.server import STATIC
from empty_db import fresh_store
from hub.store import Problem, Store
from page_words import page_words, search_helper

DOM_JS = r'''
const VOID = new Set(["input","img","br","hr","meta","link","path","rect"]);
const decode = s => s.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&amp;/g,"&");
const encode = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const kebab = k => k.replace(/[A-Z]/g, c => "-" + c.toLowerCase());

function splitTop(sel, sep) {
  const out = [];
  let cur = "", br = 0, q = "";
  for (let i = 0; i < sel.length; i++) {
    const c = sel[i];
    if (q) { cur += c; if (c === "\\" && i + 1 < sel.length) cur += sel[++i]; else if (c === q) q = ""; continue; }
    if (c === '"' || c === "'") { q = c; cur += c; continue; }
    if (c === "[") { br++; cur += c; continue; }
    if (c === "]") { br--; cur += c; continue; }
    if (!br && (sep === "," ? c === "," : /\s/.test(c))) {
      if (cur.trim()) out.push(cur.trim());
      cur = "";
    } else cur += c;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

function matchCompound(el, comp) {
  if(comp.endsWith(":not([hidden])"))return !el.hidden&&matchCompound(el,comp.split(":")[0]);
  let i = 0;
  while (i < comp.length) {
    const c = comp[i];
    if (c === "#") {
      const m = /^#([A-Za-z0-9_-]+)/.exec(comp.slice(i));
      if (!m || el.getAttribute("id") !== m[1]) return false;
      i += m[0].length;
    } else if (c === ".") {
      const m = /^\.([A-Za-z0-9_-]+)/.exec(comp.slice(i));
      if (!m || !el.classList.contains(m[1])) return false;
      i += m[0].length;
    } else if (c === ":") {
      const m = /^:([A-Za-z0-9_-]+)/.exec(comp.slice(i));
      if (!m || m[1] !== "focus" || el._doc.activeElement !== el) return false;
      i += m[0].length;
    } else if (c === "[") {
      let j = i + 1, q = "";
      while (j < comp.length && (q || comp[j] !== "]")) {
        if (q) { if (comp[j] === "\\") j++; else if (comp[j] === q) q = ""; }
        else if (comp[j] === '"' || comp[j] === "'") q = comp[j];
        j++;
      }
      const body = comp.slice(i + 1, j), eq = body.indexOf("=");
      if (eq < 0) {
        if (!el.hasAttribute(body.trim())) return false;
      } else {
        const name = body.slice(0, eq).trim();
        let val = body.slice(eq + 1).trim();
        if ((val[0] === '"' && val.at(-1) === '"') || (val[0] === "'" && val.at(-1) === "'")) {
          val = val.slice(1, -1).replace(/\\(.)/g, "$1");
        }
        if (el.getAttribute(name) !== val) return false;
      }
      i = j + 1;
    } else {
      const m = /^[A-Za-z0-9_-]+/.exec(comp.slice(i));
      if (!m || el.tagName !== m[0].toLowerCase()) return false;
      i += m[0].length;
    }
  }
  return true;
}

function matchSelector(el, sel) {
  return splitTop(sel, ",").some(branch => {
    const parts = splitTop(branch, " ");
    if (!parts.length || !matchCompound(el, parts.at(-1))) return false;
    let cur = el.parentElement;
    for (let k = parts.length - 2; k >= 0; k--) {
      while (cur && !matchCompound(cur, parts[k])) cur = cur.parentElement;
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  });
}

function parseHTML(html, doc) {
  const root = new El("#root", doc), stack = [root], s = String(html);
  let i = 0;
  while (i < s.length) {
    const lt = s.indexOf("<", i);
    if (lt < 0) { if (i < s.length) stack.at(-1)._addText(decode(s.slice(i))); break; }
    if (lt > i) stack.at(-1)._addText(decode(s.slice(i, lt)));
    if (s.startsWith("<!--", lt)) { const end = s.indexOf("-->", lt + 4); i = end < 0 ? s.length : end + 3; continue; }
    if (s[lt + 1] === "/") {
      const gt = s.indexOf(">", lt + 2), tag = s.slice(lt + 2, gt).trim().toLowerCase();
      for (let k = stack.length - 1; k > 0; k--) if (stack[k].tagName === tag) { stack.length = k; break; }
      i = gt < 0 ? s.length : gt + 1;
      continue;
    }
    let j = lt + 1;
    const tm = /^[A-Za-z][A-Za-z0-9-]*/.exec(s.slice(j));
    if (!tm) { stack.at(-1)._addText("<"); i = lt + 1; continue; }
    const tag = tm[0].toLowerCase(), el = new El(tag, doc);
    j += tm[0].length;
    let selfClose = false;
    while (j < s.length) {
      while (j < s.length && /\s/.test(s[j])) j++;
      if (s[j] === ">") { j++; break; }
      if (s[j] === "/" && s[j + 1] === ">") { selfClose = true; j += 2; break; }
      const am = /^[^\s=/>]+/.exec(s.slice(j));
      if (!am) { j++; continue; }
      const name = am[0].toLowerCase();
      j += am[0].length;
      while (j < s.length && /\s/.test(s[j])) j++;
      let val = "";
      if (s[j] === "=") {
        j++;
        while (j < s.length && /\s/.test(s[j])) j++;
        if (s[j] === '"' || s[j] === "'") {
          const q = s[j++], start = j;
          while (j < s.length && s[j] !== q) j++;
          val = decode(s.slice(start, j));
          if (s[j] === q) j++;
        } else {
          const start = j;
          while (j < s.length && !/[\s>]/.test(s[j])) j++;
          val = decode(s.slice(start, j));
        }
      }
      el.setAttribute(name, val);
    }
    stack.at(-1).append(el);
    if (!selfClose && !VOID.has(tag)) {
      if (tag === "textarea") {
        const close = s.toLowerCase().indexOf("</textarea>", j);
        if (close >= 0) { el.value = decode(s.slice(j, close)); j = close + 11; }
      } else stack.push(el);
    }
    i = j;
  }
  return root._nodes;
}

class El {
  constructor(tag, doc) {
    this.tagName = tag;
    this._doc = doc;
    this._attrs = new Map();
    this._nodes = [];
    this._listeners = new Map();
    this.parentElement = null;
    this.scrollTop = 0;
    this.style = {setProperty(){}, removeProperty(){}};
    this.dataset = new Proxy({}, {
      get: (_, k) => { const v = this.getAttribute("data-" + kebab(String(k))); return v === null ? undefined : v; },
      set: (_, k, v) => { this.setAttribute("data-" + kebab(String(k)), String(v)); return true; },
      deleteProperty: (_, k) => { this.removeAttribute("data-" + kebab(String(k))); return true; },
      has: (_, k) => this.hasAttribute("data-" + kebab(String(k))),
    });
    this.classList = {
      _set: () => new Set((this.getAttribute("class") || "").split(/\s+/).filter(Boolean)),
      _save: s => s.size ? this.setAttribute("class", [...s].join(" ")) : this.removeAttribute("class"),
      contains: c => this.classList._set().has(c),
      add: (...cs) => { const s = this.classList._set(); cs.forEach(c => s.add(c)); this.classList._save(s); },
      remove: (...cs) => { const s = this.classList._set(); cs.forEach(c => s.delete(c)); this.classList._save(s); },
      toggle: (c, force) => { const s = this.classList._set(); const on = force === undefined ? !s.has(c) : !!force; on ? s.add(c) : s.delete(c); this.classList._save(s); return on; },
    };
  }
  _addText(text) { this._nodes.push({_text: String(text), parentElement: this}); }
  _detachChildren() {
    const act = this._doc.activeElement;
    if (act && act !== this && this.contains(act)) this._doc.activeElement = this._doc.body;
    for (const n of this._nodes) n.parentElement = null;
    this._nodes = [];
  }
  getAttribute(k) { const v = this._attrs.get(k.toLowerCase()); return v === undefined ? null : v; }
  setAttribute(k, v) { this._attrs.set(k.toLowerCase(), String(v)); }
  hasAttribute(k) { return this._attrs.has(k.toLowerCase()); }
  removeAttribute(k) { this._attrs.delete(k.toLowerCase()); }
  get id() { return this.getAttribute("id") || ""; }
  set id(v) { this.setAttribute("id", v); }
  get type() { return this.getAttribute("type") || ""; }
  set type(v) { this.setAttribute("type", v); }
  get name() { return this.getAttribute("name") || ""; }
  set name(v) { this.setAttribute("name", v); }
  get className() { return this.getAttribute("class") || ""; }
  set className(v) { this.setAttribute("class", v); }
  get title() { return this.getAttribute("title") || ""; }
  set title(v) { this.setAttribute("title", v); }
  get disabled() { return this.hasAttribute("disabled"); }
  set disabled(v) { v ? this.setAttribute("disabled", "") : this.removeAttribute("disabled"); }
  get readOnly() { return this.hasAttribute("readonly"); }
  set readOnly(v) { v ? this.setAttribute("readonly", "") : this.removeAttribute("readonly"); }
  get hidden() { return this.hasAttribute("hidden"); }
  set hidden(v) { v ? this.setAttribute("hidden", "") : this.removeAttribute("hidden"); }
  get open() { return this.hasAttribute("open"); }
  set open(v) { v ? this.setAttribute("open", "") : this.removeAttribute("open"); }
  get required() { return this.hasAttribute("required"); }
  set required(v) { v ? this.setAttribute("required", "") : this.removeAttribute("required"); }
  get maxLength() { return this.hasAttribute("maxlength") ? Number(this.getAttribute("maxlength")) : -1; }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tagName === "select") {
      const opts = this.querySelectorAll("option");
      return (opts.find(o => o.hasAttribute("selected")) || opts[0])?.getAttribute("value") ?? "";
    }
    return this.getAttribute("value") ?? "";
  }
  set value(v) { this._value = String(v); }
  get elements() {
    const arr = this.querySelectorAll("input,select,textarea,button");
    for (const el of arr) { const n = el.getAttribute("name"); if (n && !(n in arr)) arr[n] = el; }
    return arr;
  }
  get children() { return this._nodes.filter(n => n instanceof El); }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  get previousElementSibling() { const s = this.parentElement?.children || [], i = s.indexOf(this); return i > 0 ? s[i - 1] : null; }
  get isConnected() { for (let c = this; c; c = c.parentElement) if (c === this._doc.body) return true; return false; }
  contains(other) { for (let c = other; c; c = c.parentElement) if (c === this) return true; return false; }
  get textContent() { return this._nodes.map(n => n._text !== undefined ? n._text : n.textContent).join(""); }
  set textContent(v) { this._detachChildren(); if (v !== "" && v != null) this._addText(v); }
  get innerHTML() { return this._nodes.map(n => n._text !== undefined ? encode(n._text) : n.outerHTML).join(""); }
  set innerHTML(html) {
    this._detachChildren();
    for (const n of parseHTML(html, this._doc)) { n.parentElement = this; this._nodes.push(n); }
  }
  get outerHTML() {
    const attrs = [...this._attrs].map(([k, v]) => v === "" ? ` ${k}` : ` ${k}="${encode(v)}"`).join("");
    return VOID.has(this.tagName) ? `<${this.tagName}${attrs}>` : `<${this.tagName}${attrs}>${this.innerHTML}</${this.tagName}>`;
  }
  set outerHTML(html) { this.replaceWith(...parseHTML(html, this._doc)); }
  getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0}; }
  insertBefore(node, ref) {
    if (node.parentElement) node.parentElement._nodes = node.parentElement._nodes.filter(n => n !== node);
    node.parentElement = this;
    const i = ref ? this._nodes.indexOf(ref) : -1;
    if (i < 0) this._nodes.push(node); else this._nodes.splice(i, 0, node);
    return node;
  }
  remove() {
    if (!this.parentElement) return;
    if (this._doc.activeElement && this.contains(this._doc.activeElement)) this._doc.activeElement = this._doc.body;
    this.parentElement._nodes = this.parentElement._nodes.filter(n => n !== this);
    this.parentElement = null;
  }
  append(...items) {
    for (const item of items) {
      if (typeof item === "string") { this._addText(item); continue; }
      if (item.parentElement) item.parentElement._nodes = item.parentElement._nodes.filter(n => n !== item);
      item.parentElement = this;
      this._nodes.push(item);
    }
  }
  replaceChildren(...items) { this._detachChildren(); this.append(...items); }
  replaceWith(...items) {
    const p = this.parentElement;
    if (!p) return;
    const i = p._nodes.indexOf(this);
    if (i < 0) return;
    if (this._doc.activeElement && this.contains(this._doc.activeElement)) this._doc.activeElement = this._doc.body;
    this.parentElement = null;
    const add = items.map(item => {
      if (typeof item === "string") return {_text: item, parentElement: p};
      if (item.parentElement) item.parentElement._nodes = item.parentElement._nodes.filter(n => n !== item);
      item.parentElement = p;
      return item;
    });
    p._nodes.splice(i, 1, ...add);
  }
  insertAdjacentHTML(pos, html) {
    if (pos === "beforeend") for (const n of parseHTML(html, this._doc)) { n.parentElement = this; this._nodes.push(n); }
  }
  focus(opts) {
    if (this.disabled) return;
    this._doc.activeElement = this;
    this._doc.focusLog.push({el: this, opts});
  }
  blur() { if (this._doc.activeElement === this) this._doc.activeElement = this._doc.body; }
  setCustomValidity() {}
  scrollIntoView() {}
  addEventListener(type, fn, opts) {
    const cap = typeof opts === "boolean" ? opts : !!opts?.capture;
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push({fn, cap});
  }
  dispatchEvent(evt) {
    const path = [];
    for (let cur = this; cur; cur = cur.parentElement) path.push(cur);
    Object.defineProperty(evt, "target", {value: this, configurable: true});
    for (let i = path.length - 1; i > 0; i--) {
      const cur = path[i];
      Object.defineProperty(evt, "currentTarget", {value: cur, configurable: true});
      for (const {fn, cap} of [...cur._listeners.get(evt.type) || []]) if (cap) fn.call(cur, evt);
    }
    Object.defineProperty(evt, "currentTarget", {value: this, configurable: true});
    for (const {fn} of [...this._listeners.get(evt.type) || []]) fn.call(this, evt);
    if (evt.type === "click" && this.onclick) this.onclick(evt);
    if (evt.type === "input" && this.oninput) this.oninput(evt);
    if (evt.type === "submit" && this.onsubmit) this.onsubmit(evt);
    if (evt.bubbles) {
      for (let i = 1; i < path.length; i++) {
        const cur = path[i];
        Object.defineProperty(evt, "currentTarget", {value: cur, configurable: true});
        for (const {fn, cap} of [...cur._listeners.get(evt.type) || []]) if (!cap) fn.call(cur, evt);
        if (evt.type === "click" && cur.onclick) cur.onclick(evt);
        if (evt.type === "input" && cur.oninput) cur.oninput(evt);
      }
    }
    return !evt.defaultPrevented;
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent(new Event("click", {bubbles: true, cancelable: true}));
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = node => { for (const child of node.children) { if (matchSelector(child, sel)) out.push(child); walk(child); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  matches(sel) { return matchSelector(this, sel); }
  closest(sel) { for (let cur = this; cur; cur = cur.parentElement) if (matchSelector(cur, sel)) return cur; return null; }
}

export function setup(opts = {}) {
  let nowMs = 1700000000000;
  Date.now = () => nowMs;
  const intervals = new Map();
  let nextId = 1;
  globalThis.setInterval = fn => { const id = nextId++; intervals.set(id, fn); return id; };
  globalThis.clearInterval = id => intervals.delete(id);
  globalThis.setTimeout = () => nextId++;
  globalThis.clearTimeout = () => {};
  globalThis.requestAnimationFrame = fn => fn();
  const winListeners = new Map();
  globalThis.addEventListener = (type, fn) => { if (!winListeners.has(type)) winListeners.set(type, []); winListeners.get(type).push(fn); };
  const dispatchWindow = evt => { for (const fn of winListeners.get(evt.type) || []) fn(evt); };
  globalThis.matchMedia = () => ({matches: false});
  globalThis.IntersectionObserver = class { observe(){} unobserve(){} disconnect(){} };
  const store = new Map();
  globalThis.localStorage = {getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k)};
  const doc = {
    documentElement: {lang: opts.lang || "en", dataset: {hub: "hub", prompts: opts.prompts || "", shown: opts.shown || "", asIs: opts.asIs || ""}},
    hidden: false,
    focusLog: [],
    createElement: tag => new El(tag.toLowerCase(), doc),
  };
  doc.body = new El("body", doc);
  doc.activeElement = doc.body;
  doc.querySelector = s => doc.body.querySelector(s);
  doc.querySelectorAll = s => doc.body.querySelectorAll(s);
  doc.addEventListener = (t, fn, o) => doc.body.addEventListener(t, fn, o);
  doc.dispatchEvent = e => doc.body.dispatchEvent(e);
  const rec = doc.createElement("div");
  rec.id = "recording";
  rec.hidden = true;
  doc.body.append(rec);
  globalThis.document = doc;
  const flush = async () => { for (let i = 0; i < 200; i++) await Promise.resolve(); };
  const tick6 = async () => { for (let i = 0; i < 6; i++) for (const fn of [...intervals.values()]) fn(); await flush(); };
  return {doc, flush, tick6, dispatchWindow, advance: ms => { nowMs += ms; }, now: () => nowMs / 1000};
}
'''

STUBS = {
    "lang.js": (
        'export const english = globalThis.__ENGLISH ?? true;\n'
        'export const zh = (s, ...v) => String.raw({raw: s}, ...v);\n'
        'export const tr = zh;\n'
        'export const say = s => s;\n'
        'export const many = (n, a, b) => Number(n) === 1 ? a : b;\n'
        'export const large = n => String(n);\n'
        'export const roundPercent = (n, d = 0) => n.toFixed(d);\n'
        'export const starter = s => s;\n'
        'export const formats = {time: {format: () => "10:00"}, date: {format: () => "Dec 25"}, day: {format: () => "Dec 25, 10:00"}};\n'
    ),
    "ui.js": search_helper()+(
        'export const esc = v => String(v ?? "").replace(/[&<>"\']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","\'":"&#39;"}[c]));\n'
        'export const contextPercent = () => null, hours = String, scrollStrip = () => {};\n'
        'export const when = at => "t:" + at;\n'
        'export const ago = at => "a:" + at;\n'
        'export const age = () => "1 m ago";\n'
        'export const reading = (_q, html) => html;\n'
        'export const opt = (v, label = v, sel = false) => `<option value="${esc(v)}"${sel ? " selected" : ""}>${esc(label)}</option>`;\n'
        'export const api = (...args) => globalThis.__API(...args);\n'
        'export const answer = async req => (await req).json();\n'
    ),
    "targets.js": 'export const targets = [{id: "host", name: "Hub"}]; export const providers = [];\n',
    "floating.js": 'export const sayThis = () => "";\n',
    "places.js": 'export const reportLinks = () => "";\n',
    "asked.js": 'export const ended=t=>["done","dropped"].includes(t.group),facts=()=>[],outcome=()=>"",forgotten=()=>"";\n',
    "asks.js": 'export const asksPage = async () => {};\n',
    "media.js": 'export const preview = () => {}; export const richText = (el, text) => { el.textContent = text; };\n',
    "attention.js": 'export const decisionCounts = () => ({});\n',
    "faces.js": 'export const face = () => "";\n',
    "rules.js": 'export const controllerStatus = () => ({state: "idle"});\n',
    "drafts.js": (
        'const store = new Map(globalThis.__INITIAL_DRAFTS || []);\n'
        'export const ready = Promise.resolve();\n'
        'export const write = (k, v) => { if (v == null) store.delete(k); else store.set(k, v); };\n'
        'export const forget = k => store.delete(k);\n'
        'export const all = start => [...store.entries()].filter(([k]) => k.startsWith(start));\n'
        'export const read = k => store.get(k) ?? null;\n'
    ),
    "pictures.js": (
        'export const gallery = (base, name, about, pictures) => {\n'
        '  globalThis.__HOOKS?.gallery?.(base, name, about, pictures);\n'
        '  const el = document.createElement("div"); el.className = "rp-pictures"; return el;\n'
        '};\n'
    ),
    "shown.js": (
        'import {esc} from "./ui.js";\n'
        'export const toRead = (text, about, how) => { globalThis.__HOOKS?.toRead?.(text, about, how); return esc(text); };\n'
        'export const whenShown = (el, text, about, draw, how) => { globalThis.__HOOKS?.whenShown?.(text, about, how); draw(text); };\n'
        'export const alsoCalled = (text, about, q) => { globalThis.__HOOKS?.alsoCalled?.(text, about, q); return ""; };\n'
        'export const inChinese = (text, about) => { globalThis.__HOOKS?.inChinese?.(text, about); return null; };\n'
        'export const other = () => "";\n'
        'export const ownFirst = words => words;\n'
        'export const ownFold = (words, said) => said ? `<details class="as-said"><summary>The English that went out</summary><p>${esc(words)}</p></details>` : "";\n'
    ),
    "prompts.js": (
        'const fields = new WeakMap();\n'
        'export const state = () => "on", afterSwitch = () => 1;\n'
        'export const chinese = t => /[\\u3400-\\u9fff]/.test(t);\n'
        'export const unturned = w => w;\n'
        'export const promptSwitch = about => { globalThis.__HOOKS?.promptSwitch?.(about); return []; };\n'
        'export const gate = about => { globalThis.__HOOKS?.gate?.(about); return {about, renew(){}, post(){}, ticket(){return "";}}; };\n'
        'export const tongue = ({text, kept}) => {\n'
        '  const field = {kept: kept || {pairs: [], own: 0, failed: ""}, ready: async () => {}, words: () => text.value, said: () => undefined, turned(){}, wanted: () => false};\n'
        '  fields.set(text, field); return field;\n'
        '};\n'
        'export const tongueOf = text => fields.get(text);\n'
    ),
    "dictation.js": (
        'export function dictation({text, mic, hint, controls, about}) {\n'
        '  globalThis.__HOOKS?.dictation?.(about);\n'
        '  let active = false;\n'
        '  return {\n'
        '    current: () => active, listening: () => active,\n'
        '    start() { active = true; mic.setAttribute("aria-pressed", "true"); controls(); },\n'
        '    async stop() {\n'
        '      if (!active) return false;\n'
        '      active = false; mic.setAttribute("aria-pressed", "false"); controls();\n'
        '      const ok = !!globalThis.__DICTATION_OK;\n'
        '      if (ok && globalThis.__DICTATION_TEXT) { text.value += globalThis.__DICTATION_TEXT; text.dispatchEvent(new Event("input")); }\n'
        '      else if (!ok) hint("Recognition failed.");\n'
        '      return ok;\n'
        '    },\n'
        '  };\n'
        '}\n'
    ),
}


class AsksServerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = fresh_store(self.home/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        self.cfg = {"project_root": str(self.home), "home": str(self.home)}

    def test_card_kind_keeps_old_rows_and_flags_sensitive_translations(self):
        from contextlib import closing
        import sqlite3
        from hub.store import SCHEMA

        path = self.home/"older.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor) VALUES('host','Old cover?','[]','[]',1,'test')")
            db.commit()
        store = Store(path)
        old, = asks.listing(store, "host")["waiting"]
        self.assertEqual((old["question"], old["kind"]), ("Old cover?", ""))
        for n, kind in enumerate(asks.KINDS):
            question = f"Blue cover number {n}?"
            asks.add(store, self.cfg, "test", "host", question, kind=kind)
            (_, payload), = chinese.cards(store, "host", [question])
            self.assertEqual(json.loads(payload)[1], kind != "choice")

    def test_case_and_punctuation_on_open_questions(self):
        args = self.store, self.cfg, "test", "host"
        number = asks.add(*args, "Print 500 copies?")["id"]
        self.assertEqual(asks.add(*args, "  PRINT   500 copies ...")["id"], number)
        self.assertEqual(len(asks.listing(self.store, "host")["waiting"]), 1)
        asks.withdraw(self.store, "host", number)
        self.assertGreater(asks.add(*args, "print 500 copies")["id"], number)

    def test_context_on_the_card(self):
        args = self.store, self.cfg, "test", "host"
        with self.assertRaisesRegex(Problem, "choice"):
            asks.add(*args, "What now?", ["As above", "Stop"], why="Time is short.")
        for options in (["A", "B"], ["The first one", "The second one"]):
            with self.assertRaisesRegex(Problem, "choice"):
                asks.add(*args, "Which draft?", options)
        with self.assertRaisesRegex(Problem, "address"):
            asks.add(*args, "Agree with the plan in report 135?")
        with self.assertRaisesRegex(Problem, "--run"):
            asks.add(*args, "Ready?", why="Please run this command from chat.")
        asks.add(*args, "Which route?", ["Option A", "Option B"], why="Option A goes east. Option B goes west.")
        asks.add(*args, "Should I open the file for you?")
        asks.add(*args, "Open the page https://example.com/a?name=b?")
        with self.assertRaisesRegex(Problem, "address"):
            asks.add(*args, "Ready?", why="Open the settings at #settings/missing.")
        with self.assertRaisesRegex(Problem, "address"):
            asks.add(*args, "Done?", waits="Please open the file.")

    def test_complete_cards(self):
        # Each line pairs a card to return with one to keep. A bar separates options.
        pairs = """
Run the command from chat?;Keep the Command palette?
Can you paste this into the terminal?;Use Command + K?
Please run this script on the server;Run the nightly checks again?
Can you open the page?;Open the page https://example.com/jobs?
Check the file before we ship?;Check the file /srv/build/list.txt?
Read the report first?;Read the report at https://example.com/r/2?
Change the setting below?;Change the setting at #settings/cloud?
Please review the attached report;Should I write a report?
Can you visit the project page?;Should we redesign the project page?
Open the settings and confirm;Open settings at #settings
Please edit the config file;Edit the file ~/app/config.ini?
Check the report in chat?;Did the report arrive?
Which layout?|As above|Other;Which layout?|Grid|List
Which route?|Option A|Option B;Which route?|Via Paris|Via Rome
Which plan?|See chat|Wait;Which plan?|Save $5|Wait
Ship now? Delete backups?;Ship now or wait?
Which day? Which size?;Which day works for you?
Can we ship and should we raise the price?;Can we ship and monitor it?
Reply by 2020-01-01 12:00;Reply by 2099-01-01 12:00
Approve before 2021-05-05?;Keep the build from 2021-05-05?
Deadline 2022-06-02 14:30;Did the job finish at 2022-06-02 14:30?
\u8bf7\u8fd0\u884c\u8fd9\u6761\u547d\u4ee4;\u4fdd\u7559\u5feb\u6377\u952e\u5417\uff1f
\u5728\u7ec8\u7aef\u91cc\u8bd5\u8bd5\uff1f;\u4eca\u665a\u518d\u6d4b\u4e00\u6b21\u5417\uff1f
\u8bf7\u6267\u884c\u8fd9\u4e2a\u811a\u672c;\u6211\u6765\u5199\u811a\u672c\u5417\uff1f
\u8bf7\u6253\u5f00\u9875\u9762;\u8bf7\u6253\u5f00\u9875\u9762 https://example.com/a
\u770b\u4e00\u4e0b\u8fd9\u4e2a\u6587\u4ef6\uff1f;\u770b\u4e00\u4e0b\u6587\u4ef6 /srv/demo/a.txt
\u8bf7\u5148\u8bfb\u62a5\u544a;\u8bf7\u8bfb\u62a5\u544a https://example.com/r
\u6539\u4e00\u4e0b\u8fd9\u4e2a\u8bbe\u7f6e\uff1f;\u6539\u4e00\u4e0b\u8bbe\u7f6e #settings/cloud
\u8bf7\u67e5\u770b\u9644\u4ef6\u91cc\u7684\u62a5\u544a;\u8981\u6211\u5199\u62a5\u544a\u5417\uff1f
\u80fd\u6253\u5f00\u9879\u76ee\u9875\u9762\u5417\uff1f;\u91cd\u65b0\u8bbe\u8ba1\u9879\u76ee\u9875\u9762\u5417\uff1f
\u6253\u5f00\u8bbe\u7f6e\u786e\u8ba4\u4e00\u4e0b;\u6253\u5f00\u8bbe\u7f6e #settings
\u8bf7\u7f16\u8f91\u914d\u7f6e\u6587\u4ef6;\u8bf7\u7f16\u8f91\u6587\u4ef6 ~/app/a.ini
\u770b\u770b\u804a\u5929\u91cc\u7684\u62a5\u544a\uff1f;\u62a5\u544a\u6536\u5230\u4e86\u5417\uff1f
\u9009\u54ea\u7248\uff1f|\u540c\u4e0a|\u5176\u4ed6;\u9009\u54ea\u7248\uff1f|\u84dd\u8272|\u7ea2\u8272
\u8d70\u54ea\u6761\u8def\uff1f|\u65b9\u6848\u4e00|\u65b9\u6848\u4e8c;\u8d70\u54ea\u6761\u8def\uff1f|\u4e1c\u95e8|\u897f\u95e8
\u7528\u54ea\u4e2a\uff1f|\u89c1\u4e0a\u6587|\u7b49\u4e00\u7b49;\u7528\u54ea\u4e2a\uff1f|\u7701\u4e94\u5143|\u7b49\u4e00\u7b49
\u73b0\u5728\u53d1\u5e03\u5417\uff1f\u5220\u5907\u4efd\u5417\uff1f;\u73b0\u5728\u53d1\u5e03\u8fd8\u662f\u7b49\u4e00\u7b49\uff1f
\u54ea\u5929\uff1f\u591a\u5927\uff1f;\u54ea\u5929\u65b9\u4fbf\uff1f
\u8981\u53d1\u5e03\u5417\uff0c\u8fd8\u8981\u6da8\u4ef7\u5417\uff1f;\u8981\u53d1\u5e03\u5e76\u76d1\u63a7\u5417\uff1f
\u8bf7\u57282020-01-01 12:00\u524d\u56de\u7b54;\u8bf7\u57282099-01-01 12:00\u524d\u56de\u7b54
2021-05-05\u524d\u6279\u51c6\u5417\uff1f;\u4fdd\u75592021-05-05\u7684\u7248\u672c\u5417\uff1f
\u622a\u6b62\u52302022-06-02 14:30;\u4efb\u52a1\u57282022-06-02 14:30\u7ed3\u675f\u4e86\u5417\uff1f
"""
        self.assertEqual(len(pairs.strip().splitlines()), 42)
        mistakes = [[], []]
        for pair in pairs.strip().splitlines():
            for good, card in enumerate(pair.split(";")):
                question, *options = card.split("|")
                try:
                    number = asks.add(self.store, self.cfg, "test", "host", question, options)["id"]
                except Problem as error:
                    if good or "--" not in str(error):
                        mistakes[good].append((card, str(error)))
                else:
                    asks.withdraw(self.store, "host", number)
                    if not good:
                        mistakes[good].append(card)
        self.assertEqual(list(map(len, mistakes)), [0, 0], mistakes)

    def test_offline_answer_stays_visible_after_recent_history_fills(self):
        with self.store.db(True) as db:
            db.executemany("INSERT INTO asks(seat,question,options,tasks,at,actor,decider,decided) "
                           "VALUES('host','When?','[]','[]',1,'test',?,?)",
                           [('owner', 1)]+[('chat', i+2) for i in range(asks.RECENT+1)])
        page = asks.overview(self.store, {"project_root": str(self.home)})
        self.assertEqual([r["id"] for r in page["decided"] if r["state"] == "held"], [1])
        self.assertEqual(len(page["decided"]), asks.RECENT+1)
        asks.undo(self.store, "owner", 1)
        self.assertEqual([r["id"] for r in asks.overview(self.store, {"project_root": str(self.home)})["asked"]], [1])

    def test_task_questions_read_the_registry_once_under_the_write_lock(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges VALUES('guest','host','Maps','','claude','idle',1,1,NULL,1,'test','')")
            db.executemany("INSERT INTO asks(seat,question,options,tasks,at,actor) VALUES('guest','When?','[]',?,1,'test')",
                           [(json.dumps([{"id": f"T{i}"}]),) for i in range(10)])
            with mock.patch.object(targets.TARGETS, "read", wraps=targets.TARGETS.read) as reads:
                self.assertEqual(len(asks.naming(db, "host")), 10)
                self.assertEqual(reads.call_count, 1)
                db.execute("UPDATE bridges SET closed=2")
                db.execute("UPDATE asks SET decided=2,decider='chat' WHERE id>1")
                self.assertEqual(len(asks.naming(db, "host")), 9)
                self.assertEqual(reads.call_count, 2)

    def test_keyboard_controls_need_no_shell_line(self):
        for question in ("Use the Command key?", "Use Command+K?", "Use Command + K?", "Use Command+Shift+P?"):
            with self.subTest(question=question):
                asks.add(self.store, self.cfg, "cli", "host", question, ("Command palette", "Toolbar"))
        asks.add(self.store, self.cfg, "cli", "host", "Keep the shortcut?", why="Run the Command palette to try it.")
        with self.assertRaisesRegex(Problem, "--run"):
            asks.add(self.store, self.cfg, "cli", "host", "Will you run the command in the Command palette?")

    def test_clock_jump_keeps_undo_after_restart(self):
        for jump in (-3600, 3600):
            number = asks.add(self.store, self.cfg, "cli", "host", "Which day?")["id"]
            with mock.patch.object(bridge, "there", return_value=True), mock.patch("time.time", return_value=10000) as wall, \
                    mock.patch("time.monotonic", return_value=100) as awake:
                asks.decide(self.store, self.cfg, "owner", {"answers": [{"id": number, "choice": None, "words": "Friday"}]})
                wall.return_value += jump
                store = Store(self.store.path)
                for seconds, sent in [(1, 0), (asks.HOLD, 1), (asks.HOLD+1, 1)]:
                    awake.return_value = 100+seconds
                    asks.release(store)
                    with store.db() as db:
                        count = db.execute("SELECT count(message) FROM asks WHERE id=?", (number,)).fetchone()[0]
                    self.assertEqual(count, sent, (jump, seconds))

    def test_stopped_decision_is_not_still_queued(self):
        number = asks.add(self.store, self.cfg, "cli", "host", "Which day?")["id"]
        asks.decide(self.store, self.cfg, "owner", {"answers": [{"id": number, "choice": None, "words": "Friday"}]})
        with mock.patch.object(bridge, "there", return_value=True):
            asks.release(self.store, now=time.time()+100)
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET stopped=at+1 WHERE id=(SELECT message FROM asks WHERE id=?)", (number,))
        self.assertEqual(asks.overview(self.store, self.cfg)["decided"][0]["state"], "stopped")
        self.assertEqual(asks.listing(self.store, "host")["answered"], [])
        # The controller confirmed delivery after the stop arrived.
        with self.store.db(True) as db:
            db.execute("UPDATE seat_messages SET delivered=at+2 WHERE id=(SELECT message FROM asks WHERE id=?)", (number,))
        self.assertEqual([a["words"] for a in asks.listing(self.store, "host")["answered"]], ["Friday"])

    def test_retry_ask_back_after_release_sends_only_once(self):
        num = asks.add(self.store, self.cfg, "cli", "host", "Which port should we bind?")["id"]
        asks.decide(self.store, self.cfg, "owner", {"entry": num, "question": "Does it break TLS?"})
        # Retrying before release() does not duplicate either.
        with self.assertRaises(Problem) as error:
            asks.decide(self.store, self.cfg, "owner", {"entry": num, "question": "Does it break TLS?"})
        self.assertEqual(error.exception.status, 409)
        with mock.patch.object(bridge, "there", return_value=True):
            asks.release(self.store, now=time.time()+100)
            # Retrying after release() set ask_notes.message must not queue a second message.
            self.assertEqual(asks.decide(self.store, self.cfg, "owner", {"entry": num, "question": "Does it break TLS?"}), {"asked": num})
            asks.release(self.store, now=time.time()+200)
        with self.store.db() as db:
            notes = db.execute("SELECT owner,text,message FROM ask_notes WHERE entry=? ORDER BY id", (str(num),)).fetchall()
            messages = db.execute("SELECT text FROM seat_messages WHERE seat='host' ORDER BY id").fetchall()
        self.assertEqual(len(notes), 1)
        self.assertIsNotNone(notes[0]["message"])
        self.assertEqual(len(messages), 1)
        self.assertIn("Does it break TLS?", messages[0]["text"])
        # Once the controller explains, asking the same question again is allowed.
        asks.explain(self.store, "cli", "host", num, "No, TLS keeps working.")
        asks.decide(self.store, self.cfg, "owner", {"entry": num, "question": "Does it break TLS?"})
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM ask_notes WHERE entry=?", (str(num),)).fetchone()[0], 3)

    def test_tabs_in_decisions_answers_and_questions(self):
        q1 = asks.add(self.store, self.cfg, "cli", "host", "Approve table layout?")["id"]
        q2 = asks.add(self.store, self.cfg, "cli", "host", "Approve log format?")["id"]
        self.assertEqual(asks.decide(self.store, self.cfg, "owner", {"entry": q1, "question": "col1\tcol2\nval1\tval2"}), {"asked": q1})
        out = asks.decide(self.store, self.cfg, "owner", {"answers": [
            {"id": q1, "choice": None, "words": "a\tb\n\tc"},
            {"id": q2, "choice": None, "words": "plain"},
        ]})
        self.assertEqual(out, {"saved": [q1, q2], "refused": []})
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT text FROM ask_notes WHERE entry=?", (str(q1),)).fetchone()["text"], "col1\tcol2\nval1\tval2")
            self.assertEqual(db.execute("SELECT words FROM asks WHERE id=?", (q1,)).fetchone()["words"], "a\tb\n\tc")
        # Non-tab control characters and tab-only questions stay refused.
        q3 = asks.add(self.store, self.cfg, "cli", "host", "Check control chars?")["id"]
        with self.assertRaises(Problem):
            asks.decide(self.store, self.cfg, "owner", {"entry": q3, "question": "bad\x07text"})
        with self.assertRaises(Problem):
            asks.decide(self.store, self.cfg, "owner", {"entry": q3, "question": "\t\t"})

    def test_chinese_cards_do_not_leak_claude_only_agent_to_workspace(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES('secret-agent','host','Secret','Private','claude','open',1,1,'test')")
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES('public-agent','host','Public','Open','claude','open',1,1,'test')")
        self.assertIn("secret-agent", targets.TARGETS)
        asks.add(self.store, self.cfg, "cli", "secret-agent", "Approve the private deal?", options=("Yes, go ahead", "No, wait"), why="Confidential terms")
        asks.add(self.store, self.cfg, "cli", "public-agent", "Deploy the public page?", options=("Deploy now", "Wait later"))
        deep_calls, claude_calls = [], []

        def fake_deep(kind, text, wait, name):
            deep_calls.append((kind, text))
            if kind == "card":
                return "\n".join(f"{line} => "+"\u6d4b\u8bd5"*10 for line in text.splitlines()), (0, 10, 10)
            return "\u6d4b\u8bd5"*10, (0, 10, 10)

        def fake_claude(kind, text, wait=60):
            claude_calls.append((kind, text))
            if kind == "card":
                return "\n".join(f"{line} => "+"\u6d4b\u8bd5"*10 for line in text.splitlines()), (0, 10, 10)
            return "\u6d4b\u8bd5"*10, (0, 10, 10)

        with mock.patch.dict(targets.SETTINGS, claude_only=["secret-agent"], as_is=[], translation_flash_only=False), \
                mock.patch.object(plugins, "language", return_value="zh"), \
                mock.patch.object(chinese.deepseek, "translation_kept", return_value=True), \
                mock.patch.object(chinese, "by_deepseek", side_effect=fake_deep), \
                mock.patch.object(chinese, "by_claude", side_effect=fake_claude):
            # The local server keeps the seat on a match and routes the whole card to Claude.
            self.assertEqual([seat for seat, _ in chinese.cards(self.store, "host", ["Approve the private deal?", "Yes, go ahead"])], ["secret-agent"])
            self.assertEqual(len(chinese.cards(self.store, "secret-agent", ["Approve the private deal?"])), 1)
            self.assertEqual(len(chinese.cards(self.store, "host", ["Deploy the public page?"])), 1)
            chinese.shown(self.store, "host", "text", ["Yes, go ahead"])
            self.assertEqual(deep_calls, [])
            self.assertTrue(any(kind == "card" and "Confidential terms" in text for kind, text in claude_calls), claude_calls)
            before = len(deep_calls)
            chinese.shown(self.store, "secret-agent", "text", ["Approve the private deal?", "Yes, go ahead"])
            self.assertEqual(len(deep_calls), before)
            self.assertTrue(any(kind == "card" and "Confidential terms" in text for kind, text in claude_calls), claude_calls)

    def add_project(self, ident, title, board_tasks):
        board_path = self.home/ident/extra(ident).board
        board_path.parent.mkdir(parents=True, exist_ok=True)
        board_path.write_text(json.dumps({"tasks": board_tasks, "events": []}))
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES(?,?,?,1,'Test','claude-sonnet-5-6','high',0,'open',1,'test',1,1)", (ident, title, ident))

    def test_brief_questions_and_answers_carry_agent_seat(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES('secret-agent','host','Secret','Private','claude','open',1,1,'test')")
        asks.add(self.store, self.cfg, "cli", "secret-agent", "Approve private spend?")
        q_done = asks.add(self.store, self.cfg, "cli", "secret-agent", "Keep old secret key?")["id"]
        asks.decide(self.store, self.cfg, "owner", {"answers": [{"id": q_done, "choice": None, "words": "Rotate it"}]})
        with mock.patch.object(bridge, "there", return_value=True):
            asks.release(self.store, now=time.time()+100)
        qs = briefs.questions(self.store, self.cfg, "host")
        ans = briefs.answers(self.store, "host")
        self.assertEqual(qs["items"][0]["seat"], "secret-agent")
        self.assertEqual(qs["items"][0]["question"], "Approve private spend?")
        self.assertEqual(ans[0]["seat"], "secret-agent")
        self.assertEqual((ans[0]["question"], ans[0]["answer"]), ("Keep old secret key?", "Rotate it"))

    def test_morning_report_keeps_claude_only_agent_off_deepseek(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES('secret-agent','host','Secret','Private','claude','open',1,1,'test')")
        num = asks.add(self.store, self.cfg, "cli", "secret-agent", "Approve secret launch?")["id"]
        host_title = targets.TARGETS["host"].title
        summary = f"## {host_title}\n\n**Waits for you**\n- #{num} Approve secret launch?\n\n**Today**\n- Regular host line"
        now = time.time()
        with self.store.db(True) as db:
            rep_id = db.execute("INSERT INTO reports(space,title,summary,tasks,link,links,at,actor,digest) VALUES('host','Morning report',?,'[]','','[]',?,'hub','m1')", (summary, now)).lastrowid
            db.execute("INSERT INTO morning_days(day,report) VALUES('2026-12-25',?)", (rep_id,))
        listed = reports.listing(self.store)
        ask_row = next(r for r in listed["items"][0]["morning"]["rows"] if r["kind"] == "ask")
        self.assertEqual((ask_row["space"], ask_row["seat"]), ("host", "secret-agent"))
        deep_calls, claude_calls = [], []

        def fake_deep(kind, text, wait, name):
            deep_calls.append((kind, text))
            if kind == "card":
                return "\n".join(f"{line} => "+"\u6d4b\u8bd5"*10 for line in text.splitlines()), (0, 10, 10)
            return "\u6d4b\u8bd5"*10, (0, 10, 10)

        def fake_claude(kind, text, wait=60):
            claude_calls.append((kind, text))
            if kind == "card":
                return "\n".join(f"{line} => "+"\u6d4b\u8bd5"*10 for line in text.splitlines()), (0, 10, 10)
            return "\u6d4b\u8bd5"*10, (0, 10, 10)

        with mock.patch.dict(targets.SETTINGS, claude_only=["secret-agent"], as_is=[], translation_flash_only=False), \
                mock.patch.object(plugins, "language", return_value="zh"), \
                mock.patch.object(chinese.deepseek, "translation_kept", return_value=True), \
                mock.patch.object(chinese, "by_deepseek", side_effect=fake_deep), \
                mock.patch.object(chinese, "by_claude", side_effect=fake_claude):
            chinese.ahead(self.store, now=now)
        self.assertFalse(any("Approve secret launch?" in text for _, text in deep_calls), deep_calls)
        self.assertTrue(any("Regular host line" in text for _, text in deep_calls), deep_calls)
        self.assertTrue(any("Approve secret launch?" in text for _, text in claude_calls), claude_calls)

    def test_overview_tasks_carry_agent_seat_from_ask(self):
        self.add_project("alpha", "Alpha", [
            {"id": "T1", "state": "blocked", "title": "Private feature", "owner": "Claude", "updatedAt": 1700000000, "waiting": True},
            {"id": "T2", "state": "blocked", "title": "Board ask task", "owner": "Claude", "updatedAt": 1700000000, "pendingDecision": "Approve board item?"},
        ])
        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) VALUES('secret-agent','alpha','Secret','Private','claude','open',1,1,'test')")
        asks.add(self.store, self.cfg, "cli", "secret-agent", "Approve private T1 change?", tasks=("T1",))
        with self.store.db() as db:
            named = asks.naming(db, "alpha")
        self.assertEqual(named["T1"]["seat"], "secret-agent")
        rows, _ = overview.tasks(self.store, self.cfg, "alpha", 1700000100, {})
        by_id = {r["id"]: r for r in rows}
        self.assertEqual((by_id["T1"]["note"], by_id["T1"].get("asker")), ("Approve private T1 change?", "secret-agent"))
        self.assertEqual((by_id["T2"]["note"], by_id["T2"].get("asker")), ("Approve board item?", None))

    def test_clock_rollback_keeps_answers_and_later(self):
        now = int(time.time())
        self.add_project("alpha", "Alpha", [
            {"id": key, "state": "blocked", "updatedAt": now, "pendingDecision": "Which day?"}
            for key in ("A", "B")
        ])
        first, second = [i["key"] for i in asks.boards(self.store, self.cfg, now)[0] if i["space"] == "alpha"]
        asks.decide(self.store, self.cfg, "owner", {"answers": [{"key": first, "choice": None, "words": "Friday"}]})
        asks.decide(self.store, self.cfg, "owner", {"entry": second, "later": True})
        self.assertFalse(asks.boards(self.store, self.cfg, now-90)[0])
        self.assertEqual([(i["key"], i["later"]) for i in asks.overview(self.store, self.cfg)["boards"]], [(second, True)])

    def test_board_decision_can_be_reasked_later_while_quick_retry_dedups(self):
        self.add_project("alpha", "Alpha", [
            {"id": "T1", "state": "blocked", "title": "Release gate", "owner": "Claude", "updatedAt": 1700000000, "pendingDecision": "Approve release?"},
        ])
        clock = [1700000100.0]
        key = next(i["key"] for i in asks.boards(self.store, self.cfg, clock[0])[0] if i["space"] == "alpha")
        with mock.patch.object(asks.time, "time", side_effect=lambda: clock[0]), \
                mock.patch.object(bridge, "there", return_value=True):
            asks.decide(self.store, self.cfg, "owner", {"entry": key, "question": "Any update?"})
            asks.release(self.store, now=clock[0]+2)
            # Retrying within 120s after delivery deduplicates a lost-reply retry.
            clock[0] = 1700000130.0
            asks.decide(self.store, self.cfg, "owner", {"entry": key, "question": "Any update?"})
            asks.release(self.store, now=clock[0]+2)
            with self.store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM ask_notes WHERE entry=?", (key,)).fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE seat='alpha'").fetchone()[0], 1)
            # Re-asking the same question later (e.g. 5 minutes later) is accepted and delivered.
            clock[0] = 1700000400.0
            asks.decide(self.store, self.cfg, "owner", {"entry": key, "question": "Any update?"})
            asks.release(self.store, now=clock[0]+2)
            with self.store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM ask_notes WHERE entry=?", (key,)).fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM seat_messages WHERE seat='alpha'").fetchone()[0], 2)
            # An unsent note (message IS NULL) still deduplicates even after 120s.
            clock[0] = 1700000500.0
            asks.decide(self.store, self.cfg, "owner", {"entry": key, "question": "Still waiting?"})
            clock[0] = 1700000800.0
            with self.assertRaises(Problem) as error:
                asks.decide(self.store, self.cfg, "owner", {"entry": key, "question": "Still waiting?"})
            self.assertEqual(error.exception.status, 409)
            with self.store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM ask_notes WHERE entry=?", (key,)).fetchone()[0], 3)


@unittest.skipUnless(shutil.which("node"), "needs node")
class AsksPageTests(unittest.TestCase):
    def test_questions_first_one_sentence_and_undo_without_history(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now,tick6}=setup();
const card={space:"host",seat:"host",options:["Yes","No"],notes:[],tasks:[],at:now()};
const state={asked:[{...card,id:1,kind:"admin",question:"Install v2.1? Read this first.",why:"Needs a restart."},
  {...card,id:2,question:"Later?",later:true}],
  boards:[{...card,key:"b".repeat(64),question:"\u54ea\u4e2a\u5c01\u9762\uff1fMore.",asked:now()}],unread:[],hold:20,
  decided:[{...card,id:3,question:"Earlier?",state:"delivered",words:"Done",decided:now()-40}]};
globalThis.__API=async()=>structuredClone(state);
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
let posts=0;
await asksPage(body,{projects:{host:"Hub"},name:()=>"Hub",agent:()=>"",native:()=>0,count(){},post(){posts++;}});
const first=()=>body.querySelector(".dc-open .dc-detail"),done=body.querySelector(".dc-done");
const cards=body.querySelectorAll(".dc-open .dc-detail");
if(cards.length!==2||cards.some(c=>c.open||c.firstElementChild.tagName!=="summary"))throw Error("need two closed questions");
if(done.open||body.querySelector(".dc-later").open)throw Error("history open");
if(cards[1].firstElementChild.textContent.includes("More"))throw Error("second sentence");
if(body.querySelector(".dc-open .ta-note").closest("details")!==cards[1])throw Error("board note outside card");
const title=first().firstElementChild.textContent.trim();
if(!title.includes("Install v2.1?")||title.includes("Read")||title.includes("restart"))throw Error(title);
first().open=true;
state.asked[0].why="Changed.";
state.decided.unshift({...card,id:4,question:"Undo?",state:"held",words:"Yes",decided:now()});
await tick6();
if(!first().open||!first().textContent.includes("Read this first.")||!first().textContent.includes("Changed."))throw Error("lost open details");
if(!first().querySelector(".dc-tags").textContent.includes("Administrator"))throw Error("missing kind");
if(!done.open||done.querySelector('[data-undo="4"]').closest("details")!==done)throw Error("no undo");
if(done.querySelector('[data-settled="3"]').closest("details").open)throw Error("old answers shown");
state.asked.shift();state.decided[0].state="delivered";await tick6();
console.log(JSON.stringify([!!body.querySelector(".dc-open .empty"),done.open,first().open,posts]));
''', copy=("asks.js","lang.js"))
        self.assertEqual(out, [False, False, False, 0])

    def test_command_copy_on_named_computer(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now,flush}=setup(),run="printf 'a  <b> & '".padEnd(300,"x"),copies=[];
Object.defineProperty(globalThis,"navigator",{value:{clipboard:{writeText:s=>copies.push(s)}}});
globalThis.__API=async()=>({asked:[{id:1,space:"host",question:"Ready?",options:[],runs:[run],
  machine:"build-box",notes:[],tasks:[],at:now()}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){}});
const box=body.querySelector(".dc-runs");
box.querySelector("button").click();await flush();
console.log(JSON.stringify([copies.length,copies[0]===run,box.textContent.includes("build-box")]));
''')
        self.assertEqual(out, [1, True, True])

    def test_card_destinations(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup();
globalThis.location={origin:"https://example.com",pathname:"/"};
globalThis.__API=async()=>({asked:[{id:1,space:"host",question:"Open #settings/cloud?",
  options:["See https://example.com/help","Later"],why:"See #settings/cloud. Skip #settings/unknown",
  notes:[{owner:true,text:"https://example.com/mine"}],tasks:[],at:now()}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){}});
console.log(JSON.stringify(body.querySelectorAll("a").map(a=>a.getAttribute("href")).sort()));
''')
        self.assertEqual(out, ["#settings/cloud", "https://example.com/help"])

    def test_old_disk_warning(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
setup();
globalThis.__API=async()=>({items:[],unread:{}});
const {reportsPage}=await import("./reports.js");
const issues=[{key:"disk//srv",title:"Disk",action:"Check space"}];
const root=await reportsPage({tab:"reports",projects:{},issues,unread(){}});
console.log(JSON.stringify(!!root.querySelector('[data-go="storage"]')));
process.exit(0);
''', copy=("reports.js",))
        self.assertTrue(out)

    def test_report_link_stays_above_the_late_translation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup({lang:"zh"});
globalThis.__API=async()=>({items:[{id:8,space:"host",title:"News",summary:"Done",at:now(),
  links:[{kind:"web",to:"https://example.invalid",name:"Map"}],tasks:[],pictures:[]}],unread:{}});
const {reportsPage}=await import("./reports.js");
const root=await reportsPage({tab:"reports",projects:{host:"Hub"},issues:[],unread(){}});
const card=root.querySelector(".rp-card");
console.log(JSON.stringify([...card.querySelectorAll("h3,.rp-ways,.rp-gist")].map(n=>n.className||"title")));
''', copy=("reports.js",))
        self.assertEqual(out, ["title", "rp-ways", "rp-gist"])

    def test_decisions_update_on_return_from_sleep(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now,advance,flush,tick6}=setup();
let reads=0;
globalThis.__API=async()=>({asked:[{space:"host",seat:"host",id:++reads,question:"Map "+reads+"?",
  options:["Blue","Red"],notes:[],tasks:[],at:now()}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:()=>"Hub",agent:()=>"",native:()=>0,count(){}});
const visibility=async hidden=>{doc.hidden=hidden;doc.dispatchEvent(new Event("visibilitychange"));await flush();};
await visibility(true);advance(500);await visibility(false);
await visibility(true);advance(10800000);await tick6();
const asleep=reads;
await visibility(false);
const fresh=body.querySelector(".dc-open .dc-detail").textContent.includes("Map 2?");
body.remove();await visibility(true);advance(10800000);await visibility(false);
console.log(JSON.stringify({asleep,fresh,reads}));
''')
        self.assertEqual(out, {"asleep": 1, "fresh": True, "reads": 2})

    def test_report_address(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup(), frames=[];
globalThis.requestAnimationFrame=fn=>frames.push(fn);
globalThis.__API=async path=>{
  if(path!=="reports/host/before/9")throw Error(path);
  return {items:[{id:8,space:"host",title:"News",summary:"Done",at:now(),tasks:[],pictures:[]}],unread:{}};
};
const {reportsPage}=await import("./reports.js");
const root=await reportsPage({tab:"reports",only:"host",entry:"8",projects:{host:"Hub"},issues:[],unread(){}});
doc.body.append(root);
root.scrollTop=0;
root.querySelector("[data-report]").getBoundingClientRect=()=>({top:100});
for(const frame of frames)await frame();
console.log(JSON.stringify(root.scrollTop));
process.exit(0);
''', copy=("reports.js",))
        self.assertEqual(out, 88)


    def test_refresh_failure_keeps_undo_until_the_next_poll(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,tick6,flush,now}=setup(),notices=[];
const state={asked:[{id:1,space:"host",question:"Day?",options:["Friday"],notes:[],tasks:[],at:now()}],
             boards:[],unread:[],decided:[],hold:20};
globalThis.__API=async()=>state;
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},
  toast:(msg,undo)=>notices.push(typeof undo==="function"),
  post:async()=>({saved:[1],refused:[]})});
body.querySelector("[data-choice]").click();
let release;
globalThis.__API=()=>new Promise(done=>release=()=>done(state));
await tick6();
globalThis.__API=async()=>{throw Error("Offline");};
body.querySelector(".dc-send").click();await flush();
const warning=()=>!!body.querySelector(".dc-refresh")?.textContent;
const failed=warning();
release();await flush();
const stale=warning();
globalThis.__API=async()=>({...state,asked:[]});
await tick6();
console.log(JSON.stringify([notices,failed,stale,warning()]));
''')
        self.assertEqual(out, [[True], True, True, False])

    def test_poll_from_previous_visit_cannot_drop_a_new_choice(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,tick6,flush,now}=setup();
const empty={asked:[],boards:[],unread:[],decided:[],hold:20};
const {asksPage}=await import("./asks.js"),{read}=await import("./drafts.js");
async function visit(){
  const body=doc.createElement("div");
  doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){}});
  return body;
}
globalThis.__API=async()=>empty;
const first=await visit();
let finish;
globalThis.__API=()=>new Promise(done=>finish=done);
await tick6();
first.remove();
globalThis.__API=async()=>({...empty,asked:[{id:1,space:"host",question:"Day?",options:["Friday"],notes:[],tasks:[],at:now()}]});
const second=await visit();
second.querySelector("[data-choice]").click();
finish(empty);
await flush();await tick6();
console.log(JSON.stringify([read("decide/1")?.choice,second.querySelector(".dc-send").disabled]));
''')
        self.assertEqual(out, [1, False])

    def run_node(self, script, *, copy=("asks.js",), stubs=None):
        if "reports.js" in copy:  # The links and the places of its rows.
            copy = (*copy, "places.js")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            for name in copy:
                shutil.copy(STATIC/name, root/name)
            page_words(root)
            (root/"dom.js").write_text(DOM_JS)
            for name, content in {**STUBS, **(stubs or {})}.items():
                if name not in copy:
                    (root/name).write_text(content)
            (root/"run.mjs").write_text(script)
            done = subprocess.run([shutil.which("node"), "run.mjs"], cwd=root, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
            return json.loads(done.stdout.strip().splitlines()[-1])

    def test_poll_and_redraw_preserve_focus_on_undo_and_card_controls(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, tick6, advance, now} = setup();
globalThis.__INITIAL_DRAFTS=[["decide/1",{words:"Keep this",choice:null}]];
const state = {
  asked: [{id: 1, seat: "host", space: "host", question: "Ship it?", options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 2 * 86400, later: false, notes: []}],
  boards: [], unread: [], hold: 20,
  decided: [{id: 2, seat: "host", space: "host", question: "Old one?", choice: "Yes", words: "Use port 8080", said: "zh words", board: null, decided: now() - 1, delivered: null, state: "held"}],
};
globalThis.__API = async () => structuredClone(state);
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
let failUndo = false;
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "",
  post: async () => { if (failUndo) throw new Error("temporary"); return {undone: 2}; },
  toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

const {read}=await import("./drafts.js");
if(read("decide/1").about?.question!=="Ship it?")throw Error("old draft lost its question");
// Even a matching control outside the refreshed list keeps its focus.
const outside=doc.createElement("button");
outside.dataset.undo="2";doc.body.append(outside);outside.focus();
state.decided[0].words="Revised";
await tick6();
if(doc.activeElement!==outside)throw Error("poll took focus");

// 1. Unchanged 6s poll keeps the exact same focused Undo button node.
const undoBtn = body.querySelector('[data-undo="2"]');
const done=body.querySelector(".dc-done");
if(!done.open||!done.querySelector("summary").textContent.includes("1"))throw Error("held answer hidden");
undoBtn.focus();
await tick6();
const sameUndoNode = doc.activeElement === undoBtn;

// 2. When decided list changes, focus moves to the recreated Undo button with preventScroll:true.
state.decided.push({id: 3, seat: "host", space: "host", question: "Earlier?", choice: "No", words: "", said: "", board: null, decided: now() - 50, delivered: now() - 30, state: "delivered"});
doc.focusLog.length = 0;
await tick6();
const afterDecidedChange = doc.activeElement?.dataset?.undo === "2" && doc.activeElement !== undoBtn && doc.focusLog.at(-1)?.opts?.preventScroll === true;

// 3. When open cards redraw because waited(i) ticks, focus on option and Send buttons is preserved.
body.querySelector('[data-key="1"] [data-choice="1"]').focus();
advance(86400000);
doc.focusLog.length = 0;
await tick6();
const keptChoice = doc.activeElement?.dataset?.choice === "1" && doc.focusLog.at(-1)?.opts?.preventScroll === true;

body.querySelector('[data-key="1"] [data-choice="1"]').click();
body.querySelector('[data-key="1"] .dc-send').focus();
advance(86400000);
doc.focusLog.length = 0;
await tick6();
const keptSend = doc.activeElement?.matches?.(".dc-send") && doc.focusLog.at(-1)?.opts?.preventScroll === true;

// 4. Failed undo re-enables the button even when done HTML is unchanged.
failUndo = true;
const btn = body.querySelector('[data-undo="2"]');
btn.click();
if(!btn.disabled)throw Error("can undo twice");
await flush();
const reenabled = btn.disabled === false;

// 5. Focused translation fold <summary> inside a settled item keeps focus when done redraws.
const foldSummary = body.querySelector('[data-settled="2"] summary');
foldSummary.focus();
state.decided.push({id: 4, seat: "host", space: "host", question: "Another?", choice: "Yes", words: "", said: "", board: null, decided: now() - 90, delivered: now() - 60, state: "delivered"});
doc.focusLog.length = 0;
await tick6();
const keptSettledSummary = doc.activeElement?.tagName === "summary" && doc.activeElement !== foldSummary &&
  doc.activeElement.closest("[data-settled]")?.dataset?.settled === "2" && doc.focusLog.at(-1)?.opts?.preventScroll === true;

console.log(JSON.stringify({sameUndoNode, afterDecidedChange, keptChoice, keptSend, reenabled, keptSettledSummary}));
process.exit(0);
''')
        self.assertEqual(out, {"sameUndoNode": True, "afterDecidedChange": True, "keptChoice": True, "keptSend": True, "reenabled": True, "keptSettledSummary": True})

    def test_undo_choice_only_or_english_keeps_zh_en_translation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup({lang: "zh-CN", shown: "zh", prompts: "en"});
localStorage.setItem("hub-english-at", String(Date.now()+3600000)); // The clock was set back.
globalThis.__ENGLISH = false;
const voiceCalls = [];
globalThis.fetch = async (url, opts) => {
  const body = JSON.parse(opts.body);
  if (url === "/controller/status") return {ok: true, status: 200, json: async () => ({ticket: "t1"})};
  if (url === "/controller/voice") {
    voiceCalls.push(body);
    return {ok: true, status: 200, json: async () => ({text: "English translation " + voiceCalls.length})};
  }
  return {ok: true, status: 200, json: async () => ({texts: []})};
};
const item = (id, q) => ({id, seat: "host", space: "host", question: q, options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 10, later: false, notes: []});
const state = {
  asked: [item(1, "Choice only?"), item(2, "English note?")],
  boards: [], unread: [], hold: 20,
  decided: [{id: 3, seat: "host", space: "host", question: "Raw Chinese?", choice: "", words: "\u539f\u6587\u53d1\u9001", said: "", board: null, decided: now() - 1, delivered: null, state: "held"}],
};
globalThis.__API = async () => structuredClone(state);
const posted = [];
const post = async (_target, body) => {
  posted.push(structuredClone(body));
  if (body.answers) {
    for (const a of body.answers) {
      const idx = state.asked.findIndex(i => i.id === a.id);
      const q = state.asked.splice(idx, 1)[0];
      state.decided.unshift({id: q.id, seat: q.seat, space: q.space, question: q.question, choice: a.choice ? q.options[a.choice - 1] : "", words: a.words, said: a.said || "", board: null, decided: now(), delivered: null, state: "held"});
    }
    return {saved: body.answers.map(a => a.id), refused: []};
  }
  if (body.undo) {
    const idx = state.decided.findIndex(i => i.id === body.undo);
    const old = state.decided.splice(idx, 1)[0];
    state.asked.unshift(item(old.id, old.question));
    return {undone: body.undo};
  }
  return {};
};
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "", post, toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

// Case A: choice-only answer -> Undo -> type Chinese -> Send translates to English.
body.querySelector('[data-key="1"] [data-choice="1"]').click();
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
body.querySelector('[data-undo="1"]').click();
await flush();
const ta1 = body.querySelector('[data-key="1"] textarea');
ta1.value = "\u8bf7\u5148\u6d4b\u8bd5";
ta1.dispatchEvent(new Event("input"));
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
const sentA = posted.at(-1).answers[0];

// Case B: English-only note -> Undo -> edit to add Chinese -> Send translates to English.
const ta2 = body.querySelector('[data-key="2"] textarea');
ta2.value = "Use port 8080";
ta2.dispatchEvent(new Event("input"));
body.querySelector('[data-key="2"] .dc-send').click();
await flush();
body.querySelector('[data-undo="2"]').click();
await flush();
const ta2b = body.querySelector('[data-key="2"] textarea');
ta2b.value = "Use port 8080 \u5e76\u52a0\u65e5\u5fd7";
ta2b.dispatchEvent(new Event("input"));
body.querySelector('[data-key="2"] .dc-send').click();
await flush();
const sentB = posted.at(-1).answers[0];

// Case C: untranslated Chinese answer -> Undo -> Send keeps raw Chinese without translating.
const voicesBeforeC = voiceCalls.length;
body.querySelector('[data-undo="3"]').click();
await flush();
body.querySelector('[data-key="3"] .dc-send').click();
await flush();
const sentC = posted.at(-1).answers[0];

console.log(JSON.stringify({sentA, sentB, sentC, voicesForAandB: voicesBeforeC, voicesAfterC: voiceCalls.length}));
process.exit(0);
''', copy=("asks.js", "prompts.js", "shown.js"))
        self.assertEqual(out["sentA"]["words"], "English translation 1")
        self.assertEqual(out["sentA"]["said"], "\u8bf7\u5148\u6d4b\u8bd5")
        self.assertEqual(out["sentB"]["words"], "English translation 2")
        self.assertEqual(out["sentB"]["said"], "Use port 8080 \u5e76\u52a0\u65e5\u5fd7")
        self.assertEqual(out["sentC"]["words"], "\u539f\u6587\u53d1\u9001")
        self.assertEqual(out["voicesForAandB"], 2)
        self.assertEqual(out["voicesAfterC"], 2)

    def test_same_english_keeps_a_different_spoken_answer(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup({prompts:"en"});
const words="Wait until Friday.";
globalThis.__INITIAL_DRAFTS=["Please wait till Friday.","Wait till Friday."].map((said,i)=>[
  "decide/"+(i+1),{words,about:{space:"host",seat:"host"},tongue:{pairs:[[said,words]]}}
]);
const decided=[1,2].map(id=>({id,words,said:"Wait till Friday.",choice:"",space:"host",seat:"host",
  question:"When?",state:"held",decided:Date.now()/1000}));
globalThis.__API=async()=>({asked:[],boards:[],unread:[],decided,hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");
doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",count(){},native:()=>0,toast(){}});
console.log(JSON.stringify([...body.querySelectorAll("[data-gone]")].map(n=>n.dataset.gone)));
''', copy=("asks.js", "prompts.js"), stubs={
            "shown.js": STUBS["shown.js"]+"export const chineseView=false, asIs=()=>false;\n"})
        self.assertEqual(out, ["1"])

    def test_stranded_decisions_stay_in_the_selected_project(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup();
globalThis.__INITIAL_DRAFTS=["host","map"].map((space,i)=>[
  "decide/"+(i+1),{words:"Draft "+space,about:{space,seat:space}}
]);
const asked=["host","map"].map((space,i)=>({id:i+3,space,question:"Day?",options:[],notes:[],tasks:[],at:10}));
globalThis.__API=async()=>({asked,boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");
doc.body.append(body);
await asksPage(body,{space:"map",projects:{host:"Hub",map:"Map"},name:s=>s,
  agent:()=>"",count(){},native:()=>0,toast(){}});
const ids=field=>[...body.querySelectorAll("[data-"+field+"]")].map(n=>n.dataset[field]);
console.log(JSON.stringify([ids("gone"),ids("key")]));
''')
        self.assertEqual(out, [["2"], ["4"]])

    def test_full_chat_keeps_stranded_answer_until_it_fits(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup();
globalThis.__INITIAL_DRAFTS=[["decide/1",{words:"Later",about:{space:"host",seat:"host"}}]];
globalThis.__API=async()=>({asked:[],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js");
const body=doc.createElement("div");
doc.body.append(body);
let room=false;
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",count(){},
  native:()=>0,toast(){},say:()=>room});
const move=()=>{body.querySelector("[data-tell]").click();return read("decide/1")?.words;};
const before=move();
room=true;
console.log(JSON.stringify([before,move()]));
''')
        self.assertEqual(out, ["Later", None])

    def test_closed_seat_stranded_draft_omits_tell_and_quote_guards(self):
        src = (STATIC/"ultra.js").read_text()
        start = src.index("function quote(")
        depth, end = 0, start
        for i in range(src.index("{", start), len(src)):
            depth += (src[i] == "{") - (src[i] == "}")
            if depth == 0:
                end = i+1
                break
        quote_src = src[start:end]
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc} = setup();
globalThis.__INITIAL_DRAFTS = [
  ["decide/10", {choice: null, words: "Draft for closed project", about: {space: "closed-proj", seat: "closed-proj", question: "Old project?"}, tongue: {pairs: []}}],
  ["decide/11", {choice: null, words: "Draft for closed agent", about: {space: "host", seat: "closed-agent", question: "Old agent?"}, tongue: {pairs: []}}],
  ["decide/12", {choice: null, words: "Draft for open controller", about: {space: "host", seat: "host", question: "Open host?"}, tongue: {pairs: []}}],
  ["decide/13", {choice: null, words: "Draft for open agent", about: {space: "host", seat: "open-agent", question: "Open agent?"}, tongue: {pairs: []}}],
];
globalThis.__API = async () => ({asked: [], boards: [], unread: [], decided: [], hold: 20});
const told = [];
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: s => s === "open-agent" ? " / Helper" : "", link: () => "",
  post: async () => ({}), toast() {}, count() {}, native: () => 0, openNative() {}, say: (s, w) => { told.push([s, w]); return true; }});

const buttons = {
  closedProj: !!body.querySelector('[data-gone="10"] [data-tell]'),
  closedAgent: !!body.querySelector('[data-gone="11"] [data-tell]'),
  openHost: !!body.querySelector('[data-gone="12"] [data-tell]'),
  openAgent: !!body.querySelector('[data-gone="13"] [data-tell]'),
};
// Even if a [data-tell] button were clicked on a closed seat, the handler refuses to call say().
const fakeBtn = doc.createElement("button");
fakeBtn.setAttribute("data-tell", "");
body.querySelector('[data-gone="11"]').append(fakeBtn);
fakeBtn.click();

// Also test ultra.js quote() guard directly when panelOf(s) is missing.
const text = {value: "", readOnly: false, maxLength: 16000, dispatchEvent: () => true};
const panels = {host: {querySelector: () => text}};
const panelOf = s => panels[s];
const prepared = [];
const prepare = s => { prepared.push(s); if (!panels[s]) throw new TypeError("Text node has no querySelector"); return panels[s]; };
const floating = {talk() {}};
''' + quote_src + r'''
const quoteClosed = quote("closed-proj", "About X: note");
const quoteOpen = quote("host", "About X: note");
const kept=text.value;
text.maxLength=kept.length+1;
if(quote("host","X"))throw Error("separator over limit");
text.value=kept+"\n";text.maxLength++;
if(!quote("host","X")||text.value!==kept+"\nX")throw Error("line fits");
text.value="";text.maxLength=kept.length;
if(!quote("host",kept))throw Error("empty draft");
console.log(JSON.stringify({buttons, toldCount: told.length, quoteClosed, quoteOpen, prepared, textValue: text.value}));
process.exit(0);
''')
        self.assertEqual(out["buttons"], {"closedProj": False, "closedAgent": False, "openHost": True, "openAgent": True})
        self.assertEqual(out["toldCount"], 0)
        self.assertFalse(out["quoteClosed"])
        self.assertTrue(out["quoteOpen"])
        self.assertEqual(out["prepared"], ["host"] * 4)
        self.assertEqual(out["textValue"], "About X: note")

    def test_safari_undo_and_discard_redraw_while_textarea_has_focus(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup();
const item = (id, q) => ({id, seat: "host", space: "host", question: q, options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 10, later: false, notes: []});
const state = {
  asked: [item(1, "Keep open"), item(2, "Will send and undo")],
  boards: [], unread: [], hold: 20,
  decided: [{id: 3, seat: "host", space: "host", question: "Already held", choice: "Yes", words: "", said: "", board: null, decided: now() - 1, delivered: null, state: "held"}],
};
globalThis.__INITIAL_DRAFTS = [
  ["decide/99", {choice: null, words: "Stranded note", about: {space: "host", seat: "host", question: "Gone question"}, tongue: {pairs: []}}],
];
globalThis.__API = async () => structuredClone(state);
let lastToastUndo = null;
const post = async (_target, body) => {
  if (body.answers) {
    for (const a of body.answers) {
      const idx = state.asked.findIndex(i => i.id === a.id);
      const q = state.asked.splice(idx, 1)[0];
      state.decided.unshift({id: q.id, seat: q.seat, space: q.space, question: q.question, choice: a.choice ? q.options[a.choice - 1] : "", words: a.words, said: "", board: null, decided: now(), delivered: null, state: "held"});
    }
    return {saved: body.answers.map(a => a.id), refused: []};
  }
  if (body.undo) {
    const idx = state.decided.findIndex(i => i.id === body.undo);
    const old = state.decided.splice(idx, 1)[0];
    state.asked.unshift(item(old.id, old.question));
    return {undone: body.undo};
  }
  return {};
};
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"), outside = doc.createElement("textarea");
doc.body.append(body, outside);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "", post,
  toast: (_msg, undo) => { lastToastUndo = undo || null; }, count() {}, native: () => 0, openNative() {}, say: () => true});

// 1. Clicking Undo in Decided while card 1's textarea stays focused (Safari) brings card 3 back immediately.
body.querySelector('[data-key="1"] textarea').focus();
body.querySelector('[data-undo="3"]').click();
await flush();
const doneUndoShown = !!body.querySelector('[data-key="3"]');

// 2. Clicking Undo in toast (takeBack) while card 1's textarea is focused brings card 2 back immediately.
body.querySelector('[data-key="2"] [data-choice="1"]').click();
body.querySelector('[data-key="2"] .dc-send').click();
await flush();
body.querySelector('[data-key="1"] textarea').focus();
await lastToastUndo();
await flush();
const toastUndoShown = !!body.querySelector('[data-key="2"]');

// 3. Clicking Discard on stranded card while card 1's textarea is focused removes it immediately, and toast Undo brings it back.
body.querySelector('[data-key="1"] textarea').focus();
body.querySelector('[data-gone="99"] [data-drop]').click();
const discardedGone = !body.querySelector('[data-gone="99"]');
body.querySelector('[data-key="1"] textarea').focus();
lastToastUndo();
const discardUndoneBack = !!body.querySelector('[data-gone="99"]');

// 4. An unrelated textarea outside Decisions (e.g. mini chat) is not blurred.
outside.focus();
body.querySelector('[data-gone="99"] [data-drop]').click();
const keptOutsideFocus = doc.activeElement === outside;

console.log(JSON.stringify({doneUndoShown, toastUndoShown, discardedGone, discardUndoneBack, keptOutsideFocus}));
process.exit(0);
''')
        self.assertEqual(out, {"doneUndoShown": True, "toastUndoShown": True, "discardedGone": True, "discardUndoneBack": True, "keptOutsideFocus": True})

    def test_old_poll_cannot_discard_a_new_choice(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, tick6, flush, now}=setup();
const empty={asked:[],boards:[],unread:[],decided:[],hold:20}, counts=[];
let finish, calls=0;
globalThis.__API=async()=>++calls===1?empty:calls===2?new Promise(done=>finish=done):
  {...empty,asked:[{id:1,space:"host",question:"Which day?",options:["Friday"],notes:[],tasks:[],at:now()}]};
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count:n=>counts.push(n.host)});
await tick6();
await tick6();
body.querySelector("[data-choice]").click();
finish(empty);
await flush();
await tick6();
console.log(JSON.stringify({counts,choice:body.querySelector("[data-choice]").getAttribute("aria-pressed")}));
''')
        self.assertEqual(out, {"counts": [0, 1, 1], "choice": "true"})

    def test_slow_reply_and_partial_undo_do_not_claim_a_result(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, advance, now}=setup();
let elapsed=0;
Object.defineProperty(globalThis,"performance",{value:{now:()=>elapsed}});
globalThis.NodeFilter={SHOW_TEXT:4};
doc.createTreeWalker=()=>({nextNode:()=>null});
doc.documentElement.classList={remove(){}};
const {asksPage}=await import("./asks.js");
const notices=[],sent=[];
for(const [delay,jump] of [[19000,0],[20000,0],[21000,0],[19000,180000],[21000,-180000]]){
  const asked=[1,2].map(id=>({id,space:"host",question:"Day "+id+"?",options:["Friday"],notes:[],tasks:[],at:now()}));
  const state={asked,boards:[],unread:[],decided:[],hold:20};
  globalThis.__API=async()=>structuredClone(state);
  const body=doc.createElement("div");doc.body.append(body);
  let back;
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},
    toast:(text,fn)=>{notices.push([text,!!fn]);back=fn;},
    post:async (_,{answers,undo})=>{
      if(answers){const ids=answers.map(a=>a.id);sent.push(ids);elapsed+=delay;advance(delay+jump);state.asked=[];return {saved:ids,refused:[]};}
      if(undo===2)throw new Error("Connection lost");
      state.asked.push(asked[0]);return {undone:undo};
    }});
  for(const option of body.querySelectorAll("[data-choice]"))if(option.getAttribute("aria-pressed")!=="true")option.click();
  body.querySelector(".dc-bar button").click();
  await flush();
  if(back)await back();
  body.remove();
}
console.log(JSON.stringify({sent,notices}));
''', copy=("asks.js", "lang.js"))
        self.assertEqual(out["sent"], [[1, 2]] * 5)
        self.assertEqual(out["notices"], [["2 sent. You can undo them for 1 second.", True],
                               ["Undo confirmed for some answers only. Check the rest in “Decisions”.", False],
                               ["Sent · 2", False], ["Sent · 2", False],
                               ["2 sent. You can undo them for 1 second.", True],
                               ["Undo confirmed for some answers only. Check the rest in “Decisions”.", False],
                               ["Sent · 2", False]])

    def test_link_to_one_older_answer_opens_its_group(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup(),body=doc.createElement("div");
doc.body.append(body);
globalThis.__API=async (path,method,body,headers)=>{
  if(path!=="asks"||headers["X-Entry"]!=="31")throw Error(path);
  return {asked:[],boards:[],unread:[],decided:[{id:31,state:"delivered",space:"host",question:"Day?",words:"Friday",choice:"",decided:now()}],hold:20};
};
const {asksPage}=await import("./asks.js");
await asksPage(body,{space:"host",entry:"31",projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){throw Error();}});
console.log(JSON.stringify([body.querySelector(".dc-done").open,body.querySelector(".dc-wanted").dataset.settled]));
''', copy=("asks.js", "lang.js"))
        self.assertEqual(out, [True, "31"])

    def test_recent_answers_show_delivery_and_only_offer_available_actions(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now,advance,tick6}=setup();
const decided=["held","chat","queued","sent","stopped","delivered"].map((state,i)=>({
  id:i+1,state,space:"host",question:"When?",words:"Later",choice:"",decided:now()}));
globalThis.__API=async()=>({asked:[],boards:[],unread:[],decided,hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
let permits=2,opened=0;
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>permits,
  openNative:()=>opened++,count(){},toast(){}});
const native=body.querySelector(".dc-native");
if(native.hidden||!native.textContent.includes("2"))throw Error("missing requests");
native.click();permits=0;
const states=()=>body.querySelectorAll("[data-settled] small").map(x=>x.textContent.split(" · ").at(-1));
const first=states();
advance(27000);await tick6();
console.log(JSON.stringify([first,states()[0],body.querySelectorAll("[data-undo]").map(b=>b.textContent),
  body.querySelector(".dc-done summary").textContent,native.hidden,opened]));
''', copy=("asks.js","lang.js"))
        self.assertEqual(out, [["Sending now", "Your chat reply, recorded by the controller",
                                "In the chat, waiting to be picked up", "Waiting for a receipt. Do not resend.",
                                "Stopped by you.", "Delivered"],
                               "Chat offline. Message queued. Wait for automatic delivery.", ["Undo", "That is not what I said"],
                               "Decided · 6, 1 can still be undone", True, 1])

    def test_mixed_batch_undo(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const asked=[1,2].map(id=>({id,revision:id+3,space:"host",question:"Day?",options:["Friday"],notes:[],tasks:[],at:now()}));
globalThis.__API=async()=>({asked,boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div"),calls=[];
doc.body.append(body);
let back;
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},
  toast(text,fn){if(fn&&text.includes("Unsent items: 1.")&&!text.includes("Changed"))back=fn;},
  post:async(_,b)=>{if(b.answers)return {saved:[2],refused:[{id:1,reason:"Changed"}]};
    calls.push(b);return {undone:b.undo};}});
for(const option of body.querySelectorAll("[data-choice]"))option.click();
body.querySelector(".dc-bar button").click();
await flush();
await back?.();
console.log(JSON.stringify(calls));
''', copy=("asks.js","lang.js"))
        self.assertEqual(out, [{"undo": 2, "revision": 5}])

    def test_partial_decision_keeps_only_refused_choice(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const asked=[1,2].map(id=>({id,space:"host",question:"Day?",options:["Friday"],notes:[],tasks:[],at:now()}));
globalThis.__API=async()=>({asked,boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"), {all}=await import("./drafts.js");
const body=doc.createElement("div");
doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
  post:async()=>({saved:[1],refused:[{id:2,reason:"Changed"}]})});
for(const option of body.querySelectorAll("[data-choice]"))option.click();
body.querySelector(".dc-bar button").click();
await flush();
console.log(JSON.stringify(all("decide/").map(([key,d])=>[key,d.choice])));
''')
        self.assertEqual(out, [["decide/2", 1]])

    def test_poll_from_previous_visit_cannot_erase_undo(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now,tick6}=setup();
const item={id:1,space:"host",seat:"host",question:"When?",options:["Monday"],notes:[],tasks:[],at:now()};
const state={asked:[],boards:[],unread:[],hold:20,decided:[
  {...item,words:"Morning",choice:"Monday",said:"",state:"held",decided:now()}]};
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js");
async function visit(){
  globalThis.__API=async()=>structuredClone(state);
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
    post:async()=>{state.asked=[item];state.decided=[];return {undone:1};}});
  return body;
}
const first=await visit(),old=structuredClone(state);
let release;
globalThis.__API=()=>new Promise(done=>release=()=>done(old));
await tick6();first.remove();
const second=await visit();
second.querySelector("[data-undo]").click();
await flush();release();await flush();await tick6();
console.log(JSON.stringify([read("decide/1")?.words,read("decide/1")?.choice,second.querySelector(".dc-send").disabled]));
''')
        self.assertEqual(out, ["Morning", 1, False])

    def test_ask_back_drops_the_choice_even_when_refresh_fails(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const ask={id:1,space:"host",question:"When?",options:["Today"],notes:[],tasks:[],at:now()};
globalThis.__API=async()=>({asked:[ask],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"),{read}=await import("./drafts.js");
const body=doc.createElement("div");doc.body.append(body);
const sent=[];
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
  post:async (_,data)=>{sent.push(data);globalThis.__API=async()=>{throw Error("offline");};}});
const edit=v=>{const t=body.querySelector("textarea");t.value=v;t.dispatchEvent(new Event("input"));};
body.querySelector("[data-choice]").click();edit("What time?");
body.querySelector(".dc-back").click();await flush();
const before=body.querySelector("textarea").value;
edit("Tomorrow");
console.log(JSON.stringify([sent,before,read("decide/1").choice]));
''')
        self.assertEqual(out, [[{"entry": 1, "question": "What time?"}], "", None])

    def test_return_before_question_receipt_drops_only_the_sent_choice(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const ask={id:1,space:"host",question:"When?",options:["Today"],notes:[],tasks:[],at:now()};
globalThis.__API=async()=>({asked:[ask],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"),{read}=await import("./drafts.js");
let release;
async function visit(){
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
    post:()=>new Promise(done=>release=done)});
  return body;
}
function edit(body,v){
  const t=body.querySelector("textarea");t.value=v;t.dispatchEvent(new Event("input"));
}
const first=await visit();
first.querySelector("[data-choice]").click();edit(first,"What time?");
first.querySelector(".dc-back").click();await flush();first.remove();
const next=await visit();
release();await flush();
const before=next.querySelector("textarea").value;
edit(next,"Tomorrow");
console.log(JSON.stringify([before,read("decide/1").choice]));
''')
        self.assertEqual(out, ["", None])

    def test_return_to_open_card_before_undo_reply(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now,tick6}=setup();
const item={id:1,space:"host",seat:"host",question:"When?",options:[],notes:[],tasks:[],at:now()};
const state={asked:[],boards:[],unread:[],hold:20,decided:[
  {...item,words:"Morning",choice:"",said:"",state:"held",decided:now()}]};
globalThis.__API=async()=>structuredClone(state);
const {asksPage}=await import("./asks.js");
let finish;
async function visit(){
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
    post:()=>new Promise(done=>{state.asked=[item];state.decided=[];finish=done;})});
  return body;
}
const first=await visit();
first.querySelector("[data-undo]").click();first.remove();
const second=await visit();
const field=second.querySelector("textarea");
field.focus();
finish({undone:1});await flush();await tick6();
if(!field.value&&(!second.querySelector(".dc-send").disabled||!second.querySelector(".dc-bar").hidden))
  throw Error("blank field offers an unseen answer");
field.blur();await tick6();
console.log(JSON.stringify(second.querySelector("textarea").value));
''')
        self.assertEqual(out, "Morning")

    def test_undo_reply_lost_after_server_reopens_question(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const {asksPage}=await import("./asks.js"),{read}=await import("./drafts.js");
const results=[];
for(const id of [1,2]){
  const item={id,space:"host",seat:"host",question:"When?",options:["Monday","Tuesday"],notes:[],tasks:[],at:now()};
  const held={...item,words:"Next week",choice:"Tuesday",said:"",state:"held",decided:now()};
  const state={asked:[item],boards:[],unread:[],hold:20,decided:[]};
  globalThis.__API=async()=>structuredClone(state);
  const body=doc.createElement("div");doc.body.append(body);
  let back,copy;
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast:(_,fn)=>{back=fn;},
    post:async(_,{answers})=>{
      if(answers){state.asked=[];state.decided=[held];return {saved:[id],refused:[]};}
      state.asked=[item];state.decided=[];
      copy=read("decide/"+id)?.words;
      throw Object.assign(new Error("Offline"),{away:true});
    }});
  body.querySelector('[data-choice="2"]').click();
  const field=body.querySelector("textarea");
  field.value=held.words;field.dispatchEvent(new Event("input",{bubbles:true}));
  body.querySelector(".dc-send").click();await flush();
  if(id===1)await back();else body.querySelector("[data-undo]").click();
  await flush();
  results.push([copy,body.querySelector("textarea").value,read("decide/"+id)?.choice]);
  body.remove();
}
console.log(JSON.stringify(results));
''')
        self.assertEqual(out, [["Next week", "Next week", 2]] * 2)

    def test_rejected_undo_does_not_select_an_old_answer(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
const item={id:1,space:"host",seat:"host",question:"When?",options:["Monday","Tuesday"],notes:[],tasks:[],at:now()};
const state={asked:[],boards:[],unread:[],hold:20,decided:[
  {...item,words:"Morning",choice:"Monday",said:"",state:"held",decided:now(),revision:0}]};
globalThis.__API=async()=>structuredClone(state);
const {asksPage}=await import("./asks.js"),{read}=await import("./drafts.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
  post:async()=>{state.asked=[{...item,revision:1}];state.decided=[];
    throw Object.assign(new Error("Changed"),{status:409});}});
body.querySelector("[data-undo]").click();await flush();
console.log(JSON.stringify([read("decide/1"),body.querySelector(".dc-send").disabled]));
''')
        self.assertEqual(out, [None, True])

    def test_undo_keeps_words_when_refresh_fails(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now,tick6}=setup();
const item={id:1,space:"host",seat:"host",question:"When?",options:["Monday","Tuesday"],notes:[],tasks:[],at:now()};
const state={asked:[],boards:[],unread:[],hold:20,decided:[
  {...item,words:"Next week",choice:"Tuesday",said:"",state:"held",decided:now()}]};
let offline=false,release;
globalThis.__API=async()=>{
  if(offline)throw new Error("Offline");
  return structuredClone(state);
};
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast(){},
  post:async()=>{state.asked=[item];state.decided=[];offline=true;return {undone:1};}});
const api=globalThis.__API,old=structuredClone(state);
globalThis.__API=()=>new Promise(done=>release=()=>done(old));
await tick6();
globalThis.__API=api;
body.querySelector("[data-undo]").click();
await flush();
release();await flush();await tick6();
const saved=read("decide/1")?.words;
offline=false;
await tick6();
console.log(JSON.stringify([saved,body.querySelector("textarea").value,read("decide/1")?.choice]));
''')
        self.assertEqual(out, ["Next week", "Next week", 2])

    def test_batch_undo_covers_answers_outside_recent_list(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now}=setup(), undone=[], sent=[];
const questions=Array.from({length:31},(_,i)=>({id:i+1,revision:i,space:"host",question:"Day "+i+"?",options:["Friday"],notes:[],tasks:[],at:now()}));
const state={asked:questions,boards:[],unread:[],decided:[],hold:20};
globalThis.__API=async()=>structuredClone(state);
let undo;
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){},toast:(_,fn)=>{undo=fn;},
  post:async (_,{answers,undo,revision})=>{
    if(answers){
      sent.push(...answers.map(a=>a.revision));
      state.asked=[];
      state.decided=questions.slice(1).map(q=>({...q,words:"",choice:"Friday",state:"held",decided:now()}));
      return {saved:answers.map(a=>a.id),refused:[]};
    }
    undone.push([undo,revision]);state.asked.push(questions[undo-1]);state.decided=state.decided.filter(q=>q.id!==undo);
    return {undone:undo};
  }});
for(const option of body.querySelectorAll("[data-choice]"))option.click();
body.querySelector(".dc-bar button").click();
await flush();await undo();
console.log(JSON.stringify({sent,undone,selected:body.querySelectorAll('[data-choice][aria-pressed="true"]').length}));
''')
        self.assertEqual(out, {"sent": list(range(31)), "undone": [[i+1, i] for i in range(31)], "selected": 31})

    def test_return_to_question_and_edit_before_post_finishes(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
globalThis.__API=async()=>({asked:[{id:1,revision:0,space:"host",question:"When?",options:[],notes:[],tasks:[],at:now()}],
  boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js");
let finish;
async function visit(words){
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,toast(){},count(){},
    post:()=>new Promise(resolve=>finish=resolve)});
  const field=body.querySelector("textarea");
  field.focus();field.value=words;field.dispatchEvent(new Event("input"));
  return body;
}
const kept=[];
for(const button of [".dc-send",".dc-back"]){
  const first=await visit("Friday");
  first.querySelector(button).click();await flush();first.remove();
  const second=await visit("Saturday");
  finish({saved:[1],refused:[]});await flush();
  kept.push([read("decide/1")?.words,doc.activeElement===second.querySelector("textarea")]);
  second.remove();
}
console.log(JSON.stringify(kept));
''')
        self.assertEqual(out, [["Saturday", True], ["Saturday", True]])

    def test_return_with_same_english_and_new_spoken_words(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
globalThis.__API=async()=>({asked:[{id:1,revision:0,space:"host",question:"When?",options:[],notes:[],tasks:[],at:now()}],
  boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js");
let finish;
async function visit(words){
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,toast(){},count(){},
    post:()=>new Promise(resolve=>finish=resolve)});
  const field=body.querySelector("textarea");
  field.focus();
  field.value="";
  field.dispatchEvent(new Event("input"));
  (await import("./prompts.js")).tongueOf(field).turned(words,"Later");
  field.value="Later";
  field.dispatchEvent(new Event("input"));
  return body;
}
const kept=[];
for(const button of [".dc-send",".dc-back"]){
  const first=await visit("Wait a bit");
  first.querySelector(button).click();await flush();first.remove();
  const second=await visit("Please wait");
  finish({saved:[1],refused:[]});await flush();
  kept.push([read("decide/1")?.tongue.pairs[0][0],doc.activeElement===second.querySelector("textarea")]);
  second.remove();
}
console.log(JSON.stringify(kept));
''', copy=("asks.js", "prompts.js"), stubs={
            "shown.js": STUBS["shown.js"]+"export const chineseView=false, asIs=()=>false;\n"})
        self.assertEqual(out, [["Please wait", True], ["Please wait", True]])

    def test_return_during_translation_does_not_send_a_new_choice(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
globalThis.__API=async()=>({asked:[{id:1,revision:0,space:"host",question:"When?",options:["Friday","Saturday"],notes:[],tasks:[],at:now()}],
  boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js"), {read}=await import("./drafts.js"), {tongueOf}=await import("./prompts.js");
let finish, sent;
async function visit(choice){
  const body=doc.createElement("div");doc.body.append(body);
  await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,toast(){},count(){},
    post:async (_,{answers})=>{sent=answers[0];return {saved:[1],refused:[]};}});
  body.querySelector('[data-choice="'+choice+'"]').click();
  return body;
}
const first=await visit(1), field=first.querySelector("textarea");
field.value="Morning";field.dispatchEvent(new Event("input"));
tongueOf(field).ready=()=>new Promise(resolve=>finish=resolve);
first.querySelector(".dc-send").click();first.remove();
await visit(2);
field.value="In the morning";field.dispatchEvent(new Event("input"));
finish();await flush();
const draft=read("decide/1");
console.log(JSON.stringify([sent.choice,sent.words,draft?.choice,draft?.words]));
''')
        self.assertEqual(out, [1, "In the morning", 2, "Morning"])

    def test_unseen_resolve_and_reopen_does_not_submit_a_stale_draft_in_a_batch(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, tick6, now}=setup();
const q={id:1,revision:0,space:"host",question:"Which day?",options:[],notes:[],tasks:[],at:now()};
globalThis.__API=async()=>({asked:[{...q}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,toast(){},count(){}});
const field=body.querySelector("textarea");
field.value="Friday";field.dispatchEvent(new Event("input"));
q.revision+=2;
await tick6();
const restored=body.querySelector("textarea"),bar=body.querySelector(".dc-bar");
const result=[restored.value,bar.hidden,body.querySelector(".dc-send").disabled];
restored.value="Saturday";restored.dispatchEvent(new Event("input"));
console.log(JSON.stringify([...result,bar.hidden]));
''')
        self.assertEqual(out, ["Friday", True, False, False])

    def test_focused_answer_keeps_the_revision_on_screen(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, tick6, now}=setup(), sent=[];
const q={id:1,revision:0,space:"host",question:"Which day?",options:[],notes:[],tasks:[],at:now()};
globalThis.__API=async()=>({asked:[{...q}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,toast(){},count(){},
  post:async (_,{answers})=>{
    sent.push(answers[0].revision);
    return {saved:[],refused:[{id:1,reason:"Changed"}]};
  }});
const field=body.querySelector("textarea");
field.focus();field.value="Friday";field.dispatchEvent(new Event("input"));
q.revision++;
await tick6();
body.querySelector(".dc-send").click();
await flush();
body.querySelector(".dc-bar button").click();
await flush();
console.log(JSON.stringify([sent,body.querySelector("textarea").value]));
''')
        self.assertEqual(out, [[0, 1], "Friday"])

    def test_send_all_warns_before_the_server_batch_limit(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup();
const asked=Array.from({length:41},(_,i)=>({id:i+1,space:"host",seat:"a"+i,question:"Question "+i,
  options:["Yes","No"],notes:[],tasks:[],at:now()}));
globalThis.__INITIAL_DRAFTS=asked.map(i=>["decide/"+i.id,{words:"Draft"}]);
globalThis.__API=async()=>({asked,boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
const body=doc.createElement("div");doc.body.append(body);
await asksPage(body,{projects:{host:"Hub"},name:s=>s,agent:s=>s,native:()=>0,toast(){},count(){}});
const bar=body.querySelector(".dc-bar"),button=bar.lastElementChild;
const result=[button.disabled,bar.textContent.includes("40"),body.querySelector(".dc-send").disabled];
const field=body.querySelector("textarea");
field.value="";field.dispatchEvent(new Event("input"));
console.log(JSON.stringify([...result,button.disabled]));
''')
        self.assertEqual(out, [True, True, False, False])

    def test_send_all_skips_an_answer_reopened_elsewhere_until_its_card_returns(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, tick6, now} = setup();
const ask = id => ({id, space:"host", question:"Question "+id, options:[], notes:[], tasks:[], at:now()});
const state = {asked:[ask(1),ask(2)], boards:[], unread:[], decided:[], hold:20}, sent=[];
globalThis.__API = async () => structuredClone(state);
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {projects:{host:"Hub"}, name:s=>s, agent:()=>"", native:()=>0, toast(){}, count(){},
  post:async (_, {answers})=>{sent.push(answers.map(a=>a.id));return {saved:[2],refused:[]};}});
function type(id, words){
  const t=body.querySelector('[data-key="'+id+'"] textarea');
  t.focus();t.value=words;t.dispatchEvent(new Event("input"));
  return t;
}
type(1,"\u7b49\u4e00\u4e0b").blur();
state.asked.shift();
await tick6();
type(2,"Second");
state.asked.unshift(ask(1));
await tick6();
const stranded=!!body.querySelector('[data-gone="1"]');
body.querySelector(".dc-bar button").click();
await flush();
console.log(JSON.stringify({stranded,sent,kept:body.querySelector('[data-key="1"] textarea')?.value}));
''')
        self.assertEqual(out, {"stranded": True, "sent": [[2]], "kept": "\u7b49\u4e00\u4e0b"})

    def test_failed_dictation_aborts_decision_and_new_project_submit(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup();
const state = {
  asked: [{id: 1, seat: "host", space: "host", question: "Approve deploy?", options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 10, later: false, notes: []}],
  boards: [], unread: [], decided: [], hold: 20,
};
globalThis.__API = async () => structuredClone(state);
const posted = [];
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "",
  post: async (_t, b) => { posted.push(b); return {saved: [1], refused: []}; },
  toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

// Pick option, start dictation that fails on stop(), click Send answer -> must abort.
globalThis.__DICTATION_OK = false;
body.querySelector('[data-key="1"] [data-choice="1"]').click();
body.querySelector('[data-key="1"] .dc-mic').click();
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
const sendAborted = posted.length === 0 && !body.querySelector('[data-key="1"] textarea').readOnly && !body.querySelector('[data-key="1"] .dc-send').disabled && body.querySelector('[data-key="1"] .dc-hint').textContent === "Recognition failed.";

// Send all with failed dictation -> must abort.
body.querySelector('[data-key="1"] .dc-mic').click();
body.querySelector('.dc-bar button').click();
await flush();
const sendAllAborted = posted.length === 0 && !body.querySelector('.dc-bar button').disabled;

// Ask first (tell) with failed dictation -> must abort.
const ta = body.querySelector('[data-key="1"] textarea');
ta.value = "Partial question";
ta.dispatchEvent(new Event("input"));
body.querySelector('[data-key="1"] .dc-mic').click();
body.querySelector('[data-key="1"] .dc-back').click();
await flush();
const askFirstAborted = posted.length === 0 && !body.querySelector('[data-key="1"] .dc-back').disabled && body.querySelector('[data-key="1"] .dc-hint').textContent === "Recognition failed.";

// Succeeding dictation still sends with the spoken words.
globalThis.__DICTATION_OK = true;
globalThis.__DICTATION_TEXT = " with caveat";
body.querySelector('[data-key="1"] .dc-mic').click();
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
const sentWhenOk = posted.length === 1 && posted[0].answers[0].words === "Partial question with caveat";

// newproject.js form submission also aborts when voice.stop() returns false.
const projectOps = [];
globalThis.fetch = async (_url, opts) => {
  const b = JSON.parse(opts.body);
  projectOps.push(b.op);
  if (b.op === "form") return {ok: true, json: async () => ({folders: [], models: {m1: "M1"}, efforts: ["high"], model: "m1", effort: "high", items: []})};
  return {ok: true, json: async () => ({online: true, items: []})};
};
const {newProject} = await import("./newproject.js");
const panel = doc.createElement("div"); doc.body.append(panel);
const sheet = {open: true, addEventListener(){}, close(){}};
await newProject({modal: (_t, html) => { panel.innerHTML = html; }, sheet, panel, toast(){}, guarded: fn => async e => fn(e), filed(){}});
const form = panel.querySelector("#projectForm");
form.elements.title.value = "Star";
form.elements.name.value = "star";
form.elements.purpose.value = "Build";
globalThis.__DICTATION_OK = false;
globalThis.__DICTATION_TEXT = "";
panel.querySelector(".project-mic").click();
form.dispatchEvent(new Event("submit", {cancelable: true}));
await flush();
const projectAborted = !projectOps.includes("submit") && panel.querySelector(".project-hint").textContent === "Recognition failed.";

globalThis.__DICTATION_OK = true;
panel.querySelector(".project-mic").click();
form.dispatchEvent(new Event("submit", {cancelable: true}));
await flush();
const projectSentWhenOk = projectOps.includes("submit");

console.log(JSON.stringify({sendAborted, sendAllAborted, askFirstAborted, sentWhenOk, projectAborted, projectSentWhenOk}));
process.exit(0);
''', copy=("asks.js", "newproject.js"))
        self.assertEqual(out, {"sendAborted": True, "sendAllAborted": True, "askFirstAborted": True, "sentWhenOk": True, "projectAborted": True, "projectSentWhenOk": True})

    def test_decisions_page_passes_agent_seat_for_translation_and_dictation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, now} = setup();
const calls = {toRead: [], inChinese: [], gallery: [], promptSwitch: [], gate: [], dictation: []};
globalThis.__HOOKS = {
  toRead: (t, a) => calls.toRead.push([t, a]),
  inChinese: (t, a) => calls.inChinese.push([t, a]),
  gallery: (_b, _n, a) => calls.gallery.push(a),
  promptSwitch: a => calls.promptSwitch.push(a),
  gate: a => calls.gate.push(a),
  dictation: a => calls.dictation.push(a),
};
globalThis.__INITIAL_DRAFTS = [
  ["decide/2", {choice: null, words: "Different unsent draft", about: {space: "alpha", seat: "secret-agent", question: "Old agent question"}, tongue: {pairs: []}}],
  ["decide/9", {choice: null, words: "Legacy draft without seat", about: {space: "alpha", question: "Legacy question"}, tongue: {pairs: []}}],
];
globalThis.__API = async () => ({
  asked: [{id: 1, seat: "secret-agent", space: "alpha", question: "Private question?", options: ["Proceed"], recommend: null, why: "Secret reason", meanwhile: "Work continues", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [{width: 100, height: 100}], until: null, at: now() - 10, later: false, notes: []}],
  boards: [], unread: [], hold: 20,
  decided: [{id: 2, seat: "secret-agent", space: "alpha", question: "Old agent question", choice: "Proceed", words: "Done", said: "", board: null, decided: now() - 5, delivered: null, state: "held"}],
});
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {alpha: "Alpha"}, name: s => s, agent: s => s === "secret-agent" ? " / Secret" : "", link: () => "",
  post: async () => ({}), toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

// Click mic on the agent's card to check speak() -> prompts.gate(about) -> dictation(about).
body.querySelector('[data-key="1"] .dc-mic').click();
const card = body.querySelector('[data-key="1"]');
if(!card.textContent.includes("Work continues"))throw Error("Missing interim plan");
const cardAttrs = {space: card.dataset.space, seat: card.dataset.seat};
const legacyToRead = calls.toRead.filter(([t]) => t === "Legacy question").map(([, a]) => a);
const agentToRead = calls.toRead.filter(([t]) => t !== "Legacy question").map(([, a]) => a);
console.log(JSON.stringify({cardAttrs, legacyToRead, agentToRead, inChinese: calls.inChinese, gallery: calls.gallery, promptSwitch: calls.promptSwitch, gate: calls.gate, dictation: calls.dictation}));
process.exit(0);
''')
        self.assertEqual(out["cardAttrs"], {"space": "alpha", "seat": "secret-agent"})
        self.assertEqual(out["legacyToRead"], ["alpha"])
        self.assertTrue(out["agentToRead"])
        self.assertEqual(set(out["agentToRead"]), {"secret-agent"})
        self.assertEqual(out["inChinese"], [["Proceed", "secret-agent"]])
        self.assertEqual(out["gallery"], ["secret-agent"])
        self.assertEqual(out["promptSwitch"], ["secret-agent"])
        self.assertEqual(out["gate"], ["secret-agent", "secret-agent"])
        self.assertEqual(out["dictation"], ["secret-agent"])

    def test_undo_english_with_chinese_in_code_keeps_zh_en_translation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup({lang: "zh-CN", shown: "zh", prompts: "en"});
globalThis.__ENGLISH = false;
const voiceCalls = [];
const codeNote = "Keep `\u786e\u8ba4` as the label";
const editedNote = "Keep `\u786e\u8ba4` as the label, \u5e76\u52a0\u4e00\u4e2a\u63d0\u793a";
globalThis.fetch = async (url, opts) => {
  const body = JSON.parse(opts.body);
  if (url === "/controller/status") return {ok: true, status: 200, json: async () => ({ticket: "t1"})};
  if (url === "/controller/voice") {
    voiceCalls.push(body.text);
    // Simulate controller/english.py returning code-only Chinese unchanged.
    if (body.text === codeNote) return {ok: true, status: 200, json: async () => ({text: body.text})};
    return {ok: true, status: 200, json: async () => ({text: "EN:" + voiceCalls.length})};
  }
  return {ok: true, status: 200, json: async () => ({texts: []})};
};
const item = (id, q) => ({id, seat: "host", space: "host", question: q, options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 10, later: false, notes: []});
const state = {
  asked: [item(1, "Label check?"), item(2, "Dictation check?")],
  boards: [], unread: [], hold: 20,
  decided: [{id: 3, seat: "host", space: "host", question: "Switch toggled?", choice: "", words: "\u539f\u6587\u53d1\u9001", said: "", board: null, decided: now() - 1, delivered: null, state: "held"}],
};
globalThis.__API = async () => structuredClone(state);
const posted = [];
const post = async (_target, body) => {
  posted.push(structuredClone(body));
  if (body.answers) {
    for (const a of body.answers) {
      const idx = state.asked.findIndex(i => i.id === a.id);
      const q = state.asked.splice(idx, 1)[0];
      state.decided.unshift({id: q.id, seat: q.seat, space: q.space, question: q.question, choice: a.choice ? q.options[a.choice - 1] : "", words: a.words, said: a.said || "", board: null, decided: now(), delivered: null, state: "held"});
    }
    return {saved: body.answers.map(a => a.id), refused: []};
  }
  if (body.undo) {
    const idx = state.decided.findIndex(i => i.id === body.undo);
    const old = state.decided.splice(idx, 1)[0];
    state.asked.unshift(item(old.id, old.question));
    return {undone: body.undo};
  }
  return {};
};
const {asksPage} = await import("./asks.js");
const prompts = await import("./prompts.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "", post, toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

// 1. Send English with Chinese inside inline code -> server returns unchanged (said="") -> Undo -> add Chinese prose -> translates.
const ta1 = body.querySelector('[data-key="1"] textarea');
ta1.value = codeNote;
ta1.dispatchEvent(new Event("input"));
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
body.querySelector('[data-undo="1"]').click();
await flush();
const ta1b = body.querySelector('[data-key="1"] textarea');
ta1b.value = editedNote;
ta1b.dispatchEvent(new Event("input"));
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
const sentEdited = posted.at(-1).answers[0];

// 2. After undoing English with Chinese in code, dictation still wants Chinese translation.
const ta2 = body.querySelector('[data-key="2"] textarea');
ta2.value = codeNote;
ta2.dispatchEvent(new Event("input"));
body.querySelector('[data-key="2"] .dc-send').click();
await flush();
body.querySelector('[data-undo="2"]').click();
await flush();
const dictationWanted = prompts.tongueOf(body.querySelector('[data-key="2"] textarea')).wanted("\u518d\u52a0\u4e00\u4e2a\u63d0\u793a", true);

// 3. Undoing raw Chinese while ZH->EN is off, then turning ZH->EN on, translates even without editing.
body.querySelector('[data-key="2"] .tongue').click(); // turn OFF
body.querySelector('[data-undo="3"]').click();
await flush();
body.querySelector('[data-key="3"] .tongue').click(); // turn ON
body.querySelector('[data-key="3"] .dc-send').click();
await flush();
const sentAfterToggle = posted.at(-1).answers[0];

console.log(JSON.stringify({sentEdited, dictationWanted, sentAfterToggle, voiceCalls}));
process.exit(0);
''', copy=("asks.js", "prompts.js", "shown.js"))
        self.assertEqual(out["sentEdited"]["words"], "EN:2")
        self.assertEqual(out["sentEdited"]["said"], "Keep `\u786e\u8ba4` as the label, \u5e76\u52a0\u4e00\u4e2a\u63d0\u793a")
        self.assertTrue(out["dictationWanted"])
        self.assertEqual(out["sentAfterToggle"]["words"], "EN:4")
        self.assertEqual(out["sentAfterToggle"]["said"], "\u539f\u6587\u53d1\u9001")

    def test_toggling_zh_en_after_undoing_raw_chinese_translates(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, advance, dispatchWindow, now} = setup({lang: "zh-CN", shown: "zh", prompts: "en"});
globalThis.__ENGLISH = false;
let failVoice = false;
const voiceCalls = [];
globalThis.fetch = async (url, opts) => {
  const body = JSON.parse(opts.body);
  if (url === "/controller/status") return {ok: true, status: 200, json: async () => ({ticket: "t1"})};
  if (url === "/controller/voice") {
    if (failVoice) return {ok: false, status: 503, json: async () => ({error: "busy"})};
    voiceCalls.push(body.text);
    return {ok: true, status: 200, json: async () => ({text: "EN:" + voiceCalls.length})};
  }
  return {ok: true, status: 200, json: async () => ({texts: []})};
};
const item = (id, q) => ({id, seat: "host", space: "host", question: q, options: ["Yes", "No"], recommend: null, why: "", meanwhile: "", waits: "", costs: "", public: false, runs: [], tasks: [], pictures: [], until: null, at: now() - 10, later: false, notes: []});
const state = {
  asked: [item(1, "Error retry?")],
  boards: [], unread: [], hold: 20,
  decided: [
    {id: 2, seat: "host", space: "host", question: "Undo then toggle?", choice: "", words: "\u539f\u6587\u53d1\u9001", said: "", board: null, decided: now() - 1, delivered: null, state: "held"},
    {id: 3, seat: "host", space: "host", question: "Undo then storage sync?", choice: "", words: "\u539f\u6587\u4e8c", said: "", board: null, decided: now() - 2, delivered: null, state: "held"},
  ],
};
globalThis.__API = async () => structuredClone(state);
const posted = [];
const post = async (_target, body) => {
  posted.push(structuredClone(body));
  if (body.answers) {
    for (const a of body.answers) {
      const idx = state.asked.findIndex(i => i.id === a.id);
      const q = state.asked.splice(idx, 1)[0];
      state.decided.unshift({id: q.id, seat: q.seat, space: q.space, question: q.question, choice: a.choice ? q.options[a.choice - 1] : "", words: a.words, said: a.said || "", board: null, decided: now(), delivered: null, state: "held"});
    }
    return {saved: body.answers.map(a => a.id), refused: []};
  }
  if (body.undo) {
    const idx = state.decided.findIndex(i => i.id === body.undo);
    const old = state.decided.splice(idx, 1)[0];
    state.asked.unshift(item(old.id, old.question));
    return {undone: body.undo};
  }
  return {};
};
const {asksPage} = await import("./asks.js");
const body = doc.createElement("div"); doc.body.append(body);
await asksPage(body, {space: "", projects: {host: "Hub"}, name: s => s, agent: () => "", link: () => "", post, toast() {}, count() {}, native: () => 0, openNative() {}, say: () => true});

// 1. Undo raw Chinese while ZH->EN is on, toggle ZH->EN off and back on -> Send translates without editing.
body.querySelector('[data-undo="2"]').click();
await flush();
advance(1000);
body.querySelector('[data-key="2"] .tongue').click(); // off
advance(1000);
body.querySelector('[data-key="2"] .tongue').click(); // on
body.querySelector('[data-key="2"] .dc-send').click();
await flush();
const afterToggle = posted.at(-1).answers[0];

// 2. Undo raw Chinese while ZH->EN is on, then another tab toggles ZH->EN via storage event -> Send translates.
advance(1000);
body.querySelector('[data-undo="3"]').click();
await flush();
advance(1000);
localStorage.setItem("hub-english-at", String(Date.now()));
localStorage.setItem("hub-english", "en");
dispatchWindow({type: "storage", key: "hub-english", newValue: "en"});
body.querySelector('[data-key="3"] .dc-send').click();
await flush();
const afterStorage = posted.at(-1).answers[0];

// 3. Transient translator error sets failed+failedAt; toggling ZH->EN retries translation instead of skipping.
const ta1 = body.querySelector('[data-key="1"] textarea');
ta1.value = "\u6d4b\u8bd5\u91cd\u8bd5";
ta1.dispatchEvent(new Event("input"));
failVoice = true;
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
failVoice = false;
advance(1000);
body.querySelector('[data-key="1"] .tongue').click(); // off
advance(1000);
body.querySelector('[data-key="1"] .tongue').click(); // on
body.querySelector('[data-key="1"] .dc-send').click();
await flush();
const afterErrorToggle = posted.at(-1).answers[0];

console.log(JSON.stringify({afterToggle, afterStorage, afterErrorToggle, voiceCalls}));
process.exit(0);
''', copy=("asks.js", "prompts.js", "shown.js"))
        self.assertEqual(out["afterToggle"]["words"], "EN:1")
        self.assertEqual(out["afterToggle"]["said"], "\u539f\u6587\u53d1\u9001")
        self.assertEqual(out["afterStorage"]["words"], "EN:2")
        self.assertEqual(out["afterStorage"]["said"], "\u539f\u6587\u4e8c")
        self.assertEqual(out["afterErrorToggle"]["words"], "EN:3")
        self.assertEqual(out["afterErrorToggle"]["said"], "\u6d4b\u8bd5\u91cd\u8bd5")

    def test_brief_page_passes_agent_seat_to_translation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, now} = setup();
const seen = [];
globalThis.__HOOKS = {toRead: (t, a) => seen.push([t, a])};
const payload = {
  space: "host", title: "Hub", at: now(), brief: null, versions: [],
  lines: {now: "", next: "", from: "", at: null}, since: null, behind: false,
  running: "Not written yet.",
  questions: {total: 1, items: [{id: 1, seat: "secret-agent", question: "Approve private spend?", waits: "", at: now()}]},
  answers: [{seat: "secret-agent", question: "Keep old secret key?", choice: "Rotate it", words: "Owner note", answer: "Rotate it. Owner note", at: now()}],
  work: {open: [], total: 0, at: null, states: {}},
  reports: [], quota: {}, git: {folder: "hub", at: now(), state: "clean", dirty: 0},
  session: {model: "Claude", effort: "high", used: null, size: null, at: null, health: null},
};
globalThis.__API = async () => structuredClone(payload);
const {briefCard, briefPage} = await import("./brief.js");
const card=(await briefCard("host")).html();
const cardSeen = seen.splice(0);
await briefPage({space: "host", projects: {host: "Hub"}, toast() {}});
const pageSeen = seen.splice(0);
payload.reports=[{id:12,title:"Update",at:now()}];
const page=await briefPage({space:"host",projects:{host:"Hub"},toast(){}});
const report=!!page.querySelector('[data-go="briefing/reports/host/12"]');
seen.splice(0);
// Board decision without seat falls back to d.space.
payload.questions.items[0] = {id: null, question: "Board question?", waits: "", at: now()};
const board=(await briefCard("host")).html();
const fallbackSeen = seen.splice(0);
console.log(JSON.stringify({cardSeen, pageSeen, fallbackSeen, card, board, report}));
process.exit(0);
''', copy=("brief.js",))
        self.assertIn('data-go="briefing/decide/host/1"', out["card"])
        self.assertIn('data-go="briefing/decide/host"', out["board"])
        self.assertTrue(out["report"])
        self.assertEqual(out["cardSeen"], [["Approve private spend?", "secret-agent"]])
        self.assertEqual(out["pageSeen"], [
            ["Approve private spend?", "secret-agent"],
            ["Keep old secret key?", "secret-agent"],
            ["Rotate it", "secret-agent"],
        ])
        self.assertEqual(out["fallbackSeen"], [["Board question?", "host"]])

    def test_addresses_on_a_decision(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup();
globalThis.location=new URL("https://example.com/ultra");
globalThis.__API=async()=>({asked:[{id:1,space:"host",at:now(),tasks:[],
  question:"Read **https://example.com/list?a=1&b=2**",
  options:["Use https://example.com/ultra#settings/cloud","Later"],
  notes:[{owner:true,text:"https://example.com/own",at:now()}]}],boards:[],unread:[],decided:[],hold:20});
const {asksPage}=await import("./asks.js");
await asksPage(doc.body,{projects:{host:"Hub"},name:s=>s,agent:()=>"",native:()=>0,count(){}});
console.log(JSON.stringify([...doc.querySelectorAll(".rp-way")].map(a=>[a.getAttribute("href"),a.getAttribute("target")||""])));
''')
        self.assertEqual(out, [["https://example.com/list?a=1&b=2", "_blank"],
                               ["https://example.com/ultra#settings/cloud", ""]])

    def test_report_links_keep_web_and_local_files_separate(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup();
const {reportLinks}=await import("./places.js");
doc.body.innerHTML=reportLinks({space:"host",id:9,links:[
  {kind:"web",to:"https://example.com",name:"Site"},
  {kind:"file",to:"/srv/demo/note.txt",name:"Note"}
]});
console.log(JSON.stringify([doc.querySelector("a")?.getAttribute("href"),
  doc.querySelector("button")?.dataset.way]));
''', copy=("reports.js",))
        self.assertEqual(out, ["https://example.com", "/reports/9/link/1"])

    def test_return_to_an_older_report_stops_on_a_failed_read(self):
        out = self.run_node(r"""
import {setup} from "./dom.js";
const {doc}=setup();
const {reportsPage}=await import("./reports.js"),{backTo}=await import("./places.js");
let calls=0, errors=0;
globalThis.__API=async path=>{
  if(path==="reports")return {items:[],next:7,unread:{}};
  calls++;
  throw Error("offline");
};
const root=await reportsPage({tab:"reports",projects:{},issues:[],unread(){},toast(){errors++;}});
doc.body.append(root);
await backTo(root,{row:'[data-report="4"]',top:0,opened:[]});
console.log(JSON.stringify([calls,errors,root.querySelector(".rp-older").disabled]));
""", copy=("reports.js",))
        self.assertEqual(out, [1, 1, False])

    def test_report_can_be_seen_again_after_a_failed_mark(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now}=setup(), watched=new Set(), counts=[];
let see, calls=0;
globalThis.IntersectionObserver=class {
  constructor(fn){see=fn;}
  observe(node){watched.add(node);}
  unobserve(node){watched.delete(node);}
};
globalThis.__API=async (path,method)=>{
  if(!method)return {items:[{id:1,space:"host",title:"One",summary:"News",links:[],at:now(),fresh:true,tasks:[],pictures:[]}],
    next:null,unread:{host:1}};
  if(++calls===1)throw Error("offline");
  return {unread:{host:0}};
};
const {reportsPage}=await import("./reports.js");
const root=await reportsPage({tab:"reports",only:"",projects:{host:"Hub"},issues:[],unread:n=>counts.push(n)});
doc.body.append(root);
const title=root.querySelector("[data-report] h3");
const timers=new Map();
globalThis.setTimeout=(fn,ms)=>{timers.set(fn,ms);return fn;};
globalThis.clearTimeout=id=>timers.delete(id);
see([{target:title,isIntersecting:true,intersectionRatio:0.9}]);
doc.hidden=true;doc.dispatchEvent(new Event("visibilitychange"));
const hidden=timers.size;
doc.hidden=false;doc.dispatchEvent(new Event("visibilitychange"));
const resumed=[...timers.values()];
globalThis.setTimeout=fn=>queueMicrotask(fn);
see([{target:title,isIntersecting:true,intersectionRatio:0.01}]);
await flush();
const partial=calls;
for(const isIntersecting of [true,false,true]){
  if(watched.has(title))see([{target:title,isIntersecting,intersectionRatio:Number(isIntersecting)}]);
  await flush();
}
console.log(JSON.stringify({hidden,resumed,partial,counts,calls,watching:watched.has(title)}));
''', copy=("reports.js",))
        self.assertEqual(out, {"hidden": 0, "resumed": [1000], "partial": 0, "counts": [1, 0], "calls": 2, "watching": False})

    def test_reports_morning_uses_ask_seat_for_translation(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, now} = setup();
const seen = [];
globalThis.__HOOKS = {whenShown: (t, a) => seen.push([t, a])};
globalThis.__API = async () => ({
  items: [{
    id: 10, space: "host", title: "Morning report", summary: "", link: "", links: [], at: now(), fresh: false, tasks: [], pictures: [],
    morning: {day: "2026-12-25", rows: [
      {kind: "name", space: "host", words: "Hub"},
      {kind: "part", part: "waits"},
      {kind: "ask", number: "7", words: "Approve secret launch?", space: "host", seat: "secret-agent"},
      {kind: "part", part: "today"},
      {kind: "line", words: "Regular host line", space: "host"},
      {kind: "report", number: "8", words: "Host news", space: "host"},
      {kind: "report", number: "9", words: "Maps news", space: "maps"},
    ]},
  }],
  next: null, unread: {host: 0},
});
const {reportsPage} = await import("./reports.js");
const root = await reportsPage({tab: "reports", only: "", projects: {host: "Hub"}, states: {}, toast() {}, issues: [], unread() {}, decide: {waiting() {}}});
const askLink = root.querySelector(".rp-to")?.dataset?.go;
const links = page => page.querySelectorAll("[data-seek]").map(b=>b.dataset.seek);
const all = links(root);
const first = seen.splice(0);
const filtered = await reportsPage({tab:"reports", only:"host", projects:{host:"Hub"}, issues:[], unread(){}});
console.log(JSON.stringify({seen:first, askLink, all, local:links(filtered), cross:!!filtered.querySelector('[data-go="briefing/reports/maps/9"]')}));
process.exit(0);
''', copy=("reports.js",))
        self.assertEqual(out["seen"], [["Approve secret launch?", "secret-agent"], ["Regular host line", "host"],
                                       ["Host news", "host"], ["Maps news", "maps"]])
        self.assertTrue(out["cross"])
        self.assertEqual(out["askLink"], "briefing/decide/host/7")
        self.assertEqual((out["all"], out["local"]), (["8", "9"], ["8"]))

    def test_task_thread_orders_links_and_never_translates_owner_text(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup();
doc.body.innerHTML='<button id="tasksButton"><span id="tasksCount"></span></button><div id="hosted"></div><section></section>';
const read=[];
globalThis.__HOOKS={toRead:(text,seat)=>read.push([text,seat])};
const worker={key:"one",task:"T1",name:"Check",helper:true,since:now()-3,seat:"helper",ai:"codex"};
globalThis.__API=async()=>({at:now(),agents:1,working:1,spaces:[
  {space:"host",crew:{rows:[worker,{...worker,task:"T10",name:"Other"}],total:1}},
  {space:"maps",crew:{rows:[{...worker,name:"Foreign"}],total:1}}]});
const {startOverview,taskThread}=await import("./overview.js");
startOverview(()=>{});await flush();
const box=doc.querySelector("section");
taskThread({space:"host",id:"T1",thread:[
  {kind:"report",id:4,at:now()-1,text:"Result"},
  {kind:"ask",id:7,at:now()-2,text:"Size?",seat:"child",state:"stopped",words:"<b>Large</b>"},
  {kind:"origin",id:1,at:now()-9,text:"<img>"}]},box);
console.log(JSON.stringify([box.querySelectorAll("[data-go]").map(n=>n.dataset.go),box.textContent,read,box.querySelectorAll("img").length]));
''', copy=("overview.js", "lang.js"))
        self.assertEqual(out[0], ["briefing/reports/host/4", "briefing/decide/host/7", "tasks/host", "briefing/tasks/host/1"])
        self.assertIn("<b>Large</b>", out[1])
        self.assertIn("Check", out[1])
        self.assertIn("stopped", out[1].lower())
        self.assertEqual(out[2], [["Result", "host"], ["Size?", "child"], ["Check", "helper"]])
        self.assertEqual(out[3], 0)

    def test_thread_keeps_the_source_and_an_open_question_in_a_long_history(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup(),box=doc.createElement("section");
doc.body.append(box);
const {taskThread}=await import("./overview.js");
const rows=Array.from({length:20},(_,i)=>({kind:"report",at:i+5,id:i+1,text:"Report",summary:"Tests passed"}));
taskThread({id:"T2",space:"host",thread:[...rows,{kind:"ask",at:3,id:1,state:"open",text:"Question"},
  {kind:"origin",at:1,id:7,text:"Request"}]},box);
const links=()=>box.querySelectorAll("[data-go]").map(n=>n.dataset.go);
const first=links();
box.querySelector("[aria-expanded]").click();
console.log(JSON.stringify([first.slice(-2),first.length<22,links().length,box.textContent.includes("Tests passed")]));
''', copy=("overview.js", "lang.js"))
        self.assertEqual(out, [["briefing/decide/host/1", "briefing/tasks/host/7"], True, 22, True])

    def test_resolved_and_settled_decisions_link_to_tasks(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup(),item={seat:"host",space:"host",question:"Which one?",at:now(),tasks:[{id:"T1",title:"Ship"}]};
const pending=[];
globalThis.__API=async()=>({asked:[{...item,id:1,later:true,resolved:{state:"queued",at:now()}}],
  boards:[],unread:[],decided:[...pending,
  {...item,id:2,decided:now()-30,choice:"Both",words:"",state:"delivered"}],hold:20});
const {reportsPage}=await import("./reports.js");
const view=()=>reportsPage({tab:"decide",only:"host",entry:"2",projects:{host:"Hub"},toast(){},decide:{native:()=>0,waiting(){},agent:()=>""}});
const root=await view();
pending.push({...item,id:3,tasks:[],decided:now(),words:"Wait",state:"held"});
const withUndo=await view();
console.log(JSON.stringify([root.querySelectorAll(".dc-settled [data-go]").map(n=>n.dataset.go),
  root.querySelector(".dc-done").open,withUndo.querySelector(".dc-history").open,root.querySelector(".dc-wanted")?.dataset.settled]));
''', copy=("reports.js", "asks.js", "lang.js"))
        self.assertEqual(out, [["task/host/T1", "task/host/T1"], True, True, "2"])

    def test_owner_chat_opens_all_linked_tasks_and_drops_corrected_links(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc}=setup(),log=doc.createElement("div");
log.innerHTML='<div class="welcome"></div>';
doc.body.append(log);
const {timeline}=await import("./timeline.js");
const feed=timeline(log,doc.createElement("button"),null,"AI",null,"host");
feed.page({turns:[{id:"m9",messages:[{id:"9",role:"owner",text:"Please check",tasks:["T1","T2"]}]}]});
const links=()=>log.querySelectorAll("[data-go]").map(n=>n.dataset.go),before=links();
feed.tasks({9:["T2"]});
const next=links();
feed.tasks({9:[]});
const cleared=links();
feed.tasks({10:["T3"]});
feed.live({turn:"m10",message:{id:"10",role:"owner",text:"After reconnect"}});
console.log(JSON.stringify([before,next,cleared,links()]));
''', copy=("timeline.js", "lang.js"), stubs={
            "pieces.js": "export const pieces=()=>({arrange(){},note(){}});",
            "media.js": "export const richText=(el,text)=>el.textContent=text,words=s=>s;",
            "ui.js": STUBS["ui.js"]+"export const explainTerms=()=>null;",
        })
        nine, ten = "briefing/tasks/host/9", "briefing/tasks/host/10"  # The number of tasks leads to all of them, with their titles.
        self.assertEqual(out, [[nine, "task/host/T1", "task/host/T2"], [nine, "task/host/T2"], [], [ten, "task/host/T3"]])

    def test_thread_reaches_an_old_report_or_message_in_two_reads(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,now}=setup(),paths=[];
globalThis.ResizeObserver=class {observe(){}};
globalThis.__API=async path=>{
  paths.push(path);
  const id=path.includes("before/3")?2:320;
  return {items:[{space:"host",id,at:now(),title:"Result",summary:"Done",tasks:[],pictures:[]}],
    messages:[{id,at:now(),text:"Original",tasks:[]}],others:{total:0},next:id===2?null:291,unread:{}};
};
const {reportsPage}=await import("./reports.js");
for(const tab of ["reports","tasks"]){
  const root=await reportsPage({tab,only:"host",entry:"2",projects:{host:"Hub"},issues:[],unread(){},toast(){}});
  doc.body.append(root);
}
console.log(JSON.stringify([paths,doc.querySelectorAll('[data-report="2"],[data-message="2"]').length]));
''', copy=("reports.js", "lang.js"))
        self.assertEqual(out, [["reports/host/before/3", "alignment/host", "alignment/host/before/3"], 2])

    def test_tasks_show_only_now_waits_and_local_day_until_opened(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc,flush,now}=setup(),start=new Date(Date.now()).setHours(0,0,0,0)/1000;
doc.body.innerHTML='<button id="tasksButton"><span id="tasksCount"></span></button>';
globalThis.getSelection=()=>"";
const tasks=Array.from({length:300},(_,i)=>({id:"T"+(i+1),title:"Ticket "+(i+1),owner:"Hub",
  group:["working","yours","done","done","queued","blocked","quiet","review","paused","dropped"][i%10],
  lane:["now","yours","done","done","next","next","next","next","parked","done"][i%10],
  at:i%10===3?start-1:start,...(i%10===1?{ask:i,note:"Choose"}:{})}));
let day;
globalThis.__API=async(path,m,b,h)=>{
  if(path==="overview"){day=h?.["X-Day-Start"];return {at:now(),spaces:[]};}
  return {space:"host",at:now(),stamp:"one",tasks};
};
const {tasksPage}=await import("./overview.js");
const root=tasksPage("host",()=>"");
doc.body.append(root);
await flush();
const paths=root.querySelectorAll(".ov-task").map(b=>b.dataset.go);
const closed=root.querySelectorAll('[aria-expanded="false"]').length;
root.querySelector('[data-group="older"] button')?.click();
const earlier=!!root.querySelector('[data-go="task/host/T10"]');
const find=root.querySelector("input");
find.value="T300";
await find.oninput();
console.log(JSON.stringify([paths.sort(),closed,earlier,root.querySelector(".ov-task")?.dataset.go,Number(day)===start]));
''', copy=("overview.js", "lang.js"), stubs={
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Hub"}],providers=[];'
        })
        # Ten that move and ten that wait for the owner, five that come next, three of today. The rest is one tap away.
        self.assertEqual(out[0], sorted("task/host/T"+str(i) for i in (*range(1, 100, 10), *range(2, 100, 10), 5, 6, 7, 8, 15, 3, 13, 23)))
        self.assertGreaterEqual(out[1], 6)
        self.assertEqual(out[2:], [True, "task/host/T300", True])

    def test_reports_only_answer_a_search(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup();
doc.body.innerHTML='<button id="tasksButton"><span id="tasksCount"></span></button>';
const items=["report","mark"].flatMap(kind=>Array.from({length:30},(_,i)=>({kind,id:(kind==="mark"?"m":"")+String(196+i),title:"Item",at:now()})));
globalThis.__API=async path=>path==="overview"?{at:now(), spaces:[], helpers:{}}:{space:"host", stamp:"one", tasks:[], items};
const {tasksPage,startOverview}=await import("./overview.js");
doc.body.insertAdjacentHTML("beforeend",'<div id="hosted"></div>');
let path;
startOverview(value=>path=value);
doc.querySelector("#tasksButton").click();
if(path!=="tasks")throw Error("task button");
const root=tasksPage("host",()=>"");
doc.body.append(root);
await flush();
if(root.querySelector('[data-space="host"]').dataset.go!=="tasks/host")throw Error("workspace link");
if(root.querySelector(".ov-task,[data-group]"))throw Error("Reports have a page of their own");
const find=root.querySelector("input");
find.value="\uff03\uff11\uff19\uff16 item";
await find.oninput();
console.log(JSON.stringify(root.querySelectorAll(".ov-task").map(b=>b.dataset.go)));
process.exit(0);
''', copy=("overview.js", "lang.js"), stubs={
            "targets.js": 'export const targets=[{id:"host",kind:"controller",title:"Hub"}], providers=[];'
        })
        self.assertEqual(out, ["briefing/reports/host/196", "briefing/tasks/host/196"])

    def test_overview_page_passes_agent_seat_to_translation_and_search(self):
        out = self.run_node(r'''
import {setup} from "./dom.js";
const {doc, flush, now} = setup();
const btn = doc.createElement("button"); btn.id = "tasksButton";
const cnt = doc.createElement("span"); cnt.id = "tasksCount";
btn.append(cnt); doc.body.append(btn);
const toReadCalls = [], searchCalls = [];
globalThis.__HOOKS = {
  toRead: (t, a) => toReadCalls.push([t, a]),
  alsoCalled: (t, a) => searchCalls.push([t, a]),
};
const t1 = {id: "T1", title: "Private feature", owner: "Claude", group: "yours", lane: "yours", at: now(), ask: 196, waits: "open", note: "Approve private T1 change?", asker: "secret-agent"};
const t2 = {id: "T2", title: "Board ask task", owner: "Claude", group: "yours", lane: "yours", at: now(), ask: "a".repeat(64), waits: "open", note: "Approve board item?"};
globalThis.__API = async path => {
  if (path === "overview") return {at: now(), spaces: [{space: "alpha", now:{text:"Ready",next:"\u5173\u95ed",at:now()}, questions: 1, counts: {done: 0, working: 0, quiet: 0, review: 0, queued: 0, yours: 2, blocked: 0, paused: 0}, total: 2, working: [], yours: 2, calls: [t1, t2], today: 0, finished: [], stuck: 0, stops: [], crew: {total: 1, ais: {claude: 1}, efforts: {"": 1}, rows: [{key:"a", idle:true, helper:true, seat:"secret-agent", name:"Read notes"}]}}], helpers: {alpha:{running:1,total:1,rows:[{title:"Check maps",tasks:[],since:now(),sign:now()}]}}, working: 0};
  return {space: "alpha", at: now(), stamp: "s1", tasks: [t1, t2]};
};
const {tasksPage,helpersBox} = await import("./overview.js");
const root = tasksPage("alpha", () => "");
doc.body.append(root);
await flush();
if(root.querySelector(".ov-next"))throw Error("Updates should start closed");
if(root.querySelector(".ov-crew"))throw Error("Workers should start closed");
globalThis.getSelection=()=>"";
const noteReads = toReadCalls.filter(([t]) => t === t1.note || t === t2.note);
root.querySelector('[data-group="details"] button').click();
if(!toReadCalls.some(([t])=>t==="\u5173\u95ed"))throw Error("Next step changed");
const worker = root.querySelector(".ov-crew .ov-task").textContent;
if(root.querySelector(".ov-crew .ov-face").dataset.state!=="quiet")throw Error("idle worker marked busy");
const helper = toReadCalls.find(([t]) => t === "Read notes");
const find = root.querySelector("input");
find.value = "private";
find.oninput();
await flush();
const noteSearch = searchCalls.filter(([t]) => t === t1.note || t === t2.note);
find.value = "#196";
await find.oninput();
const task = root.querySelector(".ov-task")?.dataset.go;
console.log(JSON.stringify({side:helpersBox("alpha",()=>""), worker, helper, noteReads, noteSearch, task}));
process.exit(0);
''', copy=("overview.js", "lang.js"), stubs={
            "targets.js": 'export const targets = [{id: "host", kind: "controller", title: "Hub"}, {id: "alpha", kind: "controller", title: "Alpha"}]; export const providers = [];\n',
        })
        self.assertEqual(out["helper"], ["Read notes", "secret-agent"])
        for place in ("side", "worker"):
            self.assertIn("model not reported", out[place])
            self.assertIn("not stated", out[place])
        self.assertEqual(out["noteReads"], [["Approve private T1 change?", "secret-agent"], ["Approve board item?", "alpha"]])
        self.assertEqual(out["task"], "task/alpha/T1")
        self.assertEqual(out["noteSearch"], [["Approve private T1 change?", "secret-agent"], ["Approve board item?", "alpha"]])


if __name__ == "__main__":
    unittest.main()
