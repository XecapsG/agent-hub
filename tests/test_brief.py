"""Brief page summary truncation: hub/static/brief.js and hub/static/brief.css."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from hub import server
from page_words import page_words

STATIC = Path(server.__file__).parent/"static"
GOAL = "Writing in the journal feels as good as on paper."
TITLE = "Stickers can be dragged, turned and resized"

HARNESS = """
const NOW = 1700000000;
Date.now = () => NOW * 1000;
globalThis.AbortSignal = {};
globalThis.setTimeout = () => 1;
globalThis.IntersectionObserver = class { observe() {} unobserve() {} };
globalThis.NodeFilter = { SHOW_TEXT: 4 };
globalThis.document = {
  documentElement: { lang: CONFIG.lang, dataset: CONFIG.dataset, classList: { remove() {} } },
  body: { querySelectorAll: () => [] },
  createTreeWalker: () => ({ nextNode: () => null }),
  addEventListener() {},
  createElement: () => ({ className: "", dataset: {}, innerHTML: "", outerHTML: "", setAttribute(){}, addEventListener() {}, querySelector: () => null }),
};
const base = {
  space: "journal", at: NOW - 60, behind: false, running: "Working",
  lines: { now: "Calendar", next: "Swiping", from: "brief" },
  questions: { total: 0, items: [] },
  brief: { at: NOW - 3600, checked: NOW - 3600, goal: CONFIG.goal, state: [], next: [], decided: [], holds: [], onward: [] },
  work: { counts: { working: 1 }, total: 1, working: [] },
  reports: [{ title: CONFIG.title, at: NOW - 14 * 3600, links: [] }],
  answers: [{question:"Can we proceed?", answer:"My reply", words:"My reply", said:"Original words", at:NOW},
            {question:"Why wait?", answer:"Older owner words", at:NOW}],
  quota: { codex: { left: 37, reset: NOW, at: NOW-60, until: NOW, old: true }, deepseek: { balance: { sign: "$", total: 42.02, others: [{sign:"¥", total:21}], at: NOW - 60, until: NOW + 3600 } },
           claude: { left: 6, reset: NOW + 86400, at: NOW - 60, until: NOW + 3600, old: false } },
  git: { dirty: 0, folder: "journal", branch: "main", commit: NOW - 3600, subject: "ok", at: NOW - 60 },
  session: { model: "claude-opus-5-6", effort: "high", used: 72500, size: 500000, at: NOW - 60, health: { worked: 60, compactions: 1, since: null } },
  versions: [{ id: 1, at: NOW - 3600 }, { id: 2, at: NOW - 7200 }],
};
globalThis.fetch = async url => {
  const data = url.endsWith("/empty") ? { ...base, space: "empty", reports: [], git: {folder:"empty", state:CONFIG.state, at:NOW} } : base;
  return { ok: true, status: 200, headers: { get: () => null }, json: async () => data };
};
const { briefPage } = await import("./brief.js");
const full = await briefPage({ space: "journal", projects: { journal: "Journal App" }, toast() {} });
const none = await briefPage({ space: "empty", projects: { empty: "Empty" }, toast() {} });
const { tick, reading } = await import("./ui.js");
const before = reading(base.quota.claude,"6%");
let after = "6%";
const value = {dataset:{renew:base.quota.claude.reset},replaceWith:v=>{after=v;}};
document.querySelectorAll = key => key==="[data-renew]" ? [value] : [];
Date.now = () => base.quota.claude.reset*1000;
tick();
console.log(JSON.stringify({ full: full.innerHTML, none: none.innerHTML, before, after }));
"""


class BriefSummary(unittest.TestCase):
    def test_summary_truncation_is_left_to_css_with_direct_children(self):
        js = (STATIC/"brief.js").read_text()
        css = (STATIC/"brief.css").read_text()
        self.assertNotRegex(js, r"\bcut\s*:")
        self.assertNotRegex(css, r"(?m)^\.bf-cols summary span\s*\{")
        hint = re.search(r"(?m)^\.bf-cols summary>span\s*\{([^}]*)\}", css)
        self.assertIsNotNone(hint)
        for prop in ("min-width:0", "margin-left:auto", "overflow:hidden", "text-overflow:ellipsis", "white-space:nowrap"):
            self.assertIn(prop, hint[1])
        tail = re.search(r"(?m)^\.bf-cols \.bf-at\s*\{([^}]*)\}", css)
        self.assertIsNotNone(tail)
        for prop in ("flex:none", "white-space:nowrap"):
            self.assertIn(prop, tail[1])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_goal_and_latest_report_keep_full_text_and_sibling_time(self):
        for lang, dataset, wrapped in (("en", {}, False), ("zh-CN", {"shown": "zh"}, True)):
            with self.subTest(lang), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for name in ("brief.js", "shown.js", "ui.js", "lang.js"):
                    shutil.copy(STATIC/name, root/name)
                (root/"targets.js").write_text('export const targets=[],providers=[{maker:"claude",name:"Claude"}];')
                (root/"floating.js").write_text('export const sayThis=()=>"";')
                (root/"places.js").write_text('export const reportLinks=()=>"";')
                (root/"package.json").write_text('{"type":"module"}')
                page_words(root)
                cfg = json.dumps({"lang": lang, "state": "Not a repository", "dataset": dataset, "goal": GOAL, "title": TITLE})
                (root/"run.js").write_text(f"const CONFIG = {cfg};\n"+HARNESS)
                run = subprocess.run([shutil.which("node"), "run.js"], cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr)
                out = json.loads(run.stdout)
                self.assertIn("<b>Original words</b>" if wrapped else "<b>My reply</b>", out["full"])
                self.assertIn("<b>Older owner words</b>", out["full"])
                with self.subTest(check="balance"):
                    self.assertIn('data-renew="1700086400"', out["before"])
                    self.assertIn("6%", out["before"])
                    self.assertEqual(out["after"], "—")
                    self.assertNotIn("37%", out["full"])
                    self.assertIn("$42.02 + ¥21.00", out["full"])
                self.assertIn('class="bf-old"', out["full"])
                if not wrapped:
                    self.assertIn("15% of context used", out["full"])
                    self.assertIn("Worked 1 min", out["full"])
                    self.assertIn("0 uncommitted changes", out["full"])
                with self.subTest(check="git"):
                    self.assertEqual(out["none"].count(chr(0x975E)+chr(0x4ED3)+chr(0x5E93) if wrapped else "Not a repository"), 2)
                inner = lambda text: rf'<span data-sn="\d+">{re.escape(text)}</span>' if wrapped else re.escape(text)
                self.assertRegex(out["full"], r"<summary><b>[^<]+</b><span>"+inner(GOAL)+r"</span></summary>")
                time_text = r"[^<]+" if wrapped else r"14 h ago"
                self.assertRegex(out["full"], r'<summary><b>[^<]+</b><span><span class="bf-cut">'+inner(TITLE)+r'</span><span class="bf-at">· <time data-at="1699949600"[^>]*>'+time_text+r"</time></span></span></summary>")
                self.assertNotIn('class="bf-at"', out["none"])
                self.assertNotIn("</time></summary>", out["none"])
                if not wrapped:
                    self.assertIn("<summary><b>Latest reports</b><span>None</span></summary>", out["none"])


if __name__ == "__main__":
    unittest.main()
