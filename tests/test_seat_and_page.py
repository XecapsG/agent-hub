"""Regression checks for seat_messages indexing, follow(), daily backups, floating layout and phone network detection."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from controller import chinese, seat
from hub import machine, devices, server, targets, ultra
from hub.store import Store
from page_words import page_words

STATIC = Path(server.__file__).parent/"static"


class SeatIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.root))

    def test_future_message_does_not_keep_an_idle_seat_busy(self):
        log = seat.Log(self.store, "host")
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered) VALUES('host','owner','Hi',4000,1,4001)")
        for now, state in [(3969, "idle"), (3970, "active")]:
            with patch("time.time", return_value=now):
                self.assertEqual(log.state()["state"], state)

    def test_seat_message_queries_use_indexes_not_table_scans(self):
        now = 1_800_000_000.0
        with self.store.db(True) as db:
            for i in range(10):
                db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered) VALUES(?,?,?,?,?,?)",
                           ("other", "owner" if i % 2 == 0 else "agent", f"msg {i}", now-7200+i, 1, now-7200+i if i % 2 == 0 else None))
            db.execute("INSERT INTO seat_messages(seat,role,text,at,final,delivered) VALUES('host','agent','old',?,1,NULL)", (now-7200,))
        log_host = seat.Log(self.store, "host")
        queries, real_db = [], self.store.db

        @contextlib.contextmanager
        def traced(write=False):
            with real_db(write) as db:
                db.set_trace_callback(queries.append)
                yield db

        spaces = targets.workspaces()
        zeros = dict.fromkeys(spaces, 0)
        with patch.object(self.store, "db", traced):
            log_host.reached()
            log_host.since(0)
            log_host.state()
            log_host.page()
            ultra.rooms(self.store, zeros, zeros)
            with patch.object(chinese.plugins, "language", return_value="zh"), patch.object(chinese, "as_is", return_value=False):
                chinese.ahead(self.store, now=now)

        msg_queries = [q for q in queries if q.lstrip().upper().startswith("SELECT") and "seat_messages" in q]
        self.assertGreaterEqual(len(msg_queries), 6)
        with real_db() as db:
            for sql in msg_queries:
                plan = [r["detail"] for r in db.execute("EXPLAIN QUERY PLAN "+sql).fetchall()]
                if "m.role='agent' AND m.final=1" in sql or "role='agent' AND final=1" in sql:
                    self.assertTrue(any("INDEX seat_final (seat=?" in line for line in plan), (sql, plan))
                elif "m.after_id" in sql:
                    self.assertTrue(any("INDEX seat_receipt (seat=? AND delivered>?" in line for line in plan), (sql, plan))
                    self.assertTrue(any("INDEX seat_turn (seat=? AND" in line for line in plan), (sql, plan))
                else:
                    self.assertTrue(any(f"INDEX {name}" in line for name in ("seat_history", "seat_by_time", "seat_waiting") for line in plan), (sql, plan))
                self.assertFalse(any(line.startswith("SCAN ") for line in plan), (sql, plan))
                if "role='agent' AND at>" in sql:
                    self.assertTrue(any("seat_by_time" in line for line in plan), (sql, plan))
                    self.assertFalse(any("TEMP B-TREE" in line for line in plan), (sql, plan))

    def test_note_reads_reuse_connection_and_close_before_stream_yields(self):
        from hub import notes
        log = seat.Log(self.store, "host")
        with self.store.db(True) as db:
            ids = [notes.enqueue(db, "unknown", "host", f"sample {n}", 1000+n)["id"] for n in range(12)]
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened:
            page = log.page()
            self.assertEqual(opened.call_count, 1)
            opened.reset_mock()
            since = log.since(0)
            self.assertEqual(opened.call_count, 1)
            opened.reset_mock()
            with patch.object(log, "more", return_value={}):
                replies = []
                for event in seat.follow(log, "test", since=ids[-1], lifetime=0):
                    self.assertIsNone(getattr(self.store.reading, "db", None))
                    if "message" in event:
                        replies.append(event["message"])
            self.assertLessEqual(opened.call_count, 5)
        self.assertEqual([turn for _, turn in since], page["turns"])
        self.assertEqual(replies, [turn["messages"][0] for turn in page["turns"]])
        self.assertEqual([m["controllerNote"]["body"] for m in replies], [f"sample {n}" for n in range(12)])

    def test_follow_skips_reached_when_known_rows_are_settled(self):
        log = seat.Log(self.store, "host")
        first = log.add("owner", "hi")
        log.arrived(first)
        log.add("agent", "hello", final=True)
        reached_calls, step, pending = 0, [0], [None]
        real_reached = log.reached

        def count_reached():
            nonlocal reached_calls
            reached_calls += 1
            return real_reached()

        def holds(_seat):
            step[0] += 1
            if step[0] in (1, 2):
                # Heartbeats from other seats bump Store.stamp() while this chat is idle and settled.
                self.store.cache_put("context/live/other", 1000+step[0], {"used": step[0], "size": 500000, "busy": False})
                return True
            if step[0] == 3:
                pending[0] = log.add("owner", "next")
                return True
            if step[0] == 4:
                with self.store.db(True) as db:
                    db.execute("UPDATE seat_messages SET handed=?,delivered=?,steered=1 WHERE id=?", (1000.0, 1000.0, pending[0]))
                return True
            if step[0] == 5:
                with self.store.db(True) as db:
                    db.execute("UPDATE seat_messages SET steered=0,delivered=? WHERE id=?", (1001.0, pending[0]))
                return True
            if step[0] == 6:
                self.store.cache_put("context/live/other", 1006, {"used": 6, "size": 500000, "busy": False})
                return True
            return False

        with patch.object(log, "reached", count_reached), patch.object(log, "holds", holds), \
                patch.object(log, "gone", return_value="gone"), \
                patch.object(seat.time, "monotonic", return_value=100.0), \
                patch.object(seat.time, "sleep"):
            events = list(seat.follow(log, "seat-id", poll=0, lifetime=60))

        # 1 initial call + 2 calls while message `pending[0]` was unsettled (stored -> seen/during -> seen).
        self.assertEqual(reached_calls, 3)
        seen_steps = [(e["message"]["step"], bool(e["message"].get("during"))) for e in events if e.get("turn") == f"m{pending[0]}"]
        self.assertEqual(seen_steps, [("stored", False), ("seen", True), ("seen", False)])

    def test_follow_drains_bursts_past_100_messages_without_further_writes(self):
        log = seat.Log(self.store, "host")
        log.add("agent", "start", final=True)
        step = [0]

        def holds(_seat):
            step[0] += 1
            if step[0] == 1:
                with self.store.db(True) as db:
                    for i in range(105):
                        db.execute("INSERT INTO seat_messages(seat,role,text,at,final) VALUES('host','agent',?,?,1)", (f"burst {i}", 2000.0+i))
                return True
            return step[0] <= 3

        with patch.object(log, "holds", holds), patch.object(log, "gone", return_value="gone"), \
                patch.object(seat.time, "monotonic", return_value=100.0), patch.object(seat.time, "sleep"):
            events = list(seat.follow(log, "seat-id", poll=0, lifetime=60))

        got = [e["message"]["text"] for e in events if "message" in e]
        self.assertEqual(got, [f"burst {i}" for i in range(105)])


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")
        self.store.cache_put("keep", 1.0, {"ok": True})

    def test_backup_disables_target_journal_and_fsyncs_after_releasing_live_db(self):
        events, real_db, real_fsync, real_rename = [], self.store.db, os.fsync, Path.rename

        class Proxy:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def backup(self, target, *args, **kwargs):
                events.append(("backup", target.execute("PRAGMA journal_mode").fetchone()[0].lower(),
                               target.execute("PRAGMA synchronous").fetchone()[0],
                               target.execute("PRAGMA locking_mode").fetchone()[0].lower()))
                return self._conn.backup(target, *args, **kwargs)

        @contextlib.contextmanager
        def watched_db(write=False):
            with real_db(write) as db:
                yield Proxy(db)
            events.append(("db_closed",))

        def watched_fsync(fd):
            events.append(("fsync",))
            return real_fsync(fd)

        def watched_rename(path, dest):
            if path.suffix == ".part":
                events.append(("rename",))
            return real_rename(path, dest)

        with patch.object(self.store, "db", watched_db), \
                patch.object(os, "fsync", watched_fsync), \
                patch.object(Path, "rename", watched_rename):
            copy = self.store.backup()

        self.assertEqual(events, [("backup", "off", 0, "exclusive"), ("db_closed",), ("fsync",), ("rename",)] + ([] if machine.WINDOWS else [("fsync",)]))
        self.assertEqual([p.name for p in copy.parent.iterdir()], [copy.name])
        with contextlib.closing(sqlite3.connect(copy)) as check:
            self.assertEqual(check.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertNotEqual(check.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(check.execute("SELECT value FROM cache WHERE name='keep'").fetchone()[0], '{"ok": true}')

    def test_exclusive_lock_blocks_readers_and_writers_until_rollback(self):
        with self.store.db() as holder, contextlib.closing(sqlite3.connect(self.store.path, timeout=0)) as other:
            self.assertEqual(holder.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
            holder.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                other.execute("SELECT value FROM cache WHERE name='keep'").fetchone()
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                other.execute("BEGIN IMMEDIATE")
            holder.rollback()
            self.assertEqual(other.execute("SELECT value FROM cache WHERE name='keep'").fetchone()[0], '{"ok": true}')
            other.execute("BEGIN IMMEDIATE")
            other.rollback()

    def test_codes_without_a_socket(self):
        devices.prepare(self.store)
        code = devices.make_code(self.store)
        self.assertIsNone(devices.redeem(self.store, "!", ""))
        with patch.object(devices.time, "time", return_value=devices.time.time()+devices.LIFE+1):
            self.assertIsNone(devices.redeem(self.store, code, ""))
        self.assertEqual(devices.listing(self.store), [])
        self.assertTrue(devices.redeem(self.store, code, ""))
        self.assertIsNone(devices.redeem(self.store, code, ""))
        self.assertEqual(len(devices.listing(self.store)), 1)

    def test_lock_keeps_the_signed_in_device_and_does_not_spend_a_new_code(self):
        devices.prepare(self.store)
        self.store.patience = 0
        key = devices.redeem(self.store, devices.make_code(self.store), "")
        code = devices.make_code(self.store)
        with contextlib.closing(sqlite3.connect(self.store.path)) as holder:
            holder.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                devices.find(self.store, devices.digest(key))
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                devices.redeem(self.store, code, "")
            holder.rollback()
        self.assertEqual(len(devices.listing(self.store)), 1)
        self.assertIsNotNone(devices.find(self.store, devices.digest(key)))
        self.assertTrue(devices.redeem(self.store, code, ""))
        copy = Store(self.store.backup())
        devices.prepare(copy)
        self.assertEqual(devices.listing(copy), [])
        self.assertEqual(len(devices.listing(self.store)), 2)

    def test_sync_failure_cannot_publish_a_copy(self):
        with patch.object(os, "fsync", side_effect=OSError("full")), self.assertRaises(OSError):
            self.store.backup()
        self.assertEqual(list((self.root/"backups").iterdir()), [])

    def test_stamp_changes_across_back_to_back_closed_updates_without_open_reader(self):
        # No reader held open: short-lived connections open and close on every write.
        before = self.store.stamp()
        self.assertIsNotNone(before[-1])
        for n in range(1, 5):
            with self.store.db(True) as db:
                db.execute("UPDATE cache SET at=?,value=? WHERE name='keep'", (float(n), f'{{"n":{n}}}'))
            after = self.store.stamp()
            self.assertNotEqual(after[-1], before[-1], n)
            before = after
        # External closed connection (as controller/hook.py or statusline.py uses) also advances the change counter.
        with contextlib.closing(sqlite3.connect(self.store.path)) as ext:
            ext.execute("UPDATE cache SET at=9.0,value='{\"n\":9}' WHERE name='keep'")
            ext.commit()
        after_ext = self.store.stamp()
        self.assertNotEqual(after_ext[-1], before[-1])
        # A read-only query must not change stamp().
        with self.store.db() as db:
            db.execute("SELECT value FROM cache WHERE name='keep'").fetchone()
        self.assertEqual(self.store.stamp(), after_ext)

    def test_backup_clears_stale_part_wal_before_copy(self):
        from datetime import date
        folder = self.root/"backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        day = date(2026, 12, 25)
        part = folder/f"hub-{day.isoformat()}.part"
        # Simulate a crashed backup leaving a valid WAL file from stale data beside .part.
        with self.store.db() as db, contextlib.closing(sqlite3.connect(part)) as seed:
            db.backup(seed)
            self.assertEqual(seed.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        with contextlib.closing(sqlite3.connect(part)) as holder:
            holder.execute("SELECT 1 FROM cache").fetchone()
            with contextlib.closing(sqlite3.connect(part)) as stale_writer:
                stale_writer.execute("UPDATE cache SET value='{\"stale\": true}' WHERE name='keep'")
                stale_writer.commit()
            stale_wal = part.with_name(part.name+"-wal").read_bytes()
        part.with_name(part.name+"-wal").write_bytes(stale_wal)
        self.store.cache_put("keep", 99.0, {"fresh": True})
        with patch("hub.store.date") as clock:
            clock.today.return_value = day
            copy = self.store.backup()
        self.assertEqual([p.name for p in folder.iterdir()], [copy.name])
        with contextlib.closing(sqlite3.connect(copy)) as check:
            self.assertEqual(check.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(check.execute("SELECT value FROM cache WHERE name='keep'").fetchone()[0], '{"fresh": true}')

    def test_file_snapshot_restore_with_closed_connections(self):
        # Mirrors demo/record.py: snapshot db + -wal (skipping -shm), write more, then restore files in place.
        wal = self.store.path.with_name(self.store.path.name+"-wal")
        shm = self.store.path.with_name(self.store.path.name+"-shm")
        saved = {p: p.read_bytes() for p in (self.store.path, wal) if p.exists()}
        for n in range(1, 20):
            self.store.cache_put(f"extra-{n}", float(n), {"n": n, "pad": "x"*500})
        shm.unlink(missing_ok=True)
        for p, data in saved.items():
            p.write_bytes(data)
        if wal not in saved:
            wal.unlink(missing_ok=True)
        with self.store.db(True) as db:
            self.assertEqual(db.execute("SELECT value FROM cache WHERE name='keep'").fetchone()[0], '{"ok": true}')
            self.assertIsNone(db.execute("SELECT value FROM cache WHERE name='extra-1'").fetchone())
            db.execute("UPDATE cache SET at=2.0,value='{\"restored\": true}' WHERE name='keep'")
        self.assertIsNotNone(self.store.stamp()[-1])


SPRING_CHECK = r"""
globalThis.matchMedia = () => ({matches: false});
const {findRoom, rect, within} = await import("./spring.js");
const shared = (a, b) => Math.max(0, Math.min(a.r, b.r) - Math.max(a.l, b.l)) * Math.max(0, Math.min(a.b, b.b) - Math.max(a.t, b.t));
function oracle(want, {girl: {w, h}, top}, walls, area) {
  const low = {x: area.l, y: area.t + top}, high = {x: Math.max(area.l, area.r - w), y: Math.max(area.t + top, area.b - h)};
  const xs = [within(want.x, low.x, high.x)], ys = [within(want.y, low.y, high.y)];
  for (const wall of walls) { xs.push(wall.l - 8 - w, wall.r + 8); ys.push(wall.t - 8 - h, wall.b + 8 + top); }
  const sorted = (list, axis) => [...new Set(list.map(Math.round))].filter(n => n >= low[axis] && n <= high[axis]).sort((a, b) => Math.abs(a - want[axis]) - Math.abs(b - want[axis]));
  const across = sorted(xs, "x"), down = sorted(ys, "y");
  let best = null;
  for (const x of across) {
    if (best && (x - want.x) ** 2 >= best.cost) break;
    for (const y of down) {
      let cost = (x - want.x) ** 2 + (y - want.y) ** 2;
      if (best && cost >= best.cost) break;
      const body = rect(x, y - top, w, h + top);
      for (const wall of walls) { const hit = shared(body, wall); if (hit) cost += wall.weight + (wall.weight < 1e7 ? 0 : hit); }
      if (!best || cost < best.cost) best = {x, y, cost};
    }
  }
  return {best, brute: walls.length + across.length * down.length * walls.length};
}
const area = {l: 0, t: 0, r: 1200, b: 800}, size = {girl: {w: 50, h: 100}, top: 20}, want = {x: 1140, y: 690};
const freeCase = [{l: 0, t: 0, r: 1200, b: 50, weight: 1e9}];
const cornerBlocked = [{l: 0, t: 0, r: 1200, b: 50, weight: 1e9}, {l: 1000, t: 650, r: 1200, b: 800, weight: 1e9}, {l: 900, t: 550, r: 1020, b: 680, weight: 1e8}];
const tiled = [];
for (let c = 0; c < 20; c++) for (let r = 0; r < 5; r++) tiled.push({l: c * 60, t: r * 160, r: (c + 1) * 60, b: (r + 1) * 160, weight: 1e8});
const results = [];
for (const raw of [freeCase, cornerBlocked, tiled]) {
  let reads = 0;
  const walls = raw.map(w => ({l: w.l, t: w.t, r: w.r, weight: w.weight, get b() { reads++; return w.b; }}));
  const got = findRoom(want, size, walls, area);
  const ref = oracle(want, size, raw, area);
  results.push({got, want: ref.best, reads, brute: ref.brute});
}
console.log(JSON.stringify(results));
"""

FLOATING_CHECK = r"""
let keptCalls = 0, disconnectCalls = 0, observeCalls = [], rafQueue = [], resizePending = false, dirty = false, reflows = 0;
const touchRead = () => { if (dirty) { reflows++; dirty = false; } };
const makeStyle = () => new Proxy({}, {
  get(target, prop) { return target[prop] ?? ""; },
  set(target, prop, value) { dirty = true; target[prop] = String(value); return true; },
});
const makeEl = (tag, extra = {}) => Object.defineProperties({
  tagName: tag, hidden: false, dataset: {}, classList: {toggle() {}, add() {}, remove() {}},
  style: makeStyle(), children: [],
  addEventListener() {}, setAttribute() {}, removeAttribute(name) { if (name === "style") { dirty = true; this.style = makeStyle(); } },
  append(...nodes) { for (const n of nodes) n.parentElement = this; },
  replaceChildren(...nodes) { this.firstChild = nodes[0] || null; },
  insertAdjacentHTML() {}, focus() {}, setSelectionRange() {},
  getAttribute() { return "false"; },
  closest() { return null; }, matches() { return false; }, checkVisibility() { return true; },
  querySelector() { return null; }, querySelectorAll() { return []; },
}, Object.getOwnPropertyDescriptors(extra));
const view = makeEl("div", {id: "view"});
const header = makeEl("header", {getBoundingClientRect() { touchRead(); return {left: 0, top: 0, right: 1200, bottom: 56, width: 1200, height: 56}; }});
const recLink = makeEl("a");
const recEl = makeEl("div", {id: "recording", hidden: true, getBoundingClientRect() { touchRead(); return {left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0}; }});
const barEl = makeEl("form", {
  closest(sel) { return sel === ".composer" ? barEl : null; },
  getBoundingClientRect() { touchRead(); return {left: 0, top: 720, right: 1200, bottom: 800, width: 1200, height: 80}; },
});
const presenceEl = makeEl("small");
const sendInComposer = makeEl("button", {closest(sel) { return sel === ".composer" ? barEl : null; }});
const pageBtn = makeEl("button", {getBoundingClientRect() { return {left: 20, top: 100, right: 120, bottom: 140, width: 100, height: 40}; }});
const dialogueEl = makeEl("div", {scrollHeight: 500, scrollTop: 0, clientHeight: 400});
const composerEl = makeEl("form", {get offsetHeight() { touchRead(); return 80; }});
const textareaEl = makeEl("textarea", {value: ""});
const micEl = makeEl("button");
const infoEl = makeEl("small", {textContent: ""});
const chatRoot = makeEl("div", {
  querySelector(sel) {
    return {"#mic": micEl, ".dialogue": dialogueEl, ".composer": composerEl, ".composer textarea": textareaEl, ".chat-info": infoEl}[sel] || null;
  },
  querySelectorAll() { return []; },
});
const flChat = makeEl("div", {firstChild: null});
const flSelect = makeEl("select", {value: "", disabled: false, title: "", options: []});
const flState = makeEl("small", {textContent: "", dataset: {}});
const flFace = makeEl("span", {dataset: {}, innerHTML: ""});
const flLast = makeEl("button", {firstElementChild: {textContent: ""}});
const body = makeEl("body");
let boxRef = null;
const observers = [], roList = [];
globalThis.MutationObserver = class {
  constructor(cb) { this.cb = cb; observers.push(this); }
  observe(target, opts) { this.target = target; this.opts = opts; }
  disconnect() {}
};
globalThis.ResizeObserver = class {
  constructor(cb) { this.cb = cb; this.pending = false; roList.push(this); }
  observe(el) { observeCalls.push(el); this.pending = true; resizePending = true; }
  unobserve() {}
  disconnect() { disconnectCalls++; }
};
const store = () => { const m = {}; return {getItem: k => m[k] ?? null, setItem(k, v) { m[k] = String(v); }}; };
globalThis.localStorage = store();
globalThis.sessionStorage = store();
globalThis.innerWidth = 1200;
globalThis.innerHeight = 800;
globalThis.matchMedia = () => ({matches: false, addEventListener() {}});
globalThis.requestAnimationFrame = fn => { rafQueue.push(fn); return rafQueue.length; };
globalThis.addEventListener = () => {};
globalThis.document = {
  documentElement: {lang: "en", dataset: {hub: "agents"}},
  body,
  addEventListener(name,fn) { if(name==="workstatus")this.update=fn; },
  createElement(tag) {
    const el = makeEl(tag, {
      get offsetHeight() { touchRead(); return 50; },
      getBoundingClientRect() { touchRead(); return {left: 750, top: 90, right: 1190, bottom: 710, width: 440, height: 620}; },
      querySelector(sel) {
        return {".fl-chat": flChat, "select": flSelect, ".fl-state": flState, ".fl-face": flFace, ".fl-last": flLast}[sel] || null;
      },
    });
    if (tag === "section") boxRef = el;
    return el;
  },
  querySelector(sel) {
    if (sel === "#view") return view;
    if (sel === "body>header") return header;
    if (sel === "#recording") return recEl;
    if (sel === "#recording a") return recLink;
    return null;
  },
  querySelectorAll(sel) {
    if (sel.startsWith("main ")) { keptCalls++; return [pageBtn]; }
    if (sel.includes("#dock")) return [barEl, recEl];
    return [];
  },
};
const {startFloating} = await import("./floating.js");
const fl = startFloating({prepare: () => chatRoot, portrait: () => "", wears: () => "", quote: () => true, go: () => {}, toast: () => {}});
fl.page("chat/host", "host");
const viewMo = observers.find(o => o.target === view);
const flushRaf = () => { while (rafQueue.length) rafQueue.shift()(); };
const flushResize = () => {
  resizePending = false;
  for (const ro of roList) if (ro.pending) { ro.pending = false; ro.cb(); }
};
// Trigger initial mount so barEl is observed once.
viewMo.cb([{target: view, addedNodes: [{nodeType: 1}], removedNodes: []}]);
flushRaf();
flushResize();

