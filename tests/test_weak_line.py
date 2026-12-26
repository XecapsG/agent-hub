"""Run the phone's requests on a clock that can skip a night."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC
from page_words import page_words
from test_chat import HARNESS, STUBS


def measure():
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        (base/"package.json").write_text('{"type":"module"}')
        (base/"harness.mjs").write_text(HARNESS)
        for name, content in STUBS.items():
            if name == "timeline.js":
                content = content.replace("clear(){}", "clear(){globalThis.cleared=true;}").replace("page(){}", "page(data){globalThis.paint(data);}")
            (base/name).write_text(content)
        for name in "chat lane shift lang ui uploads thumbs devices".split():
            shutil.copy(STATIC/(name+".js"), base)
        page_words(base)
        ultra = (STATIC/"ultra.js").read_text()
        (base/"board.js").write_text("""
import {api} from "./ui.js";
const $=()=>({value:""}),loads={},offline={},current="",space="",chatPath=s=>s,status=()=>{};
export const store={};
export """ + ultra[ultra.index("async function load("):ultra.index("async function prefs(")])
        shutil.copy(Path(__file__).with_name("weak_line.mjs"), base)
        return {case: json.loads(subprocess.check_output(
            ["node", "weak_line.mjs", case], cwd=base, text=True, timeout=10))
            for case in "home mobile slow edge crowd lost cut switch short tunnel minute night proxy reset expired board moved busy files".split()}


@unittest.skipUnless(shutil.which("node"), "needs node")
class PhoneTests(unittest.TestCase):
    def test_phone(self):
        rows = measure()
        for case, row in rows.items():
            with self.subTest(case=case):
                if case in ("board", "busy"):
                    self.assertEqual(row["pages"], [0, 1, 2, 2])
                    self.assertEqual(row["rows"], 3)
                elif case == "moved":
                    self.assertEqual(row["pages"], [0, 1, 2, 0, 1, 2])
                    self.assertEqual(row["rows"], 3)
                elif case == "files":
                    self.assertTrue(row["ok"])
                    self.assertEqual((row["attempts"], row["thumbsAsked"]), (2, 2))
                elif case == "expired":
                    self.assertEqual(row["cleared"], True)
                    self.assertEqual(row["login"], 1.0)
                    self.assertIsNone(row["sent"])
                else:
                    self.assertIsNotNone(row["words"])
                    self.assertIsNotNone(row["sent"])
                    self.assertEqual(row["ids"], 1)
                    if case in ("home", "mobile", "slow"):
                        self.assertLess(row["words"], {"home": .8, "mobile": 2.5, "slow": 9.1}[case])
                    if case in ("minute", "night"):
                        self.assertTrue(row["notice"])
                    if case == "reset":
                        self.assertLess(row["words"], 15)  # A restart of the Hub also refuses, but only for a moment.
                        self.assertLess(row["checks"], 10)
                    if case == "proxy":
                        self.assertLess(row["words"], 20)
                        self.assertTrue(row["warned"])
                    if case == "crowd":
                        self.assertEqual(row["lanes"], 1)
                    if case == "tunnel":
                        self.assertLess(row["checks"], 35)


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
