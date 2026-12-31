"""The demo as plain files. A few actions are recorded from the real demo in both languages. tests/alone_check.mjs then runs the script of
the page and compares it with the server, document by document."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from demo import export, record
from hub import machine
import ground

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT/"hub/static"
# Only the host has the full gallery and its drawing tool.
here = unittest.skipUnless((ROOT/"tools/public_copy.py").is_file(), "only where the pictures of this server are")
# What the page asks for by name. alone.js answers these. A new one has to be taught there first, and to alone_check.mjs.
API = {"alignment", "asks", "brief", "briefing", "client", "contexts", "effort", "engine", "files", "git", "going", "health", "load", "look", "mcp", "overview", "pictures", "plans", "plugins", "project-rules", "reports", "reports-without", "requests", "rules", "ultra", "usage"}
CONTROLLER = {"accounts", "answer", "asset", "back", "chats", "consult", "decide", "history", "plugins", "project", "send", "shift", "status", "task", "voice", "watch", "upload", ""}
# No wallpaper upload, live translation or project-managed handover in the static demo.
QUIET = {("backgrounds.js", "wallpaper"), ("shown.js", "shown"), ("health.js", "bridge-change"), ("locks.js", "locks"), ("asked.js", "drop")}


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.folder)
        cls.recordings, ends = {}, {}
        direct = """import os, runpy, socket, sys
sys.path[0] = os.getcwd()
def unexpected(*args):
    raise AssertionError("recording opened a listening socket")
