"""The Git page: real small repositories in a temporary folder, and a stand-in git for the slow and the forbidden commands."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hub import machine, repos, targets
from hub.server import STATIC
from page_words import page_words

FIVE = {"config", "status", "log", "rev-parse", "rev-list"}


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.invalid",
           "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@example.invalid"}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env)


class Cache(dict):
    def cache_put(self, name, at, value):
        self[name] = (at, value)

    def cache(self, name):
        return self.get(name, (None, None))


class ReposTests(unittest.TestCase):
    def test_git_reader_cannot_start(self):
        child = mock.Mock()
        with mock.patch.object(subprocess, "Popen", return_value=child), mock.patch.object(repos, "end") as end, \
                mock.patch.object(repos.ThreadPoolExecutor, "submit", side_effect=RuntimeError):
            try:
                result = repos.run(self.root, "status")
            finally:
                end.assert_called_once_with(child)
                child.wait.assert_called_once()
                child.stdout.close.assert_called_once()
        self.assertIsNone(result)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def make(self, name, commit="first"):
        path = self.root/name
        path.mkdir()
        git(path, "init", "-q")
        git(path, "checkout", "-q", "-b", "main")
        if commit:
            (path/"keep.txt").write_text("x")
            git(path, "add", ".")
            git(path, "commit", "-q", "-m", commit)
        return path

    def reading(self, log, upstream=None):
        outputs = {"rev-parse": b"true", "log": log, "status": b"", "rev-list": upstream}

        def run(path, action, *args, **options):
            return b"main" if "--abbrev-ref" in args else outputs[action]

        with mock.patch.multiple(repos, present=lambda path: True, own=lambda path: True,
                                 unfiltered=lambda path: {}, shut=lambda path: mock.Mock(), run=run):
            return repos.read(self.root, 100)

    def test_failed_log_on_a_known_branch_is_not_an_empty_project(self):
        self.assertEqual(self.reading(None), {"at": 100, "error": True})

    def test_upstream_counts_have_a_direction(self):
        row = self.reading(b"abc\x00100\x00First\x00", b"3\t7\n")
        self.assertEqual((row["ahead"], row["behind"]), (3, 7))

    def test_second_private_read_keeps_commit_time_and_count(self):
        row = {"last": {"at": 20}, "files": ["a"], "more": 4, "hidden": 2}
        repos.hide_names(row)
        repos.hide_names(row)
        self.assertEqual((row["commit_at"], row["hidden"]), (20, 7))

    def test_copy_source_does_not_count_as_another_change(self):
        counts, files, hidden = repos.changes(b"C  copy\0original\0?? next\0", lambda name: False)
        self.assertEqual((counts, files, hidden), ({"changed": 1, "new": 1, "deleted": 0}, ["copy", "next"], 0))

    def test_private_branch_and_subject_are_hidden_independently(self):
        with mock.patch.dict(targets.SETTINGS, claude_only=["Diary"]):
            for field in ("branch", "subject"):
                self.assertEqual(repos.summary("Diary", {field: "draft"}), {"branch": None, "subject": None})

    def test_the_runner_is_read_only_and_closed(self):
        self.assertEqual(repos.GIT[:2], ("git", "--no-optional-locks"))
        self.assertIn("--no-pager", repos.GIT)
        for flag in ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false"):
            self.assertIn(flag, repos.GIT)
        env = repos.environment(self.root/"one")
        self.assertEqual((env["GIT_CONFIG_NOSYSTEM"], env["GIT_CONFIG_GLOBAL"], env["GIT_TERMINAL_PROMPT"]),
                         ("1", "/dev/null", "0"))
        self.assertNotIn("GIT_DIR", env)
        self.assertEqual(env["GIT_WORK_TREE"], str(self.root/"one"))

    def test_a_clean_repository(self):
        path = self.make("clean")
        row = repos.read(path, time.time())
        self.assertEqual((row["branch"], row["empty"], row["detached"]), ("main", False, False))
        self.assertEqual((row["changed"], row["new"], row["deleted"], row["hidden"]), (0, 0, 0, 0))
        self.assertEqual(row["files"], [])
        self.assertEqual((row["ahead"], row["behind"]), (None, None))  # No upstream.
        self.assertEqual(row["last"]["subject"], "first")
        self.assertEqual(len(row["commits"]), 1)

    def test_nested_links_in_refs_and_objects_close_the_repository(self):
        path = self.make("links", commit=None)
        for name in ("refs/heads/topic/next", "refs/tags/old", "refs/remotes/up/main",
                     "objects/pack/test.pack", "objects/ab/loose", "objects/info/extra"):
            with self.subTest(name=name):
                link = path/".git"/name
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(self.root/"missing")
                self.assertFalse(repos.own(path))
                link.unlink()
        loose = path/".git/objects/cd"
        loose.symlink_to(self.root, target_is_directory=True)
        self.assertFalse(repos.own(path))
        loose.unlink()
        self.assertTrue(repos.own(path))
        with mock.patch.object(repos, "ENTRIES", 1):
            self.assertFalse(repos.own(path))

    def test_a_key_in_a_subject_or_a_branch_is_covered(self):
        path = self.make("keys", "use sk-"+"Ab1"*8+" now")
        git(path, "checkout", "-q", "-b", "ghp_"+"Ab1"*8)
        row = repos.read(path, time.time())
        self.assertEqual((row["last"]["subject"], row["branch"]), ("use \u2022\u2022\u2022 now", "\u2022\u2022\u2022"))

    def test_unmerged_paths_are_changes(self):
        counts, files, _ = repos.changes(b"UD one\0DU two\0AA three\0", lambda name: False)
        self.assertEqual(counts, {"changed": 3, "new": 0, "deleted": 0})
        self.assertEqual(files, ["one", "two", "three"])

    def test_changed_new_deleted_and_strange_names(self):
        path = self.make("dirty")
        (path/"keep.txt").write_text("changed")
        (path/"gone.txt").write_text("x")
        git(path, "add", "gone.txt")
        git(path, "commit", "-q", "-m", "second")
        (path/"gone.txt").unlink()
        (path/"new.txt").write_text("n")
        git(path, "add", "new.txt")
        weird = "weird 'quote ü.txt" if machine.WINDOWS else 'weird "quote\nline.txt'
        (path/weird).write_text("w")
        row = repos.read(path, time.time())
        self.assertEqual((row["changed"], row["new"], row["deleted"]), (1, 2, 1))
        self.assertEqual(row["hidden"], 0)
        self.assertIn(weird, row["files"])
        self.assertIn("new.txt", row["files"])
        self.assertIn("gone.txt", row["files"])

    def test_no_commit_yet_and_a_secret_file(self):
        empty = self.root/"empty"
        empty.mkdir()
        git(empty, "init", "-q")
        row = repos.read(empty, time.time())
        self.assertEqual((row["branch"], row["empty"], row["detached"]), (None, True, False))
        self.assertEqual((row["last"], row["commits"], row["ahead"]), (None, [], None))

        secret = self.make("secret")
        (secret/".env").write_text("key=value")
        row = repos.read(secret, time.time())
        self.assertEqual((row["new"], row["hidden"]), (1, 1))
        self.assertNotIn(".env", row["files"])
        (secret/".ssh").mkdir()
        (secret/".ssh/config").write_text("x")
        git(secret, "add", ".ssh/config")
        row = repos.read(secret, time.time())
        self.assertEqual((row["new"], row["hidden"], row["files"]), (2, 2, []))

    def test_renamed_files_do_not_shift_the_names(self):
        path = self.make("renamed")
        git(path, "mv", "keep.txt", "kept.txt")
        (path/"new.txt").write_text("n")
        row = repos.read(path, time.time())
        self.assertEqual((row["changed"], row["new"], row["deleted"]), (1, 1, 0))
        self.assertEqual(row["files"], ["kept.txt", "new.txt"])
        self.assertEqual(repos.changes(b" R kept.txt\0keep.txt\0?? new.txt\0", lambda name: False)[1], ["kept.txt", "new.txt"])

    def test_the_settings_of_a_repository_start_nothing(self):
        path, mark = self.make("active"), self.root/"started"
        for key in ("filter.lfs.clean", "filter.lfs.process", "core.fsmonitor", "gpg.program"):
            git(path, "config", key, f"touch {mark}; cat")
        git(path, "config", "filter.lfs.required", "true")
        git(path, "config", "log.showSignature", "true")
        (path/".gitattributes").write_text("*.bin filter=lfs\n")
        (path/"a.bin").write_text("x")
        git(path, "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false", "-c", "core.fsmonitor=false", "add", ".")
        (path/"a.bin").write_text("y")
        mark.unlink(missing_ok=True)
        row = repos.read(path, time.time())
        self.assertNotIn("error", row)
        self.assertIn("a.bin", row["files"])
        self.assertFalse(mark.exists())

    def test_too_much_output_is_an_error_and_not_zero_changes(self):
        path = self.make("much")
        for n in range(20):
            (path/f"{n}.txt").write_text("x")
        with mock.patch.object(repos, "MAX", 30):
            self.assertIs(repos.read(path, time.time())["error"], True)

    def test_detached_and_broken_and_no_repository(self):
        path = self.make("detached")
        git(path, "checkout", "-q", "--detach")
        row = repos.read(path, time.time())
        self.assertEqual((row["branch"], row["detached"], row["empty"]), (None, True, False))

        git(self.root, "init", "-q")  # A repository above must not answer for the broken one.
        broken = self.root/"broken"
        broken.mkdir()
        (broken/".git").mkdir()
        (broken/".git/HEAD").write_text("ref: refs/heads/nope")
        self.assertEqual(repos.read(broken, time.time())["error"], True)

        plain = self.root/"plain"
        plain.mkdir()
        self.assertIsNone(repos.read(plain, time.time()))

    def test_an_upstream_is_counted_but_never_named(self):
        path = self.make("up")
        bare = self.root/"remote.git"
        git(self.root, "init", "-q", "--bare", str(bare))
        git(path, "remote", "add", "origin", str(bare))
        git(path, "push", "-q", "-u", "origin", "main")
        row = repos.read(path, time.time())
        self.assertEqual((row["ahead"], row["behind"]), (0, 0))
        self.assertNotIn(str(bare), json.dumps(row))  # The remote address is never shown.

    @unittest.skipIf(machine.WINDOWS, "the stand-in for git is a script, which Windows does not start under this name")
    def test_a_slow_repository_does_not_wait(self):
        fake = self.root/"git"
        fake.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(60)\n")
        fake.chmod(0o755)
        path = self.make("slow")
        with mock.patch.dict(os.environ, {"PATH": str(self.root)+os.pathsep+os.environ.get("PATH", "")}), \
                mock.patch.object(repos, "TIME", 1):
            began = time.monotonic()
            self.assertEqual(repos.read(path, time.time())["error"], True)
            self.assertLess(time.monotonic()-began, 5)

    @unittest.skipIf(machine.WINDOWS, "the stand-in for git is a script, which Windows does not start under this name")
    def test_no_command_but_the_five_starts(self):
        record = self.root/"record.jsonl"
        script = self.root/"git"
        script.write_text(FAKE.format(record=repr(str(record))))
        script.chmod(0o755)
        path = self.root/"fake"
        path.mkdir()
        (path/".git").mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(self.root)+os.pathsep+os.environ.get("PATH", "")}):
            row = repos.read(path, time.time())
        self.assertEqual(row["branch"], "main")
        started = [json.loads(line) for line in record.read_text().splitlines()]
        self.assertTrue(started)
        for argv in started:
            self.assertEqual(Path(argv[0]).name, "git")
            self.assertIn(argv[argv.index("-C")+2], FIVE)

    def test_the_background_pass_groups_repositories(self):
        self.make("one")
        plain = self.root/"two"
        plain.mkdir()
        cfg = {"project_root": str(self.root), "exclude": [], "projects": {}}
        store = Cache()
        repos.Watch(store, cfg).look(now=1234.0)
        self.assertEqual(repos.view(store)["rest"], ["two"])
        self.assertEqual([r["name"] for r in repos.view(store)["rows"]], ["one"])

    def test_timeout_or_read_error_fails_closed_even_when_git_exits_zero(self):
        path = self.make("race")
        (path/"keep.txt").write_text("dirty")

        class FakeProc:
            pid = 424242

            def __init__(self, read_error=None, wait_timeout=False):
                self.closed = False
                self.wait_timeout = wait_timeout
                self.waits = 0
                outer = self

                class Stdout:
                    def read(self, n):
                        if read_error is not None:
                            raise read_error("read failed")
                        return b"ok"

                    def close(self):
                        outer.closed = True

                self.stdout = Stdout()

            def wait(self, timeout=None):
                self.waits += 1
                if self.wait_timeout and timeout is not None:
                    raise subprocess.TimeoutExpired("git", timeout)
                return 0

        class TimeoutPool:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def submit(self, fn, *args):
                class Future:
                    def result(self, timeout=None):
                        raise TimeoutError("timed out")

                    def running(self):
                        return False
                return Future()

        # Timeout race: reading times out right as git finishes and exits 0.
        proc, killed = FakeProc(), []
        with mock.patch.object(repos.subprocess, "Popen", return_value=proc), \
                mock.patch.object(repos, "ThreadPoolExecutor", return_value=TimeoutPool()), \
                mock.patch.object(repos, "end", killed.append):
            self.assertIsNone(repos.run(path, "status"))
            self.assertEqual((killed, proc.closed), ([proc], True))
            self.assertIsNone(repos.unfiltered(path))

        # Read OSError: real executor finishes with OSError while git exits 0.
        proc, killed = FakeProc(read_error=OSError), []
        with mock.patch.object(repos.subprocess, "Popen", return_value=proc), \
                mock.patch.object(repos, "end", killed.append):
            self.assertIsNone(repos.run(path, "status"))
            self.assertEqual((killed, proc.closed), ([proc], True))
            self.assertIsNone(repos.unfiltered(path))

        # Wait timeout race: proc.wait(timeout=...) times out, then exits 0 before SIGKILL.
        proc, killed = FakeProc(wait_timeout=True), []
        with mock.patch.object(repos.subprocess, "Popen", return_value=proc), \
                mock.patch.object(repos, "end", killed.append):
            self.assertIsNone(repos.run(path, "status"))
            self.assertEqual((killed, proc.waits, proc.closed), ([proc], 2, True))

        # In repos.read(), a status timeout race must report an error, never 0 changes.
        real_popen, real_pool, real_end = repos.subprocess.Popen, repos.ThreadPoolExecutor, repos.end
        in_status = [False]

        def popen_race(argv, *args, **kwargs):
            if "status" in argv:
                in_status[0] = True
                return FakeProc()
            return real_popen(argv, *args, **kwargs)

        def pool_race(*args, **kwargs):
            if in_status[0]:
                in_status[0] = False
                return TimeoutPool()
            return real_pool(*args, **kwargs)

        with mock.patch.object(repos.subprocess, "Popen", popen_race), \
                mock.patch.object(repos, "ThreadPoolExecutor", pool_race), \
                mock.patch.object(repos, "end", lambda p: None if isinstance(p, FakeProc) else real_end(p)):
            self.assertEqual(repos.read(path, 1.0), {"at": 1.0, "error": True})

    def test_private_repository_stores_no_branch_words_or_names(self):
        path = self.make("Diary", "secret commit message")
        git(path, "checkout", "-q", "-b", "secret-branch")
        (path/"notes.txt").write_text("x")
        cfg = {"project_root": str(self.root), "exclude": [], "projects": {}}
        store = Cache()
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]):
            repos.Watch(store, cfg).look(now=1234.0)
        [row] = repos.view(store)["rows"]
        self.assertEqual((row["branch"], row["files"], row["more"], row["last"], row["commits"]), (None, [], 0, None, []))
        self.assertEqual((row["new"], row["hidden"]), (1, 1))
        dumped = json.dumps(repos.view(store))
        for secret in ("secret-branch", "secret commit message", "notes.txt"):
            self.assertNotIn(secret, dumped)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_git_page_omits_hidden_branch_without_saying_detached(self):
        priv = self.make("Diary", "secret commit message")
        git(priv, "checkout", "-q", "-b", "secret-branch")
        (priv/"notes.txt").write_text("x")
        detached = self.make("Detached", "commit")
        git(detached, "checkout", "-q", "--detach")
        self.make("Empty", commit=None)
        self.make("Normal", "commit")
        cfg = {"project_root": str(self.root), "exclude": [], "projects": {}}
        store = Cache()
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]):
            repos.Watch(store, cfg).look(now=1700000000.0)
        data = repos.view(store)

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ("repos.js", "lang.js", "ui.js"):
                shutil.copy(STATIC/name, base/name)
            (base/"package.json").write_text('{"type":"module"}')
            page_words(base)
            (base/"targets.js").write_text("export const targets=[];")
            (base/"data.json").write_text(json.dumps(data))
            (base/"check.mjs").write_text(
                'import fs from "node:fs";\n'
                'const lang = process.argv[2];\n'
                'globalThis.NodeFilter = {SHOW_TEXT: 4};\n'
                'globalThis.document = {documentElement: {lang, classList: {remove(){}}}, body: {querySelectorAll: ()=>[]}, '
                'createTreeWalker: ()=>({nextNode: ()=>null})};\n'
                'const {missing} = await import("./lang.js");\n'
                'const {reposPage} = await import("./repos.js");\n'
                'const html = reposPage(JSON.parse(fs.readFileSync("./data.json", "utf8")));\n'
                'console.log(JSON.stringify({html, missing: [...missing]}));\n'
            )
            for lang in ("en", "zh-CN"):
                run = subprocess.run([shutil.which("node"), "check.mjs", lang], cwd=base, capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr)
                out = json.loads(run.stdout)
                self.assertEqual(out["missing"], [])
                cards = {re.search(r'<span class="repo-title">([^<]+)</span>', card)[1]: card
                         for card in re.findall(r'<details class="panel repo">.*?</details>', out["html"], re.S)}
                self.assertEqual(set(cards), {"Diary", "Detached", "Empty", "Normal"})
                self.assertNotIn("repo-branch", cards["Diary"])
                self.assertNotIn("secret-branch", cards["Diary"])
                self.assertIn('<span class="repo-branch">main</span>', cards["Normal"])
                if lang == "en":
                    self.assertNotIn("Not on a branch", cards["Diary"])
                    self.assertIn('<span class="repo-branch">Not on a branch</span>', cards["Detached"])
                    self.assertIn('<span class="repo-branch">No commits yet</span>', cards["Empty"])
                else:
                    self.assertIn('<span class="repo-branch">', cards["Detached"])
                    self.assertNotIn("Not on a branch", cards["Detached"])
                    self.assertIn('<span class="repo-branch">', cards["Empty"])
                    self.assertNotIn("No commits yet", cards["Empty"])


FAKE = '''#!/usr/bin/env python3
import json, sys
argv = sys.argv
open({record}, "a").write(json.dumps(argv)+"\\n")
i = argv.index("-C")
cmd = argv[i+2]
nul = chr(0)
if "--git-common-dir" in argv:
    print(argv[i+1]+"/.git\\n"+argv[i+1]+"/.git")
elif cmd == "config":
    assert "--name-only" in argv
elif cmd == "rev-parse":
    print("true" if "--is-inside-work-tree" in argv else "main")
elif cmd == "log":
    print("abc1234"+nul+"1790000000"+nul+"subject one"+nul+"def5678"+nul+"1790000001"+nul+"subject two"+nul)
elif cmd == "status":
    print(" M file.txt"+nul+"?? new.txt"+nul)
elif cmd == "rev-list":
    print("1\\t2")
'''


if __name__ == "__main__":
    unittest.main()