// 1. Text-only and composer-internal mutations must be ignored completely.
keptCalls = 0; disconnectCalls = 0; observeCalls = [];
viewMo.cb([
  {target: presenceEl, addedNodes: [{nodeType: 3}], removedNodes: [{nodeType: 3}]},
  {target: sendInComposer, addedNodes: [{nodeType: 1}], removedNodes: []},
]);
const ignoredRaf = rafQueue.length;
flushRaf();
flushResize();
const ignoredKept = keptCalls;

// 2. Real element mutation outside .composer must not disconnect/re-observe ResizeObserver or double-run fit().
keptCalls = 0; disconnectCalls = 0; observeCalls = []; resizePending = false;
viewMo.cb([{target: view, addedNodes: [{nodeType: 1}], removedNodes: []}]);
const realRaf = rafQueue.length;
flushRaf();
const resizeQueued = resizePending;
flushResize();
const afterElement = {realRaf, disconnectCalls, reobserved: observeCalls.length, resizeQueued, keptCalls};

// 3. With mini chat open and overlapping helper, fit() must batch layout reads before style writes (0 reflows).
globalThis.__helperOpts.pick("other");
globalThis.innerHeight = 600;
dirty = false; reflows = 0;
globalThis.__helperOpts.resized();
const openFit = {hidden: boxRef.hidden, reflows, dirtyAfterWrite: dirty};

