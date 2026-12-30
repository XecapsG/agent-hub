"""Unsent drafts across reloaded, closed, slow and duplicated tabs: drafts.js, newproject.js and ultra.js."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC
from page_words import page_words

HARNESS = r"""
const put = (name, value) => Object.defineProperty(globalThis, name, {value, configurable: true, writable: true});
if (!globalThis.crypto?.randomUUID) put("crypto", {randomUUID: (await import("node:crypto")).randomUUID});
if (!globalThis.File) globalThis.File = class File {
  constructor(parts, name) {
    this.name = name;
    this.size = parts.reduce((n, p) => n + String(p).length, 0);
  }
};

let now = 1000, seq = 0, timers = [], minDelay = 0;
Date.now = () => now;
put("setTimeout", (fn, ms = 0) => {
  const id = ++seq;
  timers.push({id, at: now + Math.max(ms, minDelay), fn});
  timers.sort((a, b) => a.at - b.at || a.id - b.id);
  return id;
});
put("clearTimeout", id => { timers = timers.filter(t => t.id !== id); });

const drain = async () => {
  for (let i = 0; i < 6; i++) await new Promise(done => setImmediate(done));
};
const advance = async ms => {
  const end = now + ms;
  for (;;) {
    await drain();
    const next = timers[0];
    if (!next || next.at > end) break;
    timers.shift();
    now = next.at;
    next.fn();
  }
  now = end;
  await drain();
};

function makeStorage(initial = {}) {
  return Object.assign(Object.create({
    getItem(k) { return Object.hasOwn(this, k) ? this[k] : null; },
    setItem(k, v) { this[k] = String(v); },
    removeItem(k) { delete this[k]; },
  }), initial);
}

const held = new Set(), idb = new Map(), local = makeStorage();
let holdGate = null;
const docListeners = [];
put("document", {
  documentElement: {dataset: {hub: "agents"}},
  addEventListener(type, fn) { docListeners.push([type, fn]); },
});
put("localStorage", local);
const locks = {
  async request(name, opts, cb) {
    if (typeof opts === "function") { cb = opts; opts = {}; }
    if (holdGate && name === holdGate.name) await holdGate.done;
    if (opts?.ifAvailable && held.has(name)) return cb(null);
    held.add(name);
    try { return await cb({name}); }
    finally { held.delete(name); }
  },
  async query() { return {held: [...held].map(name => ({name}))}; },
};
put("navigator", {locks});
put("indexedDB", {
  open() {
    const store = {
      get(k) { return {result: idb.get(k)}; },
      put(v, k) { idb.set(k, v); return {result: k}; },
      delete(k) { idb.delete(k); return {result: undefined}; },
    };
    const db = {
      createObjectStore() {},
      transaction() {
        const work = {objectStore: () => store, oncomplete: null, onerror: null, onabort: null};
        queueMicrotask(() => work.oncomplete?.());
        return work;
      },
    };
    const ask = {result: db, onupgradeneeded: null, onsuccess: null, onerror: null};
    queueMicrotask(() => { ask.onupgradeneeded?.(); ask.onsuccess?.(); });
    return ask;
  },
});

const moduleUrl = source => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const loadDrafts = (tag, session, listeners = []) => {
  put("sessionStorage", session);
  put("addEventListener", (type, fn) => { listeners.push([type, fn]); });
  const url = moduleUrl("// " + tag + "\n" + DRAFTS);
  return import(url).then(mod => ({mod, url}));
};

function makeComposer() {
  let num = "", files = [], look = {raw: false, edge: 512}, draft = null;
  const text = {value: "", dispatchEvent(e) { if (e.type === "input") draft?.save(); }};
  const images = {
    expected: null, restored: null, missing: null,
    list: () => files,
    look: () => look,
    set(next) { files = next; draft?.save(); },
    expect(names, nextLook) { this.expected = names; if (nextLook) look = nextLook; files = names; draft?.save(); },
    restore(found, missing) { this.restored = found; this.missing = missing; files = found; draft?.save(); },
  };
  return {text, images, number: {get: () => num, set: v => { num = v; }}, bind(d) { draft = d; }};
}

const stored = (win, place = "chat/host") => {
  const raw = local.getItem("agents-unsent/" + win + "/" + place);
  return raw ? JSON.parse(raw).value : null;
};
const boxNames = key => idb.has(key) ? idb.get(key).map(f => f.name) : null;
"""

DUPLICATE_SCRIPT = r"""
const DRAFTS = __DRAFTS__;
__HARNESS__

// 1. Tab 1 opens and saves a draft with an attached file.
const s1 = makeStorage(), l1 = [];
const {mod: tab1} = await loadDrafts("tab1", s1, l1);
await tab1.ready;
await drain();
const c1 = makeComposer(), d1 = tab1.chatDraft("chat/host", c1.text, c1);
c1.bind(d1);
await drain();
c1.text.value = "tab 1 words";
c1.images.set([new File(["photo-bytes"], "photo.png")]);
await drain();
const w1 = s1.getItem("agents-window");
const beforeDup = stored(w1);
const b1 = beforeDup?.box;

// 2. Tab 2 is duplicated from Tab 1 (copied sessionStorage) and starts chats before ready resolves.
const s2 = makeStorage({...s1}), l2 = [];
const {mod: tab2} = await loadDrafts("tab2", s2, l2);
const c2 = makeComposer(), d2 = tab2.chatDraft("chat/host", c2.text, c2);
c2.bind(d2);
d2.save();
await drain();
const dupBeforeReady = {text: c2.text.value, expected: c2.images.expected, box1: boxNames(b1)};
await advance(300);
await tab2.ready;
await drain();
const w2 = s2.getItem("agents-window");
const dupAfterReady = {sameWindow: w2 === w1, text: c2.text.value, expected: c2.images.expected, draft2: stored(w2), box1: boxNames(b1)};

// Tab 2 adds its own attachment, then clears and sends it; Tab 1's draft and attachment box must stay intact.
c2.text.value = "tab 2 words";
c2.images.set([new File(["other"], "other.png")]);
await drain();
const b2 = stored(w2)?.box;
const bothStored = {sameBox: b2 === b1, box1: boxNames(b1), box2: boxNames(b2)};
c2.text.value = "";
c2.images.set([]);
d2.sent();
await drain();
const afterTab2Sent = {draft1: stored(w1), draft2: stored(w2), box1: boxNames(b1), box2: boxNames(b2)};

// 3. Tab 3 is duplicated from Tab 1; early save/pagehide/sent before ready must not touch Tab 1.
const s3 = makeStorage({...s1}), l3 = [];
const {mod: tab3} = await loadDrafts("tab3", s3, l3);
const c3 = makeComposer(), d3 = tab3.chatDraft("chat/host", c3.text, c3);
c3.bind(d3);
c3.text.value = "early tab 3";
for (const [type, fn] of l3) if (type === "pagehide") fn();
d3.save();
d3.sent();
await drain();
const afterEarlyCalls = {draft1: stored(w1), box1: boxNames(b1)};
await advance(300);
await tab3.ready;
await drain();
const w3 = s3.getItem("agents-window");
const afterTab3Ready = {sameWindow: w3 === w1, draft1: stored(w1), draft3: stored(w3), box1: boxNames(b1)};

// 4. Reload of Tab 1 (old lock released after 50 ms) still restores its own text and attachment.
setTimeout(() => held.delete("agents-unsent/" + w1), 50);
const s1b = makeStorage({"agents-window": w1}), l1b = [];
const {mod: tab1b} = await loadDrafts("tab1b", s1b, l1b);
const c1b = makeComposer(), d1b = tab1b.chatDraft("chat/host", c1b.text, c1b);
c1b.bind(d1b);
await advance(100);
await tab1b.ready;
await drain();
const afterReload = {
  sameWindow: s1b.getItem("agents-window") === w1,
  text: c1b.text.value,
  restored: c1b.images.restored?.map(f => f.name) ?? null,
  missing: c1b.images.missing,
  box1: boxNames(b1),
  draft1: stored(w1),
};

// 5. Closing Tab 1 lets a new Tab 4 inherit the draft and clean up its box once sent.
held.delete("agents-unsent/" + w1);
const s4 = makeStorage(), l4 = [];
const {mod: tab4} = await loadDrafts("tab4", s4, l4);
const c4 = makeComposer(), d4 = tab4.chatDraft("chat/host", c4.text, c4);
c4.bind(d4);
await tab4.ready;
await drain();
const w4 = s4.getItem("agents-window");
const afterInherit = {
  text: c4.text.value,
  restored: c4.images.restored?.map(f => f.name) ?? null,
  missing: c4.images.missing,
  oldDraft: stored(w1),
  sameBox: stored(w4)?.box === b1,
};
c4.text.value = "";
c4.images.set([]);
d4.sent();
await drain();
const afterInheritSent = {draft4: stored(w4), box1: boxNames(b1)};