socket.socket.__init__ = unexpected
runpy.run_module("demo.record", run_name="__main__")
"""
        run = lambda *more: subprocess.Popen([*ground.PYTHON, "-s", "-E", "-B", "-c", direct, *more], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # Independent stories and probes, each with its own frozen clock and database.
        started = {language: [run(language, "--only", only+",back/,chats/taste/,send/taste/,shift/weather/", "--ends"), run(language, "--probe")]
                   for language, only in (("en", "send/weather"), ("zh", "decide/2/1"))}
        for language, both in started.items():
            said = [program.communicate() for program in both]
            if any(program.returncode for program in both):
                raise AssertionError(said[0][1].decode()+said[1][1].decode())
            now, later = (json.loads(output) for output, _ in said)
            ends[language] = now.pop("ends")
            cls.recordings[language] = [now, later]
        cls.files = export.files(cls.recordings)
        export.write(cls.folder/"out", cls.files)
        (cls.folder/"ends.json").write_text(json.dumps(ends))

    def test_nothing_was_refused(self):
        for now, later in self.recordings.values():
            self.assertEqual(now["refused"], [])
            self.assertEqual(later["refused"], [])
            self.assertEqual(len(now["samples"]), record.WAVES-1)
            self.assertTrue(now["actions"])
            if machine.STANDS_IN:
                self.assertIn("shift/weather/claude", now["actions"]["shift/weather/codex"]["last"])
            else:  # Claude alone leads there, so the page offers no other controller.
                self.assertEqual([name for name in now["actions"] if name.startswith("shift/")], [])
            for sample in now["samples"]:
                self.assertEqual(sample.keys(), now["docs"].keys())

    def test_a_copy_can_be_taken_back_and_a_guest_can_leave_and_return(self):
        for now, _ in self.recordings.values():
            actions = now["actions"]
            rows = lambda chat: [m for turn in now["docs"]["chat/"+chat]["turns"] for m in turn["messages"]]
            original, = [m for m in rows("host") if "passed" in m]
            copy, = [m for m in rows("pixel") if "seal" in m]
            number = int(original["id"])
            self.assertEqual((copy["text"], copy["seal"]["number"]), (original["text"], number))
            self.assertIn(original["text"], copy["seal"]["whole"])
            self.assertEqual(actions[f"back/host/{number}/pixel"]["answer"], {"back": number, "read": True})
            self.assertEqual(actions["chats/taste/look"]["answer"]["waiting"], 0)
            remove = actions["chats/taste/remove"]
            self.assertEqual(remove["answer"]["removed"][0]["id"], "taste")
            back = remove["last"]["chats/taste/back"]
            self.assertEqual(back["answer"]["fixed"][0]["id"], "taste")
            for action in (remove, back):
                for step in action["steps"]:
                    self.assertNotIn("ultra/pixel/index", step.get("d", {}))

    def test_the_page_says_what_the_server_says(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        said = subprocess.run([node, ROOT/"tests/alone_check.mjs", self.folder/"out", self.folder/"ends.json"], capture_output=True, text=True, timeout=300)
        self.assertEqual(said.returncode, 0, said.stderr)
        out = json.loads(said.stdout.splitlines()[-1])
        self.assertEqual(out["different"], [])
        self.assertEqual(out["unanswered"], [])
        self.assertGreater(out["compared"], 500)
        self.assertGreater(out["asked"], 300)

    def test_every_call_of_the_page_is_known(self):
        scripts = {name: content.decode() for name, content in self.files.items()
                   if name.endswith(".js") and name not in ("alone.js", "english.js", "chinese.js")}
        text = "\n".join(scripts.values())
        self.assertEqual(set(re.findall(r"""\bapi\(\s*["'`]([\w-]+)""", text))-API, set())
        extra = [(name, route) for name, code in scripts.items()
                 for route in re.findall(r"""["'`]/controller/([\w-]*)""", code) if route not in CONTROLLER]
        self.assertCountEqual(extra, QUIET)
        # A file behind the link of a report is only on a server. The story has no such link, and alone.js says that the part is missing.
        self.assertEqual(set(re.findall(r"""\bfetch\(\s*["'`]/([\w-]+)""", text))-{"api", "controller", "login", "reports"}, set())
        for now, _ in self.recordings.values():
            self.assertEqual([link for item in now["docs"]["reports"]["items"] for link in item["links"] if link["kind"] == "file"], [])

    def test_the_folder_can_go_out(self):
        self.assertEqual(list(export.wrong(self.files)), [])
        page = self.files["index.html"].decode()
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertRegex(page, r'<title>[^<]+</title>\n<meta name="claude:search" content="[^"]{50,600}">')
        for name in re.findall(r'(?:src|href)="([^"#]+)"', page):
            self.assertIn(name, self.files)
        for name, content in self.files.items():
            if name.endswith(".js"):
                # Older versions of Safari start other modules too early when one of them waits.
                self.assertNotRegex(content.decode(), r"(?m)^(?:export )?(?:const|let|var)[^\n=]*=\s*\(?await |^await ")
            for used in re.findall(r"url\(([^)\"']+)\)", content.decode()) if name.endswith(".css") else ():
                self.assertTrue(used.startswith(("data:", "#")) or used in self.files, f"{name}: {used}")

    def test_git_can_publish_the_whole_folder(self):
        # A Pages folder in a clone inherits the Hub's ignore rules.
        with tempfile.TemporaryDirectory() as place:
            repo = Path(place)
            shutil.copy(ROOT/".gitignore", repo)
            shutil.copytree(self.folder/"out", repo/"docs/demo")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            ignored = subprocess.check_output(["git", "ls-files", "--others", "--ignored",
                                               "--exclude-per-directory=.gitignore", "docs/demo"], cwd=repo)
            self.assertEqual(ignored, b"")

    def test_default_export_uses_simple_figures(self):
        art = {path.read_bytes() for path in (STATIC/"img").glob("*.webp")
               if re.match(r"face_|(?:claude|codex|gemini|grok|deepseek|whale)_", path.name)}
        self.assertTrue(art)
        self.assertFalse([name for name, data in self.files.items() if data in art])
        faces = json.loads(self.files["img/bg/index.json"])["faces"]
        self.assertTrue(faces)
        for model, numbers in faces.items():
            for number in numbers:
                self.assertIn(f"img/face_{model}_{number}.webp", self.files)

    @here
    def test_figures_are_only_there_when_asked_for(self):
        with patch.object(export.ctypes.util, "find_library", wraps=export.ctypes.util.find_library) as lookup:
            with_them = export.files(self.recordings, figures=True)
        lookup.assert_called_once_with("webp")
        movements = json.loads(with_them["img/pet/pet.json"])["characters"]
        self.assertEqual({name for name in with_them if name.startswith("img/pet/") and name.endswith(".webp")},
                         {"img/pet/"+sheet["file"] for states in movements.values() for sheet in states.values()})
        listed = lambda files: {p["id"] for p in json.loads(files["img/bg/index.json"])["pictures"]}
        self.assertEqual(listed(self.files), set(export.LANDSCAPES))
        self.assertEqual(listed(with_them), set(export.LANDSCAPES+export.OLDER+export.WITH_FIGURES))
        self.assertEqual(json.loads(self.files["img/pet/pet.json"])["characters"], {})
        self.assertFalse([name for name in self.files if "/pet/" in name and name.endswith(".webp")])
        # A drawn picture of this server under a name of the simple ones would be the worst mistake.
        for name, content in self.files.items():
            if name.startswith("img/") and not name.startswith("img/bg/") and (STATIC/name).is_file():
                self.assertNotEqual(content, (STATIC/name).read_bytes(), name)
        other = {name for name in {*self.files, *with_them} if self.files.get(name) != with_them.get(name)}
        self.assertEqual({name for name in other if not name.startswith("img/")}, {"index.html", "alone.js", "app-192.png"})
        self.assertIn(b'name="robots" content="noindex', with_them["index.html"])
        self.assertEqual(list(export.wrong(with_them)), [])
        self.assertTrue(all(p["who"] in ([], ["", ""]) for p in json.loads(with_them["img/bg/index.json"])["pictures"]))
        self.assertTrue(set(export.WALLS.values()) <= set(export.LANDSCAPES))

    @here
    def test_wallpapers_have_english_names(self):
        english = (STATIC/"english.js").read_text()
        for picture in json.loads((STATIC/"img/bg/index.json").read_text())["pictures"]:
            if picture["id"] in export.LANDSCAPES+export.OLDER+export.WITH_FIGURES:
                self.assertIn(f'"{picture["title"]}":', english)