fl.page("tasks", "host");
const dots=[];
for(const [state,answerId] of [["idle",4],["active",4],["idle",4],["idle",6]]){
  globalThis.statusRow={state,answerId};
  document.update();
  dots.push(fl.fresh("host"));
  if(dots.length===3){fl.page("chat/host","host");fl.page("tasks","host");}
}
fl.page("chat/host","host");
fl.page("tasks","host");
document.update();
dots.push(fl.fresh("host"));
console.log(JSON.stringify({ignoredRaf, ignoredKept, afterElement, openFit, dots}));
"""

CHAT_CHECK = r"""
const writes = {};
const trackText = (name, initial = "") => {
  let value = initial;
  return {
    get textContent() { return value; },
    set textContent(next) { writes[name] = (writes[name] || 0) + 1; value = String(next); },
  };
};
const baseEl = (extra = {}) => Object.defineProperties({
  hidden: false, disabled: false, readOnly: false, value: "", title: "", placeholder: "", maxLength: 16000,
  dataset: {}, options: [], textContent: "",
  setAttribute() {}, remove() {}, replaceChildren() {}, focus() {}, setSelectionRange() {},
}, Object.getOwnPropertyDescriptors(extra));
const soon = baseEl(trackText("soon", ""));
const els = {
  "textarea": baseEl(),
  "button[type=submit]": baseEl(trackText("send", "Send \u2191")),
  "#mic": baseEl(),
  ".chat-head h2": baseEl(),
  "#presence": baseEl(trackText("presence", "")),
  ".welcome h2": baseEl(trackText("welcomeTitle", "")),
  ".welcome p": baseEl(trackText("welcomeText", "")),
  ".dialogue": baseEl(),
  ".suggestions": baseEl(),
  ".chat-info": baseEl(trackText("info", "")),
  ".chat-away": baseEl(trackText("away", "")),
  "#earlier": baseEl(),
  "form": baseEl(),
  ".welcome": baseEl({hidden: true}),
  ".chat-swap": baseEl(),
  ".stop": baseEl(),
  ".chat-head": baseEl({hidden: true}),
  "#check": baseEl({hidden: true}),
  "#model": baseEl(),
  "#effort": baseEl(),
  ".send-wait": baseEl({hidden: true, textContent: ""}),
  ".live-effort": baseEl({hidden: true, querySelector: sel => sel === "small" ? soon : baseEl()}),
  ".voice-time": baseEl({hidden: true}),
  ".chat-wait": baseEl({hidden: true}),
  ".chat-back": baseEl({hidden: true}),
  "#latest": baseEl({hidden: true}),
};
const panel = {
  className: "", classList: {toggle() {}}, dataset: {}, innerHTML: "", isConnected: true,
  querySelector: sel => els[sel] || null,
  querySelectorAll: () => [],
};
const rec = baseEl({hidden: true, querySelector: () => baseEl()});
globalThis.Option = class { constructor(text, value) { this.text = text; this.value = value; } };
globalThis.ResizeObserver = class { observe() {} };
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.document = {
  documentElement: {lang: "en", dataset: {hub: "agents"}}, hidden: false,
  addEventListener() {}, dispatchEvent() {},
  createElement: () => panel,
  querySelector: sel => sel === "#recording" ? rec : null,
};
let observed = 0, doneHeartbeats;
const heartbeatsReady = new Promise(resolve => { doneHeartbeats = resolve; });
globalThis.__onObserve = () => { if (++observed === 5) doneHeartbeats(); };
let baselineDone = false, presenceAtBaseline = 0, sendAtBaseline = 0;
globalThis.fetch = async () => ({
  ok: true, status: 200,
  json: async () => ({
    binding: "b1", boot: "t1", canSteer: true, canStop: true, media: true, lazy: false,
    standing: true, models: {m: {label: "M", levels: ["high"]}}, model: "m", effort: "high",
    waiting: false, ticket: "k1", state: "idle",
  }),
});
globalThis.__stream = async () => {
  if (!baselineDone) {
    baselineDone = true;
    presenceAtBaseline = writes.presence || 0;
    sendAtBaseline = writes.send || 0;
  }
  return new Response(new ReadableStream({
    start(controller) {
      const enc = new TextEncoder();
      for (let i = 0; i < 4; i++) controller.enqueue(enc.encode(`{"state":"idle","syncedAt":${1000 + i}}\n`));
      controller.close();
    },
  }));
};
const {startChats} = await import("./chat.js");
startChats();
await heartbeatsReady;
const presenceOnHeartbeats = (writes.presence || 0) - presenceAtBaseline;
const sendOnHeartbeats = (writes.send || 0) - sendAtBaseline;
const sendBeforeTyping = writes.send || 0, infoBeforeTyping = writes.info || 0, soonBeforeTyping = writes.soon || 0;
for (const draft of ["h", "he", "hel", "hell", "hello"]) {
  els["textarea"].value = draft;
  els["textarea"].oninput();
}
console.log(JSON.stringify({
  presenceAtBaseline,
  presenceOnHeartbeats,
  sendOnHeartbeats,
  sendOnTyping: (writes.send || 0) - sendBeforeTyping,
  infoOnTyping: (writes.info || 0) - infoBeforeTyping,
  soonOnTyping: (writes.soon || 0) - soonBeforeTyping,
}));
process.exit(0);
"""

PHONE_CHECK = r"""
const load = async (tag, conn, navEntries, resEntries) => {
  const listeners = {};
  if (conn) conn.addEventListener = (type, fn) => { (listeners[type] ||= []).push(fn); };
  globalThis.window = {visualViewport: null};
  globalThis.document = {
    documentElement: {dataset: {hub: "agents", ready: "1"}, classList: {contains: () => false}},
    querySelector: () => null,
  };
  globalThis.matchMedia = () => ({matches: true});
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  Object.defineProperty(globalThis, "navigator", {value: {connection: conn}, configurable: true});
  const state = {now: 5000, nav: navEntries, res: [...resEntries]};
  Object.defineProperty(globalThis, "performance", {
    value: {now: () => state.now, getEntriesByType: kind => kind === "navigation" ? state.nav : state.res},
    configurable: true,
  });
  const mod = await import(`./phone.js?case=${tag}`);
  return {mod, state, fire: () => { for (const fn of listeners.change || []) fn(); }};
};