console.log(JSON.stringify({
  beforeDup,
  dupBeforeReady,
  dupAfterReady,
  bothStored,
  afterTab2Sent,
  afterEarlyCalls,
  afterTab3Ready,
  afterReload,
  afterInherit,
  afterInheritSent,
}));
"""

TIMEOUT_SCRIPT = r"""
const DRAFTS = __DRAFTS__;
__HARNESS__

// 1. Tab 1 saves an active chat draft with an attachment.
const s1 = makeStorage();
const {mod: tab1} = await loadDrafts("bg-tab1", s1);
await tab1.ready;
await drain();
const c1 = makeComposer(), d1 = tab1.chatDraft("chat/host", c1.text, c1);
c1.bind(d1);
await drain();
c1.text.value = "tab 1 words";
c1.images.set([new File(["photo-bytes"], "photo.png")]);
await drain();
const w1 = s1.getItem("agents-window");
const draft1 = stored(w1);
const b1 = draft1.box;

// 2. Background duplicated Tab 2: timers clamped to >= 1000 ms so 3 retries exceed the 2000 ms ready timeout.
minDelay = 1000;
const s2 = makeStorage({...s1});
const {mod: tab2} = await loadDrafts("bg-tab2", s2);
const c2 = makeComposer(), d2 = tab2.chatDraft("chat/host", c2.text, c2);
c2.bind(d2);
await advance(2000);
await tab2.ready;
await drain();
const w2AtTimeout = s2.getItem("agents-window");
const bgAtTimeout = {
  sameWindow: w2AtTimeout === w1,
  holdsOwn: held.has("agents-unsent/" + w2AtTimeout),
  text: c2.text.value,
  expected: c2.images.expected,
  draft2: stored(w2AtTimeout),
  box1: boxNames(b1),
};
await advance(3000);
const w2Later = s2.getItem("agents-window");
c2.text.value = "tab 2 bg";
c2.images.set([new File(["two"], "two.png")]);
await drain();
const b2 = stored(w2Later)?.box;
c2.text.value = "";
c2.images.set([]);
d2.sent();
await drain();
const bgAfterSent = {
  windowStable: w2Later === w2AtTimeout,
  sameBox: b2 === b1,
  draft1: stored(w1),
  draft2: stored(w2Later),
  box1: boxNames(b1),
  box2: boxNames(b2),
};

// 3. Slow lock manager: Tab 3's hold(w1) hangs past 2000 ms, then resolves after Tab 1 closes.
minDelay = 0;
let releaseSlow;
holdGate = {name: "agents-unsent/" + w1, done: new Promise(done => { releaseSlow = done; })};
const s3 = makeStorage({...s1});
const {mod: tab3} = await loadDrafts("slow-tab3", s3);
const c3 = makeComposer(), d3 = tab3.chatDraft("chat/host", c3.text, c3);
c3.bind(d3);
await advance(2000);
await tab3.ready;
await drain();
const w3AtTimeout = s3.getItem("agents-window");
held.delete("agents-unsent/" + w1);
holdGate = null;
releaseSlow();
await advance(500);
const slowResult = {
  sameWindow: w3AtTimeout === w1,
  windowStable: s3.getItem("agents-window") === w3AtTimeout,
  ghostLock: held.has("agents-unsent/" + w1),
  holdsOwn: held.has("agents-unsent/" + w3AtTimeout),
  text: c3.text.value,
};

// 4. Without navigator.locks, a reloaded tab keeps its window name after 2000 ms.
put("navigator", {});
const s4 = makeStorage({"agents-window": w1});
const {mod: tab4} = await loadDrafts("nolocks-tab4", s4);
await tab4.ready;
await advance(2500);
const noLocks = {sameWindow: s4.getItem("agents-window") === w1, draft: tab4.read("chat/host")};

console.log(JSON.stringify({draft1, bgAtTimeout, bgAfterSent, slowResult, noLocks}));
"""

EARLY_DIALOGS_SCRIPT = r"""
const DRAFTS = __DRAFTS__;
const NEWPROJECT = __NEWPROJECT__;
const CHOOSE = __CHOOSE__;
__HARNESS__
put("setInterval", () => 1);
put("clearInterval", () => {});
put("matchMedia", () => ({matches: true}));
put("AbortSignal", {timeout: () => undefined});
put("fetch", async () => ({
  json: async () => ({folders: [], model: "m1", effort: "high", models: {m1: "M1"}, efforts: ["high"], items: []}),
}));

// 1. Tab 1 saves an active New Project draft and an active Quick Question draft.
const s1 = makeStorage();
const {mod: tab1} = await loadDrafts("dlg-tab1", s1);
await tab1.ready;
await drain();
const w1 = s1.getItem("agents-window");
const npDraft1 = {title: "Secret App", folder: "", fresh: true, name: "secret-app", purpose: "Tab 1 plan", model: "m1", effort: "high"};
const consultDraft1 = {text: "Tab 1 question", tongue: {pairs: [], own: 0, failed: ""}};
tab1.write("new-project", npDraft1);
tab1.write("consult/host/room1", consultDraft1);

// 2. Tab 2 is duplicated from Tab 1; open both dialogs immediately before ready resolves.
const s2 = makeStorage({...s1}), pageListeners = [];
const {mod: tab2, url: tab2Url} = await loadDrafts("dlg-tab2", s2, pageListeners);
const npMod = await import(moduleUrl(NEWPROJECT.replace('"./drafts.js"', JSON.stringify(tab2Url))));
const consultMod = await import(moduleUrl(`
import {all as written, ready as gathered, write} from ${JSON.stringify(tab2Url)};
export const temps = new Map(), went = [], buttons = [];
let space = "host";
const sheet = {open: true};
const tr = (s, ...v) => s.reduce((a, b, i) => a + v[i - 1] + b);
const say = s => s, esc = s => String(s), face = () => "", empty = s => s;
const projects = {host: "Agent Hub"}, makers = {claude: "Claude", neon: "Gemini", codex: "Codex"};
const patience = () => undefined, providerState = () => "Signed in", checkProviders = async () => {}, propose = () => {};
const post = async () => ({models: ["Codex"], timeout: 600});
const uid = () => "new-room-id", go = p => went.push(p);
const modal = (_title, html) => {
  buttons.length = 0;
  for (const m of html.matchAll(/data-model="([^"]+)"/g)) buttons.push({dataset: {model: m[1]}, onclick: null});
};
const panel = {querySelectorAll: sel => sel === "[data-model]" ? buttons : []};
${CHOOSE}
export {chooseAgent};
`));

const field = () => ({value: "", required: false, disabled: false, focus() {}, setCustomValidity() {}});
const fMap = {title: field(), folder: field(), name: field(), purpose: field(), model: field(), effort: field()};
const fields = Object.assign(Object.values(fMap), fMap);
const dummy = () => ({hidden: false, textContent: "", replaceWith() {}, onclick: null});
const form = {isConnected: true, elements: fields, querySelector: dummy, addEventListener() {}, oninput: null, onsubmit: null};
const npPanel = {
  replaceChildren() {},
  querySelector: sel => sel === "#projectForm" ? form : {innerHTML: "", querySelectorAll: () => []},
};
const sheet = {open: true, addEventListener() {}};
let npRendered = false;
const npModal = (_title, html) => {
  if (!html.includes('id="projectForm"')) return;
  npRendered = true;
  fMap.title.value = /name="title"[^>]*value="([^"]*)"/.exec(html)?.[1] ?? "";
  fMap.name.value = /name="name"[^>]*value="([^"]*)"/.exec(html)?.[1] ?? "";
  fMap.purpose.value = /<textarea[^>]*>([^<]*)<\/textarea>/.exec(html)?.[1] ?? "";
  fMap.folder.value = "";
  fMap.model.value = "m1";
  fMap.effort.value = "high";
};

const npDone = npMod.newProject({modal: npModal, sheet, panel: npPanel, toast: () => {}, guarded: fn => fn, filed: () => {}});
const caDone = consultMod.chooseAgent();
await drain();

// Before ready resolves, neither dialog may have read Tab 1's drafts or exposed buttons that delete them.
if (npRendered) {
  fMap.title.value = "Tab 2 overwrite";
  form.oninput?.();
}
for (const [type, fn] of docListeners) if (type === "visibilitychange") fn();
for (const [type, fn] of pageListeners) if (type === "pagehide") fn();
if (consultMod.buttons[0]?.onclick) consultMod.buttons[0].onclick();
await drain();
const beforeReady = {
  npRendered,
  caRendered: consultMod.buttons.length > 0,
  tab1Np: stored(w1, "new-project"),
  tab1Consult: stored(w1, "consult/host/room1"),
};

