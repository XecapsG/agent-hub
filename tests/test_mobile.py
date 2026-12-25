"""Mobile and touch browser repairs: clipboard gesture, IndexedDB reconnect, safe areas, dictation lifecycle, login viewport, usage tooltips."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub import server

STATIC = Path(server.__file__).parent/"static"


class MobileTests(unittest.TestCase):
    def run_node(self, files, main):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"package.json").write_text('{"type":"module"}')
            for name, content in files.items():
                (root/name).write_text(content)
            (root/"main.js").write_text(main)
            done = subprocess.run([shutil.which("node"), "main.js"], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_brief_copy_starts_clipboard_write_synchronously(self):
        files = {
            "brief.js": (STATIC/"brief.js").read_text(),
            "lang.js": 'export const english=true,tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),starter=s=>s,many=(n,a,b)=>n===1?a:b,large=n=>String(n);',
            "ui.js": 'let next;export const api=p=>p.endsWith("/export")?new Promise((ok,no)=>{next={ok,no};}):Promise.resolve({space:"host",brief:null,lines:{now:"",next:"",from:""},questions:{total:0,items:[]},running:"ok",behind:false,at:1,work:{total:0},reports:[],answers:[],quota:{},git:{folder:"x"},session:{model:"m",effort:"low"},versions:[]});export const settle=(ok,v)=>ok?next.ok(v):next.no(v);export const ago=()=>"1m",esc=s=>String(s),reading=(a,t)=>t,when=()=>"now";',
            "floating.js": 'export const sayThis=()=>"";',
            "reports.js": 'export const reportLinks=()=>"";',
            "targets.js": 'export const providers=[];',
            "shown.js": 'export const toRead=s=>String(s||"");',
        }
        main = """
        let click, gesture = false, writeInGesture = false, writeCount = 0, writeTextCount = 0, copied = "", fallback = "";
        const toasts = [];
        globalThis.document = {
          createElement: () => ({className: "", innerHTML: "", addEventListener(k, fn){ if (k === "click") click = fn; }})
        };
        globalThis.ClipboardItem = class { constructor(data){ this.data = data; } };
        Object.defineProperty(globalThis, "navigator", {configurable: true, writable: true, value: {
          clipboard: {
            write(items) {
              writeCount++;
              writeInGesture = gesture;
              if (!gesture) return Promise.reject(new DOMException("gesture expired", "NotAllowedError"));
              return Promise.resolve(items[0].data["text/plain"]).then(b => b.text()).then(t => { copied = t; }, () => {
                throw new DOMException("generic clipboard failure", "NotAllowedError");
              });
            },
            writeText(text) {
              writeTextCount++;
              if (!gesture) return Promise.reject(new DOMException("gesture expired", "NotAllowedError"));
              fallback = text;
              return Promise.resolve();
            }
          }
        }});
        const {briefPage} = await import("./brief.js");
        const {settle} = await import("./ui.js");
        await briefPage({space: "host", projects: {host: "Host"}, toast: m => toasts.push(m)});
        const ev = {target: {closest: s => s === "[data-act]" ? {dataset: {act: "copy"}} : null}};
        gesture = true;
        const first = click(ev);
        gesture = false;
        const sync = writeInGesture;
        settle(true, {name: "brief.md", text: "# Whole brief"});
        await first;
        gesture = true;
        const second = click(ev);
        gesture = false;
        settle(false, new Error("Export unavailable"));
        await second;
        delete globalThis.ClipboardItem;
        navigator.clipboard.writeText = text => { writeTextCount++; fallback = text; return Promise.resolve(); };
        const third = click(ev);
        settle(true, {name: "brief.md", text: "Fallback brief"});
        await third;
        console.log(JSON.stringify({sync, writeCount, writeTextCount, copied, fallback, toasts}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertTrue(out["sync"])
        self.assertEqual((out["writeCount"], out["writeTextCount"], out["copied"], out["fallback"]), (2, 1, "# Whole brief", "Fallback brief"))
        self.assertIn("copied", out["toasts"][0])
        self.assertEqual(out["toasts"][1], "Export unavailable")
        self.assertIn("copied", out["toasts"][2])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_drafts_reopens_indexeddb_after_close_or_invalid_state(self):
        files = {
            "drafts.js": (STATIC/"drafts.js").read_text(),
            "prompts.js": "export const tongueOf=()=>null;",
        }
        main = """
        const mem = () => {
          const o = {};
          Object.defineProperties(o, {
            getItem: {value: k => Object.hasOwn(o, k) ? o[k] : null},
            setItem: {value: (k, v) => { o[k] = String(v); }},
            removeItem: {value: k => { delete o[k]; }},
          });
          return o;
        };
        globalThis.localStorage = mem();
        globalThis.sessionStorage = mem();
        globalThis.document = {documentElement: {dataset: {hub: "test"}}};
        Object.defineProperty(globalThis, "navigator", {configurable: true, writable: true, value: {}});
        globalThis.addEventListener = () => {};
        globalThis.File ??= class File { constructor(parts, name){ this.name = name; this.size = parts.join("").length; } };
        let opens = 0, failOpen = false, currentDb = null;
        const backing = new Map();
        globalThis.indexedDB = {
          open() {
            opens++;
            const req = {};
            queueMicrotask(() => {
              if (failOpen) { failOpen = false; req.error = new Error("open failed"); req.onerror?.(); return; }
              const db = {
                dead: false, failTx: null, closed: false,
                createObjectStore() {},
                close() { this.closed = true; this.dead = true; },
                transaction() {
                  if (this.dead) throw new DOMException("Connection is closing", "InvalidStateError");
                  const err = this.failTx;
                  const tx = {
                    error: null,
                    objectStore: () => {
                      const fail = req => {
                        queueMicrotask(() => {
                          req.error = err;
                          tx.onerror?.();
                          tx.error = err;
                          tx.onabort?.();
                        });
                        return req;
                      };
                      return {
                        put(val, key) { if (err) return fail({error: null}); backing.set(key, val); queueMicrotask(() => tx.oncomplete?.()); return {}; },
                        get(key) { if (err) return fail({error: null}); const r = {result: backing.get(key)}; queueMicrotask(() => tx.oncomplete?.()); return r; },
                        delete(key) { if (err) return fail({error: null}); backing.delete(key); queueMicrotask(() => tx.oncomplete?.()); return {}; },
                      };
                    }
                  };
                  return tx;
                }
              };
              currentDb = db; req.result = db; req.onsuccess?.();
            });
            return req;
          }
        };
        const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
        const {chatDraft, read} = await import("./drafts.js");
        let list = [], num = "";
        const text = {value: "", dispatchEvent(){}};
        const draft = chatDraft("chat/host", text, {number: {get: () => num, set: v => { num = v; }}, images: {list: () => list, look: () => ({raw: false, edge: 512}), expect(){}, restore(){}}});
        await flush();
        // Open error clears shelf so the next save retries.
        failOpen = true;
        list = [new File(["a"], "a.png")]; draft.save(); await flush();
        list = [new File(["ab"], "b.png")]; draft.save(); await flush();
        const afterOpenErr = {opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        // Silent IPC close throws InvalidStateError; box() closes the dead handle, clears shelf, and retries once.
        const deadPrev = currentDb;
        deadPrev.dead = true;
        list = [new File(["abc"], "photo.png")]; draft.save(); await flush();
        const afterSilentDead = {closed: deadPrev.closed, opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        // WebKit storage process termination aborts transactions asynchronously with UnknownError or AbortError.
        const unkPrev = currentDb;
        unkPrev.failTx = new DOMException("Connection to Indexed Database server lost.", "UnknownError");
        list = [new File(["ab1"], "lost1.png")]; draft.save(); await flush();
        const afterUnknownErr = {closed: unkPrev.closed, opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        const abtPrev = currentDb;
        abtPrev.failTx = new DOMException("Transaction aborted", "AbortError");
        list = [new File(["ab2"], "lost2.png")]; draft.save(); await flush();
        const afterAbortErr = {closed: abtPrev.closed, opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        // QuotaExceededError is not a dropped connection, so the healthy handle stays open without retrying.
        const quotaDb = currentDb;
        quotaDb.failTx = new DOMException("Quota exceeded", "QuotaExceededError");
        list = [new File(["ab3"], "huge.png")]; draft.save(); await flush();
        const afterQuotaErr = {closed: quotaDb.closed, opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        quotaDb.failTx = null;
        // Explicit onclose clears shelf before the next save.
        currentDb.dead = true; currentDb.onclose?.();
        list = [new File(["abcd"], "doc.pdf")]; draft.save(); await flush();
        const afterOnClose = {opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        // Version change closes the old handle and clears shelf.
        const prev = currentDb;
        prev.onversionchange?.();
        list = [new File(["abcde"], "next.png")]; draft.save(); await flush();
        const afterVersion = {closed: prev.closed, opens, names: (backing.get(read("chat/host").box) || []).map(f => f.name)};
        // Reload restores the persisted attachment with nothing missing.
        let restored = null;
        chatDraft("chat/host", {value: "", dispatchEvent(){}}, {
          number: {get: () => "", set(){}},
          images: {list: () => [], look: () => ({raw: false, edge: 512}), expect(){}, restore(files, missing){ restored = {files: files.map(f => f.name), missing}; }}
        });
        await flush();
        console.log(JSON.stringify({afterOpenErr, afterSilentDead, afterUnknownErr, afterAbortErr, afterQuotaErr, afterOnClose, afterVersion, restored}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["afterOpenErr"], {"opens": 2, "names": ["b.png"]})
        self.assertEqual(out["afterSilentDead"], {"closed": True, "opens": 3, "names": ["photo.png"]})
        self.assertEqual(out["afterUnknownErr"], {"closed": True, "opens": 4, "names": ["lost1.png"]})
        self.assertEqual(out["afterAbortErr"], {"closed": True, "opens": 5, "names": ["lost2.png"]})
        self.assertEqual(out["afterQuotaErr"], {"closed": False, "opens": 5, "names": ["lost2.png"]})
        self.assertEqual(out["afterOnClose"], {"opens": 6, "names": ["doc.pdf"]})
        self.assertEqual(out["afterVersion"], {"closed": True, "opens": 7, "names": ["next.png"]})
        self.assertEqual(out["restored"], {"files": ["next.png"], "missing": []})

    def test_fullscreen_viewers_respect_safe_areas(self):
        thumbs, ultra = (STATIC/"thumbs.css").read_text(), (STATIC/"ultra.css").read_text()
        block = lambda css, sel: re.search(re.escape(sel)+r"\s*\{([^}]*)\}", css)[1]
        row = block(thumbs, ".media-preview.picture>.row")
        for side in ("top", "right", "left"):
            self.assertIn(f"env(safe-area-inset-{side})", row)
        stage = block(thumbs, ".mp-stage")
        for side in ("right", "bottom", "left"):
            self.assertIn(f"env(safe-area-inset-{side})", stage)
        self.assertIn("env(safe-area-inset-left)", block(thumbs, '.mp-step[data-step="-1"]'))
        self.assertIn("env(safe-area-inset-right)", block(thumbs, '.mp-step[data-step="1"]'))
        viewer = block(ultra, ".picture-viewer")
        for side in ("top", "right", "bottom", "left"):
            self.assertIn(f"env(safe-area-inset-{side})", viewer)
        art = block(ultra, ".art-viewer .row")
        for side in ("bottom", "left", "right"):
            self.assertIn(f"env(safe-area-inset-{side})", art)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_dictation_stops_on_backgrounding_and_audio_interruption(self):
        files = {
            "dictation.js": (STATIC/"dictation.js").read_text(),
            "lang.js": 'export const tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),phrases={picture:"Picture “"};',
            "hearing.js": "export const better=()=>true;",
            "prompts.js": 'export const state=()=>"off",off=()=>false,chinese=()=>false,english=async s=>s,tongueOf=()=>null;',
            "shown.js": "export const chineseView=false;",
        }
        main = """
        const win = new EventTarget();
        globalThis.matchMedia = () => ({matches: true});
        globalThis.addEventListener = win.addEventListener.bind(win);
        globalThis.removeEventListener = win.removeEventListener.bind(win);
        globalThis.dispatchEvent = win.dispatchEvent.bind(win);
        globalThis.window = globalThis;
        const doc = Object.assign(new EventTarget(), {
          hidden: false, documentElement: {dataset: {hub: "test"}}, hasFocus: () => true
        });
        globalThis.document = doc;
        globalThis.localStorage = {getItem: () => null, setItem() {}};
        let lastContext, lastTrack, lastNode;
        globalThis.AudioContext = class extends EventTarget {
          constructor() { super(); this.sampleRate = 16000; this.state = "suspended"; this.closed = false; this.destination = {}; this.audioWorklet = {addModule: async () => {}}; lastContext = this; }
          async resume() { this.state = "running"; }
          async close() { this.closed = true; this.state = "closed"; }
          createMediaStreamSource() { return {connect: n => n}; }
        };
        globalThis.AudioWorkletNode = class {
          constructor() { this.port = {onmessage: null}; lastNode = this; }
          connect() {}
          disconnect() {}
        };
        globalThis.OfflineAudioContext = class {
          constructor(ch, len) { this.len = len; this.destination = {}; }
          createBuffer() { return {copyToChannel() {}}; }
          createBufferSource() { return {connect() {}, start() {}}; }
          async startRendering() { return {getChannelData: () => new Float32Array(this.len)}; }
        };
        Object.defineProperty(globalThis, "navigator", {configurable: true, writable: true, value: {
          userAgent: "iPhone", platform: "iPhone", maxTouchPoints: 5,
          mediaDevices: {
            async getUserMedia() {
              const track = Object.assign(new EventTarget(), {
                label: "Phone Mic", readyState: "live", muted: false, stopped: 0,
                stop() { this.stopped++; this.readyState = "ended"; },
                getSettings: () => ({groupId: "g1"})
              });
              lastTrack = track;
              return {getTracks: () => [track], getAudioTracks: () => [track]};
            },
            enumerateDevices: async () => []
          }
        }});
        const {dictation} = await import("./dictation.js");
        const makeText = () => Object.assign(new EventTarget(), {
          value: "", selectionStart: 0, selectionEnd: 0, maxLength: 4000, isConnected: true, focused: 0,
          focus() { this.focused++; },
          setRangeText(s, a, b) { this.value = this.value.slice(0, a) + s + this.value.slice(b); this.selectionStart = this.selectionEnd = a + s.length; }
        });
        const makeMic = () => ({
          attrs: {}, span: {textContent: ""}, style: {setProperty(){}, removeProperty(){}},
          querySelector() { return this.span; },
          setAttribute(k, v) { this.attrs[k] = v; },
        });
        const post = async (_url, body) => ({ok: true, status: 200, json: async () => (body.audio ? {text: "Hello"} : {})});

        // 1. Backgrounding stops the mic immediately while preserving spoken words (Decisions / New project have no caller listener).
        const text1 = makeText(), mic1 = makeMic();
        const v1 = dictation({text: text1, mic: mic1, hint(){}, controls(){}, post, ticket: () => "t1", renew: async () => {}, about: "host"});
        await v1.start();
        const firstTrack = lastTrack;
        lastNode.port.onmessage({data: new Float32Array(2048).fill(0.1)});
        doc.hidden = true;
        doc.dispatchEvent(new Event("visibilitychange"));
        const bgImmediate = {stopped: lastTrack.stopped > 0, closed: lastContext.closed};
        await v1.stop();
        const bgAfter = {current: v1.current(), pressed: mic1.attrs["aria-pressed"], text: text1.value, focused: text1.focused};
        doc.hidden = false;

        // 2. iOS AudioContext interrupted state stops recording cleanly, and an old ended track does not affect a new session.
        const text2 = makeText(), mic2 = makeMic();
        const v2 = dictation({text: text2, mic: mic2, hint(){}, controls(){}, post, ticket: () => "t1", renew: async () => {}, about: "host"});
        await v2.start();
        firstTrack.dispatchEvent(new Event("ended"));
        const unaffectedByOldTrack = v2.current();
        lastContext.state = "interrupted";
        lastContext.dispatchEvent(new Event("statechange"));
        const intImmediate = {stopped: lastTrack.stopped > 0, closed: lastContext.closed};
        await v2.stop();
        const intAfter = {current: v2.current(), pressed: mic2.attrs["aria-pressed"], label: mic2.span.textContent};

        // 3. Track ended stops recording cleanly.
        const text3 = makeText(), mic3 = makeMic();
        const v3 = dictation({text: text3, mic: mic3, hint(){}, controls(){}, post, ticket: () => "t1", renew: async () => {}, about: "host"});
        await v3.start();
        lastTrack.readyState = "ended";
        lastTrack.dispatchEvent(new Event("ended"));
        const endImmediate = {closed: lastContext.closed};
        await v3.stop();
        const endAfter = {current: v3.current(), pressed: mic3.attrs["aria-pressed"]};

        // 4. pagehide stops immediately without waiting.
        const text4 = makeText(), mic4 = makeMic();
        const v4 = dictation({text: text4, mic: mic4, hint(){}, controls(){}, post, ticket: () => "t1", renew: async () => {}, about: "host"});
        await v4.start();
        win.dispatchEvent(new Event("pagehide"));
        const hideAfter = {current: v4.current(), stopped: lastTrack.stopped > 0, closed: lastContext.closed, pressed: mic4.attrs["aria-pressed"]};

        console.log(JSON.stringify({bgImmediate, bgAfter, unaffectedByOldTrack, intImmediate, intAfter, endImmediate, endAfter, hideAfter}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["bgImmediate"], {"stopped": True, "closed": True})
        self.assertEqual(out["bgAfter"], {"current": False, "pressed": "false", "text": "Hello", "focused": 0})
        self.assertTrue(out["unaffectedByOldTrack"])
        self.assertEqual(out["intImmediate"], {"stopped": True, "closed": True})
        self.assertEqual(out["intAfter"], {"current": False, "pressed": "false", "label": "Voice input"})
        self.assertEqual(out["endImmediate"], {"closed": True})
        self.assertEqual(out["endAfter"], {"current": False, "pressed": "false"})
        self.assertEqual(out["hideAfter"], {"current": False, "stopped": True, "closed": True, "pressed": "false"})

    def test_login_page_uses_dynamic_viewport_height(self):
        base, login = (STATIC/"403.css").read_text(), (STATIC/"login.css").read_text()
        body = re.search(r"body\s*\{([^}]*)\}", base)[1]
        self.assertRegex(body, r"min-height:\s*100vh\s*;[^}]*min-height:\s*100dvh")
        self.assertRegex(login, r"align-items:\s*flex-end")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_usage_tooltips_survive_touch_lift_and_close_on_scroll_or_outside_tap(self):
        files = {
            "usage.js": (STATIC/"usage.js").read_text(),
            "usage-sums.js": (STATIC/"usage-sums.js").read_text(),
            "lang.js": 'export const english=true,locale="en-US",formats={},number=new Intl.NumberFormat("en-US"),tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),lower=s=>String(s).toLowerCase(),many=(n,a,b)=>n===1?a:b,large=n=>String(n);',
            "ui.js": 'export const api=async()=>({}),esc=s=>String(s),holds=()=>"",isOld=()=>false,opt=()=>"",stale=()=>"",when=()=>"",source=()=>"",empty=()=>"",table=()=>"";',
            "rules.js": "export const paintSessions=()=>{};",
            "targets.js": 'export const targets=[{id:"alpha"}];',
            "load.js": 'export const fillOf=()=>"#88f";',
        }
        main = """
        const VOID = new Set(["br", "hr", "img", "input", "meta", "link"]);
        let scrollY = 0;
        class El extends EventTarget {
          constructor(tag) {
            super();
            this.tagName = tag.toUpperCase();
            this.children = [];
            this.parentElement = null;
            this.attrs = {};
            this.dataset = {};
            this.style = {};
            this.popoverOpen = false;
            this.focusVisible = false;
            this.textContent = "";
            this.classList = {
              add: (...c) => { const s = new Set(this.classes); c.forEach(x => s.add(x)); this.className = [...s].join(" "); },
              remove: (...c) => { const s = new Set(this.classes); c.forEach(x => s.delete(x)); this.className = [...s].join(" "); },
              contains: c => this.classes.includes(c),
            };
          }
          get classes() { return (this.className || "").split(/\\s+/).filter(Boolean); }
          get className() { return this.attrs.class || ""; }
          set className(v) { this.attrs.class = v; }
          get firstElementChild() { return this.children[0] || null; }
          setAttribute(k, v) {
            this.attrs[k] = String(v);
            if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v);
          }
          append(...nodes) { for (const n of nodes) { n.parentElement = this; this.children.push(n); } }
          set innerHTML(html) {
            this.children = [];
            const stack = [this];
            for (const m of html.matchAll(/<\\/([a-z0-9]+)>|<([a-z0-9]+)((?:\\s+[^<>]*?)?)>/gi)) {
              if (m[1]) { if (stack.length > 1) stack.pop(); continue; }
              const tag = m[2].toLowerCase(), el = new El(tag);
              for (const a of m[3].matchAll(/([a-z0-9-]+)(?:=(?:"([^"]*)"|'([^']*)'))?/gi)) el.setAttribute(a[1], a[2] ?? a[3] ?? "");
              stack.at(-1).append(el);
              if (!VOID.has(tag)) stack.push(el);
            }
          }
          matches(sel) {
            return sel.split(",").some(raw => {
              const part = raw.trim();
              if (part === ":popover-open") return this.popoverOpen;
              if (part === ":focus-visible") return this.focusVisible;
              const toks = [...part.matchAll(/(\\.[a-z0-9_-]+|\\[([a-z0-9-]+)(?:="([^"]*)")?\\])/gi)];
              if (!toks.length) return false;
              return toks.every(t => t[1][0] === "." ? this.classes.includes(t[1].slice(1))
                : t[3] !== undefined ? this.attrs[t[2]] === t[3] : t[2] in this.attrs);
            });
          }
          closest(sel) { for (let n = this; n; n = n.parentElement) if (n.matches(sel)) return n; return null; }
          contains(node) { for (let n = node; n; n = n.parentElement) if (n === this) return true; return false; }
          querySelectorAll(sel) {
            const out = [];
            const walk = n => { for (const c of n.children) { if (c.matches(sel)) out.push(c); walk(c); } };
            walk(this);
            return out;
          }
          querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
          getBoundingClientRect() { return {left: 100, top: 200 - scrollY, width: 40, height: 20, bottom: 220 - scrollY, right: 140}; }
          showPopover() { this.popoverOpen = true; }
          hidePopover() { this.popoverOpen = false; }
        }
        const win = new EventTarget();
        globalThis.window = win;
        globalThis.matchMedia = () => ({matches: true});
        globalThis.addEventListener = win.addEventListener.bind(win);
        globalThis.removeEventListener = win.removeEventListener.bind(win);
        const doc = Object.assign(new EventTarget(), {createElement: tag => new El(tag)});
        globalThis.document = doc;
        globalThis.innerWidth = 1024;
        globalThis.innerHeight = 768;
        globalThis.requestAnimationFrame = () => 0;
        const fire = (host, type, extra = {}) => {
          const ev = new Event(type);
          for (const [k, v] of Object.entries(extra)) Object.defineProperty(ev, k, {value: v});
          host.dispatchEvent(ev);
        };
        const now = 1797928200;
        const data = {
          at: now, now, hide: ["grok", "deepseek"], limits: {}, accounts: {},
          providers: {claude: "Claude", codex: "Codex", grok: "Grok", gemini: "Gemini", deepseek: "DeepSeek", openai: "OpenAI"},
          projects: ["Alpha"], spaces: {Alpha: {id: "alpha", title: "Alpha"}},
          sources: {claude: {at: now, since: now - 86400, samples: 5, totals: {Alpha: 5000}}},
          hours: {claude: {Alpha: [[now - 3600, 2000], [now - 60, 3000]]}},
          minutes: {}, models: {},
        };
        const {usagePage} = await import("./usage.js");
        const workspace = new El("div"), chatLog = new El("div");
        const page = usagePage(data, () => {});
        workspace.append(page);
        const tip = page.querySelector(".use-tip"), plot = page.querySelector(".use-plot");
        const slot22 = plot.querySelector('[data-i="22"]'), slot23 = plot.querySelector('[data-i="23"]');
        const row = page.querySelector(".use-row"), outside = new El("div");

        // Touch tap on time-chart column stays open after finger lift (pointerleave with touch).
        plot.onpointerdown({target: slot22, pointerType: "touch"});
        plot.onpointerleave({pointerType: "touch"});
        plot.onfocus();
        const afterTouchPlot = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on")};

        // Tap outside dismisses the tooltip and clears the highlighted slot.
        fire(doc, "pointerdown", {target: outside});
        const afterOutsideTap = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on")};

        // Mouse hover still hides on mouse pointerleave.
        plot.onpointermove({target: slot23, pointerType: "mouse"});
        const mousePlotOpened = tip.popoverOpen;
        plot.onpointerleave({pointerType: "mouse"});
        const afterMousePlotLeave = tip.popoverOpen;

        // Touch tap on project row stays open on lift, ignores unrelated mini-chat scroll, and closes on workspace scroll.
        row.onpointerenter({pointerType: "touch"});
        row.onpointerdown({pointerType: "touch"});
        row.onpointerleave({pointerType: "touch"});
        row.onfocus();
        const afterTouchRow = tip.popoverOpen;
        scrollY += 10; fire(win, "scroll", {target: chatLog}); scrollY -= 10;
        const afterUnrelatedScroll = tip.popoverOpen;
        scrollY += 40; fire(win, "scroll", {target: workspace});
        const afterScrollRow = tip.popoverOpen;

        // Keyboard focus scrolls element into view before focus runs; the queued scroll event next frame must not close it.
        scrollY = 120;
        row.onfocus();
        fire(win, "scroll", {target: workspace});
        const afterFocusScrollRow = tip.popoverOpen;
        scrollY = 160;
        fire(win, "scroll", {target: workspace});
        const afterRealScrollRow = tip.popoverOpen;

        plot.focusVisible = true;
        scrollY = 200;
        plot.onfocus();
        fire(win, "scroll", {target: workspace});
        const afterFocusScrollPlot = {open: tip.popoverOpen, slotOn: slot23.classList.contains("on")};
        scrollY = 250;
        fire(win, "scroll", {target: workspace});
        const afterRealScrollPlot = {open: tip.popoverOpen, slotOn: slot23.classList.contains("on")};
        plot.focusVisible = false;

        // Touch tap on a partially clipped time chart: pointerdown opens before focus scrolls the chart into view.
        scrollY = 0;
        plot.onpointerdown({target: slot22, pointerType: "touch"});
        const beforeClippedTop = tip.style.top;
        plot.onpointerleave({pointerType: "touch"});
        scrollY = 50;
        plot.onfocus();
        const afterClippedTop = tip.style.top;
        fire(win, "scroll", {target: workspace});
        const afterClippedFocusScroll = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on"), moved: afterClippedTop !== beforeClippedTop};
        scrollY = 90;
        fire(win, "scroll", {target: workspace});
        const afterClippedRealScroll = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on")};

        // Switching from focused row to time-chart slot is not wiped out by row blur, and real scroll hides it too.
        row.onpointerdown({pointerType: "touch"});
        row.onfocus();
        plot.onpointerdown({target: slot22, pointerType: "touch"});
        row.onblur();
        const afterRowToPlot = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on")};
        scrollY += 30; fire(win, "scroll", {target: workspace});
        const afterScrollPlot = {open: tip.popoverOpen, slotOn: slot22.classList.contains("on")};

        // Mouse leave on row still hides tooltip.
        row.onpointerenter({pointerType: "mouse"});
        row.onpointerleave({pointerType: "mouse"});
        const afterMouseRowLeave = tip.popoverOpen;

        console.log(JSON.stringify({afterTouchPlot, afterOutsideTap, mousePlotOpened, afterMousePlotLeave, afterTouchRow, afterUnrelatedScroll, afterScrollRow, afterFocusScrollRow, afterRealScrollRow, afterFocusScrollPlot, afterRealScrollPlot, afterClippedFocusScroll, afterClippedRealScroll, afterRowToPlot, afterScrollPlot, afterMouseRowLeave}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["afterTouchPlot"], {"open": True, "slotOn": True})
        self.assertEqual(out["afterOutsideTap"], {"open": False, "slotOn": False})
        self.assertTrue(out["mousePlotOpened"])
        self.assertFalse(out["afterMousePlotLeave"])
        self.assertTrue(out["afterTouchRow"])
        self.assertTrue(out["afterUnrelatedScroll"])
        self.assertFalse(out["afterScrollRow"])
        self.assertTrue(out["afterFocusScrollRow"])
        self.assertFalse(out["afterRealScrollRow"])
        self.assertEqual(out["afterFocusScrollPlot"], {"open": True, "slotOn": True})
        self.assertEqual(out["afterRealScrollPlot"], {"open": False, "slotOn": False})
        self.assertEqual(out["afterClippedFocusScroll"], {"open": True, "slotOn": True, "moved": True})
        self.assertEqual(out["afterClippedRealScroll"], {"open": False, "slotOn": False})
        self.assertEqual(out["afterRowToPlot"], {"open": True, "slotOn": True})
        self.assertEqual(out["afterScrollPlot"], {"open": False, "slotOn": False})
        self.assertFalse(out["afterMouseRowLeave"])


if __name__ == "__main__":
    unittest.main()