class Destination(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_demo_reuses_a_port_without_clearing_real_drafts(self):
        script = """
const vm=require("node:vm"),source=require("node:fs").readFileSync("demo/page/demo.js","utf8");
const store=()=>({getItem(k){return this[k]},setItem(k,v){this[k]=v},removeItem(k){delete this[k]}});
const localStorage=store(),sessionStorage=store(),draft="agents-unsent/one/host";
localStorage.setItem(draft,"keep");
sessionStorage.setItem("agents-window","one");
const open=(run,tab=sessionStorage)=>{
  const dataset={hub:"agents"};
  vm.runInNewContext(source,{START:{run,now:1},document:{documentElement:{dataset}},localStorage,sessionStorage:tab,addEventListener(){}});
  return dataset.hub;
};
for(const run of ["first","second"]){
  const hub=open(run);
  if(localStorage[draft]!=="keep"||sessionStorage["agents-window"]!=="one")throw Error("lost a real draft");
  const key=hub+"-unsent/one/host";
  if(localStorage[key])throw Error("old demo draft");
  localStorage.setItem(key,"trial");
}
// Another tab still has the old mini window. A reload of the same run must preserve it.
const other=store(),mini=open("second",other)+"-floating";
other.setItem(mini,"open");
open("second",other);
if(!other[mini])throw Error("lost the mini window on reload");
open("third");
open("third",other);
if(other[mini])throw Error("previous demo mini window came back");
"""
        subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT, check=True, timeout=10)

    def test_a_foreign_folder_is_left_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder)
            for name in ("letter.txt", "alone.js"):
                (place/name).write_text("mine")
                with self.assertRaises(SystemExit):
                    export.write(place, {"index.html": b""})
                self.assertEqual((place/"letter.txt").read_text(), "mine")


class Differences(unittest.TestCase):
    def test_lists_keep_their_order(self):
        rows = lambda *names: [{"id": n} for n in names]
        self.assertIsNone(record.difference(rows(1, 2), rows(1, 2)))
        self.assertEqual(record.difference(rows(1, 2), rows(1, 2, 3))["at"], [[3, True, {"id": 3}]])
        self.assertEqual(record.difference(rows(1, 2), rows(3, 1, 2))["at"], [[3, None, {"id": 3}]])
        self.assertEqual(record.difference(rows(1, 2), rows(1, 3, 2))["at"], [[3, 1, {"id": 3}]])
        self.assertEqual(record.difference(rows(1, 2, 3), rows(3, 1, 2))["at"], [[3, None]])
        self.assertEqual(record.difference(rows(1, 2), rows(2))["-"], [1])
        self.assertEqual(record.difference({"n": 1, "a": "x"}, {"n": 3, "b": True}), {"{": {"n": {"+": 2}}, "*": {"b": True}, "-": ["a"]})


if __name__ == "__main__":
    unittest.main()