// After ready resolves, Tab 2 opens both dialogs cleanly under its own new window id.
await advance(300);
await Promise.all([tab2.ready, npDone, caDone]);
await drain();
const w2 = s2.getItem("agents-window");
const npInitialInTab2 = {title: fMap.title.value, purpose: fMap.purpose.value};
fMap.title.value = "Tab 2 project";
form.oninput();
for (const [type, fn] of docListeners) if (type === "visibilitychange") fn();
consultMod.buttons[0].onclick();
await drain();
const afterReady = {
  sameWindow: w2 === w1,
  npRendered,
  npInitialInTab2,
  tab1Np: stored(w1, "new-project"),
  tab2NpTitle: stored(w2, "new-project")?.title ?? null,
  tab1Consult: stored(w1, "consult/host/room1"),
  tab2ConsultDraft: consultMod.temps.get("new-room-id")?.draft ?? null,
};

console.log(JSON.stringify({beforeReady, afterReady}));
"""


def _data_url(source):
    return "data:text/javascript;base64,"+base64.b64encode(source.encode()).decode()


def _drafts_source():
    source = (STATIC/"drafts.js").read_text()
    assert '"./prompts.js"' in source
    return source.replace('"./prompts.js"', json.dumps(_data_url("export const tongueOf=()=>null;")))


def _newproject_source():
    source = (STATIC/"newproject.js").read_text()
    stubs = {
        '"./lang.js"': "export const say=s=>s,tr=(s,...v)=>s.reduce((a,b,i)=>a+v[i-1]+b),zh=tr;",
        '"./ui.js"': 'export const answer=async p=>(await p).json(),esc=s=>String(s),opt=v=>v,when=()=>"";',
        '"./dictation.js"': "export const dictation=()=>({current:()=>false,start(){},stop(){}});",
        '"./prompts.js"': 'export const gate=()=>({renew(){}}),promptSwitch=()=>[],tongue=({kept})=>({kept:kept||{pairs:[],own:0,failed:""},turned(){},wanted:()=>false,ready:async()=>{},words:()=>"",said:()=>""});',
        '"./targets.js"': 'export const targets=[{id:"host",name:"Host"}];',
    }
    for name, code in stubs.items():
        assert name in source, name
        source = source.replace(name, json.dumps(_data_url(code)))
    assert '"./drafts.js"' in source
    return source


def _choose_block():
    source = (STATIC/"ultra.js").read_text()
    start = source.index("async function chooseAgent(){")
    end = source.index("async function release(t){", start)
    return source[start:end]


class DraftTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_form_key_follows_exact_fields_and_survives_reload(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod}=await loadDrafts("a",makeStorage());
await mod.ready;
put("FormData",class{constructor(form){return [["title",form.elements.title.value]];}});
const form=()=>({elements:{title:{value:""}},querySelectorAll:()=>[],addEventListener(k,fn){this.edit=fn;}});
const a=form(),b=form(),one=mod.formDraft(a,"new-plan");
a.elements.title.value="Check";a.edit();
const before=one.snapshot(),key=one.creationKey(),two=mod.formDraft(b,"new-plan");
if(!key||two.creationKey()!==key||!two.found||one.found)throw Error("lost retry");
const title=b.elements.title.value;
b.elements.title.value="Next";b.edit();
const changed=two.creationKey();
if(!changed||changed===key)throw Error("stale key");
two.sent();
mod.write("decide/1",{words:"Later"});
console.log(JSON.stringify([JSON.parse(before),title,two.snapshot(),mod.all("new-plan")]));
"""
        self.assertEqual(self._run_node(script), [{"title": "Check"}, "Check", "null", []])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_closed_tabs_after_wall_clock_rollback(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const first=makeStorage(),second=makeStorage(),place="chat/host";
const {mod:a}=await loadDrafts("a",first);
await a.ready;
const {mod:b}=await loadDrafts("b",second);
await b.ready;
now+=180000;
a.write(place,{text:"Earlier"});
now-=180000;
b.write(place,{text:"Later"});
for(const tab of [first,second])held.delete("agents-unsent/"+tab["agents-window"]);
const {mod:c}=await loadDrafts("c",makeStorage());
await c.ready;
console.log(JSON.stringify([c.read(place).text,stored(first["agents-window"])?.text]));
"""
        self.assertEqual(self._run_node(script), ["Later", "Earlier"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_finished_answers_leave_no_draft_entries(self):
        source = _drafts_source()+"\nexport {saved};"
        script = "const DRAFTS = " + json.dumps(source) + ";\n" + HARNESS + r"""
const {mod:a}=await loadDrafts("a",makeStorage());
await a.ready;
for(let n=0;n<500;n++){
  const place="decide/"+n;
  a.write(place,{words:"Review"});
  a.forget(place);
}
console.log(JSON.stringify([a.saved.size,a.all("decide/").length]));
"""
        self.assertEqual(self._run_node(script), [0, 0])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sending_forms_keeps_later_drafts_from_closed_tabs(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod:a}=await loadDrafts("a",makeStorage());
await a.ready;
const session=makeStorage(),{mod:b}=await loadDrafts("b",session);
await b.ready;
const places=["new-plan","request","rule/new","task/map/A","new-project","decide/7"];
const forms=places.slice(0,3).map(place=>a.formDraft({addEventListener(){}},place));
await advance(5);
for(const place of places)b.write(place,{title:place});
const win=session.getItem("agents-window");
held.delete("agents-unsent/"+win);
for(const form of forms)form.sent();
for(const place of places.slice(3))a.forget(place);
await drain();
console.log(JSON.stringify(places.map(place=>stored(win,place)?.title)));
"""
        self.assertEqual(self._run_node(script), ["new-plan", "request", "rule/new", "task/map/A", "new-project", "decide/7"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_form_reload_only_clears_copies_passed_over(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const session=makeStorage(),other=makeStorage(),place="new-plan";
const {mod:b}=await loadDrafts("b",other);
await b.ready;
for(const [owner,at] of [["first",100],["second",200]])
  local.setItem("agents-unsent/"+owner+"/"+place,JSON.stringify({at,value:{title:owner}}));
const {mod:a}=await loadDrafts("a",session);
await a.ready;
b.write(place,{title:"Other"});
held.delete("agents-unsent/"+session["agents-window"]);
await advance(5);
const {mod:updated}=await loadDrafts("updated",session);
await updated.ready;
held.delete("agents-unsent/"+other["agents-window"]);
const title=updated.read(place).title;
updated.forget(place);
await drain();
console.log(JSON.stringify([title,stored("first",place),stored(other["agents-window"],place)]));
"""
        self.assertEqual(self._run_node(script), ["second", None, {"title": "Other"}])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_reload_never_substitutes_older_bytes_with_identical_metadata(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const session=makeStorage(),{mod}=await loadDrafts("first",session);
await mod.ready;
const c=makeComposer(),photo=body=>new File([body],"photo.png",{lastModified:1});
c.bind(mod.chatDraft("chat/host",c.text,c));await drain();
c.images.set([photo("old")]);await drain();
idb.set=()=>{throw new DOMException("full","QuotaExceededError");};
c.images.set([photo("new")]);await drain();
held.delete("agents-unsent/"+session.getItem("agents-window"));
const {mod:next}=await loadDrafts("reload",session), after=makeComposer();
await next.ready;
after.bind(next.chatDraft("chat/host",after.text,after));await drain();
console.log(JSON.stringify([after.images.restored.length,after.images.missing.map(f=>f.name)]));
"""
        self.assertEqual(self._run_node(script), [0, ["photo.png"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_reload_restores_request_number_and_both_files(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod}=await loadDrafts("one",makeStorage());
await mod.ready;
const files=["a.txt","b.txt"].map(name=>new File(["text"],name));
idb.set("tray",files);
mod.write("chat/map",{text:"Review",number:"first",box:"tray",files:files.map(({name,size})=>({name,size}))});
const c=makeComposer();
c.bind(mod.chatDraft("chat/map",c.text,c));
await drain();
console.log(JSON.stringify([c.number.get(),c.images.list().map(f=>f.name)]));
"""
        self.assertEqual(self._run_node(script), ["first", ["a.txt", "b.txt"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_inherit_skips_draft_changed_after_lock_snapshot(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
let finish;
locks.query=()=>new Promise(resolve=>{finish=resolve;});
const key="agents-unsent/other/chat/host";
const write=text=>local.setItem(key,JSON.stringify({at:now,value:{text}}));
write("Old");
const {mod}=await loadDrafts("one",makeStorage());
await drain();
write("New");
finish({held:[]});
await mod.ready;
console.log(JSON.stringify([mod.read("chat/host"),stored("other")]));
"""
        self.assertEqual(self._run_node(script), [None, {"text": "New"}])

    def _run_node(self, script):
        run = subprocess.run([shutil.which("node"), "--input-type=module", "-"], input=script, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_forget_only_clears_older_copies_of_this_chat(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod}=await loadDrafts("one",makeStorage());
await mod.ready;
const save=(chat,box)=>{
  local.setItem("agents-unsent/closed/chat/"+chat,JSON.stringify({at:now,value:{box}}));
  idb.set(box,[{name:box}]);
};
save("host","one");
save("map","two");
mod.forget("chat/host");
await drain();
console.log(JSON.stringify([stored("closed"),stored("closed","chat/map"),[...idb.keys()]]));
"""
        self.assertEqual(self._run_node(script), [None, {"box": "two"}, ["two"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_forget_spares_tab_opened_after_lock_snapshot(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod}=await loadDrafts("one",makeStorage());
await mod.ready;
let finish;
locks.query=()=>new Promise(resolve=>{finish=resolve;});
mod.forget("chat/host");
// The lock list is already fixed, but its reply has not arrived.
local.setItem("agents-unsent/new/chat/host",JSON.stringify({at:now,value:{text:"Next"}}));
finish({held:[]});
await drain();
console.log(JSON.stringify(stored("new")));
"""
        self.assertEqual(self._run_node(script), {"text": "Next"})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_upgrade_keeps_chat_names_ending_in_own(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const s=makeStorage({"agents-draft-my":"First","agents-draft-my-own":"Second",
  "agents-draft-my-own-own":'{"pairs":[]}',"agents-draft-one-own":"Third"});
const {mod}=await loadDrafts("upgrade",s);
await mod.ready;
console.log(JSON.stringify([mod.read("chat/my"),mod.read("chat/my-own"),mod.read("chat/one-own"),
  mod.read("chat/my-own-own"),Object.keys(s).filter(k=>k!=="agents-window")]));
"""
        self.assertEqual(self._run_node(script), [
            {"text": "First", "files": [], "own": None},
            {"text": "Second", "files": [], "own": {"pairs": []}},
            {"text": "Third", "files": [], "own": None}, None, []])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_upgrade_with_copied_tab_and_full_browser_storage(self):
        script = r"""
const DRAFTS = __DRAFTS__;
__HARNESS__
held.add("agents-unsent/first");
local.setItem("agents-unsent/first/chat/host",JSON.stringify({at:1,value:{text:"First window"}}));
const s=makeStorage({"agents-window":"first","agents-draft-host":"Earlier draft",
  "agents-draft-host-own":'{"pairs":[]}',"agents-new-project":'{"name":"Test project"}',
  "agents-decide":JSON.stringify([["1",{words:"One"}],["2",{words:"Two"}]])});
const putItem=local.setItem;
local.setItem=function(k,v){
  if(!k.startsWith("agents-unsent/first/")&&!k.endsWith("/decide/1"))throw new DOMException("full","QuotaExceededError");
  putItem.call(this,k,v);
};
const {mod}=await loadDrafts("upgrade",s);
await advance(500);
await mod.ready;
const c=makeComposer(), draft=mod.chatDraft("chat/host",c.text,c);
c.bind(draft);
await drain();
const result={first:stored("first").text,shown:c.text.value,backup:s.getItem("agents-draft-host"),
  project:mod.read("new-project")?.name,second:mod.read("decide/2")?.words,
  pending:JSON.parse(s.getItem("agents-decide")),full:!mod.kept()};
local.setItem=putItem;
result.saved=mod.kept();
result.restored=stored(s.getItem("agents-window"))?.text;
result.left=Object.keys(s).filter(k=>k!=="agents-window");
console.log(JSON.stringify(result));
"""
        result = self._run_node(script.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source())))
        self.assertEqual(result, dict(first="First window", shown="Earlier draft", backup="Earlier draft",
                                      project="Test project", second="Two", pending=[["2", {"words":"Two"}]],
                                      full=True, saved=True, restored="Earlier draft", left=[]))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_only_fully_saved_files_in_this_window_can_survive_retry(self):
        script = r"""
const DRAFTS = __DRAFTS__;
__HARNESS__
const s=makeStorage(), {mod}=await loadDrafts("retry",s), c=makeComposer();
const draft=mod.chatDraft("chat/host",c.text,c);
c.bind(draft);
await mod.ready;await drain();
const photo=()=>new File(["png"],"p.png",{lastModified:1});
const safe=()=>draft.filesKept(),check={};
c.images.set([photo()]);
check.pending=safe();
await drain();
check.saved=safe();
const next=photo();
c.images.set([next]);
check.replacing=safe();
await drain();
const win=s.getItem("agents-window");
check.replaced=safe()&&idb.get(stored(win).box)[0]===next;
s.setItem("agents-window","other");check.other=safe();
s.setItem("agents-window",win);
const huge=new File(["pdf"],"huge.pdf");
Object.defineProperty(huge,"size",{value:64*1024*1024});
c.images.set([huge]);await drain();check.exact=safe();
c.images.set([next,huge]);await drain();check.partial=safe();
c.images.set([next]);await drain();check.fits=safe();
const putFile=idb.set;
idb.set=()=>{throw new DOMException("full","QuotaExceededError");};
c.images.set([photo()]);await drain();check.full=safe();
idb.set=putFile;
draft.save(true);await drain();check.retry=safe();
local.removeItem("agents-unsent/"+win+"/chat/host");check.missing=safe();
console.log(JSON.stringify(check));
"""
        result = self._run_node(script.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source())))
        self.assertEqual(result, dict(pending=False, saved=True, replacing=False, replaced=True, other=False,
                                      exact=True, partial=False, fits=True, full=False, retry=True, missing=False))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_copied_tab_does_not_steal_or_delete_the_first_tabs_draft(self):
        code = DUPLICATE_SCRIPT.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source()))
        out = self._run_node(code)

        tab1 = out["beforeDup"]
        self.assertEqual(tab1["text"], "tab 1 words")
        self.assertEqual(tab1["files"], [{"name": "photo.png", "size": 11}])
        self.assertTrue(tab1["box"])

        self.assertEqual(out["dupBeforeReady"], {"text": "", "expected": None, "box1": ["photo.png"]})
        self.assertEqual(out["dupAfterReady"], {"sameWindow": False, "text": "", "expected": None, "draft2": None, "box1": ["photo.png"]})
        self.assertEqual(out["bothStored"], {"sameBox": False, "box1": ["photo.png"], "box2": ["other.png"]})
        self.assertEqual(out["afterTab2Sent"], {"draft1": tab1, "draft2": None, "box1": ["photo.png"], "box2": None})

        self.assertEqual(out["afterEarlyCalls"], {"draft1": tab1, "box1": ["photo.png"]})
        self.assertEqual(out["afterTab3Ready"]["sameWindow"], False)
        self.assertEqual(out["afterTab3Ready"]["draft1"], tab1)
        self.assertEqual(out["afterTab3Ready"]["draft3"], {"text": "early tab 3", "number": "", "files": []})
        self.assertEqual(out["afterTab3Ready"]["box1"], ["photo.png"])

        self.assertEqual(out["afterReload"], {
            "sameWindow": True, "text": "tab 1 words", "restored": ["photo.png"], "missing": [], "box1": ["photo.png"], "draft1": tab1,
        })
        self.assertEqual(out["afterInherit"], {
            "text": "tab 1 words", "restored": ["photo.png"], "missing": [], "oldDraft": None, "sameBox": True,
        })
        self.assertEqual(out["afterInheritSent"], {"draft4": None, "box1": None})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_slow_or_background_copied_tab_gets_its_own_name_when_ready_times_out(self):
        code = TIMEOUT_SCRIPT.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source()))
        out = self._run_node(code)

        tab1 = out["draft1"]
        self.assertEqual(out["bgAtTimeout"], {
            "sameWindow": False, "holdsOwn": True, "text": "", "expected": None, "draft2": None, "box1": ["photo.png"],
        })
        self.assertEqual(out["bgAfterSent"], {
            "windowStable": True, "sameBox": False, "draft1": tab1, "draft2": None, "box1": ["photo.png"], "box2": None,
        })
        self.assertEqual(out["slowResult"], {
            "sameWindow": False, "windowStable": True, "ghostLock": False, "holdsOwn": True, "text": "",
        })
        self.assertEqual(out["noLocks"], {"sameWindow": True, "draft": tab1})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_new_project_and_quick_question_wait_for_ready_before_touching_drafts(self):
        code = (EARLY_DIALOGS_SCRIPT
                .replace("__HARNESS__", HARNESS)
                .replace("__DRAFTS__", json.dumps(_drafts_source()))
                .replace("__NEWPROJECT__", json.dumps(_newproject_source()))
                .replace("__CHOOSE__", json.dumps(_choose_block())))
        out = self._run_node(code)

        np1 = {"title": "Secret App", "folder": "", "fresh": True, "name": "secret-app", "purpose": "Tab 1 plan", "model": "m1", "effort": "high"}
        consult1 = {"text": "Tab 1 question", "tongue": {"pairs": [], "own": 0, "failed": ""}}
        self.assertEqual(out["beforeReady"], {"npRendered": False, "caRendered": False, "tab1Np": np1, "tab1Consult": consult1})
        self.assertEqual(out["afterReady"], {
            "sameWindow": False, "npRendered": True, "npInitialInTab2": {"title": "", "purpose": ""},
            "tab1Np": np1, "tab2NpTitle": "Tab 2 project", "tab1Consult": consult1, "tab2ConsultDraft": "",
        })

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sending_keeps_another_tabs_closed_chat_draft(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const {mod:a}=await loadDrafts("a",makeStorage());
await a.ready;
const session=makeStorage(),{mod:b}=await loadDrafts("b",session);
await b.ready;
const first=makeComposer(),second=makeComposer();
const draft=a.chatDraft("chat/host",first.text,first);
first.bind(draft);
second.bind(b.chatDraft("chat/host",second.text,second));
await drain();
second.text.value="Later";
second.images.set([new File(["notes"],"notes.txt")]);
await drain();
const win=session.getItem("agents-window");
held.delete("agents-unsent/"+win);
first.text.value="Now";
draft.save();
first.text.value="";
draft.sent();
await drain();
const left=stored(win);
console.log(JSON.stringify([a.read("chat/host"),left?.text,boxNames(left?.box)]));
"""
        self.assertEqual(self._run_node(script), [None, "Later", ["notes.txt"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_update_with_own_draft_keeps_other_tabs_file(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const session=makeStorage(), other=makeStorage();
const {mod:a}=await loadDrafts("a",session);
await a.ready;
const {mod:b}=await loadDrafts("b",other);
await b.ready;
const file=makeComposer();
file.bind(b.chatDraft("chat/host",file.text,file));
await drain();
file.images.set([new File(["notes"],"notes.txt")]);
await drain();
a.write("chat/host",{text:"Send this",files:[]});
held.delete("agents-unsent/"+session["agents-window"]);
await advance(200000);
const {mod:updated}=await loadDrafts("updated",session);
await updated.ready;
const own=makeComposer(),draft=updated.chatDraft("chat/host",own.text,own);
own.bind(draft);
await drain();
const sent=own.text.value;
held.delete("agents-unsent/"+other["agents-window"]);
own.text.value="";
draft.sent();
await drain();
const left=stored(other["agents-window"]);
console.log(JSON.stringify([sent,boxNames(left?.box)]));
"""
        self.assertEqual(self._run_node(script), ["Send this", ["notes.txt"]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_closed_tab_keeps_its_unsure_send_when_another_draft_is_sent(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
for(const [owner,at] of [["first",100],["second",200]])
  local.setItem("agents-unsent/"+owner+"/chat/host",JSON.stringify({at,value:{text:owner,files:[],number:owner+"-id"}}));
const {mod:a}=await loadDrafts("a",makeStorage());
await a.ready;
const c=makeComposer(),draft=a.chatDraft("chat/host",c.text,c);
c.bind(draft);
await drain();
const sent=c.text.value;
c.text.value="";
draft.sent();
await drain();
console.log(JSON.stringify([sent,stored("first")?.number,stored("second")]));
"""
        self.assertEqual(self._run_node(script), ["second", "first-id", None])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_inherited_chat_clears_only_identical_copies_after_update(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
for(const [owner,at] of [["first",100],["copy",150],["second",200]])
  local.setItem("agents-unsent/"+owner+"/chat/host",JSON.stringify({at,value:{text:owner==="copy"?"second":owner,files:[]}}));
const session=makeStorage(),{mod:a}=await loadDrafts("a",session);
await a.ready;
held.delete("agents-unsent/"+session["agents-window"]);
const {mod:b}=await loadDrafts("b",session);
await b.ready;
const c=makeComposer(),draft=b.chatDraft("chat/host",c.text,c);
c.bind(draft);
await drain();
const sent=c.text.value;
c.text.value="";
draft.sent();
await drain();
console.log(JSON.stringify([sent,stored("first")?.text,stored("copy"),stored("second"),b.read("chat/host")]));
"""
        self.assertEqual(self._run_node(script), ["second", "first", None, None, None])

    def _picker_case(self, case):
        script = r"""
        const put = (name, value) => Object.defineProperty(globalThis, name, {value, configurable: true, writable: true});
        if (!globalThis.crypto?.randomUUID) put("crypto", {randomUUID: (await import("node:crypto")).randomUUID});
        if (!globalThis.File) put("File", class File {
          constructor(parts, name, opts = {}) {
            this.name = name; this.type = opts.type || ""; this.lastModified = opts.lastModified || 0;
            this._data = parts.join(""); this.size = this._data.length;
          }
          async arrayBuffer() { return new TextEncoder().encode(this._data).buffer; }
        });
        put("setTimeout", () => 1);
        put("clearTimeout", () => {});
        const mem = (init = {}) => Object.assign(Object.create({
          getItem(k) { return Object.hasOwn(this, k) ? this[k] : null; },
          setItem(k, v) { this[k] = String(v); },
          removeItem(k) { delete this[k]; },
        }), init);
        const local = mem(), session = mem(), idb = new Map();
        put("localStorage", local);
        put("sessionStorage", session);
        put("navigator", {});
        put("addEventListener", () => {});
        const elem = (tag = "") => {
          const el = {tag, className: "", type: "", title: "", alt: "", src: "", textContent: "", hidden: false, disabled: false,
            checked: false, value: "", max: 0, dataset: {}, children: [],
            append(...a) { this.children.push(...a); }, replaceChildren(...a) { this.children = a; },
            setAttribute() {}, addEventListener() {}, contains() { return false; }, querySelectorAll() { return []; }, click() {}};
          if (tag === "canvas") {
            el.width = 0; el.height = 0;
            el.getContext = () => ({imageSmoothingQuality: "", drawImage() {}, fillRect() {}});
            el.toBlob = (cb, fmt) => cb({type: fmt, size: 100, data: "data:image/png;base64,iVBOR"});
          }
          return el;
        };
        let seq = 0;
        put("document", {documentElement: {dataset: {hub: "agents"}, lang: "en", classList: {remove() {}}}, createElement: elem});
        URL.createObjectURL = () => "blob:" + ++seq;
        URL.revokeObjectURL = () => {};
        put("Image", class { constructor() { this.naturalWidth = 64; this.naturalHeight = 64; } decode() { return Promise.resolve(); } });
        put("FileReader", class { readAsDataURL(b) { this.result = b.data; this.onload(); } });
        put("indexedDB", {
          open() {
            const store = {
              get(k) { return {result: idb.get(k)}; },
              put(v, k) { idb.set(k, v); return {result: k}; },
              delete(k) { idb.delete(k); return {result: undefined}; },
            };
            const db = {
              createObjectStore() {},
              close() {},
              transaction() {
                const work = {objectStore: () => store, oncomplete: null, onerror: null, onabort: null};
                queueMicrotask(() => work.oncomplete?.());
                return work;
              },
            };
            const ask = {result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null};
            queueMicrotask(() => { ask.onupgradeneeded?.(); ask.onsuccess?.(); });
            return ask;
          },
        });
        const drain = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };
        const {picker} = await import("./media.js");
        const makeTab = async tag => {
          const {chatDraft, read, ready} = await import("./drafts.js?" + tag);
          const choose = elem("button"), input = elem("input"), tray = elem("div"), original = elem("input"), scale = elem("select"), mode = elem("div");
          scale.value = "512"; input.files = [];
          const form = {...elem("form"), querySelector: s => ({".choose-image": choose, "input[type=file]": input, ".attachment-tray": tray, ".original input": original, ".review-scale": scale, ".review-mode": mode})[s]};
          let draft = null, p = null;
          const hints=[];
          p = picker(form, elem("div"), m => hints.push(m), () => { draft?.save(); p?.update(true, false); }, globalThis.transfer || (async f => ({id: "u1", name: f.name})));
          p.update(true, false);
          let num = "";
          const text = {value: "", dispatchEvent(e) { if (e.type === "input") draft?.save(); }};
          const warnings=[];
          draft = chatDraft("chat/host", text, {warn:m=>warnings.push(m), images: p, number: {get: () => num, set: v => { num = v; }}});
          await ready;
          await p.settled();
          await drain();
          return {p, input, tray, draft, read, original, text, warnings, hints};
        };

        """ + case
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            for name in ("drafts.js", "media.js", "uploads.js"):
                shutil.copy(STATIC/name, root/name)
            (root/"lang.js").write_text('export const english=true,called=s=>s,downloadName=s=>s,many=(n,a,b)=>n===1?a:b,say=s=>s,tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),formats={exact:{format:()=>""}};')
            page_words(root)
            (root/"prompts.js").write_text("export const tongueOf=()=>null;")
            (root/"run.mjs").write_text(script)
            run = subprocess.run([shutil.which("node"), "run.mjs"], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_five_pictures_keep_exact_pixels_and_explain_the_extra_file(self):
        out = self._picker_case("""
        let index=-1;
        put("createImageBitmap",async()=>({width:64,height:64,close(){},decoded:true}));
        document.createElement=tag=>{
          const el=elem(tag);
          if(tag==="canvas"){
            const n=++index;
            const ctx={drawImage(img){this.changed=img.decoded&&n===1;},clearRect(){},
              getImageData(){return {data:new Uint8ClampedArray([4,5,6,this.changed?0:255])};}};
            el.getContext=()=>ctx;
            el.toBlob=(cb,type,q)=>cb({type,size:type==="image/png"?60000:n===2?70000:40000,data:type});
          }
          return el;
        };
        const t=await makeTab("one");
        t.input.files=Array.from({length:5},(_,i)=>new File([String(i)],i+".png",{type:"image/png"}));
        await t.input.onchange();await drain();
        const first=[t.p.values(),t.p.files().length,t.p.list().length,t.hints.at(-1)];
        const r=await makeTab("two");
        console.log(JSON.stringify([first,r.p.whole(),r.p.files().length,r.p.list().length]));
        """)
        first, *rest = out
        self.assertEqual(first[:3], [["image/webp", "image/png", "image/png", "image/webp"], 1, 5])
        self.assertIn("4", first[3])
        self.assertEqual(rest, [True, 1, 5])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_mixed_pick_keeps_both_the_skip_and_original_file_warnings(self):
        out = self._picker_case("""
        const t=await makeTab("one");
        t.input.files=[new File([],"empty"),new File(["heic"],"photo.heic",{type:"image/heic"})];
        await t.input.onchange();await drain();
        console.log(JSON.stringify([t.hints.at(-1),t.p.files().length]));
        """)
        self.assertEqual(out[1], 1)
        self.assertIn("Empty file or folder skipped", out[0])
        self.assertIn("HEIC", out[0])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_extra_picture_cannot_be_added_again_as_an_inline_picture(self):
        out = self._picker_case("""
        const t=await makeTab("one"), photo=i=>new File([String(i)],i+".png",{type:"image/png"});
        t.input.files=[0,1,2,3,4].map(photo);
        await t.input.onchange();await drain();
        t.tray.children[0].children[0].onclick();
        t.input.files=[photo(4)];await t.input.onchange();await drain();
        const r=await makeTab("two");
        console.log(JSON.stringify([t.p.list().length,r.p.values().length,r.p.files().length,r.p.whole()]));
        """)
        self.assertEqual(out, [4, 3, 1, True])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_reload_does_not_change_a_reference_into_a_picture(self):
        out = self._picker_case("""
        const t=await makeTab("one"), photo=()=>new File(["photo"],"a.png",{type:"image/png"});
        t.input.files=[photo()];await t.input.onchange();t.p.accepted();
        t.input.files=[photo()];await t.input.onchange();
        t.tray.children[0].children[2].children[0].onclick();await drain();
        const r=await makeTab("two");
        console.log(JSON.stringify([t.p.references().length,r.p.references().length,r.p.values().length]));
        """)
        self.assertEqual(out, [1, 1, 0])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_full_phone_keeps_the_files_already_saved_and_warns(self):
        out = self._picker_case("""
        const t=await makeTab("one");
        t.input.files=[new File(["old"],"a.pdf")];
        await t.input.onchange();await drain();
        idb.set=()=>{throw new DOMException("full","QuotaExceededError");};
        t.text.value="unsent";t.input.files=[new File(["new"],"a.pdf")];
        await t.input.onchange();await drain();
        const r=await makeTab("two");
        const files=await Promise.all(r.p.list().map(f=>f instanceof File?f.text():"missing"));
        console.log(JSON.stringify([r.text.value,files,r.p.whole(),t.warnings.at(-1)]));
        """)
        self.assertEqual(out, ["unsent", ["old", "missing"], False, "full"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_reload_keeps_tab_backup_separate_from_a_closed_windows_draft(self):
        script = "const DRAFTS = " + json.dumps(_drafts_source()) + ";\n" + HARNESS + r"""
const session=makeStorage(),place="chat/host";
const {mod}=await loadDrafts("own",session);
await mod.ready;
const win=session["agents-window"],write=local.setItem;
local.setItem=()=>{throw new DOMException("full","QuotaExceededError");};
mod.write(place,{text:"This window",files:[],number:"first"});
local.setItem=write;
local.setItem("agents-unsent/other/"+place,JSON.stringify({at:now,value:{text:"Other window"}}));
held.delete("agents-unsent/"+win);
const {mod:next}=await loadDrafts("reload",session),c=makeComposer();
await next.ready;
c.bind(next.chatDraft(place,c.text,c));
await drain();
console.log(JSON.stringify([c.text.value,c.number.get(),stored("other")?.text]));
"""
        self.assertEqual(self._run_node(script), ["This window", "first", "Other window"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_failed_digest_keeps_the_saved_picture_for_reload(self):
        out = self._picker_case("""
        const t=await makeTab("one");
        t.input.files=[new File(["picture"],"camera.png",{type:"image/png"})];
        await t.input.onchange();await drain();
        const original=crypto;
        put("crypto",{randomUUID:()=>original.randomUUID(),subtle:{digest:async()=>{throw Error("busy");}}});
        const r=await makeTab("two");
        put("crypto",original);
        const again=await makeTab("three");
        console.log(JSON.stringify([r.p.whole(),again.p.whole(),again.p.values().length,again.p.files().length]));
        """)
        self.assertEqual(out, [False, True, 1, 0])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_restoring_a_preview_never_uploads_original_on_decode_failure(self):
        out = self._picker_case("""
        const sent=[];
        globalThis.transfer=async f=>{sent.push(f.name);return {id:"one",name:f.name};};
        const t=await makeTab("one");
        t.input.files=[new File(["original"],"camera.jpg",{type:"image/jpeg"})];
        await t.input.onchange();await drain();
        const decode=Image.prototype.decode;
        Image.prototype.decode=async()=>{throw Error("decoder busy");};
        const r=await makeTab("two");
        Image.prototype.decode=decode;
        const again=await makeTab("three");
        console.log(JSON.stringify([t.p.values().length,r.p.whole(),sent,again.p.values().length]));
        """)
        self.assertEqual(out, [1, False, [], 1])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_words_stay_in_the_tab_when_local_storage_is_full(self):
        out = self._picker_case("""
        const t=await makeTab("one");
        t.text.value="old";t.draft.save();
        local.setItem=()=>{throw new DOMException("full","QuotaExceededError");};
        t.text.value="new words";t.draft.save();
        const r=await makeTab("two");
        console.log(JSON.stringify([r.text.value,t.warnings.at(-1)]));
        """)
        self.assertEqual(out, ["new words", "text"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_same_pick_once_and_upload_receipt_survives_reload(self):
        out = self._picker_case("""
        const requests=[];
        globalThis.transfer=async(f,signal,progress,key,check)=>{
          requests.push([key,check]);
          return {id:"one",name:f.name};
        };
        const t=await makeTab("one");
        const file=()=>new File(["data"],"same.pdf",{lastModified:1});
        t.text.value="words from voice";t.input.files=[file(),file()];
        await t.input.onchange();await drain();
        const r=await makeTab("two");
        r.p.reupload();await drain();
        const edited=await makeTab("three");
        console.log(JSON.stringify([edited.text.value,edited.p.list().length,edited.p.whole(),requests]));
        """)
        self.assertEqual(out[:3], ["words from voice", 1, True])
        first, again, edited, reload = out[3]
        self.assertTrue(first[0])
        self.assertEqual([first[1], again], [False, [first[0], True]])
        self.assertNotEqual(first[0], edited[0])
        self.assertEqual([edited[1], reload], [False, [edited[0], True]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_resizing_cannot_replace_another_missing_image(self):
        out = self._picker_case("""
        const t=await makeTab("one"), file=new File(["x"],"photo.png",{type:"image/png"});
        t.input.files=[file];
        await t.input.onchange();
        t.p.restore([], [{name:file.name,size:file.size}]);
        t.original.checked=true;
        await t.original.onchange();
        console.log(JSON.stringify([t.p.whole(),t.p.list().length]));
        """)
        self.assertEqual(out, [False, 2])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_distinct_files_with_equal_metadata_both_enter_tray(self):
        out = self._picker_case("""
        const t=await makeTab("one");
        const file=v=>new File([v],"a.pdf",{lastModified:1});
        const a=file("a"),b=file("b");
        t.input.files=[a,b];
        await t.input.onchange();
        await drain();
        console.log(JSON.stringify(t.p.list().map(f=>f===a?"a":f===b?"b":"other")));
        """)
        self.assertEqual(out, ["a", "b"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_one_saved_file_cannot_cover_two_after_reload(self):
        for size in (1, 64*1024*1024):
            with self.subTest(size=size):
                out = self._picker_case("const size="+str(size)+";"+"""
                const t=await makeTab("one");
                const file=(size,lastModified)=>Object.defineProperty(new File(["a"],"a.pdf",{lastModified}),"size",{value:size});
                t.input.files=[file(64*1024*1024,1),file(size,2)];
                await t.input.onchange();
                await drain();
                const r=await makeTab("two");
                console.log(JSON.stringify([r.p.whole(),r.p.list().map(f=>f instanceof File)]));
                """)
                self.assertEqual(out, [False, [True, False]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_readding_missing_attachment_with_same_size_saves_to_indexeddb(self):
        out = self._picker_case(r"""
        const bytes = "x".repeat(50);
        const t1 = await makeTab("1");
        t1.input.files = [new File([bytes], "photo.png", {type: "image/png", lastModified: 100})];
        await t1.input.onchange();
        await drain();
        const box1 = t1.read("chat/host")?.box;
        const savedFirst = idb.get(box1)?.map(f => f.name) ?? null;
        idb.clear();

        // Reload after IndexedDB eviction puts a plain {name,size} placeholder in media.js gone.
        const t2 = await makeTab("2");
        const box2 = t2.read("chat/host")?.box;
        const afterEvict = {
          sameBox: box2 === box1,
          idbHas: idb.has(box2),
          goneListed: t2.p.list().map(f => ({name: f.name, size: f.size, isFile: f instanceof File})),
        };

        // Re-adding photo.png with the same name and size without clicking remove first must save to IndexedDB.
        t2.input.files = [new File([bytes], "photo.png", {type: "image/png", lastModified: 100})];
        await t2.input.onchange();
        await drain();
        const afterReadd = {
          idbNames: idb.get(box2)?.map(f => f.name) ?? null,
          idbIsFile: idb.get(box2)?.every(f => f instanceof File) ?? false,
        };

        // Second reload restores the real File from IndexedDB with nothing missing.
        const t3 = await makeTab("3");
        const afterSecondReload = {
          restored: t3.p.list().map(f => ({name: f.name, size: f.size, isFile: f instanceof File})),
          whole: t3.p.whole(),
        };
        console.log(JSON.stringify({savedFirst, afterEvict, afterReadd, afterSecondReload}));
        """)
        self.assertEqual(out["savedFirst"], ["photo.png"])
        self.assertEqual(out["afterEvict"], {"sameBox": True, "idbHas": False, "goneListed": [{"name": "photo.png", "size": 50, "isFile": False}]})
        self.assertEqual(out["afterReadd"], {"idbNames": ["photo.png"], "idbIsFile": True})
        self.assertEqual(out["afterSecondReload"], {"restored": [{"name": "photo.png", "size": 50, "isFile": True}], "whole": True})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_indexeddb_recovers_from_hung_blocked_and_aborted_connections(self):
        script = r"""
        const DRAFTS = __DRAFTS__;
        __HARNESS__

        let opens = 0, puts = 0, deletes = 0, mode = "ok", currentDb = null, lateReq = null, blockedReq = null;
        const makeDb = () => ({
          closed: false, failAbort: null,
          createObjectStore() {},
          close() { this.closed = true; },
          transaction() {
            const modeErr = this.failAbort;
            const store = {
              get(k) { return {result: idb.get(k), error: null}; },
              put(v, k) { puts++; if (!modeErr) idb.set(k, v); return {result: k, error: null}; },
              delete(k) { deletes++; if (!modeErr) idb.delete(k); return {result: undefined, error: null}; },
            };
            const work = {objectStore: () => store, error: null, oncomplete: null, onerror: null, onabort: null};
            if (modeErr === "hung") return work;
            queueMicrotask(() => {
              if (modeErr) {
                work.error = modeErr === "null" ? null : modeErr;
                work.onabort?.();
              } else {
                work.oncomplete?.();
              }
            });
            return work;
          },
        });
        put("indexedDB", {
          open() {
            opens++;
            const req = {result: null, error: null, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null};
            if (mode === "hang") { lateReq = req; return req; }
            if (mode === "blocked") { blockedReq = req; queueMicrotask(() => req.onblocked?.()); return req; }
            queueMicrotask(() => {
              const db = makeDb();
              currentDb = db;
              req.result = db;
              req.onupgradeneeded?.();
              req.onsuccess?.();
            });
            return req;
          },
        });

        // Like media.js, keep missing placeholders in list() on restore so save() sees them.
        const makeGoneComposer = () => {
          const c = makeComposer();
          c.images.restore = function(found, missing) {
            this.restored = found;
            this.missing = missing;
            this.set([...found, ...missing]);
          };
          return c;
        };

        const s1 = makeStorage();
        const {mod: tab1} = await loadDrafts("idb-tab1", s1);
        await tab1.ready;
        await drain();
        const c1 = makeGoneComposer(), d1 = tab1.chatDraft("chat/host", c1.text, c1);
        c1.bind(d1);
        await drain();
        c1.images.set([new File(["photo"], "photo.png")]);
        await drain();
        const w1 = s1.getItem("agents-window");
        const b1 = stored(w1)?.box;

        // 1. A slow open finishing at 20 s (within the 30 s limit) still restores the intact attachment.
        held.delete("agents-unsent/" + w1);
        mode = "hang";
        const sSlow = makeStorage({"agents-window": w1});
        const {mod: tabSlow} = await loadDrafts("idb-slow", sSlow);
        const cSlow = makeGoneComposer(), dSlow = tabSlow.chatDraft("chat/host", cSlow.text, cSlow);
        cSlow.bind(dSlow);
        await tabSlow.ready;
        await drain();
        await advance(20000);
        const slowDb = makeDb();
        currentDb = slowDb;
        lateReq.result = slowDb;
        lateReq.onsuccess?.();
        await drain();
        const afterSlow = {
          closed: slowDb.closed,
          restored: cSlow.images.restored?.map(f => f.name) ?? null,
          missing: cSlow.images.missing,
          deletes,
          names: boxNames(b1),
        };

        // 2. An onblocked open during restore does not delete the intact saved attachment, so a later reload recovers it.
        held.delete("agents-unsent/" + w1);
        mode = "blocked";
        const sBlk = makeStorage({"agents-window": w1});
        const {mod: tabBlk} = await loadDrafts("idb-blk", sBlk);
        const cBlk = makeGoneComposer(), dBlk = tabBlk.chatDraft("chat/host", cBlk.text, cBlk);
        cBlk.bind(dBlk);
        await tabBlk.ready;
        await drain();
        const afterBlockedRestore = {deletes, names: boxNames(b1), missing: cBlk.images.missing};
        held.delete("agents-unsent/" + w1);
        mode = "ok";
        const sRec = makeStorage({"agents-window": w1});
        const {mod: tabRec} = await loadDrafts("idb-rec", sRec);
        const cRec = makeGoneComposer(), dRec = tabRec.chatDraft("chat/host", cRec.text, cRec);
        cRec.bind(dRec);
        await tabRec.ready;
        await drain();
        const afterRecoverReload = {restored: cRec.images.restored?.map(f => f.name) ?? null, missing: cRec.images.missing, deletes};

        // 3. Hung open past 30 s times out without deleting intact photo.png, closes late onsuccess, and allows later saves.
        held.delete("agents-unsent/" + w1);
        mode = "hang";
        const s2 = makeStorage({"agents-window": w1}), l2 = [];
        const {mod: tab2} = await loadDrafts("idb-tab2", s2, l2);
        const c2 = makeGoneComposer(), d2 = tab2.chatDraft("chat/host", c2.text, c2);
        c2.bind(d2);
        await tab2.ready;
        await drain();
        const opensDuringHang = opens;
        mode = "ok";
        await advance(30000);
        const opensAfterTimeout = opens, intactAfterTimeout = boxNames(b1), deletesAfterTimeout = deletes;
        const lateDb = makeDb();
        lateReq.result = lateDb;
        lateReq.onsuccess?.();
        await drain();
        c2.images.set([new File(["after-hang"], "fresh.png")]);
        await drain();
        const afterHang = {
          opensDuringHang, opensAfterTimeout, opensAfterSave: opens, intactAfterTimeout, deletesAfterTimeout,
          lateClosed: lateDb.closed, missing: c2.images.missing, names: boxNames(b1),
        };

        // 4. onblocked during save clears shelf, closes late handle, throttles retries, then saves the same file after recovery.
        currentDb.onclose?.();
        mode = "blocked";
        c2.images.set([new File(["blocked-try"], "blocked.png")]);
        await drain();
        const blockedDb = makeDb();
        blockedReq.result = blockedDb;
        blockedReq.onsuccess?.();
        mode = "ok";
        const opensAtBlocked = opens;
        await advance(1000);
        c2.text.value = "typing during cooldown";
        d2.save();
        await drain();
        const opensDuringCooldown = opens, namesDuringCooldown = boxNames(b1);
        await advance(4000);
        c2.text.value = "typing after cooldown";
        d2.save();
        await drain();
        const afterBlocked = {
          blockedClosed: blockedDb.closed, opensAtBlocked, opensDuringCooldown, namesDuringCooldown,
          opensAfterCooldown: opens, names: boxNames(b1),
        };

        // 5. work.onabort with null work.error and null ask.error closes db, clears shelf, and retries once.
        const nullDb = currentDb;
        nullDb.failAbort = "null";
        c2.images.set([new File(["null-abort"], "null.png")]);
        await drain();
        const afterNullAbort = {closed: nullDb.closed, names: boxNames(b1)};

        // 6. work.onabort with another error name (e.g. NotFoundError) also resets and retries once.
        const nfDb = currentDb;
        nfDb.failAbort = new DOMException("store missing", "NotFoundError");
        c2.images.set([new File(["not-found"], "nf.png")]);
        await drain();
        const afterNotFound = {closed: nfDb.closed, names: boxNames(b1)};

        // 7. QuotaExceededError keeps healthy db open; once room returns, pagehide saves the failed file without repeating.
        const quotaDb = currentDb, opensBeforeQuota = opens;
        quotaDb.failAbort = new DOMException("quota", "QuotaExceededError");
        c2.images.set([new File(["too-big"], "quota.png")]);
        await drain();
        const afterQuota = {closed: quotaDb.closed, opensDelta: opens - opensBeforeQuota, names: boxNames(b1)};
        quotaDb.failAbort = null;
        for (const [type, fn] of l2) if (type === "pagehide") fn();
        await drain();
        const putsAfterFirstHide = puts;
        for (const [type, fn] of l2) if (type === "pagehide") fn();
        await drain();
        const afterQuotaPagehide = {
          opensDelta: opens - opensBeforeQuota, names: boxNames(b1), extraPuts: puts - putsAfterFirstHide,
        };

        // Even an open database can stop answering a transaction. The queue must move again.
        currentDb.failAbort = "hung";
        c2.images.set([new File(["later"], "later.png")]);
        await drain();
        await advance(30000);
        await drain();
        const afterHungWrite = {closed: quotaDb.closed, names: boxNames(b1)};

        // A quota failure leaves older bytes in the box. Never attach them in place of the missing file.
        currentDb.failAbort = new DOMException("quota", "QuotaExceededError");
        c2.images.set([new File(["next"], "next.png")]);
        await drain();
        held.delete("agents-unsent/" + w1);
        const {mod: tab3} = await loadDrafts("idb-stale", makeStorage({"agents-window": w1}));
        const c3 = makeGoneComposer(), d3 = tab3.chatDraft("chat/host", c3.text, c3);
        c3.bind(d3);
        await tab3.ready;
        await drain();
        const afterStale = {restored: c3.images.restored, missing: c3.images.missing};

        console.log(JSON.stringify({
          afterHungWrite, afterStale,
          afterSlow, afterBlockedRestore, afterRecoverReload, afterHang, afterBlocked, afterNullAbort, afterNotFound, afterQuota, afterQuotaPagehide,
        }));
        """
        out = self._run_node(script.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source())))
        self.assertEqual(out["afterSlow"], {"closed": False, "restored": ["photo.png"], "missing": [], "deletes": 0, "names": ["photo.png"]})
        self.assertEqual(out["afterBlockedRestore"], {"deletes": 0, "names": ["photo.png"], "missing": [{"name": "photo.png", "size": 5}]})
        self.assertEqual(out["afterRecoverReload"], {"restored": ["photo.png"], "missing": [], "deletes": 0})
        self.assertEqual(out["afterHang"], {
            "opensDuringHang": 5, "opensAfterTimeout": 5, "opensAfterSave": 6, "intactAfterTimeout": ["photo.png"],
            "deletesAfterTimeout": 0, "lateClosed": True, "missing": [{"name": "photo.png", "size": 5}], "names": ["fresh.png"],
        })
        self.assertEqual(out["afterBlocked"], {
            "blockedClosed": True, "opensAtBlocked": 7, "opensDuringCooldown": 7, "namesDuringCooldown": ["fresh.png"],
            "opensAfterCooldown": 8, "names": ["blocked.png"],
        })
        self.assertEqual(out["afterNullAbort"], {"closed": True, "names": ["null.png"]})
        self.assertEqual(out["afterNotFound"], {"closed": True, "names": ["nf.png"]})
        self.assertEqual(out["afterQuota"], {"closed": False, "opensDelta": 0, "names": ["nf.png"]})
        self.assertEqual(out["afterQuotaPagehide"], {"opensDelta": 0, "names": ["quota.png"], "extraPuts": 0})
        self.assertEqual(out["afterHungWrite"], {"closed": True, "names": ["later.png"]})
        self.assertEqual(out["afterStale"], {"restored": [], "missing": [{"name": "next.png", "size": 4}]})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_pagehide_rewrites_cleared_draft_and_retries_after_quota_error(self):
        script = r"""
        const DRAFTS = __DRAFTS__;
        __HARNESS__

        let failQuota = () => false, writes = 0;
        const origSet = local.setItem;
        Object.defineProperty(local, "setItem", {
          configurable: true, writable: true,
          value(k, v) {
            writes++;
            if (failQuota(k)) throw new DOMException("quota", "QuotaExceededError");
            return origSet.call(this, k, v);
          },
        });

        const s1 = makeStorage(), l1 = [];
        const {mod: tab1} = await loadDrafts("ph-tab1", s1, l1);
        await tab1.ready;
        await drain();
        const c1 = makeComposer(), d1 = tab1.chatDraft("chat/host", c1.text, c1);
        c1.bind(d1);
        const c2 = makeComposer(), d2 = tab1.chatDraft("chat/other", c2.text, c2);
        c2.bind(d2);
        const c3 = makeComposer(), d3 = tab1.chatDraft("chat/third", c3.text, c3);
        c3.bind(d3);
        const c4 = makeComposer(), d4 = tab1.chatDraft("chat/fourth", c4.text, c4);
        c4.bind(d4);
        await drain();
        const w1 = s1.getItem("agents-window");

        // 1. Wipe localStorage externally while the draft stays visible; pagehide must rewrite it.
        c1.text.value = "still visible in textarea";
        d1.save();
        const writesBeforeRepeat = writes;
        d1.save();
        const redundantWrite = writes - writesBeforeRepeat;
        for (const k of Object.keys(local)) local.removeItem(k);
        const afterWipe = {stored: stored(w1), kept: tab1.kept()};
        for (const [type, fn] of l1) if (type === "pagehide") fn();
        const afterPagehide = {stored: stored(w1), kept: tab1.kept()};

        // 2. QuotaExceededError on Chat A, then Chat B frees space: kept() retries Chat A without Chat A calling save(),
        //    and reverting Chat A back to its pre-quota text must still update localStorage.
        c2.text.value = "big draft in chat B";
        d2.save();
        failQuota = () => true;
        c1.text.value = "written while full";
        d1.save();
        const whileFull = {stored: stored(w1), kept: tab1.kept()};
        c2.text.value = "";
        d2.sent();
        failQuota = () => false;
        const afterOtherFreed = {kept: tab1.kept(), storedA: stored(w1, "chat/host"), storedB: stored(w1, "chat/other")};
        c1.text.value = "still visible in textarea";
        d1.save();
        const afterRevert = stored(w1, "chat/host");

        // 3. Initially empty Chat C fails quota, kept() saves C while Chat D still fails; clearing Chat C must delete it.
        failQuota = () => true;
        c3.text.value = "draft in C";
        d3.save();
        c4.text.value = "huge draft in D";
        d4.save();
        failQuota = k => k.endsWith("/chat/fourth");
        const partialKept = tab1.kept();
        const storedCAfterPartial = stored(w1, "chat/third");
        c3.text.value = "";
        d3.save();
        failQuota = () => false;
        const afterClearC = {partialKept, storedCAfterPartial, storedCAfterClear: stored(w1, "chat/third"), keptAfterAllFree: tab1.kept()};

        // 4. QuotaExceededError must not advance saved state; same-chat save() with identical text retries once space is free.
        failQuota = () => true;
        c1.text.value = "second full write";
        d1.save();
        failQuota = () => false;
        d1.save();
        const afterSameChatRetry = {storedA: stored(w1, "chat/host"), kept: tab1.kept()};

        console.log(JSON.stringify({redundantWrite, afterWipe, afterPagehide, whileFull, afterOtherFreed, afterRevert, afterClearC, afterSameChatRetry}));
        """
        out = self._run_node(script.replace("__HARNESS__", HARNESS).replace("__DRAFTS__", json.dumps(_drafts_source())))
        self.assertEqual(out["redundantWrite"], 0)
        self.assertEqual(out["afterWipe"], {"stored": None, "kept": True})
        self.assertEqual(out["afterPagehide"], {"stored": {"text": "still visible in textarea", "number": "", "files": []}, "kept": True})
        self.assertEqual(out["whileFull"], {"stored": {"text": "still visible in textarea", "number": "", "files": []}, "kept": False})
        self.assertEqual(out["afterOtherFreed"], {
            "kept": True, "storedA": {"text": "written while full", "number": "", "files": []}, "storedB": None,
        })
        self.assertEqual(out["afterRevert"], {"text": "still visible in textarea", "number": "", "files": []})
        self.assertEqual(out["afterClearC"], {
            "partialKept": False,
            "storedCAfterPartial": {"text": "draft in C", "number": "", "files": []},
            "storedCAfterClear": None,
            "keptAfterAllFree": True,
        })
        self.assertEqual(out["afterSameChatRetry"], {
            "storedA": {"text": "second full write", "number": "", "files": []}, "kept": True,
        })


if __name__ == "__main__":
    unittest.main()
