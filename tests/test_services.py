"""controller/services.py, which keeps the page and the chats running on Windows: its rules in one process, and then a whole life with stand-ins
for the AI programs. On Linux that life runs under tests/like_windows.py."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib import request
import zipfile
import io

from controller import services
from hub import machine
import ground

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ground.PYTHON if machine.WINDOWS else [sys.executable, "-B", "-X", "utf8", str(ROOT/"tests/like_windows.py")]
# As Claude Code answers over its pipes: an echo of the message, then a turn. It notes its process, and ends in the middle when it is told to.
CLAUDE = r'''
import json, os, sys
from pathlib import Path
home = Path.home()
if sys.argv[1:] == ["auth", "status"]:
    sys.exit(0)
for stream in (sys.stdin, sys.stdout):
    stream.reconfigure(encoding="utf-8", errors="strict")
with (home/"claudes").open("a") as notes:
    notes.write(f"{os.getpid()}\n")
def tell(**event):
    print(json.dumps(event), flush=True)
for line in sys.stdin:
    event = json.loads(line)
    text = event["message"]["content"][-1]["text"]
    if (home/"crash").exists():
        (home/"crash").unlink()
        os._exit(3)
    tell(type="system", subtype="init")
    tell(**{**event, "isReplay": True})
    tell(type="assistant", message={"content": [{"type": "text", "text": "Heard: "+text[:40]}], "usage": {"input_tokens": 5}})
    tell(type="result", is_error=False, result="Heard: "+text[:40])
'''
# A person at the terminal, whose answers are known before.
PERSON = """
import io, sys
class Person(io.StringIO):
    def isatty(self):
        return True
sys.stdin = Person(sys.argv.pop(1))
from controller import setup
sys.exit(setup.main([]))
"""
WRITE = "import sys\nfrom controller import seat\nprint(seat.Log(seat.hub_store(), 'host').add('owner', sys.argv[1]))"


class Rules(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name, value in (("FOLDER", self.folder), ("LOCK", self.folder/"lock"), ("STOP", self.folder/"stop")):
            self.enterContext(mock.patch.object(services, name, value))
        self.now, self.code = 1000.0, "raise SystemExit(3)"
        self.one = services.Supervisor(lambda name: [*ground.PYTHON, "-B", "-c", self.code], clock=lambda: self.now)
        self.one.note = lambda text: None
        self.addCleanup(lambda: [machine.end_all(service.process) or service.process.wait() for service in self.one.all.values() if service.process])

    def want(self, name):
        services.mark(name).touch()

    def ended(self, name):
        self.one.all[name].process.wait(20)

    def test_what_ends_starts_again_after_a_pause_that_grows(self):
        chat = services.SEAT+"@host"
        self.want(chat+".service")
        self.assertEqual(services.wanted(), [chat])
        pauses = []
        for _ in range(6):
            self.one.look([chat])
            self.ended(chat)
            self.one.look([chat])
            service = self.one.all[chat]
            self.assertIsNone(service.process)
            pauses.append(service.again-self.now)
            self.now = service.again-1
            self.one.look([chat])
            self.assertIsNone(service.process)
            self.now += 1
        self.assertEqual(pauses, [15, 30, 60, 120, 120, 120])
        # One that has run for long begins anew, and so does one that somebody asks for again.
        self.one.look([chat])
        self.ended(chat)
        self.now += services.STEADY
        self.one.look([chat])
        self.assertEqual(self.one.all[chat].again-self.now, 15)
        os.utime(services.mark(chat), (1, 1))
        self.one.look([chat])
        self.assertIsNotNone(self.one.all[chat].process)

    def test_what_is_not_wanted_any_more_is_asked_and_then_made_to_end(self):
        page, ready = services.PAGE, self.folder/"ready"
        self.code = ("import signal, sys, time\nfrom pathlib import Path\nfrom hub import machine\n"
                     f"for sign in machine.ENDINGS: signal.signal(sign, lambda *_: None)\nPath({str(ready)!r}).touch()\nwhile True: time.sleep(.1)")
        self.one.look([page])
        self.assertTrue(services.until(ready.exists, 20))
        process = self.one.all[page].process
        self.one.look([])
        time.sleep(.5)
        self.one.look([])
        self.assertIsNone(process.poll())  # It does not listen. That is not the time yet.
        self.now += services.GRACE+1
        self.one.look([])
        process.wait(20)
        self.one.look([])
        self.assertEqual(self.one.all, {})

    def test_the_words_of_systemctl(self):
        with mock.patch.object(services, "start", return_value=True) as start, mock.patch.object(services, "running", return_value=True):
            self.assertEqual(services.systemctl("is-active", "--quiet", services.PAGE+".service"), 3)
            self.assertEqual(services.systemctl("enable", "--now", services.PAGE+".service"), 0)
            start.assert_called_once_with()
            self.assertEqual(services.systemctl("enable", "--now", services.SEAT+"@a.service"), 0)
            (self.folder/"something.on").touch()
            self.assertEqual(services.wanted(), [services.PAGE, services.SEAT+"@a"])
            self.assertEqual(services.systemctl("is-active", "--quiet", services.PAGE+".service"), 0)
            self.assertEqual(services.systemctl("disable", "--now", services.PAGE+".service"), 0)
            self.assertEqual(services.wanted(), [services.SEAT+"@a"])
            self.assertEqual(services.systemctl("reset-failed", services.SEAT+"@a.service"), 0)

    def test_what_they_print_does_not_grow_for_ever(self):
        with services.paper("x") as out:
            out.write("a"*(services.LARGEST+1))
        services.paper("x").close()
        self.assertEqual({path.name: path.stat().st_size for path in self.folder.iterdir()}, {"x.log": 0, "x.old.log": services.LARGEST+1})

    def test_they_see_no_key_of_the_terminal(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x", "KEPT": "y"}):
            env = services.surroundings()
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["KEPT"], "y")
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(Path.home()/".local/bin"))


def program(path, text):
    """A program from a text in Python. Windows starts only a real one: the small starter that pip puts in front of its own scripts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.write_text("#!"+sys.executable+"\n"+text)
        path.chmod(0o755)
        return
    try:
        import pip._vendor.distlib as distlib
    except ImportError:
        raise unittest.SkipTest("this Python has no pip, which has the starter for a made-up program") from None
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as out:
        out.writestr("__main__.py", text)
    starter = Path(distlib.__file__).with_name("t64.exe" if sys.maxsize > 2**32 else "t32.exe").read_bytes()
    path.write_bytes(starter+f'#!"{sys.executable}"\n'.encode()+packed.getvalue())


