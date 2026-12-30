"""The Files page: real small repositories in a temporary folder, and everything somebody could try to get out of them."""
import base64
import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from hub import closed, files, machine, repos, server, shut, targets
from hub.store import Problem, Store
import ground

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
WHO = "owner@example.com"


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lists = self.root/"stand-in.json"
        self.enterContext(mock.patch.object(closed, "LISTS", self.lists))
        self.enterContext(mock.patch.object(files, "kept", files.Kept()))
        self.home = self.root/"home"
        self.home.mkdir()
        self.store = Store(self.root/"hub.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        self.cfg = {"project_root": str(self.home), "exclude": [], "projects": {}, "owners": [WHO], "home": str(self.home)}

    def make(self, name="one", **content):
        path = self.home/name
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        self.cfg["projects"][name] = {}
        (path/"keep.txt").write_text("kept")
        return path

    def put(self, path, name, content="x"):
        (path/name).parent.mkdir(parents=True, exist_ok=True)
        (path/name).write_bytes(content if isinstance(content, bytes) else content.encode())

    def seen(self, name="one"):
        """The marks of a project by path, read now."""
        files.kept.rows.clear()
        got = files.view(self.store, self.cfg, files.mark(name, size=12))
        while got["reading"]:
            time.sleep(.02)
            got = files.view(self.store, self.cfg, got["key"])
        self.last = got
        return {f["path"]: f["id"] for f in got["files"]}

    def show(self, path, name="one"):
        return files.content(self.cfg, files.mark(name, size=12), self.seen(name)[path])

    def refused(self, ident, name="one", way=files.content):
        with self.assertRaises(Problem) as caught:
            way(self.cfg, files.mark(name, size=12), ident)
        self.assertEqual(caught.exception.status, 404)


class ListTests(Case):
    def test_private_move(self):
        old = self.make("Diary")
        new = old.rename(self.home/"Archive")
        ground.link(self.home/"alias", new)
        ground.link(old, self.home/"alias")
        self.cfg["projects"]["Archive"] = {}
        with mock.patch.dict(targets.SETTINGS, claude_only=["journal"]), mock.patch.dict(targets.MORE, Diary="journal"):
            self.assertEqual(self.seen("Archive"), {})
            self.assertEqual(self.last["state"], "private")

    def test_private_project_never_returns_a_cached_list(self):
        key = files.mark("one", size=12)
        (self.home/"one").mkdir()
        self.cfg["projects"]["one"] = {}
        files.kept.rows[key] = (100, {"state": "open", "files": {"one": "keep.txt"}})
        with mock.patch.object(targets, "private", return_value=True), mock.patch("time.time", return_value=101):
            self.assertEqual(files.view(self.store, self.cfg, key)["files"], [])
            self.assertEqual(files.listing(self.cfg)["projects"][0]["state"], "private")

    def test_changed_work_tree_discards_the_list(self):
        row = {"path": self.root, "name": "one", "private": False}
        with (mock.patch.object(repos, "present", return_value=True), mock.patch.object(repos, "own", side_effect=[True, False]),
              mock.patch.object(files, "shut", return_value=mock.Mock()), mock.patch.object(repos, "run", return_value=b"one.txt\0")):
            self.assertEqual(files.names(row), {"state": "error"})

    def test_missing_git_reports_a_read_error(self):
        path = self.make()
        with mock.patch.object(repos.subprocess, "Popen", side_effect=FileNotFoundError):
            self.assertEqual(files.names({"path": path, "private": False}), {"state": "error"})

    def test_only_what_git_names_is_listed(self):
        path = self.make()
        self.put(path, ".gitignore", "*.log\n")
        self.put(path, "a.log")
        self.put(path, "sub/new.txt")
        inner = path/"inner"
        inner.mkdir()
        git(inner, "init", "-q")
        self.put(inner, "x.txt")
        self.assertEqual(set(self.seen()), {".gitignore", "keep.txt", "sub/new.txt"})

    def test_secrets_databases_and_transcripts_are_counted_and_not_named(self):
        path = self.make()
        bad = (".env", ".env.local", "a/.ENV", ".ssh/config", "id_ed25519", "server.PEM", "tls.key", "private/a.txt", "Private/b.txt", "secrets/c.txt", "credentials.json",
               ".git-credentials", "data/hub.sqlite3", "x.sqlite3-wal", "x.sqlite3.bak", "y.db", ".claude/s.jsonl", "old/chat.jsonl", "transcripts/a.md", ".codex/auth.json",
               "bare.git/config", ".netrc", ".npmrc", "api_token", "uploads/me.txt", ".htpasswd")
        for name in bad:
            self.put(path, name)
        self.assertEqual(set(self.seen()), {"keep.txt"})
        self.assertEqual(self.last["hidden"], len(bad))
        self.assertNotIn("ed25519", json.dumps(self.last))

    def test_the_entry_of_the_workspace_counts_and_not_only_the_name_of_the_folder(self):
        path = self.make("Folder_X")
        self.put(path, "deploy/key-notes.txt")
        self.lists.write_text(json.dumps({"ws": {"full": {}, "sealed": ["deploy"]}}))
        with mock.patch.dict(targets.MORE, Folder_X="ws"):
            self.assertEqual(set(self.seen("Folder_X")), {"keep.txt"})
        self.lists.write_text(json.dumps({"folder-x": {"full": {}, "sealed": ["deploy"]}}))
        self.assertEqual(set(self.seen("Folder_X")), {"keep.txt"})

    def test_a_list_that_cannot_be_read_shows_nothing(self):
        self.make()
        for text in ('{"one": {"folders": "x", "files": []}}', '{"one": {"full": {}, "hidden": [], "typo": 1}}', "{", "7", "[]", "null", '{"one": []}', '{"one": null}', '{"one": {"folders": [], "files": [], "also": true}}'):
            self.lists.write_text(text)
            self.assertEqual((self.seen(), self.last["state"]), ({}, "broken"), text)
            self.assertEqual(set(repos.read(self.home/"one", 1.0)), {"at", "error"}, text)

    def test_a_project_of_claude_alone_shows_and_stores_nothing(self):
        self.make("Diary")
        ident = self.seen("Diary")["keep.txt"]
        with mock.patch.dict(targets.SETTINGS, claude_only=["diary"]):
            self.refused(ident, "Diary")
            self.assertEqual((self.seen("Diary"), self.last["state"], self.last["git"]), ({}, "private", None))
            repos.Watch(self.store, self.cfg).look()
        row = repos.view(self.store)["rows"][0]
        self.assertEqual((row["files"], row["commits"], row["last"], row["new"]), ([], [], None, 1))
        self.assertNotIn(b"keep.txt", (self.root/"hub.sqlite3").read_bytes())

    def test_only_configured_projects(self):
        self.make()
        other = self.make("Downloads")
        del self.cfg["projects"]["Downloads"]
        self.put(other, "a.txt")
        (self.home/"linked").symlink_to(other)
        self.cfg["projects"]["linked"] = {}
        self.assertEqual([p["title"] for p in files.listing(self.cfg)["projects"]], ["one"])
        for name in ("Downloads", "linked", "../one", ""):
            with self.assertRaises(Problem):
                files.view(self.store, self.cfg, files.mark(name, size=12))

    def test_strange_names(self):
        path = self.make()
        names = ("a b.txt", 'q"uo\'te.txt', "new\nline.txt", "<img src=x onerror=alert(1)>.txt", "-rf", "\\..\\x", "umlaut-\u00fc.txt", "\u202egpj.txt")
        names = [name for name in names if not (machine.WINDOWS and machine.reserved(name))]
        for name in names:
            self.put(path, name, name)
        raw = [] if machine.WINDOWS else [os.fsdecode(b"bad-\xff.txt")]
        for name in raw:
            self.put(path, name, "raw")
        found = self.seen()
        self.assertEqual(set(found), {"keep.txt", *raw, *names})
        for name in names:
            self.assertEqual(self.show(name)["text"].split("\n"), name.split("\n"))
        for name in raw:
            self.assertEqual(self.show(name)["text"], "raw")
        json.dumps(self.last, ensure_ascii=True).encode()

    def test_limits_and_errors(self):
        path = self.make()
        for n in range(5):
            self.put(path, f"{n}.txt")
        asked, hides = [], shut.Shut.hides
        with mock.patch.object(files, "LIMIT", 4), mock.patch.object(shut.Shut, "hides", lambda self, path: asked.append(path) or hides(self, path)):
            self.assertEqual((len(self.seen()), self.last["more"]), (4, 2))
        self.assertEqual(len(asked), 4)  # Nobody is asked about names that are not shown.
        with mock.patch.object(files, "NAMES_MAX", 10):
            self.assertEqual((self.seen(), self.last["state"]), ({}, "error"))
        self.cfg["projects"]["plain"] = {}
        (self.home/"plain").mkdir()
        self.assertEqual((self.seen("plain"), self.last["state"]), ({}, "none"))

    def test_a_slow_list_holds_no_request_and_is_read_once(self):
        self.make()
        begun, go = [], threading.Event()

        def slow(row):
            begun.append(1)
            go.wait(5)
            return {"state": "open", "files": {}, "more": 0, "hidden": 0}
        key = files.mark("one", size=12)
        with mock.patch.object(files, "names", slow), mock.patch.object(files, "PATIENCE", .05):
            start = time.monotonic()
            try:
                for _ in range(12):
                    view = files.view(self.store, self.cfg, key)
                    self.assertEqual((view["state"], view["reading"], view["at"]), ("reading", True, None))
                self.assertLess(time.monotonic()-start, 2)
            finally:
                go.set()
            end = time.monotonic()+2
            while files.view(self.store, self.cfg, key)["reading"]:
                self.assertLess(time.monotonic(), end, "file list never finished")
                time.sleep(.01)
        self.assertEqual(len(begun), 1)

    def test_a_slow_list_is_read_less_often(self):
        row, asked = files.Kept(), []
        look = lambda: asked.append(1) or 1
        # Finish each read before moving the clock and changing the cache.
        self.assertFalse(row.get("k", look, patience=2)[2])
        at = time.time()
        for took, later, reads in ((0, 9, 1), (0, 11, 2), (3, 29, 2), (3, 31, 3)):
            row.rows["k"], row.took["k"] = (at, 1), took
            with mock.patch.object(files.time, "time", return_value=at+later):
                self.assertFalse(row.get("k", look, patience=2)[2])
            self.assertEqual(len(asked), reads, (took, later))

    def test_names_that_are_closed_and_source_files_that_stay(self):
        path = self.make()
        bad = ("prod.env", "x.env.bak", "env.sh", "my_api_key.txt", "APIKEY.json", "keys.json", "google-service-account.json", "service_account.json", "a.p8", "a.asc", "a.gpg",
               "oauth_creds.json", "my-oauth2-creds.json", "storageState.json", "kubeconfig-prod", "terraform.tfstate.backup", "prod.tfvars", ".my.cnf", "rclone.conf", "wg0.conf",
               ".dockercfg", ".docker/config.json", ".config/gh/hosts.yml", ".vault-pass", ".mcp.json", ".bash_history", "app.db.old", "a.har", "a.eml", "a.mbox", "chat.json",
               "conversations.json", "a.log", "users.sql", "export/USERS.SQL", "dump.sql", "db-backup-3.sql", "all.sql.gz", "api-key.txt", "storage_state.json", "oauth.json", "session.json",
               "x-firebase-adminsdk-1.json", ".s3cfg", ".boto", "my.cnf", "passwd", "recovery-codes.txt", ".claude/settings.local.json", "logs.log/a.txt", ".yarnrc", ".yarnrc.yml", ".claude.json", ".claude.json.backup", ".bundle/config", "netrc", "_netrc",
               ".terraformrc", ".terraform.d/credentials.tfrc.json", "a.tfvars.json", ".wrangler/config/default.toml", ".dev.vars", ".huggingface/token", "prod.kubeconfig",
               ".config/gcloud/application_default_credentials.json", ".cargo/credentials.toml", ".gem/credentials", ".composer/auth.json", ".m2/settings.xml", "kaggle.json",
               "\uff0eenv", ".e\u200bnv", " .ssh /config", "\uff53ecrets/a.txt", "netrc\u2060", "sk-"+"a1"*12+".txt")
        good = ("environment.py", "history.py", "chat.js", "schema.sql", "env.d.ts", "alembic/env.py", "vite.env.js", "api_keys.py", "service-account.ts", "changelog.md", "logs/a.py",
                "keys.py", "mock.db.ts", ".config/app.yml", "migrations/001.sql", "catalog.json", "docs/sk-learn/a-long-name-of-a-page-2.md", "session.py", "passwd.go", "yarn.lock", "bundle/a.js", ".cargo/config.toml", "main.tf", "wrangler.toml")
        bad = [name for name in bad if not (machine.WINDOWS and any(map(machine.reserved, name.split("/"))))]  # " .ssh " ends with a space.
        for name in (*bad, *good):
            self.put(path, name)
        self.assertEqual(set(self.seen()), {"keep.txt", *good})
        self.assertEqual(self.last["hidden"], len(bad))

    def test_the_inside_of_a_repository_under_any_name(self):
        path = self.make()
        git(path, "init", "-q", "--bare", "store/copy")
        self.put(path, "store/notes.txt")
        self.put(path, "HEAD")
        self.assertEqual(set(self.seen()), {"keep.txt", "HEAD", "store/notes.txt"})
        self.assertGreater(self.last["hidden"], 2)

    @unittest.skipIf(machine.WINDOWS, "Git itself stops at such a name there")
    def test_a_name_too_long_for_the_disk_shuts_only_itself(self):
        path = self.make()
        blob = subprocess.run(["git", "hash-object", "-w", "keep.txt"], cwd=path, capture_output=True, text=True, check=True).stdout.strip()
        git(path, "update-index", "--add", "--cacheinfo", "100644,"+blob+","+"n"*300+"/a.txt")
        self.assertEqual((set(self.seen()), self.last["state"], self.last["hidden"]), ({"keep.txt"}, "open", 1))
        self.assertNotIn("error", repos.read(path, 1.0))

    def test_the_page_git_hides_the_same_names(self):
        path = self.make()
        for name in ("deploy/a.txt", "private/b.txt", "x.log", "c.txt"):
            self.put(path, name)
        self.lists.write_text(json.dumps({"one": {"full": {}, "sealed": ["deploy"]}}))
        row = repos.read(path, 1.0)
        self.assertEqual((row["files"], row["hidden"], row["new"]), (["c.txt", "keep.txt"], 3, 5))

    def test_another_folder_as_the_work_tree(self):
        path, other = self.make(), self.home/"other"
        self.put(other, "one/theirs.txt")
        for tree in (other, self.home, self.home/"one/sub"):
            git(path, "config", "core.worktree", str(tree))
            self.assertEqual(set(self.seen()), {"keep.txt"}, tree)
            self.assertEqual(repos.read(path, 1.0)["files"], ["keep.txt"], tree)

    def test_the_git_folder_of_another_project(self):
        theirs = self.make("theirs")
        git(theirs, "add", ".")
        git(theirs, "commit", "-q", "-m", "words of theirs")
        both = lambda name: (self.seen(name) and self.last["state"] or self.last["state"], "error" in repos.read(self.home/name, 1.0))
        plain = self.home/"plain"
        self.put(plain, "a.txt")
        self.cfg["projects"].update(plain={}, tree={}, linked={})
        for text in ("../theirs/.git", str(theirs/".git")):
            (plain/".git").write_text(f"gitdir: {text}\n")
            self.assertEqual(both("plain"), ("foreign", True))
        # A folder of its own that borrows the inside of the other one.
        linked = self.home/"linked"
        linked.mkdir()
        git(linked, "init", "-q")
        (linked/".git/index").symlink_to(theirs/".git/index")
        self.assertEqual(both("linked"), ("foreign", True))
        (linked/".git/index").unlink()
        self.assertEqual(both("linked"), ("open", False))
        (linked/".git/commondir").write_text("../../theirs/.git\n")
        self.assertEqual(both("linked"), ("foreign", True))
        (linked/".git/commondir").unlink()
        # Commits that lie in another repository.
        (linked/".git/objects/info").mkdir(exist_ok=True)
        (linked/".git/objects/info/alternates").write_text(str(theirs/".git/objects")+"\n")
        self.assertEqual(both("linked"), ("foreign", True))
        (linked/".git/objects/info/alternates").unlink()
        self.assertEqual(both("linked"), ("open", False))
        # A real worktree: only when both folders are one project, and never one of Claude alone.
        git(theirs, "worktree", "add", "-q", "../tree")
        self.assertEqual(both("tree"), ("foreign", True))
        with mock.patch.dict(targets.MORE, theirs="ws", tree="ws"):
            self.assertEqual(both("tree"), ("open", False))
            with mock.patch.dict(targets.SETTINGS, claude_only=["theirs"]):
                self.assertEqual(both("tree"), ("foreign", True))
            # A pipe never answers, so it is not waited for.
            back = theirs/".git/worktrees/tree/gitdir"
            words = back.read_text()
            back.unlink()
            if hasattr(os, "mkfifo"):
                os.mkfifo(back)
                begun = time.monotonic()
                self.assertEqual(both("tree"), ("foreign", True))
                self.assertLess(time.monotonic()-begun, 5)
                back.unlink()
            back.write_text(words)
            (plain/".git").write_text((self.home/"tree/.git").read_text())
            with mock.patch.dict(targets.MORE, plain="ws"):
                self.assertEqual(both("plain"), ("foreign", True))

    def test_non_ascii_worktrees_stay_isolated(self):
        work, diary = "\u5de5\u4f5c", "\u65e5\u8bb0"
        self.assertEqual((targets.whose(work), targets.whose(diary)), (set(), set()))
        theirs = self.make(work)
        git(theirs, "add", ".")
        git(theirs, "commit", "-q", "-m", "words of theirs")
        git(theirs, "worktree", "add", "-q", "../"+diary)
        self.cfg["projects"][diary] = {}
        both = lambda name: (self.seen(name) and self.last["state"] or self.last["state"], "error" in repos.read(self.home/name, 1.0))
        self.assertEqual(both(diary), ("foreign", True))
        with self.store.db(True) as db:
            for ident, title, folder in (("work-a", "Work", work), ("diary-b", "Diary", diary)):
                db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed) VALUES(?,?,?,1,'','','',0,'open',1,'me',1)",
                           (ident, title, folder))
        self.assertEqual((targets.whose(work), targets.whose(diary)), ({"work-a"}, {"diary-b"}))
        self.assertEqual(both(diary), ("foreign", True))
        with mock.patch.dict(targets.MORE, {work: "ws", diary: "ws"}):
            self.assertEqual(both(diary), ("open", False))
        # Mixed non-ASCII/ASCII folder names must not collide on leftover ASCII fragments.
        work2, diary2 = "\u5de5\u4f5c-2026", "\u65e5\u8bb0-2026"
        self.assertEqual((targets.whose(work2), targets.whose(diary2)), (set(), set()))
        theirs2 = self.make(work2)
        git(theirs2, "add", ".")
        git(theirs2, "commit", "-q", "-m", "words of theirs")
        git(theirs2, "worktree", "add", "-q", "../"+diary2)
        self.cfg["projects"][diary2] = {}
        self.assertEqual(both(diary2), ("foreign", True))
        with self.store.db(True) as db:
            for ident, title, folder in (("work-2026", "Work 2026", work2), ("diary-2026", "Diary 2026", diary2)):
                db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed) VALUES(?,?,?,1,'','','',0,'open',1,'me',1)",
                           (ident, title, folder))
        self.assertEqual((targets.whose(work2), targets.whose(diary2)), ({"work-2026"}, {"diary-2026"}))
        self.assertEqual(both(diary2), ("foreign", True))
        with mock.patch.dict(targets.SETTINGS, claude_only=["app"]):
            self.assertFalse(targets.private("\u65e5\u8bb0-app"))
            self.assertTrue(targets.private("app"))

    def test_git_starts_nothing_of_the_repository(self):
        path, sign = self.make(), self.root/"started"
        git(path, "add", ".")
        git(path, "commit", "-q", "-m", "x")
        for key in ("core.fsmonitor", "filter.x.clean", "filter.a=b.clean", "filter.x.process", "core.pager", "diff.external", "core.sshCommand", "alias.ls-files"):
            git(path, "config", key, f"touch {sign}; cat")
        git(path, "config", "filter.x.required", "true")
        hook = path/".git/hooks/post-index-change"
        hook.write_text(f"#!/bin/sh\ntouch {sign}\n")
        hook.chmod(0o755)
        (path/".gitattributes").write_text("*.txt filter=x\n*.bin filter=a=b\n")
        self.put(path, "keep.txt", "KEPT")  # As long as before, so Git has to look inside.
        before = (path/".git/index").read_bytes()
        self.assertIn("keep.txt", self.seen())
        self.assertEqual(repos.read(path, time.time())["changed"], 1)
        self.assertFalse(sign.exists())
        self.assertEqual((path/".git/index").read_bytes(), before)


