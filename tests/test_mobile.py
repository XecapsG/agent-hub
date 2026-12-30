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
            shutil.copy(STATIC/"clock.js", root)
            (root/"package.json").write_text('{"type":"module"}')
            for name, content in files.items():
                (root/name).write_text(content)
            (root/"main.js").write_text(main)
            done = subprocess.run([shutil.which("node"), "main.js"], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_keyboard_keeps_the_draft_below_the_file_tray_in_view(self):
        out = self.run_node({"phone.js": (STATIC/"phone.js").read_text()}, """
        const viewport=Object.assign(new EventTarget(),{height:360,scale:1});
        const classes=new Set(),style=new Map(),form={scrollTop:0,scrollHeight:240};
        const row={closest:s=>s===".composer"?form:null};
        const field={matches:s=>s.includes("textarea"),closest:s=>s===".u-input"?row:null};
        classes.contains=classes.has;
        classes.toggle=(k,on)=>on?classes.add(k):classes.delete(k);
        style.setProperty=style.set;style.removeProperty=style.delete;style.getPropertyValue=style.get;
        Object.assign(globalThis,{window:{visualViewport:viewport},innerWidth:800,innerHeight:360,scrollY:0,
          document:{activeElement:field,documentElement:{dataset:{},classList:classes,style}},
          matchMedia:()=>({matches:true}),dispatchEvent:()=>{},requestAnimationFrame:fn=>fn(),setTimeout:()=>0});
        const phone=await import("./phone.js");
        const resize=height=>{
          viewport.height=height;viewport.dispatchEvent(new Event("resize"));
          return [phone.high(),classes.has("typing"),style.get("--full"),form.scrollTop];
        };
        console.log(JSON.stringify([resize(320),resize(160),resize(360)]));
        """)
        self.assertEqual(out, [[360, False, None, 0], [160, True, "160px", 240], [360, False, None, 240]])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_brief_copy_starts_clipboard_write_synchronously(self):
        files = {
            "brief.js": (STATIC/"brief.js").read_text(),
            "lang.js": 'export const roundPercent=(n,d=0)=>n.toFixed(d),english=true,tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),starter=s=>s,many=(n,a,b)=>n===1?a:b,large=n=>String(n);',
            "ui.js": 'let next;export const contextPercent=()=>null,hours=String,scrollStrip=()=>{};export const api=p=>p.endsWith("/export")?new Promise((ok,no)=>{next={ok,no};}):Promise.resolve({space:"host",brief:null,lines:{now:"",next:"",from:""},questions:{total:0,items:[]},running:"ok",behind:false,at:1,work:{total:0},reports:[],answers:[],quota:{},git:{folder:"x"},session:{model:"m",effort:"low"},versions:[]});export const settle=(ok,v)=>ok?next.ok(v):next.no(v);export const ago=()=>"1m",esc=s=>String(s),reading=(a,t)=>t,when=()=>"now";',
            "floating.js": 'export const sayThis=()=>"";',
            "places.js": 'export const reportLinks=()=>"";',
            "targets.js": 'export const targets=[],providers=[];',
            "shown.js": 'export const toRead=s=>String(s||"");',
        }
        main = """
        let click, gesture = false, writeInGesture = false, writeCount = 0, writeTextCount = 0, copied = "", fallback = "";
        const toasts = [];
        globalThis.document = {
          createElement: () => ({className: "", innerHTML: "", querySelector:()=>null, addEventListener(k, fn){ if (k === "click") click = fn; }})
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
            "hearing.js": (STATIC/"hearing.js").read_text(),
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

        // The tablet app pauses even with a mouse and even before the document becomes hidden.
        navigator.userAgent="Android AgentHubAndroid/1.0.0";
        globalThis.matchMedia=()=>({matches:false});
        const tablet=await import("./dictation.js?tablet");
        const voice=tablet.dictation({text:makeText(),mic:makeMic(),hint(){},controls(){},post,ticket:()=>"test"});
        await voice.start();
        doc.dispatchEvent(new Event("hubpause"));
        const paused=lastTrack.stopped>0&&lastContext.closed;
        await voice.stop();
        await voice.start();
        voice.stop();
        doc.hidden=true;
        doc.dispatchEvent(new Event("visibilitychange"));
        const stopped=lastTrack.stopped>0&&lastContext.closed;
        await voice.stop();

        let asked=0;
        doc.hidden=false;
        localStorage.getItem=()=>"remembered";
        navigator.mediaDevices.getUserMedia=async()=>{asked++;throw new DOMException("denied","NotAllowedError");};
        await voice.start();
        const denied=asked===1&&!voice.current()&&lastContext.closed;
        console.log(JSON.stringify({bgImmediate, bgAfter, unaffectedByOldTrack, intImmediate, intAfter, endImmediate, endAfter, hideAfter, paused, stopped, denied}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["bgImmediate"], {"stopped": True, "closed": True})
        self.assertEqual(out["bgAfter"], {"current": False, "pressed": "false", "text": "Hello", "focused": 0})
        self.assertTrue(out["unaffectedByOldTrack"])
        self.assertTrue(out["paused"] and out["stopped"])
        self.assertTrue(out["denied"])
        self.assertEqual(out["intImmediate"], {"stopped": True, "closed": True})
        self.assertEqual(out["intAfter"], {"current": False, "pressed": "false", "label": "Voice input"})
        self.assertEqual(out["endImmediate"], {"closed": True})
        self.assertEqual(out["endAfter"], {"current": False, "pressed": "false"})
        self.assertEqual(out["hideAfter"], {"current": False, "stopped": True, "closed": True, "pressed": "false"})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_dictation_wakes_audio_in_click_and_recovers_from_interrupted_or_hung_resume(self):
        files = {
            "dictation.js": (STATIC/"dictation.js").read_text(),
            "lang.js": 'export const tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),phrases={picture:"Picture “"};',
            "hearing.js": (STATIC/"hearing.js").read_text(),
            "prompts.js": 'export const state=()=>"off",off=()=>false,chinese=()=>false,english=async s=>s,tongueOf=()=>null;',
            "shown.js": "export const chineseView=false;",
        }
        main = r"""
        process.on("unhandledRejection", err => { throw err; });
        let now = 0, nextId = 1, mode = "gesture", gesture = false, lastContext, lastTrack;
        const timers = new Map(), reports = [];
        Date.now = () => now;
        globalThis.setTimeout = (fn, ms = 0, ...args) => { const id = nextId++; timers.set(id, {at: now + Number(ms), fn, args}); return id; };
        globalThis.clearTimeout = id => { timers.delete(id); };
        if (globalThis.AbortSignal) Object.defineProperty(AbortSignal, "timeout", {configurable: true, writable: true, value: () => new AbortController().signal});
        const flush = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
        const advance = async ms => {
          const target = now + ms;
          for (;;) {
            let pick = null;
            for (const [id, t] of timers) if (t.at <= target && (!pick || t.at < pick.t.at)) pick = {id, t};
            if (!pick) break;
            timers.delete(pick.id);
            now = Math.max(now, pick.t.at);
            pick.t.fn(...pick.t.args);
            await flush();
          }
          now = target;
          await flush();
        };
        const win = new EventTarget();
        globalThis.matchMedia = () => ({matches: true});
        globalThis.addEventListener = win.addEventListener.bind(win);
        globalThis.removeEventListener = win.removeEventListener.bind(win);
        globalThis.window = globalThis;
        globalThis.document = Object.assign(new EventTarget(), {hidden: false, documentElement: {dataset: {hub: "test"}}, hasFocus: () => true});
        globalThis.localStorage = {getItem: () => null, setItem() {}};
        globalThis.AudioContext = class extends EventTarget {
          constructor() {
            super();
            this.sampleRate = 16000;
            this.state = mode === "interrupted" ? "interrupted" : "suspended";
            this.closed = false;
            this.pending = [];
            this.destination = {};
            this.audioWorklet = {addModule: async () => {}};
            lastContext = this;
          }
          resume() {
            if (this.state === "running") return Promise.resolve();
            if ((mode === "gesture" || mode === "resuspend") && gesture) { this.state = "running"; return Promise.resolve(); }
            return new Promise((_, reject) => { this.pending.push(reject); });
          }
          async close() {
            this.closed = true;
            this.state = "closed";
            for (const reject of this.pending.splice(0)) reject(new DOMException("closed", "InvalidStateError"));
          }
          createMediaStreamSource() { return {connect: n => n}; }
        };
        globalThis.AudioWorkletNode = class {
          constructor() { this.port = {onmessage: null}; }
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
              if (mode === "resuspend") lastContext.state = "suspended";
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
        const make = () => {
          const text = Object.assign(new EventTarget(), {value: "", selectionStart: 0, selectionEnd: 0, maxLength: 4000, isConnected: true, focus() {}, setRangeText() {}});
          const mic = {attrs: {}, span: {textContent: ""}, style: {setProperty(){}, removeProperty(){}}, querySelector() { return this.span; }, setAttribute(k, v) { this.attrs[k] = v; }};
          const hints = [], controlStates = [];
          const post = async (_url, body) => { if (body.report) reports.push(body.report); return {ok: true, status: 200, json: async () => ({})}; };
          const voice = dictation({text, mic, hint: m => hints.push(m), controls: () => controlStates.push({current: voice.current(), listening: voice.listening()}), post, ticket: () => "t1", renew: async () => {}, about: "host"});
          return {voice, mic, hints, controlStates};
        };

        // 1. First-time grant: resume() works only inside the synchronous click; after await it would hang.
        mode = "gesture";
        const c1 = make();
        gesture = true;
        const p1 = c1.voice.start();
        gesture = false;
        await flush();
        const gestureStarted = {current: c1.voice.current(), listening: c1.voice.listening(), label: c1.mic.span.textContent};
        await c1.voice.stop(true);
        await p1;

        // 2. Context already interrupted when start() runs stops immediately instead of hanging in resume().
        mode = "interrupted";
        const c2 = make();
        gesture = true;
        const p2 = c2.voice.start();
        gesture = false;
        await flush();
        await p2;
        const interrupted = {current: c2.voice.current(), listening: c2.voice.listening(), stopped: lastTrack.stopped > 0, closed: lastContext.closed, label: c2.mic.span.textContent, pressed: c2.mic.attrs["aria-pressed"], lastControl: c2.controlStates.at(-1), timers: timers.size};

        // 3. Context re-suspended during permission prompt with a hung WebKit resume() times out and releases the mic.
        mode = "resuspend";
        const c3 = make();
        gesture = true;
        const p3 = c3.voice.start();
        gesture = false;
        await flush();
        const beforeTimeout = {current: c3.voice.current(), listening: c3.voice.listening()};
        await advance(3999);
        const justBefore = {current: c3.voice.current(), listening: c3.voice.listening()};
        await advance(1);
        await p3;
        const afterTimeout = {current: c3.voice.current(), listening: c3.voice.listening(), stopped: lastTrack.stopped > 0, closed: lastContext.closed, label: c3.mic.span.textContent, pressed: c3.mic.attrs["aria-pressed"], hint: c3.hints.at(-1), outcome: reports.at(-1)?.outcome, lastControl: c3.controlStates.at(-1), timers: timers.size};

        // 4. Cancelling while resume() is hung releases the mic and clears the timeout immediately.
        mode = "hang";
        const c4 = make();
        const p4 = c4.voice.start();
        await flush();
        const stopped4 = await c4.voice.stop();
        await p4;
        const afterCancel = {stopped4, current: c4.voice.current(), stopped: lastTrack.stopped > 0, closed: lastContext.closed, timers: timers.size};

        console.log(JSON.stringify({gestureStarted, interrupted, beforeTimeout, justBefore, afterTimeout, afterCancel}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["gestureStarted"], {"current": True, "listening": True, "label": "Stop recording"})
        self.assertEqual(out["interrupted"], {"current": False, "listening": False, "stopped": True, "closed": True, "label": "Voice input", "pressed": "false", "lastControl": {"current": False, "listening": False}, "timers": 0})
        self.assertEqual(out["beforeTimeout"], {"current": True, "listening": False})
        self.assertEqual(out["justBefore"], {"current": True, "listening": False})
        self.assertEqual(out["afterTimeout"], {"current": False, "listening": False, "stopped": True, "closed": True, "label": "Voice input", "pressed": "false", "hint": "Microphone did not open. Nothing recorded. Try again.", "outcome": "microphone-TimeoutError", "lastControl": {"current": False, "listening": False}, "timers": 0})
        self.assertEqual(out["afterCancel"], {"stopped4": False, "current": False, "stopped": True, "closed": True, "timers": 0})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_dictation_survives_phone_lock_after_stop_or_send(self):
        files = {
            "dictation.js": (STATIC/"dictation.js").read_text(),
            "lang.js": 'export const tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),phrases={picture:"Picture “"};',
            "hearing.js": (STATIC/"hearing.js").read_text(),
            "prompts.js": 'export const state=()=>"off",off=()=>false,chinese=()=>false,english=async s=>s,tongueOf=()=>null;',
            "shown.js": "export const chineseView=false;",
        }
        main = r"""
        process.on("unhandledRejection", err => { throw err; });
        let now = 0, nextId = 1, coarse = true, lastNode;
        const timers = new Map();
        Date.now = () => now;
        globalThis.setTimeout = (fn, ms = 0, ...args) => { const id = nextId++; timers.set(id, {at: now + Number(ms), fn, args}); return id; };
        globalThis.clearTimeout = id => { timers.delete(id); };
        if (globalThis.AbortSignal) Object.defineProperty(AbortSignal, "timeout", {configurable: true, writable: true, value: () => new AbortController().signal});
        const flush = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
        const advance = async ms => {
          const target = now + ms;
          for (;;) {
            let pick = null;
            for (const [id, t] of timers) if (t.at <= target && (!pick || t.at < pick.t.at)) pick = {id, t};
            if (!pick) break;
            timers.delete(pick.id);
            now = Math.max(now, pick.t.at);
            pick.t.fn(...pick.t.args);
            await flush();
          }
          now = target;
          await flush();
        };
        const win = new EventTarget();
        globalThis.matchMedia = () => ({matches: coarse});
        globalThis.addEventListener = win.addEventListener.bind(win);
        globalThis.removeEventListener = win.removeEventListener.bind(win);
        globalThis.window = globalThis;
        const doc = Object.assign(new EventTarget(), {hidden: false, documentElement: {dataset: {hub: "test"}}, hasFocus: () => true});
        globalThis.document = doc;
        globalThis.localStorage = {getItem: () => null, setItem() {}};
        globalThis.AudioContext = class extends EventTarget {
          constructor() { super(); this.sampleRate = 16000; this.state = "running"; this.destination = {}; this.audioWorklet = {addModule: async () => {}}; }
          async resume() { this.state = "running"; }
          async close() { this.state = "closed"; }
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
                label: "Phone Mic", readyState: "live", muted: false,
                stop() { this.readyState = "ended"; },
                getSettings: () => ({groupId: "g1"})
              });
              return {getTracks: () => [track], getAudioTracks: () => [track]};
            },
            enumerateDevices: async () => []
          }
        }});
        const {dictation} = await import("./dictation.js");
        const feed = (n, v) => { for (let i = 0; i < n; i++) lastNode.port.onmessage({data: new Float32Array(2048).fill(v)}); };
        const make = () => {
          const text = Object.assign(new EventTarget(), {
            value: "", selectionStart: 0, selectionEnd: 0, maxLength: 4000, isConnected: true, focus() {},
            setRangeText(s, a, b) { this.value = this.value.slice(0, a) + s + this.value.slice(b); this.selectionStart = this.selectionEnd = a + s.length; }
          });
          const mic = {attrs: {}, span: {textContent: ""}, style: {setProperty(){}, removeProperty(){}}, querySelector() { return this.span; }, setAttribute(k, v) { this.attrs[k] = v; }};
          const hints = [], requests = [];
          const post = (_url, body, signal) => {
            if (body.report) return Promise.resolve({ok: true, status: 200, json: async () => ({})});
            if (signal?.aborted) return Promise.reject(new DOMException("aborted", "AbortError"));
            let resolve, reject;
            const entry = {aborted: false, ok: words => resolve({ok: true, status: 200, json: async () => ({text: words})}), fail: err => reject(err)};
            const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
            signal?.addEventListener("abort", () => { entry.aborted = true; reject(new DOMException("aborted", "AbortError")); });
            requests.push(entry);
            return promise;
          };
          const voice = dictation({text, mic, hint: m => hints.push(m), controls() {}, post, ticket: () => "t1", renew: async () => {}, about: "host"});
          return {text, voice, hints, requests};
        };

        // 1. iPhone locked for >20s after Stop/Send while final recognition drops in the background: waking resets the 20s limit and keeps the final sentence.
        coarse = true;
        const s1 = make();
        await s1.voice.start();
        feed(5, 0.2);
        const done1 = s1.voice.stop();
        await advance(250);
        await advance(1000);
        doc.hidden = true;
        doc.dispatchEvent(new Event("visibilitychange"));
        s1.requests[0].fail(new TypeError("network dropped"));
        await flush();
        // Phone sleeps 25s (timers frozen), then unlocks and overdue timers fire.
        now += 25000;
        doc.hidden = false;
        doc.dispatchEvent(new Event("visibilitychange"));
        await advance(0);
        const awakeAfterSleep = {current: s1.voice.current(), calls: s1.requests.length, aborted: s1.requests[1]?.aborted ?? true};
        s1.requests[1].ok("Last spoken sentence.");
        await flush();
        const afterWake = {ok: await done1, current: s1.voice.current(), text: s1.text.value};

        // 2. After waking from sleep, staying hung for a full 20s while awake still times out.
        const s2 = make();
        await s2.voice.start();
        feed(5, 0.2);
        const done2 = s2.voice.stop();
        await advance(250);
        await advance(1000);
        doc.hidden = true;
        doc.dispatchEvent(new Event("visibilitychange"));
        now += 25000;
        doc.hidden = false;
        doc.dispatchEvent(new Event("visibilitychange"));
        await advance(0);
        await advance(19999);
        const stillWaiting = {current: s2.voice.current(), aborted: s2.requests[0].aborted};
        await advance(1);
        const timedOut = {ok: await done2, current: s2.voice.current(), aborted: s2.requests[0].aborted, hint: s2.hints.at(-1)};

        // 3. Desktop tab hidden for >20s after Stop also preserves the final sentence on return.
        coarse = false;
        const s3 = make();
        await s3.voice.start();
        feed(5, 0.2);
        const done3 = s3.voice.stop();
        await advance(250);
        doc.hidden = true;
        doc.dispatchEvent(new Event("visibilitychange"));
        now += 25000;
        doc.hidden = false;
        doc.dispatchEvent(new Event("visibilitychange"));
        await advance(0);
        s3.requests[0].ok("Desktop last sentence.");
        await flush();
        const desktop = {ok: await done3, current: s3.voice.current(), text: s3.text.value};

        console.log(JSON.stringify({awakeAfterSleep, afterWake, stillWaiting, timedOut, desktop}));
        process.exit(0);
        """
        out = self.run_node(files, main)
        self.assertEqual(out["awakeAfterSleep"], {"current": True, "calls": 2, "aborted": False})
        self.assertEqual(out["afterWake"], {"ok": True, "current": False, "text": "Last spoken sentence."})
        self.assertEqual(out["stillWaiting"], {"current": True, "aborted": False})
        self.assertEqual(out["timedOut"], {"ok": False, "current": False, "aborted": True, "hint": "Recognition timed out. Text may be incomplete. Check the draft."})
        self.assertEqual(out["desktop"], {"ok": True, "current": False, "text": "Desktop last sentence."})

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
            "lang.js": 'export const roundPercent=(n,d=0)=>n.toFixed(d),english=true,locale="en-US",deviceFormat=(...a)=>new Intl.DateTimeFormat(...a),formats={},number=new Intl.NumberFormat("en-US"),tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??"")+b),say=x=>String(x||""),lower=s=>String(s).toLowerCase(),many=(n,a,b)=>n===1?a:b,large=n=>String(n);',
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