// 1. iPhone cached repeat visit on fast Wi-Fi: cached assets dropped, <20 KB HTML+JSON, fast TTFB.
const cachedNav = [{name: "https://hub/ultra", startTime: 0, transferSize: 4000, encodedBodySize: 3800, requestStart: 10, responseStart: 30, responseEnd: 35}];
const cachedRes = [
  {name: "https://hub/v/abc/ultra.js", startTime: 35, transferSize: 0, encodedBodySize: 40000, requestStart: 35, responseStart: 36, responseEnd: 37},
  {name: "https://hub/api/ultra/host/dashboard", startTime: 40, transferSize: 5000, encodedBodySize: 4800, requestStart: 40, responseStart: 55, responseEnd: 60},
];
const iosCached = (await load("ios-cached", undefined, cachedNav, cachedRes)).mod.sparing();

// 2. iPhone with zero uncached entries (parts.length === 0).
const iosEmpty = (await load("ios-empty", undefined, [{name: "https://hub/ultra", startTime: 0, transferSize: 0, encodedBodySize: 4000, requestStart: 10, responseStart: 20, responseEnd: 25}], [])).mod.sparing();

// 3. iPhone slow latency repeat visit (<20 KB, TTFB 250ms > 120ms) still spares data.
const slowSmallNav = [{name: "https://hub/ultra", startTime: 0, transferSize: 4000, encodedBodySize: 3800, requestStart: 10, responseStart: 260, responseEnd: 270}];
const iosSlowTtfb = (await load("ios-slow-ttfb", undefined, slowSmallNav, [])).mod.sparing();

