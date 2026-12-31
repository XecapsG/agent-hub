"""Everything is English, and the Chinese that somebody can switch on is complete and lies in its own files. docs/language.md"""
import ast
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from demo import chinese as story, outside, words
from hub import rules
from hub.server import STATIC
from test_demo import Demo

ROOT = Path(__file__).resolve().parents[1]
HAN = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
PLACES = ("controller/copy.zh.json", "hub/static/chinese.js", "hub/static/login-chinese.js", "demo/chinese.py", "demo/config/zh/hub.json", "README.zh.md", "CHANGELOG.zh.md", "tests/test_chinese.py")
# The switch and the links in the README and the list of what is new name the language in its own word.
SWITCH = ("hub/static/settings.js", "hub/static/login.html", "README.md", "CHANGELOG.md")
TEXT = (".py", ".js", ".mjs", ".css", ".html", ".md", ".json", ".webmanifest", ".service")


def templates(source):
    """The texts of a JavaScript file: [(kind, text)]. The kind is the tag of a template, "" for one without a tag, or "text" for a
    plain string. Values in a template count as {0}, {1} … and are searched as well, a word from many() as {0:one|more}."""
    found, at = [], 0
    name_ = re.compile(r"[\w$.]+")

    def template(at, tag):
        text, gaps = "", 0
        while source[at] != "`":
            if source[at] == "\\":
                text, at = text+source[at:at+2], at+2
            elif source.startswith("${", at):
                start, at = at+2, code(at+2, "}")
                word = re.fullmatch(r'many\(.*,("[^"]*"),("[^"]*")\)', source[start:at-1], re.S)
                text, gaps = text+("{%d:%s|%s}" % (gaps, *map(json.loads, word.groups())) if word else "{%d}" % gaps), gaps+1
            else:
                text, at = text+source[at], at+1
        found.append((tag, text))
        return at+1

    def code(at, end):
        """Reads until the bracket that closes, or the end of the file. Returns the place behind it."""
        deep, before = 0, ""
        while at < len(source):
            sign = source[at]
            if sign == end and not deep:
                return at+1
            if source.startswith("//", at) and before != "word":
                at = source.find("\n", at) if "\n" in source[at:] else len(source)
                continue
            if source.startswith("/*", at):
                at = source.index("*/", at)+2
                continue
            if sign.isspace():
                at += 1
                continue
            if sign == "/" and before not in ("word", ")", "]", "value"):
                inside, at = False, at+1
                while source[at] != "/" or inside:
                    inside = {"[": True, "]": False}.get(source[at], inside)
                    at += 2 if source[at] == "\\" else 1
                at, before = at+1, "value"
                continue
            if sign in "\"'":
                start = at
                at += 1
                while source[at] != sign:
                    at += 2 if source[at] == "\\" else 1
                at, before = at+1, "value"
                found.append(("text", source[start+1:at-1]))
                continue
            if sign == "`":
                at, before = template(at+1, tag if before == "word" else ""), "value"
                continue
            if name := name_.match(source, at):
                tag, at = name[0], name.end()
                before = "" if tag in ("return", "typeof", "case", "in", "of", "await", "else", "yield", "delete", "void") else "word"
                continue
            deep += (sign in "({[")-(sign in ")}]")
            at, before = at+1, sign
        return at
    code(0, None)
    return found


def tables():
    """The tables of chinese.js as they stand in the file: pairs, so a key that is there twice is seen."""
    out = [[], []]
    number = 0
    for line in (STATIC/"chinese.js").read_text().splitlines():
        if line.startswith("},{"):
            number = 1
        elif match := re.match(r'^("(?:[^"\\]|\\.)*"):("(?:[^"\\]|\\.)*"),?$', line):
            out[number].append((json.loads(match[1]), json.loads(match[2])))
    return out


