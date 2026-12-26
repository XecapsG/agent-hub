"""Project signals: hardened git reads, secret and claude_only redaction, and tmux pane classification."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hub import machine, briefs, closed, config, dashboard, projects, repos, system, targets
from hub.store import Store
from page_words import page_words

NOW = 1790000000.0
ROOT = Path(__file__).resolve().parents[1]


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.com",
           "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@example.com",
           "GIT_AUTHOR_DATE": "1790000000 +0000", "GIT_COMMITTER_DATE": "1790000000 +0000",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env)


class ProjectsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root/"home"
        self.home.mkdir()
        self.proc = self.root/"proc"
        self.proc.mkdir()
        self.enterContext(mock.patch.object(closed, "LISTS", self.root/"stand-in.json"))
        self.enterContext(mock.patch.dict(targets.SETTINGS, claude_only=[]))
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        self.cfg = {"project_root": str(self.home), "exclude": [], "projects": {},
                    "thresholds": dict(config.DEFAULTS["thresholds"])}

    def make(self, name, branch="main", commit="init", files=None):
        path = self.home/name
        path.mkdir()
        git(path, "init", "-q")
        git(path, "checkout", "-q", "-b", branch)
        for rel, text in ({"keep.txt": "kept"} if files is None else files).items():
            (path/rel).parent.mkdir(parents=True, exist_ok=True)
            (path/rel).write_text(text)
        if commit is not None:
            git(path, "add", ".")
            git(path, "commit", "-q", "-m", commit)
        return path

    def snapshot(self, rows):
        return {"hardware": {"at": NOW, "monitor": {"latest": None, "set": False, "history": []}, "boots": [], "sensors": []},
                "storage": {"disks": []}, "services": [], "spool": {"failed": 0, "at": NOW},
                "projects": rows, "unmatched": [], "queues": []}

    def test_git_info_is_hardened_and_runs_no_repo_commands(self):
        evil = self.make("evil", files={"keep.txt": "kept", ".gitattributes": "*.txt filter=x\n"})
        mark = self.root/"started"
        hit = self.root/"hit.sh"
        hit.write_text(f"#!/bin/sh\ntouch {mark}\n")
        hit.chmod(0o755)
        hooks = self.root/"hooks"
        hooks.mkdir()
        (hooks/"post-index-change").write_text(f"#!/bin/sh\ntouch {mark}\n")
        (hooks/"post-index-change").chmod(0o755)
        for key in ("filter.x.clean", "filter.x.process", "filter.lfs.clean", "filter.lfs.process", "core.fsmonitor"):
            git(evil, "config", key, f"touch {mark}; cat")
        git(evil, "config", "filter.x.required", "true")
        git(evil, "config", "filter.lfs.required", "true")
        git(evil, "config", "log.showSignature", "true")
        git(evil, "config", "gpg.program", str(hit))
        git(evil, "config", "core.hooksPath", str(hooks))
        (evil/"keep.txt").write_text("KEPT")
        before = (evil/".git/index").read_bytes()

        info = projects.git_info(str(evil), NOW, system.command)
        self.assertEqual(info, {"state": "Has commits", "branch": "main", "commit": NOW, "subject": "init", "dirty": 1, "at": NOW})
        self.assertFalse(mark.exists())
        self.assertEqual((evil/".git/index").read_bytes(), before)

        other = self.home/"other"
        other.mkdir()
        for n in range(3):
            (other/f"{n}.txt").write_text("x")
        git(evil, "config", "core.worktree", str(other))
        self.assertEqual(projects.git_info(str(evil), NOW, system.command)["dirty"], 1)
        self.assertFalse(mark.exists())

        theirs = self.make("theirs", commit="words of theirs")
        linked = self.home/"linked"
        linked.mkdir()
        (linked/".git").symlink_to(theirs/".git")
        self.assertEqual(projects.git_info(str(linked), NOW, system.command), {"state": "Not a repository", "at": NOW})

        foreign = self.home/"foreign"
        foreign.mkdir()
        (foreign/".git").write_text("gitdir: ../theirs/.git\n")
        self.assertEqual(projects.git_info(str(foreign), NOW, system.command),
                         {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": NOW})

        plain = self.home/"plain"
        plain.mkdir()
        self.assertEqual(projects.git_info(str(plain), NOW, system.command), {"state": "Not a repository", "at": NOW})

        empty = self.make("empty", commit=None, files={})
        self.assertEqual(projects.git_info(str(empty), NOW, system.command),
                         {"state": "No commits yet", "branch": "main", "commit": None, "subject": None, "dirty": 0, "at": NOW})

        detached = self.make("detached", commit="pinned")
        git(detached, "checkout", "-q", "--detach")
        self.assertEqual(projects.git_info(str(detached), NOW, system.command),
                         {"state": "Has commits", "branch": "Detached HEAD", "commit": NOW, "subject": "pinned", "dirty": 0, "at": NOW})

        discovered = system.discover(self.cfg)
        projects.collect_projects(discovered, {}, NOW, self.home, run=lambda args: "", proc=self.proc)
        self.assertFalse(mark.exists())
        by_name = {p["name"]: p["git"] for p in discovered}
        self.assertEqual(by_name["evil"]["dirty"], 1)
        self.assertEqual(by_name["linked"]["state"], "Not a repository")
        self.assertEqual(by_name["foreign"]["state"], "Unknown")

    def test_git_info_masks_secrets_and_redacts_claude_only(self):
        tail = "Ab1"*8
        self.make("public", branch="ghp_"+tail, commit="use sk-"+tail+" now")
        diary = self.make("Diary", branch="secret-diary-branch", commit="private diary words")
        (diary/"draft.txt").write_text("entry")

        built = {
            "pub": targets.Target("pub", "controller", "Pub controller", "Pub", self.home/"public"),
            "diary": targets.Target("diary", "controller", "Diary controller", "Diary", self.home/"Diary"),
        }
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]), \
                mock.patch.dict(targets.BUILT_IN, built), \
                mock.patch("hub.dashboard.time.time", return_value=NOW):
            rows = system.discover(self.cfg)
            projects.collect_projects(rows, {}, NOW, self.home, run=lambda args: "", proc=self.proc)
            self.store.cache_put("overview", NOW, self.snapshot(rows))
            repos.Watch(self.store, self.cfg).look(now=NOW)
            note = dashboard.brief(self.store, self.cfg, "reader")
            pub_vcs = briefs.vcs(self.store, self.cfg, "pub")
            diary_vcs = briefs.vcs(self.store, self.cfg, "diary")

        by_name = {p["name"]: p["git"] for p in rows}
        self.assertEqual((by_name["public"]["branch"], by_name["public"]["subject"]), ("\u2022\u2022\u2022", "use \u2022\u2022\u2022 now"))
        self.assertEqual(by_name["Diary"], {"state": "Has commits", "branch": None, "commit": NOW, "subject": None, "dirty": 1, "at": NOW})

        diary_repo = next(r for r in repos.view(self.store)["rows"] if r["name"] == "Diary")
        self.assertEqual((diary_repo["branch"], diary_repo["files"], diary_repo["last"], diary_repo["commits"], diary_repo["new"]),
                         (None, [], None, [], 1))

        self.assertEqual((pub_vcs["branch"], pub_vcs["subject"]), ("\u2022\u2022\u2022", "use \u2022\u2022\u2022 now"))
        self.assertEqual((diary_vcs["branch"], diary_vcs["commit"], diary_vcs["subject"], diary_vcs["dirty"]), (None, NOW, None, 1))

        stored = (self.root/"hub.sqlite3").read_bytes()
        for leaked in (tail, "secret-diary-branch", "private diary words", "draft.txt"):
            self.assertNotIn(leaked.encode(), stored)
            self.assertNotIn(leaked, note)
            self.assertNotIn(leaked, json.dumps(pub_vcs))
            self.assertNotIn(leaked, json.dumps(diary_vcs))

    def test_previous_git_reading_after_project_becomes_private(self):
        from hub import files
        name = "Diary"
        git = {"name": name, "at": NOW, "branch": "draft", "last": {"subject": "draft", "at": NOW},
               "commits": [{"subject": "draft"}], "files": ["draft"], "hidden": 2, "more": 1,
               "changed": 4, "new": 0, "deleted": 0, "empty": False, "detached": False}
        self.store.cache_put("git", NOW, {"rows": [git]})
        rows = [{"name": name, "path": "/srv/Diary", "title": name}]
        projects.collect_projects(rows, {}, NOW, self.home, run=lambda args: "", proc=self.proc, git={"rows": [git]})
        self.store.cache_put("overview", NOW, self.snapshot(rows))
        target = targets.Target("diary", "controller", name, name, Path("/srv/Diary"))
        with (mock.patch.dict(targets.SETTINGS, claude_only=["diary"]), mock.patch.dict(targets.BUILT_IN, diary=target),
              mock.patch.object(files, "project", return_value={"name": name, "private": True}),
              mock.patch.object(files.kept, "get", return_value=(NOW, {"state": "open", "files": {"id": "draft"}}, False))):
            page = repos.view(self.store)["rows"][0]
            overview = dashboard.dashboard(self.store, self.cfg, NOW)["projects"][0]["git"]
            vcs = briefs.vcs(self.store, self.cfg, "diary")
            listing = files.view(self.store, self.cfg, "key")
            for result in (page, overview, vcs, listing):
                with self.subTest(keys=list(result)):
                    self.assertNotIn("draft", json.dumps(result))
            self.assertEqual((page["hidden"], page["commit_at"], vcs["commit"]), (4, NOW, NOW))

    def test_quoted_tmux_start_commands_are_agent_panes(self):
        cases = [
            ("%1", '"claude"', True),
            ("%2", '"/srv/u/.local/bin/claude" --resume', True),
            ("%3", 'bash -lc "codex"', True),
            ("%4", "bash -lc 'agy; exec bash'", True),
            ("%5", 'bash -lc "cd /srv/u/app;gemini"', True),
            ("%6", 'sh -c "(claude)"', True),
            ("%7", "claude", True),
            ("%8", "bash", False),
            ("%9", "vite --port 5173", False),
            ("%10", "cd /srv/u/claude/app && npm run dev", False),
            ("%11", 'vim "/srv/u/claude-notes.txt"', False),
            ("%12", "python3 claude_helper.py", False),
            ("%13", 'cat "claude.log"', False),
            ("%14", "", False),
            ("%15", 'bash -lc "cd \'my app\' && \\"/srv/u/.local/bin/claude\\""', True),
            ("%16", 'sh -c \'exec \\"claude\\"\'', True),
            ("%17", "sh -c \"exec \\'codex\\'\"", True),
            ("%18", 'bash -lc "cd /srv/u/app&&claude"', True),
            ("%19", 'sh -c "test -f .ok||codex"', True),
            ("%20", 'sh -c "cat prompt|gemini"', True),
            ("%21", r"grep claude\b file", False),
            ("%22", 'curl "https://example.test/?a=1&claude=2"', False),
        ]
        def fake_run(args):
            fmt = args[-1]
            if "#{pane_pid}" in fmt:
                return "\n".join(f"s {pane} /srv/u/app {100+i}" for i, (pane, _, _) in enumerate(cases))
            if "#{pane_start_command}" in fmt:
                return "\n".join(f"{pane} {cmd}" for pane, cmd, _ in cases)
            if "#{window_activity}" in fmt:
                return "\n".join(f"{pane} {int(NOW)}" for pane, _, _ in cases)
            return None

        rows = projects.tmux([{"name": "app", "path": "/srv/u/app"}], NOW, fake_run)["app"]
        self.assertEqual({r["pane"]: r["agent"] for r in rows}, {pane: want for pane, _, want in cases})

        quoted = {**rows[0], "agent_pids": []}
        project = {"name": "app", "title": "App", "path": "/srv/u/app", "at": NOW, "proc_ok": True,
                   "processes": [], "units": [], "panes": [quoted], "activity": None,
                   "claude": {"count": 0, "latest": None}, "codex": {"count": 0, "latest": None, "threads": []},
                   "gemini": {"count": 0, "latest": None}, "git": {"state": "Not a repository", "at": NOW}}
        self.assertEqual(projects.state(project, NOW, 600), ("Disconnected", NOW))
        self.store.cache_put("overview", NOW, self.snapshot([project]))
        data = dashboard.dashboard(self.store, self.cfg, NOW)
        self.assertEqual(data["projects"][0]["panes"][0]["state"], "Disconnected")
        self.assertIn("agent/app", [i["key"] for i in data["issues"]])

        pane = data["projects"][0]["panes"][0]
        pane["state"] = "Session ended"
        self.assertIn("agent/app", [i["key"] for i in dashboard.blockers(data, self.cfg, NOW)])
        self.assertEqual(pane["activityCode"], "disconnected")
        for short in (True, False):
            for age, expected in ((0, True), (601, False)):
                view = dashboard.dashboard(self.store, self.cfg, NOW+age, short=short)
                self.assertEqual(any(i["key"] == "agent/app" for i in view["issues"]), expected)

    def test_non_agent_tmux_pane_is_not_disconnected(self):
        idle_shell = {"session": "dev", "pane": "%9", "cwd": "/srv/u/app", "pid": 200, "at": NOW, "agent": False, "agent_pids": []}
        busy_shell = {"session": "dev", "pane": "%10", "cwd": "/srv/u/app", "pid": 201, "at": NOW, "agent": False, "agent_pids": [300]}
        project = {"name": "app", "title": "App", "path": "/srv/u/app", "at": NOW, "proc_ok": True,
                   "processes": [], "units": [], "panes": [idle_shell], "activity": None,
                   "claude": {"count": 0, "latest": None}, "codex": {"count": 0, "latest": None, "threads": []},
                   "gemini": {"count": 0, "latest": None}, "git": {"state": "Not a repository", "at": NOW}}

        self.assertEqual(projects.session_state(project, idle_shell, NOW, 600), "Not an agent pane")
        self.assertEqual(projects.session_state(project, busy_shell, NOW, 600), "Running")
        self.assertEqual(projects.session_state(project, idle_shell, NOW + 601, 600), "Unknown")
        self.assertEqual(projects.session_state({**project, "proc_ok": False}, idle_shell, NOW, 600), "Unknown")

        self.store.cache_put("overview", NOW, self.snapshot([project]))
        data = dashboard.dashboard(self.store, self.cfg, NOW)
        self.assertEqual(data["projects"][0]["panes"][0]["state"], "Not an agent pane")
        self.assertEqual([i for i in data["issues"] if i["key"].startswith("agent/")], [])
        self.assertIn('"Not an agent pane":', (ROOT/"hub/static/chinese.js").read_text())

    def test_sampler_reuses_cached_git_and_stops_after_status_failure(self):
        app = self.make("app", commit="hello")
        self.make("Diary", branch="secret-branch", commit="secret words")
        (self.home/"plain").mkdir()
        cfg = {**self.cfg, "home": str(self.home)}
        for target, kw in ((system, {"hardware": {"at": NOW, "monitor": {"latest": None, "set": False, "history": []}, "boots": [], "sensors": []},
                                     "disks": {"at": NOW, "disks": [], "devices": []},
                                     "services": ([], {}, True),
                                     "queues": ([], {"at": NOW, "set": False, "name": "", "incoming": None, "running": None, "failed": None})}),
                           (dashboard.work, {"collect": {}})):
            for attr, val in kw.items():
                self.enterContext(mock.patch.object(target, attr, return_value=val))
        self.enterContext(mock.patch.object(projects, "processes", side_effect=lambda ps, now, proc=None: ({p["name"]: [] for p in ps}, [], True)))
        self.enterContext(mock.patch.object(projects, "tmux", side_effect=lambda ps, now, run=None: {p["name"]: [] for p in ps}))

        with mock.patch.object(repos, "read", side_effect=AssertionError("overview must reuse cached git")), \
                mock.patch("hub.dashboard.time.time", return_value=NOW):
            dashboard.Sampler(self.store, cfg).sample()
        _, snap = self.store.cache("overview")
        by_name = {p["name"]: p["git"] for p in snap["projects"]}
        self.assertEqual(by_name["app"], {"state": "Unknown", "branch": None, "commit": None, "subject": None, "dirty": None, "at": NOW})
        self.assertEqual(by_name["plain"], {"state": "Not a repository", "at": NOW})

        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]):
            repos.Watch(self.store, cfg).look(now=NOW)
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]), \
                mock.patch.dict(targets.BUILT_IN, app=targets.Target("app", "controller", "App controller", "App", app)), \
                mock.patch.object(repos, "read", side_effect=AssertionError("overview must reuse cached git")), \
                mock.patch("hub.dashboard.time.time", return_value=NOW + 30):
            dashboard.Sampler(self.store, cfg).sample()
            vcs = briefs.vcs(self.store, cfg, "app")
        _, snap = self.store.cache("overview")
        by_name = {p["name"]: p["git"] for p in snap["projects"]}
        self.assertEqual(by_name["app"], {"state": "Has commits", "branch": "main", "commit": NOW, "subject": "hello", "dirty": 0, "at": NOW})
        self.assertEqual(by_name["Diary"], {"state": "Has commits", "branch": None, "commit": NOW, "subject": None, "dirty": 0, "at": NOW})
        self.assertEqual(by_name["plain"], {"state": "Not a repository", "at": NOW + 30})
        self.assertEqual(vcs["at"], NOW)

        calls, real_run = [], repos.run
        def failing_status(path, *args, **kwargs):
            calls.append(args)
            return None if args and args[0] == "status" else real_run(path, *args, **kwargs)
        with mock.patch.object(repos, "run", failing_status):
            self.assertEqual(repos.read(app, NOW), {"at": NOW, "error": True})
        self.assertNotIn("rev-list", [args[0] for args in calls])
        self.assertEqual(sum("--git-common-dir" in args for args in calls), 1)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_repos_page_hides_branch_for_claude_only_without_calling_it_detached(self):
        self.make("public", branch="main", commit="hello")
        self.make("Diary", branch="secret-diary-branch", commit="private words")
        detached = self.make("detached", commit="pinned")
        git(detached, "checkout", "-q", "--detach")
        self.make("empty", commit=None, files={})
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]):
            repos.Watch(self.store, self.cfg).look(now=NOW)
        data = repos.view(self.store)

        js = self.root/"js"
        js.mkdir()
        for name in ("repos.js", "ui.js", "lang.js"):
            shutil.copy(ROOT/"hub/static"/name, js/name)
        (js/"package.json").write_text('{"type":"module"}')
        page_words(js)
        (js/"targets.js").write_text("export const targets=[];")
        (js/"try.js").write_text(
            'globalThis.document={documentElement:{lang:"en"}};\n'
            "Date.now=()=>1790000000000;\n"
            'const {reposPage}=await import("./repos.js");\n'
            f"console.log(reposPage({json.dumps(data)}));\n")
        run = subprocess.run([shutil.which("node"), "try.js"], cwd=js, capture_output=True, text=True, check=True, timeout=60)
        cards = run.stdout.split('<details class="panel repo">')[1:]
        by_title = {name: next(c for c in cards if f'<span class="repo-title">{name}</span>' in c)
                    for name in ("Diary", "public", "detached", "empty")}
        self.assertNotIn("Not on a branch", by_title["Diary"])
        self.assertNotIn('class="repo-branch"', by_title["Diary"])
        self.assertNotIn("secret-diary-branch", by_title["Diary"])
        self.assertIn('<span class="repo-branch">main</span>', by_title["public"])
        self.assertIn('<span class="repo-branch">Not on a branch</span>', by_title["detached"])
        self.assertIn('<span class="repo-branch">No commits yet</span>', by_title["empty"])

    def test_unreadable_git_subfolder_does_not_abort_other_repos(self):
        self.make("good", commit="ok")
        bad = self.make("bad", commit="broken")
        real_is_symlink, real_exists = Path.is_symlink, Path.exists

        def deny_refs(p):
            if p.name == "heads" and p.parent.name == "refs" and bad.name in p.parts:
                raise PermissionError(13, "Permission denied", str(p))
            return real_is_symlink(p)

        def deny_alternates(p):
            if p.name == "alternates" and bad.name in p.parts:
                raise PermissionError(13, "Permission denied", str(p))
            return real_exists(p)

        for attr, fake in (("is_symlink", deny_refs), ("exists", deny_alternates)):
            with mock.patch.object(Path, attr, fake):
                repos.Watch(self.store, self.cfg).look(now=NOW)
                rows = {r["name"]: r for r in repos.view(self.store)["rows"]}
                self.assertIs(rows["bad"].get("error"), True)
                self.assertEqual(rows["good"]["last"]["subject"], "ok")
                self.assertEqual(projects.git_info(str(bad), NOW)["state"], "Unknown")
                discovered = system.discover(self.cfg)
                projects.collect_projects(discovered, {}, NOW, self.home, run=lambda args: "", proc=self.proc)
                by_name = {p["name"]: p["git"] for p in discovered}
                self.assertEqual((by_name["good"]["state"], by_name["bad"]["state"]), ("Has commits", "Unknown"))

        if not machine.WINDOWS and os.geteuid() != 0:  # chmod cannot deny a read on Windows.
            refs = bad/".git/refs"
            refs.chmod(0o000)
            try:
                repos.Watch(self.store, self.cfg).look(now=NOW)
                rows = {r["name"]: r for r in repos.view(self.store)["rows"]}
                self.assertIs(rows["bad"].get("error"), True)
                self.assertEqual(rows["good"]["last"]["subject"], "ok")
                self.assertEqual(projects.git_info(str(bad), NOW)["state"], "Unknown")
            finally:
                refs.chmod(0o700)


if __name__ == "__main__":
    unittest.main()