// 4. iPhone slow bandwidth first visit (>=20 KB, 50 KB in 200ms < 1000 B/ms, low TTFB) still spares data.
const slowBwRes = [{name: "https://hub/v/abc/ultra.js", startTime: 10, transferSize: 52000, encodedBodySize: 50000, requestStart: 10, responseStart: 40, responseEnd: 240}];
const iosSlowBw = (await load("ios-slow-bw", undefined, [], slowBwRes)).mod.sparing();

// 5. Android tablet on fast Wi-Fi ignores slow initial cellular entries without falling through to measured().
const wifiConn = {type: "wifi", effectiveType: "4g", downlink: 10, saveData: false};
const androidWifi = (await load("android-wifi", wifiConn, slowSmallNav, [])).mod.sparing();

// 6. Android fast home Wi-Fi -> slow Wi-Fi (downlink: 1) with immutable fast navigation entry must spare data.
const dropConn = {type: "wifi", effectiveType: "4g", downlink: 10, saveData: false};
const drop = await load("android-drop", dropConn, cachedNav, cachedRes);
const fastHome = drop.mod.sparing();
drop.state.now = 6000;
dropConn.downlink = 1;
drop.fire();
const slowWifiAfterFast = drop.mod.sparing();

// 7. Android cellular (immutable slow navigation) -> Wi-Fi -> unknown network (no stale re-latch, measures post-switch traffic) -> saveData -> 3g.
const dynConn = {type: "cellular", effectiveType: "4g", downlink: 10, saveData: false};
const dyn = await load("android-switch", dynConn, slowSmallNav, []);
let notified = 0;
dyn.mod.onFilms(() => { notified++; });
const onCell = dyn.mod.sparing();
dyn.state.now = 6000; dynConn.type = "wifi"; dynConn.downlink = 10; dyn.fire();
const afterWifi = dyn.mod.sparing();
dyn.state.now = 7000; dynConn.type = "other"; dynConn.downlink = null; dyn.fire();
const unknownBeforeTraffic = dyn.mod.sparing();
dyn.state.res.push({name: "https://hub/api/look", startTime: 7100, transferSize: 3000, encodedBodySize: 2800, requestStart: 7100, responseStart: 7350, responseEnd: 7360});
const unknownAfterSlowTraffic = dyn.mod.sparing();
dyn.state.now = 8000; dyn.fire();
dyn.state.res.push({name: "https://hub/api/look", startTime: 8100, transferSize: 3000, encodedBodySize: 2800, requestStart: 8100, responseStart: 8120, responseEnd: 8125});
const unknownAfterFastTraffic = dyn.mod.sparing();
dyn.state.now = 9000; dynConn.type = "wifi"; dynConn.downlink = 10; dynConn.saveData = true; dyn.fire();
const saveData = dyn.mod.sparing();
dyn.state.now = 10000; dynConn.saveData = false; dynConn.effectiveType = "3g"; dyn.fire();
const slowEff = dyn.mod.sparing();