class ChineseTests(unittest.TestCase):
    maxDiff = None

    def test_the_rest_is_english(self):
        found = []
        for folder in ("bin", "config", "controller", "demo", "docs", "hub", "tests"):
            for path in (ROOT/folder).rglob("*"):
                name = path.relative_to(ROOT).as_posix()
                if HAN.search(name):
                    found.append(name)
                if path.is_file() and (path.suffix in TEXT or folder == "bin") and name not in PLACES:
                    text = path.read_text()
                    found += [f"{name}: {line[:80]}" for line in text.splitlines() if HAN.search(line.replace("中文", "") if name in SWITCH else line)]
        self.assertEqual(found, [])

    def test_every_text_of_the_page_has_its_chinese(self):
        page, answers = map(dict, tables())
        cook = lambda text: re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)
        said = {cook(text) for path in STATIC.glob("*.js") if path.name != "login.js" for kind, text in templates(path.read_text()) if kind == "tr"}
        self.assertEqual(sorted(said-set(page)), [], "add these to the first table of hub/static/chinese.js")
        html = (STATIC/"ultra.html").read_text()
        shown = {text for text in re.findall(r">\s*([^<>]*[a-z][^<>]*?)\s*<", html.split("<body", 1)[1])} | set(re.findall(r'(?:title|aria-label|placeholder)="([^"]*[a-z][^"]*)"', html))
        same = {text for text in shown if "%" in text or text.endswith(" controller") or text == "Ctrl K"}
        self.assertEqual(sorted(shown-same-set(page)), [])
        for table in (page, answers):
            for key, value in table.items():
                self.assertLessEqual(set(re.findall(r"\{(\d)", value)), set(re.findall(r"\{(\d)\}", key)), key)
                self.assertEqual(re.findall(r"<[^>]*>", value), re.findall(r"<[^>]*>", key), key)
        self.assertEqual([len(table) for table in tables()], [len(page), len(answers)], "twice in one table")

    def test_rules_and_pane_labels_in_chinese(self):
        page, answers = map(dict, tables())
        note = "The context size is how much can be read at once. The percentage uses the last input count, or total usage if that is all the AI reported. The remaining space is unknown."
        self.assertEqual(page[note], "上下文大小是一次最多能读多少内容。百分比按上次读入量计算。只有总用量时，按合计计算。当前余量未知。")
        for label, text in (("Low", "低"), ("Medium", "中"), ("High", "高"), ("Very high", "超高"), ("Max", "最高")):
            self.assertEqual(page[label], text)
        self.assertEqual(answers["Not an agent pane"], "非 Agent 窗格")

    def test_the_sign_in_page_has_its_chinese(self):
        found = templates((STATIC/"login.js").read_text())
        known = {json.loads(row) for row in re.findall(r'^("(?:[^"\\]|\\.)*"):', (STATIC/"login-chinese.js").read_text(), re.M)}
        self.assertEqual(sorted({text for kind, text in found if kind == "tr"}-known), [])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_speaks_the_language_it_was_given(self):
        code = """
        globalThis.document={documentElement:{lang:PAGE,classList:{remove(){}}},body:{querySelectorAll:()=>[]},createTreeWalker:()=>({nextNode:()=>null})};
        globalThis.NodeFilter={SHOW_TEXT:4};
        const {tr,say,many,upper,large,formats,starter,missing}=await import(LANG);
        const left=n=>tr`${n} ${many(n,"task","tasks")}`;
        console.log(JSON.stringify({one:left(1),many:left("1,200"),kept:tr`Nobody wrote this ${3}`,upper:upper("codex"),word:say("Confirmed"),name:say("A line of the owner"),
          server:say("3 days ago"),frame:say("Weather Site is not running"),reply:say("Controller replying. Message not sent. Send it when the reply ends."),start:starter("The workspace is new and has no tasks yet"),
          then:starter("The controller reads the project, then agrees on the first step with you"),
          removed:say("[HUB] The owner removed the chat taste from the left list. `~/agent-hub/bin/hub session` now answers exit code 4 for it. Let its running work reach a safe point, then stop its program. The Hub stops nothing. Do not open it under another id."),
          restored:say("[HUB] The owner brought the chat taste back to the left list. Start its program again if it no longer runs. Messages without an answer come again with `session next`."),
          receipt:say("I take back what I said in Agent Hub (number 7). What is done stays."),
          count:large(1234567,Math.round),date:formats.exact.format(new Date(2026,11,22,9,5)),missing:[...missing]}));
        """
        out = {}
        module = lambda source: json.dumps("data:text/javascript;base64,"+base64.b64encode(source.encode()).decode())
        # targets.js is made by the server.
        source = (STATIC/"lang.js").read_text().replace('"./targets.js"', module("export const targets=[]")).replace('"./chinese.js"', module((STATIC/"chinese.js").read_text()))
        for language in ("en", "zh-CN"):
            run = subprocess.run([shutil.which("node"), "--input-type=module", "-"], env={**os.environ, "TZ":"Asia/Kathmandu"}, input=code.replace("PAGE", json.dumps(language)).replace("LANG", module(source)),
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr[-600:])
            out[language] = json.loads(run.stdout)
        english, chinese = out["en"], out["zh-CN"]
        self.assertEqual((english["one"], english["many"], english["upper"], english["word"]), ("1 task", "1,200 tasks", "Codex", "Confirmed"))
        self.assertEqual((english["count"], english["date"], english["missing"]), ("1M", "Dec 22, 2026, 09:05", []))
        self.assertEqual((chinese["one"], chinese["word"], chinese["server"], chinese["count"]), ("任务 1 项", "已确认", "3 天前", "123 万"))
        self.assertEqual(chinese["reply"], "总控正在回复，消息未发出。请等回复结束后再发。")
        self.assertIn("移走对话 taste", chinese["removed"])
        self.assertIn("退出码 4", chinese["removed"])
        self.assertIn("对话 taste 放回左边", chinese["restored"])
        self.assertIn("我收回了在 Agent Hub", chinese["receipt"])
        self.assertEqual((chinese["frame"], chinese["start"], chinese["then"]), ("Weather Site 未运行", "工作区刚建好，还没有任务", "总控读完项目后和你确认第一步"))
        # What has no Chinese shows as it is, and is counted.
        self.assertEqual((chinese["kept"], chinese["name"]), ("Nobody wrote this 3", "A line of the owner"))
        self.assertEqual(chinese["missing"], ["Nobody wrote this {0}", "A line of the owner"])

    def test_the_story_of_the_demo_has_its_chinese(self):
        seen = set()
        for name in words.MODULES:
            translate = words.Translate()
            translate.visit(ast.parse((words.FOLDER/(name+".py")).read_text()))
            seen |= set(translate.seen)
        seen |= {text for rule in rules.USUAL for text in rule}  # demo/outside.py takes these from the Hub.
        self.assertEqual(sorted(set(story.WORDS)-seen), [], "nobody uses these any more")
        for key, value in story.WORDS.items():
            self.assertEqual(set(re.findall(r"\{[\w-]+\}", key)), set(re.findall(r"\{[\w-]+\}", value)), key)
        settings = [json.loads((words.FOLDER/folder/"hub.json").read_text()) for folder in ("config", "config/zh")]
        self.assertEqual(*[[(row["id"], row["folder"]) for row in rows["workspaces"]] for rows in settings])

    def test_every_module_imports_what_it_takes_from_lang(self):
        given = {"tr", "say", "many", "upper", "lower", "phrases"}
        for path in sorted(STATIC.glob("*.js")):
            text = path.read_text()
            taken = {name.strip() for part in re.findall(r'import \{([^}]*)\} from "\./lang\.js"', text) for name in part.split(",")}
            for name in given-taken if path.name != "lang.js" else ():
                used = re.search(r"(?<![\w$.\-])"+name+(r"\." if name == "phrases" else "[`(]"), text)
                own = re.search(r"(?:const|let|function|,)\s*"+name+r"\b\s*[=(]", text)
                self.assertFalse(used and not own, f"{path.name} uses {name}")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_draft_that_only_names_its_subject_is_known(self):
        line = next(row for row in (STATIC/"floating.js").read_text().splitlines() if row.startswith("export const onlyNames"))
        drafts = {"en": ("Task “J8 · Swipe”:", "Task “J8 · Swipe”: go on"), "zh-CN": ("任务「J8 · 滑动」：", "任务「J8 · 滑动」：继续")}
        for language, (named, said) in drafts.items():
            with self.subTest(language), tempfile.TemporaryDirectory() as folder:
                for name in ("lang.js", "chinese.js"):
                    shutil.copy(STATIC/name, folder)
                (Path(folder)/"targets.js").write_text("export const targets=[];")
                (Path(folder)/"package.json").write_text('{"type":"module"}')
                (Path(folder)/"try.js").write_text(
                    'globalThis.NodeFilter={SHOW_TEXT:4};globalThis.document={documentElement:{lang:%s,classList:{remove(){}}},'
                    'body:{querySelectorAll:()=>[]},createTreeWalker:()=>({nextNode:()=>null})};\n'
                    'const {phrases}=await import("./lang.js");\n%s\nconsole.log(JSON.stringify(%s.map(onlyNames)));'
                    % (json.dumps(language), line.removeprefix("export "), json.dumps([named, said, "Hello"])))
                run = subprocess.run(["node", "try.js"], cwd=folder, capture_output=True, text=True, timeout=60)
                self.assertEqual(run.stdout.strip(), "[true,false,false]", run.stderr)

    def test_every_picture_of_the_demo_has_a_small_one(self):
        for folder in ("pictures", "pictures/zh"):
            for path in (words.FOLDER/folder).glob("*.jpg"):
                self.assertEqual(outside.preview(path.read_bytes()), (path.parent/"small"/(path.stem+".png")).read_bytes(), path.name)

    def test_the_demo_tells_its_story_in_chinese(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        demo = Demo(folder, "--lang", "zh", "--speed", "10", speaks="C.UTF-8")
        try:
            self.assertIn('<html data-language="zh"', demo.ask("/ultra")[1])
            self.assertIn(json.dumps("天气"), demo.ask("/targets.js")[1])
            ticket = demo.json("/controller/status", {"target": "host"})["ticket"]
            demo.json("/controller/send", {"target": "host", "ticket": ticket, "text": "Claude 的额度还够用多久？", "model": "", "effort": ""})
            demo.until(lambda: "撑到今天下午" in demo.texts("host"), "the answer")
        finally:
            result = demo.end()
            demo.process.stdout.close()
        self.assertEqual(result["seen"], [])


if __name__ == "__main__":
    unittest.main()