class OpenTests(Case):
    def test_failed_file_checks_close_the_file(self):
        path = self.home/"image.png"
        path.write_bytes(PNG)
        with mock.patch.object(os, "fstat", side_effect=OSError("disk error")) as check:
            with self.assertRaisesRegex(OSError, "disk error"):
                files.opened(self.home, Path(path.name))
        with self.assertRaises(OSError):
            os.fstat(check.call_args.args[0])

    def test_failed_picture_read_closes_the_file(self):
        picture = mock.Mock()
        picture.read.side_effect = OSError("disk error")
        with mock.patch.object(files, "chosen", return_value=(picture, "image.png")):
            with self.assertRaisesRegex(OSError, "disk error"):
                files.picture(self.cfg, "project", "image")
        picture.close.assert_called_once_with()

    def test_opened_never_leaves_its_folder(self):
        path = self.make()
        (self.home/"outside.txt").write_text("outside")
        self.put(path, "sub/a.txt")
        for name in ("../outside.txt", "sub/../../outside.txt", "sub/../keep.txt", "..", ".", "", str(self.home/"outside.txt"), "/etc/passwd", "sub", "keep.txt/x", "nul\0"):
            with self.assertRaises((OSError, ValueError), msg=name):
                files.opened(path, Path(name))
        # Not even when a list holds such a path.
        key = files.mark("one", size=12)
        for name in ("../outside.txt", "/etc/passwd", ".git/config", ".env"):
            files.kept.rows[key] = (time.time(), {"state": "open", "files": {"0"*24: name}})
            self.refused("0"*24)

    def test_old_tab_after_move(self):
        folder = self.make()
        old = self.seen()["keep.txt"]
        folder.rename(self.home/"moved")
        self.make()
        self.refused(old)
        stale = files.view(self.store, self.cfg, files.mark("one", size=12))
        self.assertEqual((stale["state"], stale["files"]), ("error", []))
        new = self.seen()["keep.txt"]
        self.assertNotEqual(old, new)
        self.refused(old)

    def test_git_ignore_changes_apply_before_the_list_expires(self):
        path = self.make()
        self.put(path, "a[1].txt")
        self.put(path, "a1.txt")
        found = self.seen()
        key = files.mark("one", size=12)
        self.assertEqual(files.content(self.cfg, key, found["a[1].txt"])["text"], "x")
        self.put(path, ".gitignore", "a[[]1].txt\n")
        self.refused(found["a[1].txt"])
        self.assertEqual(files.content(self.cfg, key, found["a1.txt"])["text"], "x")

    def test_an_old_list_opens_nothing_by_itself(self):
        path = self.make()
        self.put(path, "a.txt")
        found, key = self.seen(), files.mark("one", size=12)
        self.put(path, ".gitignore", "a.txt\n")
        files.kept.rows[key] = (time.time()-61, files.kept.rows[key][1])
        self.refused(found["a.txt"])
        files.kept.rows[key] = (time.time()-61, files.kept.rows[key][1])
        self.assertEqual(files.content(self.cfg, key, found["keep.txt"])["text"], "kept")

    def test_marks_differ_in_every_process(self):
        ask = [*ground.PYTHON, "-B", "-c", "from hub import files; print(files.mark('one', 'keep.txt'))"]
        made = {subprocess.run(ask, cwd=Path(files.__file__).parents[1], capture_output=True, text=True, check=True).stdout for _ in range(2)}
        self.assertEqual(len(made), 2)

    def test_cover_checks_html_entities_without_rewriting_normal_text(self):
        ordinary = "A &amp; B\n"
        sample = "access&#95;token=sample123456789\n"
        self.assertEqual(shut.cover(ordinary+sample+"End"), (ordinary+shut.MARK+"\nEnd", 1))
        self.assertEqual(shut.cover(ordinary), (ordinary, 0))

    def test_what_looks_like_a_key_is_covered(self):
        path, tail = self.make(), "Ab1"*8
        secrets = ["sk-"+tail, "sk-"+"ant-"+tail, "ghp_"+tail, "gho_"+tail, "github_pat_"+tail, "AIza"+tail, "AKIA"+"ABCDEFGH12345678", "xoxb-"+tail,
                   "eyJ"+tail+"."+tail+"."+tail, "Bearer "+tail, "bearer  "+"abc123def4", "https://me:pass%20word@host/x", "postgres://me:hunter@db", "postgres://me:hunter/2@x@db",
                   "gsk_"+tail, "sk_live_"+tail, "xai-"+tail, "GOCSPX-"+tail, "SG."+tail, "pypi-"+tail, "tskey-auth-"+tail, "glrt-"+tail, "Basic "+tail+"=", "KEY:\\nsk-"+tail,
                   "key%3Dsk-"+tail, "https://hooks.slack.com/services/T1234/B1234/"+tail]
        for ending in ("txt", "md"):
            self.put(path, "a."+ending, "".join(f"x = '{secret}' end\n" for secret in secrets))
            got = self.show("a."+ending)
            shown = got.get("text") or got["html"]
            self.assertEqual((got["covered"], shown.count(shut.MARK), shown.count("end")), (len(secrets),)*3)
            for word in (tail, "ABCDEFGH", "abc123def4", "pass%20word", "hunter"):
                self.assertNotIn(word, shown)
        plain = "task-force-of-many-people-in-a-row, risk-"+"a"*30+", Bearer of news, https://host:8080/a@b, sk-short, eyJ, hf_transformer_model_name_long, npm_config_registry_of_mine, sk_learn_pipeline_of_mine, Basic understanding, SG.a"
        self.put(path, "b.txt", plain)
        self.assertEqual((self.show("b.txt")["text"], self.show("b.txt")["covered"]), (plain, 0))
        self.put(path, "cut.txt", "abc sk-"+tail)
        with mock.patch.object(files, "TEXT_MAX", 12):
            self.assertEqual((self.show("cut.txt")["text"], self.last["state"]), ("abc "+shut.MARK, "open"))
        begun = time.monotonic()
        for line in ("a"*300000, "://"*100000, "bearer "*50000, "eyJ"*100000, "://a:"*60000):
            shut.cover(line, True)
        self.assertLess(time.monotonic()-begun, 5)

    def test_what_stands_after_the_key_of_a_login_is_covered(self):
        for text in ('npmAuthToken: "abcdef"', "npmAuthIdent: dXNlcjpwYXNz", "//registry.example.com/:_authToken=abcdef", '{"accessToken": "abcdef", "x": 1}', "refreshToken: 'abcdef'",
                     '\\"refresh_token\\":\\"abcdef\\"', "access_token = abcdef123456"):
            shown, found = shut.cover(text)
            self.assertEqual((found, "abcdef" in shown or "dXNl" in shown), (1, False), text)
        for text in ('npmAuthToken: "${NPM_TOKEN}"', "_authToken=${NPM_TOKEN}", "accessToken: string;", "const accessToken = await read();", "refreshToken: this.refreshToken,", 'accessToken: ""'):
            self.assertEqual(shut.cover(text), (text, 0))
        begun = time.monotonic()
        for line in ("accessToken="*20000, "access_token: "*20000, "npmAuthToken"+" "*200000):
            shut.cover(line, True)
        self.assertLess(time.monotonic()-begun, 5)

    def test_links_and_odd_files(self):
        path, outside = self.make(), self.home/"outside"
        self.put(outside, "a.txt", "outside")
        (path/"link.txt").symlink_to(outside/"a.txt")
        (path/"folder").symlink_to(outside)
        os.link(outside/"a.txt", path/"hard.txt")
        found = self.seen()
        for name in ("link.txt", "folder", "hard.txt"):
            self.refused(found[name])
        if not machine.WINDOWS:
            fds = len(os.listdir("/proc/self/fd"))
            for _ in range(5):
                self.refused(found["hard.txt"])
            self.assertEqual(len(os.listdir("/proc/self/fd")), fds)

    def test_what_changes_after_the_list_was_made(self):
        path, outside = self.make(), self.home/"outside"
        self.put(outside, "a.txt", "outside")
        for name in ("a.txt", "b.txt", "sub/a.txt", "gone.txt", "notes/a.txt"):
            self.put(path, name)
        found = self.seen()
        (path/"a.txt").unlink()
        (path/"a.txt").symlink_to(outside/"a.txt")
        (path/"b.txt").unlink()
        if hasattr(os, "mkfifo"):
            os.mkfifo(path/"b.txt")
        (path/"sub").rename(path/"was")
        (path/"sub").symlink_to(outside)
        (path/"gone.txt").unlink()
        for name in ("a.txt", "b.txt", "sub/a.txt", "gone.txt"):
            self.refused(found[name])
        # A rule that came since counts at once.
        self.lists.write_text(json.dumps({"one": {"full": {}, "sealed": ["notes"]}}))
        self.refused(found["notes/a.txt"])
        self.lists.unlink()
        self.assertEqual(files.content(self.cfg, files.mark("one", size=12), found["notes/a.txt"])["text"], "x")

    def test_a_swap_while_opening_is_never_followed(self):
        path, outside = self.make(), self.home/"outside"
        self.put(outside, "a.txt", "outside")
        self.put(path, "sub/a.txt", "inside")
        real, open_ = path/"real", os.open

        def swapped(name, flags, *args, **more):
            if name == "sub" or machine.WINDOWS:  # There the whole way is opened in one step.
                (path/"sub").rename(real)
                (path/"sub").symlink_to(outside)
            return open_(name, flags, *args, **more)
        with mock.patch.object(os, "open", swapped), self.assertRaises(OSError):
            files.opened(path, Path("sub/a.txt"))

    def test_marks_of_nothing_and_of_another_project(self):
        self.make()
        self.put(self.make("two"), "b.txt")
        self.seen()
        other = self.seen("two")["b.txt"]
        self.refused(other)
        self.refused("0"*24)
        with self.assertRaises(Problem):
            files.content(self.cfg, "0"*12, other)

    def test_kinds(self):
        path = self.make()
        self.put(path, "photo.txt", PNG)
        self.put(path, "fake.png", "<script>no()</script>")
        self.put(path, "x.svg", "<svg onload='no()'></svg>")
        self.put(path, "zero", b"a\0b")
        self.put(path, "latin.txt", b"\xe9t\xe9")
        self.put(path, "empty")
        (path/"empty").write_text("")
        self.put(path, "base", b"SQLite format 3\0")
        self.put(path, "notes.txt", "x\n-----BEGIN OPENSSH PRIVATE "+"KEY-----\nabc")
        self.put(path, "big.md", "["*200000)
        self.put(path, "long.md", "["*3000)
        kinds = {name: self.show(name)["kind"] for name in self.seen()}
        self.assertEqual(kinds, {"keep.txt": "text", "photo.txt": "picture", "fake.png": "text", "x.svg": "text", "zero": "other", "latin.txt": "other", "empty": "text",
                                 "base": "other", "notes.txt": "secret", "big.md": "text", "long.md": "text"})
        self.assertNotIn("abc", json.dumps(self.show("notes.txt")))
        with mock.patch.object(files, "PICTURE_MAX", 8):
            found = self.seen()
            self.assertEqual(self.show("photo.txt")["kind"], "large")
            self.refused(found["photo.txt"], way=files.picture)
        self.refused(self.seen()["x.svg"], way=files.picture)

    def test_a_long_text_may_be_cut_through_a_sign(self):
        path = self.make()
        self.put(path, "long.txt", "abc\u4e2d\u6587")
        for size, text in ((3, "abc"), (4, "abc"), (5, "abc"), (6, "abc\u4e2d"), (8, "abc\u4e2d")):
            with mock.patch.object(files, "TEXT_MAX", size):
                got = self.show("long.txt")
            self.assertEqual((got["kind"], got["text"], got["cut"]), ("text", text, True), size)
        self.assertFalse(self.show("long.txt")["cut"])
        self.put(path, "torn.txt", "abc\u4e2d".encode()[:-1])  # Not cut by us, so it is no text.
        self.assertEqual(self.show("torn.txt")["kind"], "other")

    def test_markdown_stays_harmless(self):
        path = self.make()
        self.put(path, "a.md", "# Hi\n<img src=x onerror=no()> [x](javascript:no()) ![y](https://evil.example/p.png) <script>no()</script>")
        html = self.show("a.md")["html"]
        self.assertIn("<h1>Hi</h1>", html)
        for bad in ("<img", "<script", 'href="javascript', "src="):
            self.assertNotIn(bad, html.replace("&lt;img src=", ""))


