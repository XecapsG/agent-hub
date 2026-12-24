"""The Git page: real small repositories in a temporary folder, and a stand-in git for the slow and the forbidden commands."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hub import machine, repos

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

    def test_a_key_in_a_subject_or_a_branch_is_covered(self):
        path = self.make("keys", "use sk-"+"Ab1"*8+" now")
        git(path, "checkout", "-q", "-b", "ghp_"+"Ab1"*8)
        row = repos.read(path, time.time())
        self.assertEqual((row["last"]["subject"], row["branch"]), ("use \u2022\u2022\u2022 now", "\u2022\u2022\u2022"))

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
