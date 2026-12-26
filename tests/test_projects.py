"""Overview git collector: sandboxing, secret redaction and claude_only privacy."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from hub import briefs, config, dashboard, projects, repos, targets
from hub.server import STATIC
from hub.store import Store


def git(cwd, *args, input=None):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.invalid",
           "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@example.invalid"}
    return subprocess.run(["git", *args], cwd=cwd, input=input, check=True, capture_output=True, text=input is None, env=env)


class ProjectGitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root/"home"
        self.home.mkdir()
        self.enterContext(mock.patch.dict(targets.SETTINGS, claude_only=[]))

    def make(self, name, commit="first"):
        path = self.home/name
        path.mkdir()
        git(path, "init", "-q")
        git(path, "checkout", "-q", "-b", "main")
        if commit:
            (path/"keep.txt").write_text("kept")
            git(path, "add", ".")
            git(path, "commit", "-q", "-m", commit)
        return path

    def test_git_info_starts_no_repo_programs_and_ignores_submodules(self):
        path, mark = self.make("active", "initial"), self.root/"started"
        (path/"a.bin").write_text("aaaa")
        (path/"b.dat").write_text("bbbb")
        (path/".gitattributes").write_text("*.bin filter=lfs\n*.txt filter=x\n*.dat filter=a=b\n")
        git(path, "add", ".")
        git(path, "commit", "-q", "-m", "files")
        sub = path/"sub"
        sub.mkdir()
        git(sub, "init", "-q")
        git(sub, "checkout", "-q", "-b", "main")
        (sub/"sub.txt").write_text("ssss")
        (sub/".gitattributes").write_text("*.txt filter=subf\n")
        git(sub, "add", ".")
        git(sub, "commit", "-q", "-m", "sub commit")
        sha = git(sub, "rev-parse", "HEAD").stdout.strip()
        git(path, "update-index", "--add", "--cacheinfo", f"160000,{sha},sub")
        (path/".gitmodules").write_text('[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n')
        git(path, "add", ".gitmodules")
        git(path, "commit", "-q", "-m", "with sub")
        # Rewrite HEAD with a synthetic gpgsig header so git log invokes gpg.program unless log.showSignature=false.
        tree = git(path, "rev-parse", "HEAD^{tree}").stdout.strip()
        parent = git(path, "rev-parse", "HEAD^").stdout.strip()
        signed = (f"tree {tree}\nparent {parent}\n"
                  "author A <a@example.invalid> 1700000000 +0000\n"
                  "committer A <a@example.invalid> 1700000000 +0000\n"
                  "gpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n -----END PGP SIGNATURE-----\n\nwith sub\n")
        git(path, "update-ref", "HEAD", git(path, "hash-object", "-t", "commit", "-w", "--stdin", input=signed.encode()).stdout.decode("ascii").strip())

        hooks = self.root/"hooks"
        hooks.mkdir()
        hook = hooks/"post-index-change"
        hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(mark.as_posix())}\n", newline="\n")
        hook.chmod(0o755)
        gpg_mark, gpg_hook = self.root/"gpg_started", self.root/"fake-gpg"
        gpg_hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(gpg_mark.as_posix())}\ncat >/dev/null\n", newline="\n")
        gpg_hook.chmod(0o755)
        for key in ("filter.lfs.clean", "filter.lfs.process", "filter.x.clean", "filter.a=b.clean", "filter.x.process",
                    "core.fsmonitor", "core.pager"):
            git(path, "config", key, f"touch {shlex.quote(mark.as_posix())}; cat")
        git(path, "config", "gpg.program", gpg_hook.as_posix())
        git(path, "config", "filter.lfs.required", "true")
        git(path, "config", "filter.x.required", "true")
        git(path, "config", "core.hooksPath", str(hooks))
        git(path, "config", "log.showSignature", "true")
        git(sub, "config", "filter.subf.clean", f"touch {shlex.quote(mark.as_posix())}; cat")
        git(sub, "config", "filter.subf.required", "true")

        # Same byte length forces git to read content if filters or submodule checks are active.
        (path/"keep.txt").write_text("KEPT")
        (path/"a.bin").write_text("AAAA")
        (path/"b.dat").write_text("BBBB")
        (sub/"sub.txt").write_text("SSSS")
        mark.unlink(missing_ok=True)
        gpg_mark.unlink(missing_ok=True)

        info = projects.git_info(str(path), 1000.0)
        self.assertFalse(mark.exists())
        self.assertFalse(gpg_mark.exists())
        self.assertEqual((info["state"], info["branch"], info["commit"], info["subject"], info["dirty"]),
                         ("Has commits", "main", 1700000000.0, "with sub", 3))
        # Confirm the signed commit really triggers gpg.program when log.showSignature is not disabled.
        git(path, "log", "-1", "--format=%ct%x00%s")
        self.assertTrue(gpg_mark.exists())

    def test_git_info_rejects_symlinks_foreign_gitdir_worktree_and_swap(self):
        theirs = self.make("theirs", "secret words of theirs")
        (theirs/"extra.txt").write_text("x")

        # Symlinked .git is not followed.
        sym = self.home/"sym"
        sym.mkdir()
        (sym/".git").symlink_to(theirs/".git")
        self.assertEqual(projects.git_info(str(sym), 1000.0), {"state": "Not a repository", "at": 1000.0})

        # Foreign gitdir pointer is rejected.
        ptr = self.home/"ptr"
        ptr.mkdir()
        (ptr/".git").write_text(f"gitdir: {theirs/'.git'}\n")
        self.assertEqual(projects.git_info(str(ptr), 1000.0),
                         {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": 1000.0})

        # core.worktree cannot redirect inspection to another folder.
        own = self.make("own", "mine")
        other = self.home/"other"
        other.mkdir()
        (other/"a.txt").write_text("x")
        (other/"b.txt").write_text("y")
        git(own, "config", "core.worktree", str(other))
        self.assertEqual(projects.git_info(str(own), 1000.0)["dirty"], 0)

        # Broken .git inside a parent repository does not walk up past GIT_CEILING_DIRECTORIES.
        outer = self.make("outer", "outer commit")
        broken = outer/"broken"
        broken.mkdir()
        (broken/".git").mkdir()
        (broken/".git/HEAD").write_text("ref: refs/heads/nope")
        info = projects.git_info(str(broken), 1000.0)
        self.assertEqual((info["state"], info["subject"]), ("Unknown", None))

        # Swapping .git after the initial ownership check discards the read.
        swapped = self.make("swapped", "before")
        with mock.patch.object(repos, "own", side_effect=[True, False]):
            self.assertEqual(projects.git_info(str(swapped), 1000.0),
                             {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": 1000.0})

        # If unfiltered() fails, git status must not run and dirty stays None.
        seen, real_run = [], repos.run
        def spy(p, *args, **kwargs):
            seen.append(args[0])
            return real_run(p, *args, **kwargs)
        with mock.patch.object(repos, "unfiltered", return_value=None), mock.patch.object(repos, "run", spy):
            info = projects.git_info(str(swapped), 1000.0)
        self.assertNotIn("status", seen)
        self.assertIsNone(info["dirty"])

    def test_git_info_redacts_secrets_and_hides_private_projects(self):
        pub = self.make("pub", "deploy sk-"+"Ab1"*8+" to https://me:hunter2@db.invalid/x")
        git(pub, "checkout", "-q", "-b", "fix/ghp_"+"Ab1"*8)
        priv = self.make("Diary", "my secret diary commit")
        git(priv, "checkout", "-q", "-b", "private-branch")
        (priv/"draft.txt").write_text("x")
        empty_priv = self.home/"Vault"
        empty_priv.mkdir()
        git(empty_priv, "init", "-q")
        git(empty_priv, "checkout", "-q", "-b", "vault-branch")

        rows = [{"name": p.name, "title": p.name, "path": str(p)} for p in (pub, priv, empty_priv)]
        def only_tmux(args):
            self.assertIn(args[0], ("tmux", "pgrep"))
            return None
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary", "vault"]):
            projects.collect_projects(rows, {}, 1000.0, self.home, run=only_tmux, proc=self.root/"no-proc")

        by_name = {r["name"]: r["git"] for r in rows}
        self.assertEqual(by_name["pub"]["branch"], "fix/\u2022\u2022\u2022")
        self.assertEqual(by_name["pub"]["subject"], "deploy \u2022\u2022\u2022 to https://\u2022\u2022\u2022@db.invalid/x")
        self.assertEqual((by_name["Diary"]["state"], by_name["Diary"]["branch"], by_name["Diary"]["subject"], by_name["Diary"]["dirty"]),
                         ("Has commits", None, None, 1))
        self.assertIsInstance(by_name["Diary"]["commit"], float)
        self.assertEqual((by_name["Vault"]["state"], by_name["Vault"]["branch"], by_name["Vault"]["subject"], by_name["Vault"]["commit"], by_name["Vault"]["dirty"]),
                         ("No commits yet", None, None, None, 0))

        # Overview cache, dashboard.brief() cursors, and briefs.markdown() keep no private words or secrets.
        store = Store(self.root/"hub.sqlite3")
        snap = {"hardware": {"at": 1000.0, "monitor": {"latest": None, "set": False, "history": []}, "boots": [], "sensors": []},
                "storage": {"at": 1000.0, "disks": []}, "services": [], "spool": {"failed": 0, "at": 1000.0},
                "projects": rows, "unmatched": [], "queues": []}
        store.cache_put("overview", 1000.0, snap)
        cfg = {**config.DEFAULTS, "project_root": str(self.home), "home": str(self.home)}
        with mock.patch("hub.dashboard.time.time", return_value=1000.0):
            report = dashboard.brief(store, cfg, "reader")
        raw_db = (self.root/"hub.sqlite3").read_bytes()
        self.assertIn(b"project/Diary", raw_db)
        for secret in ("private-branch", "vault-branch", "my secret diary commit", "Ab1", "hunter2"):
            self.assertNotIn(secret, report)
            self.assertNotIn(secret.encode(), raw_db)

        md = briefs.markdown({
            "at": 1060.0, "title": "Diary", "brief": None, "since": None,
            "questions": {"total": 0, "items": []}, "answers": [], "work": {"total": 0}, "reports": [], "quota": {},
            "git": {"folder": "Diary", "at": 1000.0, **by_name["Diary"]},
            "session": {"model": "Claude", "effort": "high", "used": None, "size": None, "at": None, "health": None},
        })
        version_line = next(line for line in md.splitlines() if line.startswith("- folder ~/Diary"))
        self.assertIn("last commit ", version_line)
        self.assertNotIn("None", version_line)
        self.assertNotIn("\u201c", version_line)
        self.assertIn("uncommitted changes: 1", version_line)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_brief_page_omits_empty_subject_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ("clock.js", "brief.js", "lang.js", "chinese.js", "ui.js"):
                shutil.copy(STATIC/name, base/name)
            (base/"package.json").write_text('{"type":"module"}')
            (base/"targets.js").write_text("export const targets=[]; export const providers=[];")
            (base/"floating.js").write_text('export const sayThis=()=>"";')
            (base/"reports.js").write_text('export const reportLinks=()=>"";')
            (base/"shown.js").write_text("export const toRead=t=>t;")
            (base/"check.mjs").write_text(
                'const [lang, subject] = [process.argv[2], JSON.parse(process.argv[3])];\n'
                'globalThis.AbortSignal = {timeout: ()=>undefined};\n'
                'globalThis.NodeFilter = {SHOW_TEXT: 4};\n'
                'globalThis.document = {documentElement: {lang, classList: {remove(){}}}, body: {querySelectorAll: ()=>[]}, '
                'createTreeWalker: ()=>({nextNode: ()=>null}), createElement: ()=>({className: "", innerHTML: "", querySelector: ()=>null, addEventListener(){}})};\n'
                'globalThis.fetch = async ()=>({ok: true, headers: {get: ()=>null}, json: async ()=>({\n'
                '  space: "diary", at: 1700000060, brief: null, versions: [], behind: false,\n'
                '  running: "The controller has not written a brief yet.", lines: {now: "", next: "", from: ""},\n'
                '  questions: {total: 0, items: []}, answers: [], work: {total: 0}, reports: [], quota: {},\n'
                '  git: {folder: "Diary", state: "Has commits", branch: null, commit: 1700000000, subject, dirty: 1, at: 1700000060},\n'
                '  session: {model: "Claude", effort: "high", used: null, size: null, at: null, health: null},\n'
                '})});\n'
                'const {missing} = await import("./lang.js");\n'
                'const {briefPage} = await import("./brief.js");\n'
                'const root = await briefPage({space: "diary", projects: {diary: "Diary"}, toast: ()=>{}});\n'
                'console.log(JSON.stringify({html: root.innerHTML, missing: [...missing]}));\n'
            )
            for lang, empty_colon in (("en", ": </li>"), ("zh-CN", "\uff1a</li>")):
                without = subprocess.run([shutil.which("node"), "check.mjs", lang, "null"], cwd=base, capture_output=True, text=True, timeout=30)
                self.assertEqual(without.returncode, 0, without.stderr)
                out = json.loads(without.stdout)
                self.assertIn("</time></li>", out["html"])
                self.assertNotIn(empty_colon, out["html"])
                self.assertEqual(out["missing"], [])
                with_subj = subprocess.run([shutil.which("node"), "check.mjs", lang, '"clean msg"'], cwd=base, capture_output=True, text=True, timeout=30)
                self.assertEqual(with_subj.returncode, 0, with_subj.stderr)
                self.assertIn("clean msg</li>", json.loads(with_subj.stdout)["html"])


if __name__ == "__main__":
    unittest.main()
