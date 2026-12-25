"""Unsent drafts across reloaded, closed, slow and duplicated tabs: drafts.js, newproject.js and ultra.js."""
import base64
import json
import shutil
import subprocess
import unittest

from hub.server import STATIC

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
const providerState = () => "Signed in", checkProviders = async () => {}, propose = () => {};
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
    def _run_node(self, script):
        run = subprocess.run([shutil.which("node"), "--input-type=module", "-"], input=script, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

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


if __name__ == "__main__":
    unittest.main()