class RouteTests(Case):
    def test_the_routes(self):
        path = self.make()
        self.put(path, "a.png", PNG)
        found, key = self.seen(), files.mark("one", size=12)
        web = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        web.store, web.cfg = self.store, self.cfg
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)

        def ask(address, method="GET", **head):
            link = http.client.HTTPConnection(*web.server_address, timeout=20)
            self.addCleanup(link.close)
            link.request(method, address, headers={"Host": "localhost", "Tailscale-User-Login": WHO, **head})
            answer = link.getresponse()
            return answer.status, answer.headers, answer.read()
        code, head, data = ask(f"/files/{key}/{found['a.png']}")
        self.assertEqual((code, data, head["Content-Type"], head["X-Content-Type-Options"], head["Content-Security-Policy"], head["Cache-Control"]),
                         (200, PNG, "image/png", "nosniff", server.SEALED, "no-store"))
        self.assertEqual(json.loads(ask(f"/api/files/{key}/{found['keep.txt']}")[2])["text"], "kept")
        self.assertEqual([p["key"] for p in json.loads(ask("/api/files")[2])["projects"]], [key])
        for address in ("/api/files/one", "/api/files/one/keep.txt", f"/api/files/{key}/keep.txt", f"/api/files/{key}/../../etc/passwd", f"/files/{key}/..%2f..%2fetc%2fpasswd",
                        f"/api/files/{key}/{'0'*24}", f"/files/{key}/{found['keep.txt']}", f"/api/files/{key}/{found['keep.txt']}/", f"/api/files/{key}/{found['keep.txt']}%0a"):
            self.assertEqual(ask(address)[0], 404, address)
        for address in ("/api/files", f"/api/files/{key}", f"/api/files/{key}/{found['keep.txt']}", f"/files/{key}/{found['a.png']}", "/api/mcp", "/api/files/x"):
            self.assertEqual(ask(address)[1]["Cross-Origin-Resource-Policy"], "same-origin", address)
        for more in ({"Tailscale-User-Login": "stranger@example.com"}, {"Host": "evil.example"}):
            for address in ("/api/files", f"/api/files/{key}", f"/api/files/{key}/{found['keep.txt']}", f"/files/{key}/{found['a.png']}", "/api/mcp"):
                self.assertEqual(ask(address, **more)[0], 403, address)


if __name__ == "__main__":
    unittest.main()