def lives(number):
    if os.name != "nt":
        try:
            return Path(f"/proc/{number}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {number}", "/NH", "/FO", "CSV"], capture_output=True, text=True, errors="replace").stdout
    return f'"{number}"' in out


class Life(unittest.TestCase):
    """From setup to the last file, as on a computer of somebody who has just cloned the Hub."""
    maxDiff = None

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base/"Ann & Lee (50%) \u9879\u76ee"
        self.hub, self.slug = self.home/"agent-hub", f"trial{os.getpid()}"
        for name in ("hub", "controller", "bin", "config"):
            shutil.copytree(ROOT/name, self.hub/name, ignore=shutil.ignore_patterns("__pycache__", "bg", "hub.json", "stand-in.json", "private-links.json"))
        # A name of its own, because the startup folder of Windows is the real one.
        (self.hub/"config/hub.json").write_text(json.dumps({"slug": self.slug}))
        program(self.home/".local/bin/claude.exe", CLAUDE)
        self.env = ground.surroundings(self.home)
        self.services = self.hub/".work/services"
        self.addCleanup(self.last)

    def last(self):
        """Whatever has failed: nothing stays, and the files say why."""
        done = self.run_hub("-m", "controller.services", "remove")
        for number in self.processes():
            if lives(number):
                os.kill(number, signal.SIGTERM)
        self.assertEqual(done.returncode, 0, done.stdout+done.stderr)

    def run_hub(self, *args, **more):
        return subprocess.run([*PYTHON, *args], cwd=self.hub, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120, **{"stdin": subprocess.DEVNULL, **more})

    def typed(self, word):
        """A command of bin/hub.cmd, on Windows by that file."""
        if os.name == "nt":
            return subprocess.run([str(self.hub/"bin/hub.cmd"), word], env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
        return self.run_hub("-m", "controller.services", word)

    def said(self, name="supervisor"):
        try:
            return (self.services/(name+".log")).read_text()
        except FileNotFoundError:
            return ""

    def everything(self):
        return "\n".join(f"== {path.name}\n{path.read_text()[-3000:]}" for path in sorted(self.services.glob("*.log")))

    def processes(self):
        claudes = self.home/"claudes"
        return [int(number) for number in re.findall(r"process (\d+)", self.said())+(claudes.read_text().split() if claudes.exists() else [])]

    def until(self, what, why, seconds=60):
        self.assertTrue(services.until(what, seconds), f"{why} did not come\n{self.everything()}")

    def answers(self):
        try:
            with request.urlopen(self.address+"/login", timeout=5) as page:
                return page.status == 200
        except OSError:
            return False

    def texts(self):
        with sqlite3.connect(self.hub/"data/hub.sqlite3") as db:
            rows = db.execute("SELECT text FROM seat_messages WHERE seat='host' AND role='agent' ORDER BY id").fetchall()
        db.close()
        return [text for text, in rows]

    def ask(self, text):
        done = self.run_hub("-c", WRITE, text)
        self.assertEqual(done.returncode, 0, done.stderr)

    def waiting(self):
        """The chats whose session runs."""
        code = "from controller import seat\nprint([name for name in ('host', 'star-game') if seat.alive(name)])"
        return self.run_hub("-c", code).stdout.strip()

    def test_it_lives_and_goes(self):
        project = ["star-game", "", "", ""]
        setup = self.run_hub("-c", PERSON, "\n".join(["", "Ada", "", "", "", "", *project, "", "", ""])+"\n")
        self.assertEqual(setup.returncode, 0, setup.stdout+setup.stderr+self.everything())
        self.assertIn("after each sign-in to Windows", setup.stdout)
        self.assertIn("runas", setup.stdout)
        settings = json.loads((self.hub/"config/hub.json").read_text())
        self.assertEqual((settings["owners"], settings["project_root"], settings["slug"]), (["Ada"], str(self.home), self.slug))
        self.address = settings["address"]
        self.assertRegex(setup.stdout, re.escape(self.address)+"/login#[0-9A-Z-]{14}")
        self.assertTrue(self.answers())
        self.assertTrue((self.home/"star-game").is_dir())
        self.assertEqual(self.waiting(), "['host', 'star-game']")
        entry = Path(re.search(r"^   (.*-hub\.cmd)$", setup.stdout, re.M)[1])
        self.assertTrue(entry.is_file())
        again = self.run_hub("-c", PERSON, "\n"*20)
        self.assertEqual(again.returncode, 0, again.stdout+again.stderr)
        self.assertIn("everything is running", again.stdout)

        # A second one is refused, and `start` is content with the first.
        second = self.run_hub("-m", "controller.services", "run")
        self.assertEqual((second.returncode, second.stderr.strip()), (1, "It is running already."))
        self.assertEqual(self.typed("start").returncode, 0)

        # A message goes to the program and its answer comes back, whatever its letters are.
        self.ask("Hello \u4f60\u597d \U0001f40b")
        self.until(lambda: any("\u4f60\u597d \U0001f40b" in text for text in self.texts()), "the answer")
        # The program ends in the middle. The chat is started again and the message arrives.
        (self.home/"crash").touch()
        self.ask("After the crash")
        self.until(lambda: any("After the crash" in text for text in self.texts()) and not (self.home/"crash").exists(), "the answer after the crash", 90)
        self.assertIn("host ended with 1", self.said())
        self.assertIn("host again in 15 s", self.said())

        # The supervisor is ended by force, and all the others with it.
        numbers = self.processes()
        alive = [number for number in numbers if lives(number)]
        self.assertGreaterEqual(len(alive), 6, self.everything())  # The supervisor, the page, two chats and their programs.
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(numbers[0])], check=True, capture_output=True)
        else:
            os.kill(numbers[0], signal.SIGKILL)
        self.until(lambda: not any(map(lives, numbers)), "the end of all processes", 20)
        self.assertFalse(self.answers())

        # After the next sign-in Windows starts the file in the startup folder.
        if os.name == "nt":
            # With a second pair of quotes, because cmd.exe takes one away when there is a & in the name.
            woken = subprocess.run(f'cmd /d /c ""{entry}""', env=self.env, capture_output=True, timeout=60)
            self.assertEqual(woken.returncode, 0, (woken.stdout+woken.stderr).decode("utf-8", "replace")+self.everything())
        else:
            self.assertIn(f'"{str(self.hub).replace("%", "%%")}/bin/hub.cmd" start', entry.read_text())
            self.assertEqual(self.typed("start").returncode, 0)
        self.until(self.answers, "the page", 90)  # Windows may keep the port for a while after the end by force.
        self.until(lambda: self.waiting() == "['host', 'star-game']", "the chats")
        numbers = [number for number in self.processes() if lives(number)]

        done = self.typed("stop")
        self.assertEqual(done.returncode, 0, done.stderr+self.everything())
        self.until(lambda: not any(map(lives, numbers)), "the end of all processes", 5)
        self.assertNotIn("by force", self.said())
        for name in (self.slug+"-hub", self.slug+"-seat@host", self.slug+"-seat@star-game"):
            # The crash above says this, and so does a chat whose program hears of the end before the chat itself does.
            wrong = [line for line in re.findall(r"^.*(?:Error|Exception|failed).*$", self.said(name), re.M) if line != "seat stopped: ConnectionError"]
            self.assertEqual(wrong, [], self.said(name)[-3000:])
        self.assertTrue(entry.exists())

        done = self.typed("remove")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(str(self.hub), done.stdout)
        self.assertFalse(entry.exists() or self.services.exists() or (self.home/f".local/run/{self.slug}-hub").exists())
        self.assertTrue((self.hub/"data/hub.sqlite3").is_file() and (self.home/"star-game").is_dir())


if __name__ == "__main__":
    unittest.main()
