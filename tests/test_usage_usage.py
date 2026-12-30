"""Usage accounting: Claude attribution, 1h model breakdown, touch tooltips, Grok Build, Claude quota freshness, clock jumps, and races."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from hub import claude_usage, metering, shifts, usage
from hub.server import STATIC
from hub.store import SCHEMA, Store
from empty_db import fresh_store
from hub.targets import HOST_LEDGER, Target
from page_words import page_words


def claude_line(ident, cwd, fresh=100, cached=0, cache_write=0, output=0, model="claude-opus-4-6"):
    return json.dumps({
        "type": "assistant", "timestamp": "2026-06-01T10:00:00+00:00", "requestId": ident, "cwd": str(cwd),
        "message": {"id": ident, "model": model, "usage": {
            "input_tokens": fresh, "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": cache_write, "output_tokens": output}}
    }, separators=(",", ":")) + "\n"


USAGE_JS_CHECK = r"""
globalThis.innerWidth = 800;
globalThis.innerHeight = 600;
globalThis.requestAnimationFrame = () => {};
let scrolled = 0;
const rect = () => ({left: 50, top: 200 - scrolled, width: 40, height: 20, bottom: 220});
const classes = () => { const s = new Set(); return {s, add: c => s.add(c), remove: c => s.delete(c)}; };
const makeSlot = i => ({
  dataset: {i: String(i)}, classList: classes(),
  firstElementChild: {getBoundingClientRect: rect},
  closest(sel) { return sel.includes(".use-slot") ? this : null; }
});
const slots = Array.from({length: 24}, (_, i) => makeSlot(i));
const plot = {
  querySelector: s => slots[Number(s.match(/\d+/)[0])],
  contains: el => slots.includes(el),
  matches: () => false
};
const row0 = {
  dataset: {name: "Alpha"}, classList: classes(), focusVisible: false,
  matches(sel) { return sel === ":focus-visible" && this.focusVisible; },
  querySelector: s => s === ".use-bar" ? {getBoundingClientRect: rect} : null,
  closest(sel) { return sel.includes(".use-row") ? this : null; }
};
const area = {
  querySelector: s => s === ".use-plot" ? plot : s === ".use-spoken" ? {textContent: ""} : null,
  querySelectorAll: s => s === ".use-row" ? [row0] : []
};
const tip = {
  open: false, isConnected: true, style: {}, innerHTML: "",
  matches: s => s === ":popover-open" && tip.open,
  showPopover: () => { tip.open = true; },
  hidePopover: () => { tip.open = false; },
  getBoundingClientRect: rect,
  querySelectorAll: () => []
};
const btn1h = {dataset: {period: "1h"}, setAttribute() {}};
const btnAll = {dataset: {period: "all"}, setAttribute() {}};
const body = {innerHTML: "", querySelectorAll: () => [], querySelector: () => null};
const root = {
  innerHTML: "",
  contains: el => el === row0 || slots.includes(el),
  querySelector: s => s === ".use-body" ? body : s === ".use-tip" ? tip : s === '[data-channel="claude"]' ? area : null,
  querySelectorAll: s => s === "[data-period]" ? [btn1h, btnAll] : []
};
const menu = {closest: () => null};
const foreignRow = {closest(sel) { return sel.includes(".use-row") ? this : null; }};
const listeners = new Map();
const countListeners = () => [...listeners.values()].reduce((n, s) => n + s.size, 0) - permanent;
const fire = (type, e = {}) => { for (const fn of [...(listeners.get(type) || [])]) fn(e); };
globalThis.document = {
  documentElement: {lang: "en", classList: classes()},
  createElement: () => root,
  addEventListener: (t, fn, opts) => {
    if (!listeners.has(t)) listeners.set(t, new Set());
    listeners.get(t).add(fn);
    opts?.signal?.addEventListener("abort", () => listeners.get(t).delete(fn), {once: true});
  },
  removeEventListener: (t, fn) => { listeners.get(t)?.delete(fn); }
};
globalThis.window = globalThis;
globalThis.addEventListener = document.addEventListener;
const {usagePage} = await import("./usage.js");
const permanent = listeners.get("visibilitychange").size;  // The device clock follows the whole page.
if (permanent !== 1) throw Error("expected one clock listener");
usagePage(DATA, () => {});
btnAll.onclick();
const htmlAll = body.innerHTML;
btn1h.onclick();
const html1h = body.innerHTML;
if (!html1h.includes("<h4>Every 5 minutes</h4>")) throw Error("wrong hourly scale");
if (!/<\/small>(<\/div>)+<p class="use-spoken"/.test(html1h)) throw Error("last tick missing");
if (/<p(?: data-tone="(?!warn)[^"]*")?><span role="img"[^>]*>⚠/.test(html1h)) throw Error("ordinary note shown as warning");
const tapSlot = s => {
  fire("pointerdown", {pointerType: "touch", target: s});
  plot.onpointerdown({pointerType: "touch", target: s});
  plot.onpointerleave({pointerType: "touch"});
};
tapSlot(slots[5]);
const slotAfterLeave = tip.open && slots[5].classList.s.has("on");
fire("pointerdown", {pointerType: "touch", target: slots[5]});
plot.onpointerdown({pointerType: "touch", target: slots[5]});
plot.onpointermove({pointerType: "touch", target: slots[5]});
plot.onpointerleave({pointerType: "touch"});
const slotAfterToggle = !tip.open && !slots[5].classList.s.has("on") && countListeners() === 0;
tapSlot(slots[5]);
fire("pointercancel", {pointerType: "touch"});
const slotAfterCancel = !tip.open && !slots[5].classList.s.has("on") && countListeners() === 0;
tapSlot(slots[5]);
fire("pointerdown", {pointerType: "touch", target: menu});
const slotAfterOutside = !tip.open && countListeners() === 0;
const tapRow = () => {
  fire("pointerdown", {pointerType: "touch", target: row0});
  row0.onpointerenter({pointerType: "touch"});
  row0.onpointerdown({pointerType: "touch", target: row0});
  row0.onpointerleave({pointerType: "touch"});
};
tapRow();
const rowAfterLeave = tip.open;
scrolled += 30;
fire("scroll", {target: document});
const rowAfterScroll = !tip.open && countListeners() === 0;
tapRow();
row0.focusVisible = false;
fire("pointerdown", {pointerType: "touch", target: row0});
row0.onpointerdown({pointerType: "touch", target: row0});
row0.onfocus();
const rowAfterToggleAndFocus = !tip.open && countListeners() === 0;
row0.focusVisible = true;
row0.onfocus();
const rowKeyboardOpen = tip.open;
row0.onblur();
const rowKeyboardBlur = !tip.open && countListeners() === 0;
row0.focusVisible = false;
tapRow();
fire("pointerdown", {pointerType: "touch", target: foreignRow});
const rowAfterForeignOutside = !tip.open && countListeners() === 0;
tapRow();
plot.onkeydown({key: "ArrowLeft", preventDefault() {}});
const keyAfterRow = tip.open && slots[11].classList.s.has("on");
btn1h.onclick();
const detachedOnRedraw = countListeners() === 0;
tapSlot(slots[5]);
tip.isConnected = false;
tip.open = false;
fire("pointerdown", {pointerType: "touch", target: slots[5]});
const detachedWhenGone = countListeners() === 0;
tip.isConnected = true;
plot.onpointermove({pointerType: "mouse", target: slots[5]});
const mouseSlotOpen = tip.open;
plot.onpointerleave({pointerType: "mouse"});
const mouseSlotLeft = !tip.open;
row0.onpointerenter({pointerType: "mouse"});
const mouseRowOpen = tip.open;
row0.onpointerleave({pointerType: "mouse"});
const mouseRowLeft = !tip.open;
console.log(JSON.stringify({html1h, htmlAll, slotAfterLeave, slotAfterToggle, slotAfterCancel, slotAfterOutside, rowAfterLeave, rowAfterScroll,
  rowAfterToggleAndFocus, rowKeyboardOpen, rowKeyboardBlur, rowAfterForeignOutside, keyAfterRow, detachedOnRedraw, detachedWhenGone,
  mouseSlotOpen, mouseSlotLeft, mouseRowOpen, mouseRowLeft}));
"""


class PollTests(unittest.TestCase):
    """Only the sampler uses this connection. The provider threads return fixed answers."""
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        self.store = Mock(db=Mock(return_value=db))
        self.store.cache = lambda name: Store.cache(self.store, name)
        self.enterContext(patch.object(usage, "BALANCE", self.root/"no-balance.json"))

    def test_missing_codex_zero_cannot_replay_a_thread(self):
        now = 1800000000
        for offset, total in enumerate((100, 0, 110)):
            reading = {"rows": [usage.Counter("thread", "Lab", total)], "missing": int(total == 0)}
            usage.save_sample(self.store, {"codex": reading}, {}, [], now+offset*300)
        self.assertEqual(usage.report(self.store, now+600)["periods"]["1h"]["codex"], {"Lab": 10})

    def test_host_and_working_copy_have_separate_owners(self):
        from controller import deepseek
        host = Target("host", "controller", "Host", "Host", self.root/"hub")
        lab = Target("lab", "controller", "Lab", "Lab", self.root/"projects/lab")
        acting = host.folder/".work/acting"
        paths = [host.folder/"packets/a", acting/"lab-1/files/helper", acting/"lab-2/files"]
        rows = [(str(i), str(path), count, 1) for i, (path, count) in enumerate(zip(paths, (7, 11, 13)))]
        with self.store.db() as db:
            db.execute("INSERT INTO shifts(seat,holder,state,why,at,actor,thread) VALUES('lab','codex','on','',1,'me','test')")
        with (patch.dict(claude_usage.BUILT_IN, {"host": host, "lab": lab}, clear=True),
              patch.object(shifts, "ACTING", acting), patch.object(deepseek, "renew"),
              patch.object(metering, "read_rows", return_value=rows),
              patch.multiple(metering, coded=dict, discover=lambda cfg: [{"name": "lab"}], codex_limits=lambda: None,
                             cli_limits=lambda *a: None, xai_limits=lambda *a: None, claude_limits=lambda *a: None)):
            metering.collect(self.store, {"project_root": str(self.root/"projects")})
        counters = self.store.cache("usage")[1]["sources"]["codex"]
        self.assertEqual(counters["totals"], {HOST_LEDGER: 7, "lab": 11, usage.UNKNOWN: 13})

    def test_paid_receipts_follow_finish_time_at_la_midnight(self):
        midnight = 1793516400
        for at, rows in ((midnight-150, []), (midnight+150, [
                usage.Counter("a", "Lab", 7, midnight-1), usage.Counter("b", "Lab", 11, midnight+1),
                usage.Counter("b", "Lab", 11, midnight+1)])):
            usage.save_sample(self.store, {p: {"rows": rows} for p in ("deepseek", "openai")}, {}, [], at)
        report = usage.report(self.store, midnight+150)
        for key in ("openai", "deepseek"):
            self.assertEqual([r[:2] for r in report["hours"][key]["Lab"]], [[midnight-3600, 7], [midnight, 11]])

    def test_receipt_finished_during_previous_poll_counts_once(self):
        midnight = 1793516400
        rows = [usage.Counter("earlier", "Lab", 7, midnight-10),
                usage.Counter("late", "Lab", 11, midnight-1)]
        for offset in (0, 300, 600):
            readings = {key: {"rows": rows if offset else []} for key in ("deepseek", "openai")}
            usage.save_sample(self.store, readings, {}, [], midnight+offset+3, started=midnight+offset-3)
        report = usage.report(self.store, midnight+603)
        for key in ("deepseek", "openai"):
            self.assertEqual(report["periods"]["1h"][key], {"Lab": 11})
            self.assertEqual(report["hours"][key]["Lab"][0][:2], [midnight-3600, 11])

    def test_receipt_overlap_survives_one_missed_reading(self):
        now = 1800000000
        rows = [usage.Counter("late", "Lab", 11, now-1)]
        keys = ("deepseek", "openai")
        usage.save_sample(self.store, {k: {"rows": []} for k in keys}, {}, [], now, started=now-3)
        # Older caches only have the poll start at the top level.
        at, sample = self.store.cache("usage")
        sample["sources"]["openai"].pop("started", None)
        Store.cache_put(self.store, "usage", at, sample)
        usage.save_sample(self.store, {"deepseek": None}, {}, [], now+300, started=now+297)
        for offset in (600, 900):
            usage.save_sample(self.store, {k: {"rows": rows} for k in keys}, {}, [], now+offset, started=now+offset-3)
        report = usage.report(self.store, now+900)
        for key in keys:
            self.assertEqual(report["periods"]["1h"][key], {"Lab": 11}, key)
            self.assertEqual(report["hours"][key]["Lab"][0][:2], [now-3600, 11])

    def test_quota_and_chart_include_the_same_first_receipt(self):
        now = 1800000000
        rows = [usage.Counter("first", "Lab", 7, now-86400)]
        for at, items in ((now-86500, []), (now-86200, rows), (now, rows)):
            usage.save_sample(self.store, {"deepseek": {"rows": items}}, {}, [], at)
        self.assertEqual(usage.report(self.store, now)["periods"]["24h"]["deepseek"], {"Lab": 7})
        self.assertEqual(usage.quota(self.store, now)["deepseek"]["day"], 7)

    def test_paid_receipts_skip_private_folders(self):
        from controller import deepseek
        for folder in ("app", "secret-files"):
            (self.root/folder).mkdir()
        project = Mock()
        project.receipts.return_value = {"deepseek": {"rows": [usage.Counter("one", "app", 45)]}}
        cfg = {"project_root": str(self.root), "exclude": [], "projects": {}}
        with (patch.object(metering, "coded", return_value={"app": project}),
              patch.multiple(metering, codex_limits=lambda: None, cli_limits=lambda *a: None,
                             xai_limits=lambda *a: None, claude_limits=lambda *a: None, codex=lambda *a: None),
              patch.object(deepseek, "renew"), patch("time.time", return_value=1800000000)):
            metering.collect(self.store, cfg)
        data = self.store.cache("usage")[1]
        self.assertEqual(data["projects"], ["app"])
        self.assertEqual(data["sources"]["deepseek"]["totals"], {"app": 45})

    def test_duplicate_poll_cannot_replace_a_counter(self):
        for total in (50, 80):
            rows = [usage.Counter("one", "app", total), usage.Counter("bad", "app", -1)]
            usage.save_sample(self.store, {"codex": {"rows": rows}}, {}, ["app"], 1800000000)
            self.store.db.assert_called_with(True)  # Lock before comparing with the prior poll.
        source = self.store.cache("usage")[1]["sources"]["codex"]
        self.assertEqual((source["samples"], source["totals"]), (1, {"app": 50}))

    def test_late_poll_counts_new_threads_within_clock_tolerance(self):
        now = 1800000000
        for at, rows in ((now, []), (now+600, [usage.Counter("one", "app", 7, now+630),
                                              usage.Counter("two", "app", 9, now+631)])):
            usage.save_sample(self.store, {"codex": {"rows": rows}}, {}, ["app"], at)
        report = usage.report(self.store, now+600)
        self.assertIsNone(report["sources"]["codex"]["gap"])
        self.assertEqual(report["periods"]["1h"]["codex"], {"app": 7})
        with self.store.db() as db:
            self.assertEqual(usage.increments(db, now+600), {})
            self.assertEqual(usage.slots(db, now+300, 300)["codex"]["app"][0][:2], [now+300, 7])

    def test_future_full_window_cannot_mark_an_account_empty(self):
        now = 1800000000
        usage.save_sample(self.store, {}, {"codex": [metering.window("week", 100, now+86400)]}, [], now)
        self.assertNotIn("codex", usage.spent(self.store, now-3600))
        self.assertIn("codex", usage.spent(self.store, now-30))
        usage.save_sample(self.store, {}, {"codex": None}, [], now+300)
        self.assertIn("codex", usage.spent(self.store, now+3600))

    def test_partial_codex_poll_cannot_assign_previous_usage_to_new_work(self):
        now = 1800000000
        week = metering.window("7 days", 100, now+86400)
        short = metering.window("5 hours", 20, now+8000)
        for offset, window, a, b in ((0, dict(week, used=90), 1, 1), (300, week, 11, 1), (600, short, 11, 11)):
            rows = [usage.Counter("a", "Lab", a), usage.Counter("b", "Art", b)]
            usage.save_sample(self.store, {"codex": {"rows": rows}}, {"codex": [window]}, [], now+offset)
        windows = usage.report(self.store, now+600)["limits"]["codex"]["windows"]
        self.assertNotIn("estimated", next(w for w in windows if w["label"] == week["label"]))
        self.assertEqual(shifts.quota(self.store, "codex", now+600)["at"], now+300)

    def test_partial_poll_does_not_refresh_a_spent_week(self):
        now = 1800000000
        week = metering.window("Gemini week", 100, now+86400)
        other = metering.window("Claude", 20, now+8000)
        usage.save_sample(self.store, {}, {"gemini": [week]}, [], now)
        for offset in (300, 2100):
            usage.save_sample(self.store, {}, {"gemini": [other]}, [], now+offset)
        with patch.dict(usage.PAID, hide=[]):
            row = usage.quota(self.store, now+2100)["gemini"]
        self.assertEqual((row["at"], row["old"]), (now, True))
        self.assertIn("gemini", usage.spent(self.store, now+2100))

    def test_partial_poll_keeps_a_full_window_until_its_original_timeout(self):
        now = 1800000000
        week = metering.window("Gemini week", 100, None)
        other = metering.window("Claude", 20, now+8000)
        usage.save_sample(self.store, {}, {"gemini": [week]}, [], now)
        for offset in (300, 1500):
            usage.save_sample(self.store, {}, {"gemini": [other]}, [], now+offset)
        self.assertIn("gemini", usage.spent(self.store, now+1500))
        self.assertNotIn("gemini", usage.spent(self.store, now+1801))

    def test_full_account_without_reset_expires(self):
        now = 1800000000
        usage.save_sample(self.store, {}, {"codex": [metering.window("week", 100, None)]}, [], now)
        self.assertIn("codex", usage.spent(self.store, now+100))
        self.assertNotIn("codex", usage.spent(self.store, now+1801))


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = fresh_store(self.root/"test.sqlite3")
        self.enterContext(patch.dict(usage.PAID, {"hide": []}))
        self.enterContext(patch.object(usage, "BALANCE", self.root/"no-balance.json"))

    def test_claude_usage_attributes_host_and_discovered_projects(self):
        home = self.root/"home"
        projects_root, host_dir = home/"projects", home/"agent-hub"
        for folder in (host_dir, projects_root/"added-app", projects_root/"backups", projects_root/"secret-tokens"):
            folder.mkdir(parents=True)
        base = home/".claude/projects"
        files = {
            (claude_usage.encoded(host_dir), "s1.jsonl"): claude_line("m1", host_dir, 100, 200, 50, 40),
            (claude_usage.encoded(home), "s2.jsonl"): claude_line("m2", host_dir/"sub", 10, 20, 5, 4),
            ("-tmp", "s3.jsonl"): claude_line("m3", host_dir, 1, 2, 3, 4),
            (claude_usage.encoded(projects_root/"added-app"), "s4.jsonl"): claude_line("m4", projects_root/"added-app", 500, 0, 0, 100),
            (claude_usage.encoded(home), "s5.jsonl"): claude_line("m5", projects_root/"added-app/src", 50, 0, 0, 10),
            (claude_usage.encoded(projects_root/"backups"), "s6.jsonl"): claude_line("m6", projects_root/"backups", 70),
            (claude_usage.encoded(projects_root/"secret-tokens"), "s7.jsonl"): claude_line("m7", projects_root/"secret-tokens", 80),
        }
        for (folder, name), content in files.items():
            (base/folder).mkdir(parents=True, exist_ok=True)
            (base/folder/name).write_text(content)
        cfg = {"home": str(home), "project_root": str(projects_root), "exclude": [], "projects": {}}
        host = Target("host", "controller", "Agent Hub controller", "Agent Hub", host_dir)
        with patch.object(claude_usage, "load_config", return_value=cfg), \
                patch.dict(claude_usage.BUILT_IN, {"host": host}), \
                patch.dict(claude_usage.NAMES, {}, clear=True), \
                patch.object(sys, "argv", ["claude_usage", "--db", str(self.store.path)]):
            claude_usage.main()
        with self.store.db() as db:
            got = dict(db.execute("SELECT project, SUM(fresh+cached+cache_write+output) FROM usage_slots WHERE provider='claude' GROUP BY project").fetchall())
        self.assertEqual(got, {HOST_LEDGER: 439, "added-app": 660, usage.UNKNOWN: 150})
        # When host lies inside project_root, a sibling with a shared prefix still keeps its own name.
        hub_dir, sibling = home/"hub", home/"hub-tools"
        names = {"hub": "hub", "hub-tools": "hub-tools"}
        with patch.dict(claude_usage.BUILT_IN, {"host": Target("host", "controller", "Agent Hub controller", "Agent Hub", hub_dir)}):
            self.assertEqual(claude_usage.owner(claude_usage.encoded(hub_dir), home, names), HOST_LEDGER)
            self.assertEqual(claude_usage.owner(claude_usage.encoded(sibling), home, names), "hub-tools")
            self.assertEqual(claude_usage.place(str(hub_dir), home, names), HOST_LEDGER)
            self.assertEqual(claude_usage.place(str(sibling), home, names), "hub-tools")

    def test_claude_model_minutes_and_touch_tooltips(self):
        hour = 1700000000 // 3600 * 3600
        now = hour + 4*60
        with self.store.db(True) as db:
            usage.save_slots(db, "claude", {
                ("Beta", hour - 40*86400, "claude-opus"): [100, 5, 0, 10, 1],
                ("Alpha", hour - 3600, "claude-opus"): [100, 0, 0, 50, 1],
                ("Alpha", hour - 1800, "claude-opus"): [200, 500, 100, 50, 2],
                ("Alpha", hour, "claude-sonnet"): [10, 20, 0, 5, 1],
            })
        self.store.cache_put("usage/claude-files", now, {"complete": True, "since": hour - 7200, "bad": 0})
        usage.save_sample(self.store, {}, {}, ["Alpha"], now)
        rep = usage.report(self.store, now)
        self.assertEqual(rep["modelMinutes"]["claude-opus"], [[hour - 3600, 150, 0, 1], [hour - 1800, 850, 500, 2]])
        self.assertEqual(rep["modelMinutes"]["claude-sonnet"], [[hour, 35, 20, 1]])
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        folder = self.root/"js"
        folder.mkdir()
        for name in ("lang.js", "ui.js", "usage-sums.js", "usage.js"):
            shutil.copy(STATIC/name, folder/name)
        (folder/"package.json").write_text('{"type":"module"}')
        page_words(folder)
        (folder/"targets.js").write_text("export const targets=[];\n")
        (folder/"rules.js").write_text("export const paintSessions=()=>{};\n")
        (folder/"load.js").write_text('export const fillOf=()=>"#8b90a6";\n')
        (folder/"check.js").write_text(USAGE_JS_CHECK.replace("DATA", json.dumps(rep)))
        run = subprocess.run([node, "check.js"], cwd=folder, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertIn("<tr><td>claude-opus</td><td>610</td><td>505</td><td>4</td></tr>", out["htmlAll"])
        self.assertIn("<tr><td>claude-opus</td><td>350</td><td>500</td><td>2</td></tr>", out["html1h"])
        self.assertIn("<tr><td>claude-sonnet</td><td>15</td><td>20</td><td>1</td></tr>", out["html1h"])
        for key in ("slotAfterLeave", "slotAfterToggle", "slotAfterCancel", "slotAfterOutside", "rowAfterLeave", "rowAfterScroll",
                    "rowAfterToggleAndFocus", "rowKeyboardOpen", "rowKeyboardBlur", "rowAfterForeignOutside", "keyAfterRow",
                    "detachedOnRedraw", "detachedWhenGone", "mouseSlotOpen", "mouseSlotLeft", "mouseRowOpen", "mouseRowLeft"):
            self.assertTrue(out[key], key)

    def test_future_slots_do_not_leak_into_all_time_counts(self):
        now = 1800000000
        with self.store.db(True) as db:
            for key in ("claude", "grok"):
                usage.save_slots(db, key, {("A", now-300, "m"): [5, 20, 1, 2, 1],
                                           ("A", now+300, "m"): [17, 11, 10, 10, 1]})
        usage.save_sample(self.store, {}, {}, [], now)
        sources = usage.report(self.store, now)["sources"]
        for key in ("claude", "grok"):
            self.assertEqual([sources[key][k]["A"] for k in ("totals", "again", "calls", "context")], [28, 20, 1, 26])

    def test_grok_build_since_uses_earliest_project(self):
        now = 1797923000
        old, recent = (now - 10*86400)//300*300, (now - 600)//300*300
        with self.store.db(True) as db:
            usage.save_slots(db, "grok", {("Zeta", old, "grok-3"): [100, 200, 0, 50, 1], ("Alpha", recent, "grok-3"): [100, 200, 0, 50, 1]})
            usage.save_slots(db, "claude", {("Zeta", old, "claude-opus"): [100, 200, 0, 50, 1], ("Alpha", recent, "claude-opus"): [100, 200, 0, 50, 1]})
        usage.save_sample(self.store, {}, {}, ["Alpha", "Zeta"], now)
        rep = usage.report(self.store, now)
        self.assertEqual(rep["sources"]["grok"]["since"], old)
        self.assertEqual(rep["sources"]["claude"]["since"], old)

    def test_grok_build_stays_live_after_legacy_grok_stops(self):
        home = self.root/"home"
        projects = home/"projects"
        for name in ("Alpha", "Zeta"):
            (projects/name).mkdir(parents=True)
        t0 = 1797920000
        legacy = home/".grok/agent-host/sessions/s1"
        legacy.mkdir(parents=True)
        (legacy/"usage.json").write_text(json.dumps({"sessionId": "s1", "session": {"totalTokens": 500}}))
        (legacy/"meta.json").write_text(json.dumps({"sessionId": "s1", "workspacePaths": [str(projects/"Zeta")], "createdAtMs": (t0 - 60)*1000}))
        build = home/".grok-xai/sessions"/quote(str(projects/"Alpha"), safe="")/"b1"
        build.mkdir(parents=True)
        turn = lambda at: {"inputTokens": 1000, "cachedReadTokens": 200, "cacheCreationTokens": 100, "outputTokens": 50, "modelCalls": 1, "endedAt": at, "primaryModelId": "grok-3"}
        (build/"usage.json").write_text(json.dumps({"sessionId": "b1", "turns": [turn(t0 - 60)]}))
        cfg = {"home": str(home), "project_root": str(projects), "exclude": [], "projects": {}}
        from controller import deepseek
        with patch.object(metering, "codex_limits", return_value=None), \
                patch.object(metering, "cli_limits", return_value=None), \
                patch.object(metering, "xai_limits", return_value=None), \
                patch.object(metering, "codex", return_value=None), \
                patch.object(metering, "coded", return_value={}), \
                patch.dict(metering.NAMES, {}, clear=True), \
                patch.object(deepseek, "renew", return_value=None), \
                patch.object(metering.time, "time") as clock:
            clock.return_value = t0
            metering.collect(self.store, cfg)
            shutil.rmtree(home/".grok/agent-host/sessions")
            t1 = t0 + 7200
            (build/"usage.json").write_text(json.dumps({"sessionId": "b1", "turns": [turn(t0 - 60), turn(t1 - 60)]}))
            clock.return_value = t1
            metering.collect(self.store, cfg)
            rep = usage.report(self.store, t1)
            self.assertEqual(rep["sources"]["grok"]["at"], t1)
            self.assertFalse(rep["sources"]["grok"].get("unavailable"))
            self.assertGreaterEqual(rep["sources"]["grok"]["samples"], 2)
            self.assertEqual(rep["periods"]["1h"]["grok"]["Alpha"], 1050)
            shutil.rmtree(home/".grok-xai/sessions")
            t2 = t1 + 600
            clock.return_value = t2
            metering.collect(self.store, cfg)
            rep2 = usage.report(self.store, t2)
            self.assertEqual(rep2["sources"]["grok"]["at"], t1)
            self.assertTrue(rep2["sources"]["grok"].get("unavailable"))

    def test_claude_quota_uses_true_time_and_updates_report_and_shifts(self):
        t0 = 1797920000
        reset = t0 + 86400
        usage.observe_claude(self.store, {"seven_day": (50, reset)}, t0)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0 + 300)}, [], t0 + 300)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0 + 1500)}, [], t0 + 1500)
        rep = usage.report(self.store, t0 + 1680)
        cl = rep["limits"]["claude"]
        self.assertEqual((cl["at"], cl["windows"][0]["until"], cl["windows"][0]["baseAt"]), (t0, t0 + 1800, t0))
        # After 30 minutes idle, saved quota becomes unavailable; a new turn updates report and shifts immediately.
        self.assertIsNone(usage.claude_limits(self.store, t0 + 2100))
        usage.save_sample(self.store, {}, {"claude": None}, [], t0 + 2100)
        self.assertIsNone(shifts.suggestion(self.store, t0 + 2100))
        self.assertTrue(shifts.quota(self.store, "claude", t0 + 2100)["old"])
        usage.observe_claude(self.store, {"seven_day": (95, reset)}, t0 + 2160)
        rep = usage.report(self.store, t0 + 2165)
        cl = rep["limits"]["claude"]
        self.assertEqual((cl["at"], cl.get("unavailable"), cl["windows"][0]["used"]), (t0 + 2160, None, 95.0))
        self.assertEqual((cl["windows"][0]["baseAt"], cl["windows"][0]["baseUsed"], cl["windows"][0]["until"]), (t0, 50.0, t0 + 2160 + 1800))
        self.assertEqual(shifts.suggestion(self.store, t0 + 2165), {"kind": "low", "left": 5.0, "window": "7 days", "reset": reset, "at": t0 + 2160})
        self.assertEqual(shifts.quota(self.store, "claude", t0 + 2165), {"left": 5.0, "window": "7 days", "reset": reset, "at": t0 + 2160, "old": False, "until": t0 + 2160 + 1800})
        self.assertIsNone(usage.claude_limits(self.store, t0 + 1000))
        # A pre-reset reading never gets stamped with a post-reset sampler time.
        store2 = fresh_store(self.root/"pre-reset.sqlite3")
        usage.observe_claude(store2, {"five_hour": (95, t0 + 600)}, t0)
        usage.save_sample(store2, {}, {"claude": usage.claude_limits(store2, t0 + 900)}, [], t0 + 900)
        cl2 = usage.report(store2, t0 + 900)["limits"]["claude"]
        self.assertEqual((cl2["at"], cl2["windows"][0]["until"]), (t0, t0 + 600))

    def test_backward_clock_jump_does_not_freeze_or_spike(self):
        t0 = 1797920000 // 300 * 300
        reset = t0 + 86400
        sample = lambda alpha, beta, used, at, ds=0: usage.save_sample(
            self.store, {
                "codex": {"rows": [usage.Counter("c1", "Alpha", alpha, t0 - 60), usage.Counter("c2", "Beta", beta, t0 - 60)], "missing": 0},
                "deepseek": {"rows": [usage.Counter("d1", "Alpha", ds, t0 - 60)], "missing": 0},
            },
            {"codex": [{"label": "7 days", "used": used, "reset": reset}]}, ["Alpha", "Beta"], at)
        sample(1000, 1000, 10, t0, 500)
        sample(201000, 1000, 12, t0 + 300, 1500)
        # Future usage_slots row recorded under the drifted clock must not bleed into earlier reports.
        with self.store.db(True) as db:
            usage.save_slots(db, "claude", {("Alpha", t0 + 300, "claude-opus"): [5000, 0, 0, 1000, 1]})
        self.store.cache_put("usage/claude-files", t0 + 300, {"complete": True, "since": t0 - 7200, "bad": 0})
        # Tiny overlap (< 30 s) is still ignored.
        sample(201050, 1000, 13, t0 + 290, 1550)
        self.assertEqual(self.store.cache("usage")[1]["at"], t0 + 300)
        # Large backward jump drops future increments, records a gap, resets future baseAt, and creates no spike.
        t_back = t0 - 3300
        sample(205000, 1000, 20, t_back, 2000)
        data = self.store.cache("usage")[1]
        self.assertEqual((data["at"], data["sources"]["codex"]["at"], data["sources"]["codex"]["since"], data["sources"]["codex"]["gap"]),
                         (t_back, t_back, t_back, t_back))
        self.assertEqual((data["limits"]["codex"]["at"], data["limits"]["codex"]["windows"][0]["baseAt"], data["limits"]["codex"]["windows"][0]["baseUsed"]),
                         (t_back, t_back, 20))
        sample(205000, 11000, 22, t_back + 300, 2100)
        with self.store.db() as db:
            rows = [(r["at"], r["project"], r["amount"]) for r in db.execute("SELECT at, project, amount FROM usage_increments WHERE provider='codex' ORDER BY at")]
        self.assertEqual(rows, [(t_back + 300, "Beta", 10000)])
        rep = usage.report(self.store, t_back + 300)
        self.assertEqual(rep["periods"]["1h"]["codex"], {"Alpha": 0, "Beta": 10000})
        self.assertEqual(rep["minutes"]["codex"], {"Beta": [[t_back, 10000, 0, 0, 0]]})
        self.assertEqual(rep["limits"]["codex"]["windows"][0]["estimated"], {"Beta": 2.0})
        self.assertEqual(rep["periods"]["1h"]["claude"], {"Alpha": 0})
        self.assertEqual((rep["models"], rep["modelMinutes"]), ({}, {}))
        self.assertEqual(usage.quota(self.store, t_back + 300)["deepseek"]["day"], 100)
        # When wall time reaches t0 + 300 again, only real new usage is recorded (no double-counted spike).
        sample(205000, 11000, 22, t0, 2100)
        sample(205060, 11000, 23, t0 + 300, 2150)
        with self.store.db() as db:
            amount = db.execute("SELECT amount FROM usage_increments WHERE provider='codex' AND at=?", (t0 + 300,)).fetchone()[0]
        self.assertEqual(amount, 60)
        self.assertEqual(usage.report(self.store, t0 + 300)["periods"]["1h"]["codex"]["Alpha"], 60)

    def test_first_counter_after_a_jump_and_an_outage_sets_a_new_baseline(self):
        def sample(at, total):
            reading = None if total is None else {"rows": [usage.Counter("one", "Alpha", total)]}
            usage.save_sample(self.store, {"codex": reading}, {}, ["Alpha"], at)

        sample(7200, 100)
        sample(3600, None)
        sample(3900, 10000)
        sample(4200, 10010)
        with self.store.db() as db:
            self.assertEqual(usage.increments(db, 0), {"codex": {"Alpha": 10}})
        self.assertEqual(usage.report(self.store, 4200)["sources"]["codex"]["gap"], 3900)

    def test_quota_expiring_or_arriving_during_a_poll_keeps_its_time(self):
        usage.observe_claude(self.store, {"seven_day": (60, 86400)}, 3600)
        old = usage.claude_limits(self.store, 5399)
        usage.save_sample(self.store, {}, {"claude": old}, [], 5401)
        account = usage.report(self.store, 5401)["limits"]["claude"]
        self.assertTrue(account["unavailable"])
        self.assertEqual(account["at"], 3600)
        usage.observe_claude(self.store, {"seven_day": (96, 86400)}, 5600)
        usage.save_sample(self.store, {}, {"claude": None}, [], 5700)
        self.assertEqual(shifts.suggestion(self.store, 5701)["at"], 5600)

    def test_concurrent_observe_claude_does_not_overwrite_higher_reading(self):
        t0 = 1797920000
        reset = t0 + 86400
        usage.observe_claude(self.store, {"seven_day": (55, reset)}, t0)
        real_cache = self.store.cache
        raced = False

        def racing_cache(name):
            nonlocal raced
            result = real_cache(name)
            if name == "usage/claude" and not raced:
                raced = True
                usage.observe_claude(self.store, {"seven_day": (92, reset)}, t0 + 12)
            return result

        with patch.object(self.store, "cache", side_effect=racing_cache):
            usage.observe_claude(self.store, {"seven_day": (60, reset)}, t0 + 10)
        at, rows = real_cache("usage/claude")
        self.assertEqual((at, rows[0]["used"]), (t0 + 12, 92.0))

    def test_future_claude_quota_is_unavailable_after_backward_clock_jump(self):
        t0 = 1797920000
        reset = t0 + 86400
        usage.observe_claude(self.store, {"seven_day": (95, reset)}, t0)
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0 + 60)}, [], t0 + 60)
        t_back = t0 - 3600
        # Even before the next sampler pass, a future reading is marked unavailable and old across all readers.
        cl = usage.report(self.store, t_back)["limits"]["claude"]
        self.assertEqual((cl.get("unavailable"), cl["windows"][0]["until"]), (True, 0))
        self.assertTrue(usage.quota(self.store, t_back)["claude"]["old"])
        self.assertIsNone(shifts.suggestion(self.store, t_back))
        self.assertTrue(shifts.quota(self.store, "claude", t_back)["old"])
        # After the sampler marks it unavailable, it does not resurrect at t0+10 or on later sampler passes (t0+300).
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t_back)}, [], t_back)
        for check_at in (t_back, t0 + 10):
            cl = usage.report(self.store, check_at)["limits"]["claude"]
            self.assertEqual((cl.get("unavailable"), cl["windows"][0]["until"]), (True, 0))
            self.assertTrue(usage.quota(self.store, check_at)["claude"]["old"])
            self.assertIsNone(shifts.suggestion(self.store, check_at))
            self.assertTrue(shifts.quota(self.store, "claude", check_at)["old"])
        usage.save_sample(self.store, {}, {"claude": usage.claude_limits(self.store, t0 + 300)}, [], t0 + 300)
        cl = usage.report(self.store, t0 + 300)["limits"]["claude"]
        self.assertEqual((cl.get("unavailable"), cl["windows"][0]["until"]), (True, 0))
        self.assertTrue(usage.quota(self.store, t0 + 300)["claude"]["old"])
        self.assertIsNone(shifts.suggestion(self.store, t0 + 300))
        self.assertTrue(shifts.quota(self.store, "claude", t0 + 300)["old"])
        # Same when the clock jumps before save_sample() captured observe_claude(), and a new turn within 30 s before t0 counts immediately.
        store_unsaved = fresh_store(self.root/"unsaved-future.sqlite3")
        usage.observe_claude(store_unsaved, {"seven_day": (95, reset)}, t0)
        usage.save_sample(store_unsaved, {}, {"claude": usage.claude_limits(store_unsaved, t_back)}, [], t_back)
        self.assertIsNone(usage.claude_limits(store_unsaved, t0 + 300))
        self.assertTrue(usage.quota(store_unsaved, t0 + 10)["claude"]["old"])
        self.assertIsNone(shifts.suggestion(store_unsaved, t0 + 10))
        usage.observe_claude(store_unsaved, {"seven_day": (95, reset)}, t0 - 10)
        self.assertEqual(shifts.suggestion(store_unsaved, t0 - 5)["kind"], "low")
        self.assertFalse(usage.quota(store_unsaved, t0 - 5)["claude"]["old"])
        # A future 100% reading without a reset time does not mark Claude spent, even after wall time passes t0.
        store2 = fresh_store(self.root/"spent-future.sqlite3")
        usage.observe_claude(store2, {"seven_day": (100, None)}, t0)
        self.assertIn("claude", usage.spent(store2, t0 + 60))
        self.assertNotIn("claude", usage.spent(store2, t_back))
        usage.save_sample(store2, {}, {"claude": usage.claude_limits(store2, t_back)}, [], t_back)
        usage.save_sample(store2, {}, {"claude": usage.claude_limits(store2, t0 + 300)}, [], t0 + 300)
        self.assertNotIn("claude", usage.spent(store2, t0 + 300))
        # A new turn at the corrected time clears unavailable right away.
        usage.observe_claude(self.store, {"seven_day": (95, reset)}, t0 + 360)
        self.assertEqual(shifts.suggestion(self.store, t0 + 365)["kind"], "low")
        self.assertFalse(usage.quota(self.store, t0 + 365)["claude"]["old"])

    def test_grok_build_availability_on_backward_jump_and_skipped_sample(self):
        home = self.root/"home-grok"
        projects = home/"projects"
        (projects/"Alpha").mkdir(parents=True)
        t0 = 1797920000
        build = home/".grok-xai/sessions"/quote(str(projects/"Alpha"), safe="")/"b1"
        build.mkdir(parents=True)
        turn = {"inputTokens": 1000, "cachedReadTokens": 200, "cacheCreationTokens": 100, "outputTokens": 50, "modelCalls": 1, "endedAt": t0 - 60, "primaryModelId": "grok-3"}
        (build/"usage.json").write_text(json.dumps({"sessionId": "b1", "turns": [turn]}))
        cfg = {"home": str(home), "project_root": str(projects), "exclude": [], "projects": {}}
        from controller import deepseek
        with patch.object(metering, "codex_limits", return_value=None), \
                patch.object(metering, "cli_limits", return_value=None), \
                patch.object(metering, "xai_limits", return_value=None), \
                patch.object(metering, "codex", return_value=None), \
                patch.object(metering, "coded", return_value={}), \
                patch.dict(metering.NAMES, {}, clear=True), \
                patch.object(deepseek, "renew", return_value=None), \
                patch.object(metering.time, "time") as clock:
            clock.return_value = t0
            metering.collect(self.store, cfg)
            # Overlapping / skipped sample within 30 s must not regress usage/grok-build or mark Grok Build unavailable.
            clock.return_value = t0 - 10
            metering.collect(self.store, cfg)
            self.assertEqual(self.store.cache("usage/grok-build")[0], t0)
            rep = usage.report(self.store, t0)
            self.assertEqual((rep["sources"]["grok"]["at"], rep["sources"]["grok"].get("unavailable")), (t0, None))
            # Backward clock jump while Grok Build is missing keeps its stop time fixed at t_back across later polls and t0.
            shutil.rmtree(home/".grok-xai/sessions")
            t_back = t0 - 7200
            for at in (t_back, t_back + 300, t_back + 3900, t0):
                clock.return_value = at
                metering.collect(self.store, cfg)
                rep_back = usage.report(self.store, at)
                self.assertEqual((rep_back["sources"]["grok"]["at"], rep_back["sources"]["grok"].get("unavailable")), (t_back, True))
                if at >= t_back + 3600:
                    self.assertNotIn("grok", rep_back["periods"]["1h"])
            # Same when legacy Grok also existed before both stopped and the clock jumped back.
            store_both = fresh_store(self.root/"grok-both.sqlite3")
            legacy = home/".grok/agent-host/sessions/s1"
            legacy.mkdir(parents=True)
            (legacy/"usage.json").write_text(json.dumps({"sessionId": "s1", "session": {"totalTokens": 500}}))
            (legacy/"meta.json").write_text(json.dumps({"sessionId": "s1", "workspacePaths": [str(projects/"Alpha")], "createdAtMs": (t0 - 60)*1000}))
            build.mkdir(parents=True)
            (build/"usage.json").write_text(json.dumps({"sessionId": "b1", "turns": [turn]}))
            clock.return_value = t0
            metering.collect(store_both, cfg)
            shutil.rmtree(home/".grok/agent-host/sessions")
            shutil.rmtree(home/".grok-xai/sessions")
            for at in (t_back, t_back + 300, t_back + 3900, t0):
                clock.return_value = at
                metering.collect(store_both, cfg)
                rep_both = usage.report(store_both, at)
                self.assertEqual((rep_both["sources"]["grok"]["at"], rep_both["sources"]["grok"].get("unavailable")), (t_back, True))
                if at >= t_back + 3600:
                    self.assertNotIn("grok", rep_both["periods"]["1h"])
            # If legacy Grok recovers later and then stops again, stale unavailable usage/grok-build does not overwrite its timestamp.
            legacy.mkdir(parents=True)
            (legacy/"usage.json").write_text(json.dumps({"sessionId": "s1", "session": {"totalTokens": 500}}))
            (legacy/"meta.json").write_text(json.dumps({"sessionId": "s1", "workspacePaths": [str(projects/"Alpha")], "createdAtMs": (t0 + 60)*1000}))
            clock.return_value = t0 + 300
            metering.collect(store_both, cfg)
            rep_leg = usage.report(store_both, t0 + 300)
            self.assertEqual((rep_leg["sources"]["grok"]["at"], rep_leg["sources"]["grok"].get("unavailable")), (t0 + 300, None))
            shutil.rmtree(home/".grok/agent-host/sessions")
            clock.return_value = t0 + 600
            metering.collect(store_both, cfg)
            rep_stop = usage.report(store_both, t0 + 600)
            self.assertEqual((rep_stop["sources"]["grok"]["at"], rep_stop["sources"]["grok"].get("unavailable")), (t0 + 300, True))


if __name__ == "__main__":
    unittest.main()