console.log(JSON.stringify({
  iosCached, iosEmpty, iosSlowTtfb, iosSlowBw, androidWifi, fastHome, slowWifiAfterFast,
  onCell, afterWifi, unknownBeforeTraffic, unknownAfterSlowTraffic, unknownAfterFastTraffic, saveData, slowEff, notified,
}));
process.exit(0);
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class FloatingAndChatTests(unittest.TestCase):
    def run_node(self, folder, script, *args):
        (folder/"package.json").write_text('{"type":"module"}')
        page_words(folder)
        (folder/"check.mjs").write_text(script)
        done = subprocess.run([shutil.which("node"), "check.mjs", *args], cwd=folder, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_spring_find_room_prunes_wall_checks_and_matches_brute_force(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copy(STATIC/"spring.js", folder/"spring.js")
        (folder/"touch.js").write_text("export const fly=()=>{},jelly=()=>({});")
        results = self.run_node(folder, SPRING_CHECK)
        for row in results:
            self.assertEqual(row["got"], row["want"])
        # Worst-case tiled viewport where every candidate touches a wall (best.cost >= 1e8).
        tiled = results[-1]
        self.assertLess(tiled["reads"], tiled["brute"]*0.2, tiled)

    def test_floating_avoids_double_fit_text_mutations_and_reflows(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("floating.js", "spring.js"):
            shutil.copy(STATIC/name, folder/name)
        stubs = {
            "lang.js": "export const tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??'')+b);export const phrases={named:/^$/};",
            "targets.js": 'export const targets=[{id:"host",name:"Host",kind:"controller"},{id:"other",name:"Other",kind:"controller"}];',
            "rules.js": 'export const controllerStatus=id=>id==="host"&&globalThis.statusRow||{state:"idle"};export const linkFor=()=>null;',
            "ui.js": 'export const esc=s=>String(s),opt=(v,t)=>`<option value="${v}">${t}</option>`;',
            "phone.js": "export const high=()=>globalThis.innerHeight;",
            "shown.js": "export const called=t=>t.name;",
            "touch.js": "export const fly=()=>{},jelly=()=>({});",
            "helper.js": (
                "export function startHelper(opts){globalThis.__helperOpts=opts;"
                "const root={hidden:false,querySelector:()=>({focus(){}})};"
                "return {root,show(on){root.hidden=!on;},paint(){},rest(){},done(){},inChats:()=>true,plain:()=>false,settings:()=>({}),head(){},"
                "place(walls,push){return walls.some(w=>w.weight===1e7)?{l:760,t:200,r:870,b:310,off:push?0:50}:{l:760,t:200,r:870,b:310,off:0};}};}"
            ),
        }
        for name, content in stubs.items():
            (folder/name).write_text(content)
        out = self.run_node(folder, FLOATING_CHECK)
        self.assertEqual(out["dots"], [False, False, False, True, False])
        self.assertEqual((out["ignoredRaf"], out["ignoredKept"]), (0, 0), out)
        self.assertEqual(out["afterElement"], {"realRaf": 1, "disconnectCalls": 0, "reobserved": 0, "resizeQueued": False, "keptCalls": 1}, out)
        self.assertEqual(out["openFit"], {"hidden": False, "reflows": 0, "dirtyAfterWrite": True}, out)

    def test_chat_guards_unchanged_text_content_on_keystrokes_and_heartbeats(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copy(STATIC/"chat.js", folder/"chat.js")
        stubs = {
            "lang.js": "export const english=true,say=x=>x,tr=(s,...v)=>s.reduce((a,b,i)=>a+(v[i-1]??'')+b);",
            "lane.js": "export const stream=(...a)=>globalThis.__stream(...a);",
            "ui.js": "export const api=async()=>({});",
            "rules.js": 'export const agentFor=()=>"Claude",linkFor=()=>null,observeSession=()=>globalThis.__onObserve(),paintSessions=()=>{},standingIn=()=>false;',
            "timeline.js": "export const timeline=()=>({working(){},page(){},live(){},clear(){},scroll(){},nearEnd:()=>true,began(){},rename(){},accepted(){}});",
            "dictation.js": "export const dictation=()=>({current:()=>false,listening:()=>false,stop:async()=>true,start(){}});",
            "prompts.js": 'export const tongue=()=>({turned(){},wanted(){},kept:{pairs:[]},words:()=>"",said:()=>"",ready:async()=>{}});export const unturned=x=>x;',
            "media.js": "export const attachment=()=>{},preview=()=>{},picker=()=>({update(){},undecided:()=>false,loading:()=>false,has:()=>false,pending:()=>false,whole:()=>true,list:()=>[],look:()=>({}),forget(){}});",
            "thumbs.js": "export const showPictures=()=>{},thumbs=()=>({known(){}});",
            "uploads.js": "export const sender=()=>()=>{};",
            "attention.js": "export const decisions=()=>({reset(){},update(){}});",
            "targets.js": 'export const targets=[{id:"host",name:"Host",kind:"controller",about:"",ai:""}];',
            "floating.js": "export const onlyNames=()=>false;",
            "drafts.js": "export const chatDraft=()=>({save(){},sent(){}});",
            "stop.js": "export const stopButton=()=>()=>{};",
            "shift.js": 'export const dutyLine=()=>Object.assign(()=>{},{offered:()=>false}),writer=()=>"";',
        }
        for name, content in stubs.items():
            (folder/name).write_text(content)
        out = self.run_node(folder, CHAT_CHECK)
        self.assertEqual(out, {"presenceAtBaseline": 2, "presenceOnHeartbeats": 0, "sendOnHeartbeats": 0, "sendOnTyping": 0, "infoOnTyping": 0, "soonOnTyping": 0}, out)

    def test_phone_sparing_handles_cached_visits_wifi_and_network_switches(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copy(STATIC/"phone.js", folder/"phone.js")
        out = self.run_node(folder, PHONE_CHECK)
        self.assertEqual(out, {
            "iosCached": False, "iosEmpty": False, "iosSlowTtfb": True, "iosSlowBw": True,
            "androidWifi": False, "fastHome": False, "slowWifiAfterFast": True,
            "onCell": True, "afterWifi": False, "unknownBeforeTraffic": False,
            "unknownAfterSlowTraffic": True, "unknownAfterFastTraffic": False,
            "saveData": True, "slowEff": True, "notified": 5,
        }, out)


if __name__ == "__main__":
    unittest.main()
