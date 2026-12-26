"""Codex stand-in: config gate, copy exclusions, shift fencing, sandbox checks, MCP flags, and streaming deltas."""
import contextlib
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest import mock

from controller import desk as desk_mod, handover, hook, seat, stand_in, windows
from hub import machine, closed, config, contexts, shifts, targets
from hub.store import Problem, Store


DEFAULT_SYSTEM = stand_in.SYSTEM_SETTINGS


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


@unittest.skipUnless(machine.STANDS_IN, "Codex cannot stand in without the Linux sandbox")
class Case(unittest.TestCase):
    def test_git_writer_cannot_start(self):
        child = mock.Mock()
        with mock.patch.object(subprocess, "Popen", return_value=child), \
                mock.patch.object(stand_in.threading.Thread, "start", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                stand_in.clean_commit(self.root, [("100644 blob abc", "file")], [])
        child.stdin.close.assert_called_once()
        child.stdout.close.assert_called_once()
        child.wait.assert_called_once()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root/"home"
        self.home.mkdir()
        self.hub_root = self.root/"hub"
        (self.hub_root/"config").mkdir(parents=True)
        self.lists = self.hub_root/"config/stand-in.json"
        self.acting = self.root/"acting"
        self.codex_home = self.root/"codex"
        self.db_path = self.root/"hub.sqlite3"
        self.store = Store(self.db_path)
        self.enterContext(targets.TARGETS.attached(self.store, self.home))
        self.enterContext(mock.patch.object(closed, "LISTS", self.lists))
        self.enterContext(mock.patch.object(stand_in, "ACTING", self.acting))
        self.enterContext(mock.patch.object(seat, "ROOT", self.hub_root))
        self.enterContext(mock.patch.object(stand_in, "load_config", lambda: config.load_config(self.hub_root)))
        self.enterContext(mock.patch.object(handover, "load_config", lambda: config.load_config(self.hub_root)))
        self.enterContext(mock.patch.object(hook, "spool", lambda path, target: self.root/"spool"/target))
        self.enterContext(mock.patch.object(stand_in, "reserved", lambda top=Path("/etc"): []))
        self.enterContext(mock.patch.object(stand_in, "SYSTEM_SETTINGS", ()))
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home)}))
        self.write_hub(["owner@example.com"])

    def write_hub(self, owners):
        (self.hub_root/"config/hub.json").write_text(json.dumps({"owners": owners, "sign_in": "device"}))

    def add_project(self, ident="alpha", title="Alpha"):
        folder = self.home/ident
        folder.mkdir(exist_ok=True)
        git(folder, "init", "-q", "-b", "main")
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,opened,changed) "
                       "VALUES(?,?,?,1,'test','opus','high',0,'open',1,'owner',1,1)", (ident, title, ident))
        return folder

    def put(self, folder, name, content="ok\n"):
        path = folder/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def copied(self, place):
        return {p.relative_to(place["files"]).as_posix() for p in place["files"].rglob("*")
                if (p.is_file() or p.is_symlink()) and ".git" not in p.parts}


class GateAndShiftTests(Case):
    def test_offered_rejects_unlisted_malformed_private_and_agent(self):
        self.add_project("alpha")
        self.assertFalse(shifts.offered("alpha"))
        self.assertFalse(shifts.offered("missing"))
        with self.assertRaises(Problem) as caught:
            shifts.ask(self.store, "owner@example.com", "alpha", "codex", 0)
        self.assertEqual(caught.exception.status, 400)

        self.lists.write_text('{"other": {"folders": [], "files": []}}')
        self.assertFalse(shifts.offered("alpha"))
        for bad in ("{", '{"alpha": {"folders": [], "files": [], "extra": 1}}', '{"alpha": {"folders": ["../out"], "files": []}}',
                    '{"alpha": {"folders": [], "files": ["a/b"]}}', '{"alpha": {"folders": [], "files": [], "also": {"take": ["*.txt"], "not": []}}}',
                    '{"alpha": {"folders": [], "files": [], "names": "yes"}}'):
            self.lists.write_text(bad)
            self.assertIsNone(closed.closed("alpha"), bad)
            self.assertFalse(shifts.offered("alpha"), bad)

        self.lists.write_text('{"alpha": {"folders": [], "files": []}, "worker": {"folders": [], "files": []}}')
        self.assertTrue(shifts.offered("alpha"))
        with mock.patch.object(shifts, "KEPT", frozenset(("alpha",))):
            self.assertFalse(shifts.offered("alpha"))

        with self.store.db(True) as db:
            db.execute("INSERT INTO bridges(id,parent,title,about,ai,state,opened,changed,actor) "
                       "VALUES('worker','alpha','Worker','','codex','open',1,1,'owner')")
        self.assertTrue(targets.agent("worker"))
        self.assertFalse(shifts.offered("worker"))

        self.store.cache_put(shifts.ABLE+"alpha", 1.0, True)
        state = shifts.ask(self.store, "owner@example.com", "alpha", "codex", 0)
        self.assertEqual((state["number"], state["holder"], state["state"]), (1, "codex", "asked"))
        with self.assertRaises(Problem) as stale:
            shifts.ask(self.store, "owner@example.com", "alpha", "codex", 0)
        self.assertEqual(stale.exception.status, 409)

    def test_seated_fencing_blocks_writes_after_shift_change(self):
        self.add_project("alpha")
        claude_seat = shifts.Seated(self.db_path, "alpha")
        self.assertEqual(claude_seat.number, 0)
        claude_seat.cache_put("test/ok", 1.0, "a")

        with self.store.db(True) as db:
            number = shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=100.0)
        self.assertEqual(number, 1)
        with self.assertRaises(shifts.Relieved):
            claude_seat.duty()
        with self.assertRaises(shifts.Relieved):
            claude_seat.cache_put("test/late", 2.0, "b")
        with self.assertRaises(shifts.Relieved):
            with claude_seat.db(True):
                pass
        with self.assertRaises(shifts.Relieved):
            claude_seat.note(state="on")
        self.assertEqual(self.store.cache("test/late"), (None, None))

        with contextlib.redirect_stderr(io.StringIO()):
            hook.write(self.db_path, "alpha", {"hook_event_name": "Said", "text": "late", "final": True, "ref": "r1", "shift": 0}, now=101.0)
        self.assertEqual(seat.Log(self.store, "alpha").rows("1=1", (), "ASC", 10), [])

        codex_seat = shifts.Seated(self.db_path, "alpha")
        self.assertEqual(codex_seat.number, 1)
        codex_seat.note(state="on", began=102.0)
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "claude", "owner", "owner@example.com", now=200.0)
        with self.assertRaises(shifts.Relieved):
            codex_seat.note(state="ending")

    def test_handover_redacts_new_project_and_tracks_careful_changes(self):
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "careful": ["deploy"]}}))
        self.put(folder, "AGENTS.md", "rules\n")
        self.put(folder, "deploy/run.sh", "echo ok\n")
        self.put(folder, "src/app.py", "x = 1\n")
        place = stand_in.prepare("alpha", 1)

        log = seat.Log(self.store, "alpha")
        log.add("owner", "Please fix src/app.py")
        log.add("owner", "[NEW PROJECT]\nName: SecretApp\nId: secret-app\nPurpose: TOP-SECRET-DESCRIPTION")
        after = max(r["at"] for r in log.rows("1=1", (), "ASC", 10))+1
        with mock.patch.object(handover, "brief", lambda store, target: "(no brief)"):
            text = handover.opening(self.store, "alpha", {"id": 1, "at": after}, place)
        self.assertIn("Please fix src/app.py", text)
        self.assertIn("SecretApp", text)
        self.assertIn("secret-app", text)
        self.assertNotIn("TOP-SECRET-DESCRIPTION", text)
        self.assertIn(place["branch"], text)

        (place["files"]/"deploy/run.sh").write_text("echo changed\n")
        (place["files"]/"src/app.py").write_text("x = 2\n")
        git(place["files"], "add", "deploy/run.sh", "src/app.py")
        git(place["files"], "commit", "-q", "-m", "draft fix")

        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=100.0)
            shifts.begin(db, "alpha", "claude", "failed", "hub", now=110.0)
            row = shifts.current(db, "alpha")
        self.assertIn("it did not start", handover.returning(self.store, "alpha", row))

        with self.store.db(True) as db:
            db.execute("UPDATE shifts SET began=105.0 WHERE id=1")
            db.execute("UPDATE shifts SET brief='Prepared draft fix.' WHERE id=2")
            row = shifts.current(db, "alpha")
        back = handover.returning(self.store, "alpha", row)
        self.assertIn("Prepared draft fix.", back)
        self.assertIn("draft fix", back)
        self.assertIn("It changed these of them: deploy/run.sh", back)


class PrepareTests(Case):
    def test_link_after_lookup(self):
        folder = self.add_project()
        self.lists.write_text('{"alpha": {"folders": [], "files": []}}')
        self.assertTrue(shifts.offered("alpha"))
        folder.rename(self.home/"moved")
        folder.symlink_to("moved")
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)

    def test_move_during_copy(self):
        folder = self.add_project()
        self.put(folder, "note.txt")
        self.lists.write_text('{"alpha": {"folders": [], "files": []}}')
        listing = stand_in.lying

        def move(source, repo):
            result = listing(source, repo)
            source.rename(self.home/"moved")
            self.put(source, "note.txt", "another project")
            return result

        with mock.patch.object(stand_in, "lying", move), self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)
        self.assertFalse((stand_in.workplace("alpha", 1)["home"]/"ready").exists())

    def test_ready_disk_full(self):
        self.add_project()
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))
        ready = stand_in.workplace("alpha", 1)["home"]/"ready"
        write = Path.write_text

        def full(path, text, **options):
            if path == ready:
                write(path, "")
                raise OSError(28, "full")
            return write(path, text, **options)

        with mock.patch.object(Path, "write_text", full), mock.patch("os.replace", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            stand_in.prepare("alpha", 1)
        self.assertTrue(stand_in.intact(stand_in.prepare("alpha", 1)))

    def test_restart_rechecks_permission_before_reusing_a_copy(self):
        self.add_project()
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": []}}))
        place = stand_in.prepare("alpha", 1)
        self.lists.write_text("{}")
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)
        self.assertTrue(place["files"].is_dir())

    def test_prepare_refuses_unlisted_project(self):
        self.add_project("alpha")
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)
        self.assertFalse(self.acting.exists())

    def test_prepare_excludes_closed_paths_also_not_symlinks_and_git_history(self):
        folder = self.add_project("alpha")
        self.put(folder, "old-secret.txt", "OLD-HISTORY-SECRET\n")
        git(folder, "add", "old-secret.txt")
        git(folder, "commit", "-q", "-m", "add secret")
        git(folder, "rm", "-q", "old-secret.txt")
        git(folder, "commit", "-q", "-m", "remove secret")

        self.lists.write_text(json.dumps({
            "alpha": {
                "folders": ["closed_dir", "notes"],
                "files": ["local.cfg"],
                "also": {"take": ["notes/*.md", "ignored/*.txt"], "not": ["notes/secret.md", "docs/private/**"]},
            }
        }))
        outside = self.home/"outside.txt"
        outside.write_text("OUTSIDE-SECRET\n")
        for name, body in (
            (".gitignore", "ignored/\n*.tmp\n"), ("keep.txt", "hello\n"), (".env", "API_KEY=secret\n"),
            ("secrets/key.txt", "secret\n"), ("sub/server.pem", "pem\n"), ("closed_dir/a.txt", "closed\n"),
            ("sub/local.cfg", "cfg\n"), ("docs/private/x.txt", "not\n"), ("notes/ok.md", "reopened\n"),
            ("notes/secret.md", "blocked\n"), ("ignored/reopened.txt", "from ignored\n"),
            ("ignored/skip.tmp", "temp\n"), ("ignored/token.txt", "tok\n"),
        ):
            self.put(folder, name, body)
        (folder/"notes/link.md").symlink_to(outside)
        (folder/"notes/inner_link.md").symlink_to(folder/"keep.txt")
        (folder/"ignored/link.txt").symlink_to(outside)

        self.assertEqual(closed.closed("alpha").more(folder), {"notes/ok.md", "ignored/reopened.txt"})
        place = stand_in.prepare("alpha", 1)
        self.assertEqual(self.copied(place), {".gitignore", "keep.txt", "notes/ok.md", "ignored/reopened.txt"})
        self.assertEqual(place["added"], 2)

        count = subprocess.run(["git", "-C", str(place["repo"]), "rev-list", "--count", place["branch"]], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(count, "1")
        objects = subprocess.run(["git", "-C", str(place["repo"]), "rev-list", "--all", "--objects"], capture_output=True, text=True, check=True).stdout
        self.assertNotIn("old-secret.txt", objects)

    def test_prepare_excludes_secret_words_and_catches_race(self):
        folder = self.add_project("alpha")
        self.write_hub(["Alice@example.com"])
        links = self.hub_root/config.PRIVATE_LINKS
        links.write_text(json.dumps({"alpha": {"doc": "https://docs.example/view#SecretTokenKey123456"}}))
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))

        words = closed.secret_words(config.load_config(self.hub_root), links)
        self.assertIn(b"alice@example.com", words)
        self.assertIn(b"https://docs.example/view#secrettokenkey123456", words)
        self.assertIn(b"secrettokenkey123456", words)

        self.put(folder, "clean.txt", "nothing private here\n")
        self.put(folder, "has_owner.txt", "Contact alice@example.com\n")
        self.put(folder, "has_key.txt", "key=SecretTokenKey123456\n")
        (folder/"link_owner").symlink_to("../alice@example.com/x")

        place = stand_in.prepare("alpha", 1)
        self.assertEqual(self.copied(place), {"clean.txt"})

        links.write_text("{broken")
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 2)

        links.unlink()
        with mock.patch.object(stand_in, "holds", return_value=False), self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 3)

    def test_short_and_non_ascii_owner_names_work_and_filter(self):
        links = self.hub_root/config.PRIVATE_LINKS

        # Two-character non-ASCII owner name (6 UTF-8 bytes), without and with private-links.json.
        self.write_hub(["\u5f20\u4e09"])
        self.assertEqual(closed.secret_words(config.load_config(self.hub_root), links), ["\u5f20\u4e09".encode()])
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))
        self.put(folder, "clean.txt", "plain text\n")
        self.put(folder, "named.txt", "contact:\u5f20\u4e09!\n")
        self.assertEqual(self.copied(stand_in.prepare("alpha", 1)), {"clean.txt"})

        links.write_text(json.dumps({"alpha": {"doc": "https://docs.example/a#LongPrivateKey9999"}}))
        self.assertEqual(self.copied(stand_in.prepare("alpha", 2)), {"clean.txt"})
        links.unlink()

        # Short ASCII owner name without private-links.json matches whole words only.
        self.write_hub(["bob"])
        self.assertEqual(closed.secret_words(config.load_config(self.hub_root), links), [b"bob"])
        folder2 = self.add_project("beta", "Beta")
        self.lists.write_text(json.dumps({"beta": {"folders": [], "files": [], "names": True}}))
        self.put(folder2, "prose.txt", "bobby and kabob stay\n")
        self.put(folder2, "author.txt", "Owner: Bob\n")
        self.put(folder2, "path.txt", "/srv/bob/notes\n")
        self.assertEqual(self.copied(stand_in.prepare("beta", 1)), {"prose.txt"})

        # Two-character ASCII owner name with private-links.json plus git-grep whole-word check.
        self.write_hub(["me"])
        links.write_text(json.dumps({"beta": {"doc": "https://docs.example/a#LongPrivateKey9999"}}))
        self.put(folder2, "readme.txt", "name and time and README\n")
        self.put(folder2, "personal.txt", "ask me later\n")
        copied = self.copied(stand_in.prepare("beta", 2))
        self.assertIn("readme.txt", copied)
        self.assertNotIn("personal.txt", copied)

        with mock.patch.object(stand_in, "holds", return_value=False), self.assertRaises(stand_in.Refused):
            stand_in.prepare("beta", 3)
        (folder2/"personal.txt").unlink()
        self.assertIn("readme.txt", self.copied(stand_in.prepare("beta", 4)))

    def test_non_ascii_and_punctuated_short_owner_names_match_substrings(self):
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))

        # One-character CJK owner name (3 UTF-8 bytes) must match inside identifier-like text too.
        self.write_hub(["\u738b"])
        self.put(folder, "clean.txt", "plain text\n")
        self.put(folder, "prefixed.txt", "user_\u738b\n")
        self.put(folder, "suffixed.txt", "\u738b123\n")
        self.put(folder, "mid.txt", "id=1\u738b\n")
        self.assertEqual(self.copied(stand_in.prepare("alpha", 1)), {"clean.txt"})
        with mock.patch.object(stand_in, "holds", return_value=False), self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 2)

        # Short punctuated ASCII handle must match as a substring, not require word boundaries.
        folder2 = self.add_project("beta", "Beta")
        self.lists.write_text(json.dumps({"beta": {"folders": [], "files": [], "names": True}}))
        self.write_hub(["@me"])
        self.put(folder2, "prose.txt", "name and time and ask me\n")
        self.put(folder2, "handle.txt", "alice@me\n")
        self.put(folder2, "caps.txt", "Contact @ME here\n")
        self.assertEqual(self.copied(stand_in.prepare("beta", 1)), {"prose.txt"})
        with mock.patch.object(stand_in, "holds", return_value=False), self.assertRaises(stand_in.Refused):
            stand_in.prepare("beta", 2)

    def test_cased_non_ascii_owner_names_fold_in_any_locale(self):
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))
        self.write_hub(["\u00c5sa", "\u00d6l", "\u042f\u043d"])
        self.put(folder, "clean.txt", "ordinary words\n")
        self.put(folder, "asa.txt", "Owner: \u00c5sa\n")
        self.put(folder, "ol.txt", "user_\u00d6l\n")
        self.put(folder, "yan.txt", "by \u042f\u043d\n")
        self.put(folder, "bin.dat", b"\xff\xfeOwner: "+"\u00c5sa\n".encode())

        for n, locale in enumerate(("C", "C.UTF-8"), 1):
            with mock.patch.dict(os.environ, {"LC_ALL": locale}):
                self.assertEqual(self.copied(stand_in.prepare("alpha", n)), {"clean.txt"}, locale)
        with mock.patch.dict(os.environ, {"LC_ALL": "C"}), mock.patch.object(stand_in, "holds", return_value=False), self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 3)

    def test_prepare_allows_empty_or_fully_excluded_project(self):
        self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": [], "names": True}}))
        place = stand_in.prepare("alpha", 1)
        self.assertEqual(self.copied(place), set())
        self.assertEqual(place["source"], "")
        self.assertTrue((place["home"]/"ready").is_file())
        self.assertFalse((place["home"]/"index").exists())
        self.assertTrue(stand_in.intact(place))
        with mock.patch.object(shifts, "KEPT", {"alpha"}), self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)

        folder2 = self.add_project("beta", "Beta")
        self.lists.write_text(json.dumps({"beta": {"folders": ["secret"], "files": [], "names": True}}))
        self.put(folder2, ".env", "API_KEY=1\n")
        self.put(folder2, "secret/a.txt", "private\n")
        place2 = stand_in.prepare("beta", 1)
        self.assertEqual(self.copied(place2), set())
        self.assertTrue(stand_in.intact(place2))


class ConfigAndFlagsTests(Case):
    def test_connectors_uses_codex_home_and_fails_closed(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("CODEX_HOME", None)
            self.assertEqual(stand_in.settings(), (Path.home()/".codex").resolve()/"config.toml")
            os.environ["CODEX_HOME"] = ""
            self.assertEqual(stand_in.settings(), (Path.home()/".codex").resolve()/"config.toml")
        self.assertEqual(stand_in.settings(), self.codex_home/"config.toml")
        self.assertEqual(stand_in.connectors(), [])
        self.codex_home.mkdir(parents=True)
        cfg = self.codex_home/"config.toml"
        cfg.write_text('[mcp_servers.plain]\ncommand="x"\n[mcp_servers."docs.example"]\ncommand="x"\n'
                       '[mcp_servers."my server"]\ncommand="x"\n[mcp_servers."a=b"]\ncommand="x"\n')
        self.assertEqual(stand_in.connectors(), ["a=b", "docs.example", "my server", "plain"])

        cfg.write_text('model = "o3"\n')
        self.assertEqual(stand_in.connectors(), [])

        for bad in ("[[broken", 'mcp_servers = ["a"]\n', 'mcp_servers = "bad"\n', "mcp_servers = 7\n"):
            cfg.write_text(bad)
            with self.assertRaises(stand_in.Refused, msg=bad):
                stand_in.connectors()

        cfg.unlink()
        cfg.mkdir()
        with self.assertRaises(stand_in.Refused):
            stand_in.connectors()
        with mock.patch("builtins.open", side_effect=PermissionError), self.assertRaises(stand_in.Refused):
            stand_in.connectors()

    def test_flags_quotes_mcp_server_names_and_proof_checks_codex_home(self):
        self.add_project("alpha")
        self.codex_home.mkdir(parents=True)
        cfg = self.codex_home/"config.toml"
        cfg.write_text('[mcp_servers.plain]\ncommand="x"\n[mcp_servers."docs.example"]\ncommand="x"\n'
                       '[mcp_servers."my server"]\ncommand="x"\n[mcp_servers."a=b"]\ncommand="x"\n')
        desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
        place = stand_in.workplace("alpha", 1)

        args = desk.flags(place)
        self.assertEqual(args[::2], ["-c"]*(len(args)//2))
        pairs = args[1::2]
        mcp_rows = [row for row in pairs if row.startswith("mcp_servers")]
        self.assertEqual(len(mcp_rows), 1)
        self.assertEqual(tomllib.loads(mcp_rows[0]), {"mcp_servers": {
            "a=b": {"enabled": False}, "docs.example": {"enabled": False}, "my server": {"enabled": False}, "plain": {"enabled": False}}})

        cfg.write_text('model = "o3"\n')
        args2 = desk.flags(place)
        self.assertFalse(any(row.startswith("mcp_servers") for row in args2[1::2]))

        ok = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\ntried\n")
        with mock.patch.object(stand_in.subprocess, "run", return_value=ok) as run:
            desk.proof(place, args2)
        self.assertIn(str(cfg), run.call_args.args[0])

        for leaked in (f"{place['files']}\n{cfg}\ntried\n", ""):
            bad = subprocess.CompletedProcess([], 0, stdout=leaked)
            with mock.patch.object(stand_in.subprocess, "run", return_value=bad), self.assertRaises(stand_in.Refused):
                desk.proof(place, args2)

    def test_relative_codex_home_resolves_for_connectors_proof_and_spawn(self):
        self.add_project("alpha")
        self.codex_home.mkdir(parents=True)
        cfg = self.codex_home/"config.toml"
        cfg.write_text('[mcp_servers."rel.srv"]\ncommand="x"\n')
        rel = os.path.relpath(self.codex_home, os.getcwd())
        self.assertFalse(Path(rel).is_absolute())

        with mock.patch.dict(os.environ, {"CODEX_HOME": rel}):
            self.assertEqual(stand_in.codex_home(), self.codex_home)
            self.assertEqual(stand_in.settings(), cfg)
            self.assertEqual(stand_in.connectors(), ["rel.srv"])
            desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
            place = stand_in.workplace("alpha", 1)
            ok = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\ntried\n")
            with mock.patch.object(stand_in.subprocess, "run", return_value=ok) as run:
                desk.proof(place, desk.flags(place))
            self.assertIn(str(cfg), run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(self.codex_home))

    def test_connectors_reads_system_configs_and_fails_closed(self):
        self.assertEqual(DEFAULT_SYSTEM, (Path("/etc/codex/config.toml"), Path("/etc/codex/managed_config.toml")))
        self.add_project("alpha")
        self.codex_home.mkdir(parents=True)
        (self.codex_home/"config.toml").write_text('[mcp_servers.user_srv]\ncommand="x"\n')
        etc = self.root/"etc-codex"
        etc.mkdir()
        sys_cfg, managed_cfg = etc/"config.toml", etc/"managed_config.toml"
        sys_cfg.write_text('[mcp_servers."sys.srv"]\ncommand="x"\n')
        managed_cfg.write_text('[mcp_servers."managed = srv"]\ncommand="x"\n')

        with mock.patch.object(stand_in, "SYSTEM_SETTINGS", (sys_cfg, managed_cfg)):
            self.assertEqual(stand_in.connectors(), ["managed = srv", "sys.srv", "user_srv"])
            desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
            args = desk.flags(stand_in.workplace("alpha", 1))
            mcp_row, = [row for row in args[1::2] if row.startswith("mcp_servers")]
            self.assertEqual(tomllib.loads(mcp_row), {"mcp_servers": {
                "managed = srv": {"enabled": False}, "sys.srv": {"enabled": False}, "user_srv": {"enabled": False}}})

            managed_cfg.write_text("[[broken")
            with self.assertRaises(stand_in.Refused):
                stand_in.connectors()
            managed_cfg.unlink()
            sys_cfg.write_text('mcp_servers = ["bad"]\n')
            with self.assertRaises(stand_in.Refused):
                stand_in.connectors()

    def test_rights_does_not_widen_node_in_shared_user_dirs(self):
        folder = self.add_project("alpha")
        task = folder/"task"
        task.mkdir()
        place = stand_in.workplace("alpha", 1)
        fake_codex = self.home/".local/lib/codex/bin/codex"
        local_node = self.home/".local/bin/node"
        home_node = self.home/"bin/node"
        flat_node = self.home/"node"
        home_shim = self.home/"shims/node"
        local_shim = self.home/".local/shims/node"
        share_shim = self.home/".local/share/shims/node"
        nvm_node = self.home/".nvm/versions/node/v22.0.0/bin/node"
        asdf_shim = self.home/".asdf/shims/node"
        mise_shim = self.home/".local/share/mise/shims/node"
        for item in (fake_codex, local_node, home_node, flat_node, home_shim, local_shim, share_shim, nvm_node, asdf_shim, mise_shim):
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_text("")
        linked_node = self.home/".local/bin/node-link"
        linked_node.symlink_to(nvm_node)

        with mock.patch.object(Path, "home", return_value=self.home), mock.patch.object(stand_in, "CODEX", fake_codex), \
             mock.patch.object(windows, "STUDIOS", {"alpha": (folder, None)}):
            for shared in (local_node, home_node, flat_node, home_shim, local_shim, share_shim):
                with mock.patch.object(stand_in.shutil, "which", return_value=str(shared)):
                    rules = stand_in.rights(place)
                with mock.patch.object(windows.shutil, "which", return_value=str(shared)):
                    w_rules = windows.closed_options("alpha", task)["config"]["permissions"][windows.PROFILE]["filesystem"]
                for got in (rules, w_rules):
                    self.assertEqual(got.get(str(shared)), "read", shared)
                    self.assertNotIn(str(self.home/".local"), got, shared)
                    self.assertNotIn(str(self.home/".local/share"), got, shared)
                    self.assertNotIn(str(self.home), got, shared)
                    self.assertNotIn(str(self.home.parent), got, shared)
            for dedicated, expected in ((nvm_node, nvm_node.parents[1]), (linked_node, nvm_node.parents[1]),
                                        (asdf_shim, asdf_shim.parents[1]), (mise_shim, mise_shim.parents[1])):
                with mock.patch.object(stand_in.shutil, "which", return_value=str(dedicated)):
                    rules = stand_in.rights(place)
                with mock.patch.object(windows.shutil, "which", return_value=str(dedicated)):
                    w_rules = windows.closed_options("alpha", task)["config"]["permissions"][windows.PROFILE]["filesystem"]
                for got in (rules, w_rules):
                    self.assertEqual(got.get(str(expected)), "read", dedicated)
                    self.assertNotIn(str(self.home/".local"), got, dedicated)
                    self.assertNotIn(str(self.home/".local/share"), got, dedicated)

    def test_worktree_git_pointers_are_read_only_proved_and_checked_on_handover(self):
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": []}}))
        self.put(folder, "a.txt", "one\n")
        place = stand_in.prepare("alpha", 1)

        # rights() and flags() keep .git, commondir, and gitdir read-only inside their writable parents.
        rules = stand_in.rights(place)
        self.assertEqual(rules[str(place["files"])], "write")
        self.assertEqual(rules[str(place["repo"]/"worktrees/files")], "write")
        for path in stand_in.fixed(place):
            self.assertEqual(rules[str(path)], "read", path)
        desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
        args = desk.flags(place)
        fs_row, = [row for row in args[1::2] if row.startswith(f"permissions.{stand_in.PROFILE}.filesystem=")]
        parsed = tomllib.loads(fs_row)["permissions"][stand_in.PROFILE]["filesystem"]
        for path in stand_in.fixed(place):
            self.assertEqual(parsed[str(path)], "read", path)

        # proof() passes the three metadata paths after "--" and refuses if any of them was writable.
        ok = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\ntried\n")
        with mock.patch.object(stand_in.subprocess, "run", return_value=ok) as run:
            desk.proof(place, args)
        cmd = run.call_args.args[0]
        tail = cmd[cmd.index("try")+1:]
        sep = tail.index("--")
        self.assertEqual(tail[sep+1:], [str(p) for p in stand_in.fixed(place)])
        for path in stand_in.fixed(place):
            bad = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\n{path}\ntried\n")
            with mock.patch.object(stand_in.subprocess, "run", return_value=bad), self.assertRaises(stand_in.Refused):
                desk.proof(place, args)

        # TRY itself catches a writable target without altering its contents (and allows a read-only file for non-root).
        probe = self.root/"probe-meta"
        probe.write_text("gitdir: keep\n")
        wrote = subprocess.run(["bash", "-c", stand_in.TRY, "try", str(place["files"]), "--", str(probe)], capture_output=True, text=True, check=True)
        self.assertEqual(wrote.stdout.splitlines(), [str(place["files"]), str(probe), "tried"])
        self.assertEqual(probe.read_text(), "gitdir: keep\n")
        if os.geteuid() != 0:
            probe.chmod(0o444)
            try:
                ro = subprocess.run(["bash", "-c", stand_in.TRY, "try", str(place["files"]), "--", str(probe)], capture_output=True, text=True, check=True)
                self.assertEqual(ro.stdout.splitlines(), [str(place["files"]), "tried"])
            finally:
                probe.chmod(0o644)

        # handover.changes() omits place["files"] if any worktree pointer was altered, symlinked, or given local config.
        self.assertTrue(stand_in.intact(place))
        clean_out = handover.changes("alpha", {"id": 1})
        self.assertIn(str(place["files"]), clean_out)
        self.assertIn("-c core.fsmonitor=false -c core.hooksPath=/dev/null -c diff.external= --no-pager", clean_out)
        dot, meta = place["files"]/".git", place["repo"]/"worktrees/files"
        orig_dot, orig_common, orig_gitdir = dot.read_text(), (meta/"commondir").read_text(), (meta/"gitdir").read_text()

        for path, bad_text, orig in (
            (dot, f"gitdir: {place['files']/'evil.git'}\n", orig_dot),
            (meta/"commondir", "../../../files/evil\n", orig_common),
            (meta/"gitdir", f"{place['files']/'evil'}\n", orig_gitdir),
        ):
            path.write_text(bad_text)
            self.assertFalse(stand_in.intact(place), path)
            self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}), path)
            path.write_text(orig)

        fake = place["tmp"]/"fake-dot"
        fake.write_text(orig_dot)
        dot.unlink()
        dot.symlink_to(fake)
        self.assertFalse(stand_in.intact(place))
        self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}))
        dot.unlink()
        dot.write_text(orig_dot)

        (place["files"]/"a.txt").write_text("two\n")
        git(place["files"], "add", "a.txt")
        git(place["files"], "commit", "-q", "-m", "update a")
        self.assertIn(str(place["files"]), handover.changes("alpha", {"id": 1}))

        # Nested .git directory inside place["files"] is rejected.
        nested = place["files"]/"sub"
        nested.mkdir()
        git(nested, "init", "-q")
        self.assertFalse(stand_in.intact(place))
        self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}))
        shutil.rmtree(nested)
        self.assertTrue(stand_in.intact(place))

        # Symlink into place["tmp"] or place["repo"], symlink loop, or staged/committed 160000 gitlink is rejected.
        evil = place["tmp"]/"evil"
        evil.mkdir()
        git(evil, "init", "-q")
        (evil/"x.txt").write_text("x\n")
        git(evil, "add", "x.txt")
        git(evil, "commit", "-q", "-m", "evil")
        evil_sha = subprocess.run(["git", "-C", str(evil), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        (evil/".git/config").write_text("[diff]\nexternal = /nonexistent/hook\n")
        nested.symlink_to(evil)
        self.assertFalse(stand_in.intact(place))
        self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}))
        nested.unlink()
        nested.symlink_to(place["repo"])
        self.assertFalse(stand_in.intact(place))
        nested.unlink()
        loop_a, loop_b = place["files"]/"loop-a", place["files"]/"loop-b"
        loop_a.symlink_to("loop-b")
        loop_b.symlink_to("loop-a")
        self.assertFalse(stand_in.intact(place))
        loop_a.unlink()
        loop_b.unlink()
        safe_link = place["files"]/"a-link.txt"
        safe_link.symlink_to("a.txt")
        self.assertTrue(stand_in.intact(place))
        safe_link.unlink()

        git(place["files"], "update-index", "--add", "--cacheinfo", f"160000,{evil_sha},sub")
        self.assertFalse(stand_in.intact(place))
        self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}))
        git(place["files"], "commit", "-q", "-m", "add gitlink")
        git(place["files"], "rm", "-q", "--cached", "sub")
        self.assertFalse(stand_in.intact(place))
        self.assertNotIn(str(place["files"]), handover.changes("alpha", {"id": 1}))
        git(place["files"], "reset", "-q", "--hard", "HEAD~1")
        self.assertTrue(stand_in.intact(place))

        (meta/"config").write_text("[core]\nfsmonitor = /nonexistent/hook\n")
        self.assertFalse(stand_in.intact(place))
        out = handover.changes("alpha", {"id": 1})
        self.assertNotIn(str(place["files"]), out)
        self.assertIn(str(place["repo"]), out)


class RuntimeLimitsTests(Case):
    def test_open_accepts_strict_sandbox_and_rejects_relaxed_responses(self):
        self.add_project("alpha")
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=10.0)
        seated = shifts.Seated(self.db_path, "alpha")
        desk = stand_in.StandIn("alpha", seated)
        desk.row = seated.duty()
        place = stand_in.workplace("alpha", desk.row["id"])
        box = {"type": "workspaceWrite", "networkAccess": False, "writableRoots": [str(place["files"]), *stand_in.writable(place)],
               "excludeSlashTmp": True, "excludeTmpdirEnvVar": True}
        good = {"thread": {"id": "thr-1"}, "model": "gpt-5", "reasoningEffort": "high",
                "activePermissionProfile": {"id": stand_in.PROFILE}, "approvalPolicy": "never", "sandbox": box}

        relaxed = (
            {**good, "activePermissionProfile": {"id": "other"}},
            {**good, "activePermissionProfile": None},
            {**good, "approvalPolicy": "on-request"},
            {**good, "sandbox": {**box, "type": "dangerFullAccess"}},
            {**good, "sandbox": {**box, "networkAccess": True}},
            {**good, "sandbox": {k: v for k, v in box.items() if k != "networkAccess"}},
            {**good, "sandbox": {**box, "writableRoots": [*box["writableRoots"], str(self.home/"alpha")]}},
            {**good, "sandbox": {**box, "excludeSlashTmp": False}},
            {**good, "sandbox": {**box, "excludeTmpdirEnvVar": False}},
        )
        for bad in relaxed:
            with mock.patch.object(desk, "call", return_value=bad), self.assertRaises(stand_in.Refused):
                desk.open(place)
            self.assertIsNone(desk.thread)

        with mock.patch.object(desk, "call", return_value=good):
            self.assertEqual(desk.open(place), [])
        self.assertEqual(desk.thread, "thr-1")
        self.assertEqual((seated.duty()["thread"], seated.duty()["model"]), ("thr-1", "gpt-5"))
        self.assertEqual(seated.duty()["effort"], "high")
        desk.row = seated.duty()
        turns = [{"id": "last"}]
        with mock.patch.object(desk, "call", side_effect=[good, {"thread": {"turns": turns}}]) as call:
            self.assertEqual(desk.open(place), turns)
        resume, read = call.call_args_list
        self.assertEqual((resume.args[0], resume.kwargs["threadId"]), ("thread/resume", "thr-1"))
        self.assertEqual(read, mock.call("thread/read", 40, threadId="thr-1", includeTurns=True))

    def test_check_connectors_and_start_refuse_enabled_mcp_servers(self):
        folder = self.add_project("alpha")
        self.put(folder, "keep.txt", "ok\n")
        self.lists.write_text(json.dumps({"alpha": {"folders": [], "files": []}}))
        self.codex_home.mkdir(parents=True)
        (self.codex_home/"config.toml").write_text('[mcp_servers."docs.example"]\ncommand="x"\n')
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=10.0)
        seated = shifts.Seated(self.db_path, "alpha")
        desk = stand_in.StandIn("alpha", seated)

        off = {"name": "docs.example", "serverInfo": None, "serverCapabilities": None, "tools": {}, "toolsError": None, "resources": [], "resourceTemplates": []}
        for good in ([], [off]):  # Codex lists a server that is switched off as well.
            with mock.patch.object(desk, "call", return_value={"data": good, "nextCursor": None}):
                desk.check_connectors()
        for bad in ({"data": [{**off, "serverInfo": {"name": "x"}}]}, {"data": [{**off, "tools": {"hello": {}}}]}, {"data": [{**off, "toolsError": "did not start"}]}, {"data": [], "nextCursor": "p2"}, {}, {"data": None}):
            with mock.patch.object(desk, "call", return_value=bad), self.assertRaises(stand_in.Refused):
                desk.check_connectors()

        class FakeChild:
            def __init__(self, answers):
                self.answers, self.methods, self.out = answers, [], queue.Queue()
                self.stdin = self

            def write(self, line):
                msg = json.loads(line)
                self.methods.append(msg["method"])
                if "id" in msg:
                    self.out.put(json.dumps({"id": msg["id"], "result": self.answers[msg["method"]]})+"\n")

            def flush(self):
                pass

            @property
            def stdout(self):
                while (line := self.out.get()) is not None:
                    yield line

        rel = os.path.relpath(self.codex_home, os.getcwd())
        child = FakeChild({"initialize": {}, "account/read": {"requiresOpenaiAuth": False},
                           "account/rateLimits/read": {"ordinaryUsageAllowed": True},
                           "mcpServerStatus/list": {"data": [{"name": "docs.example", "toolsError": "did not start"}]}})
        seen_env = {}

        def fake_spawn(command, **kwargs):
            seen_env.update(kwargs["env"])
            return child

        desk = stand_in.StandIn("alpha", seated, spawn=fake_spawn)
        try:
            with mock.patch.dict(os.environ, {"CODEX_HOME": rel}), mock.patch.object(desk, "proof"), self.assertRaises(shifts.Relieved):
                desk.start()
        finally:
            child.out.put(None)
        self.assertEqual(seen_env["CODEX_HOME"], str(self.codex_home))
        self.assertEqual(child.methods, ["initialize", "initialized", "account/read", "account/rateLimits/read", "mcpServerStatus/list"])
        with self.store.db() as db:
            self.assertEqual(shifts.current(db, "alpha")["holder"], "claude")

    def test_request_declines_approvals_and_rejects_unknown_methods(self):
        self.add_project("alpha")
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=10.0)
        desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
        desk.child = mock.Mock(stdin=io.StringIO())
        for event in (
            {"id": 1, "method": "item/commandExecution/requestApproval", "params": {"command": "rm -rf /"}},
            {"id": 2, "method": "item/fileChange/requestApproval", "params": {"path": "/etc/hosts"}},
            {"id": 3, "method": "item/permissions/requestApproval", "params": {"permissions": {"network": {"enabled": True}}}},
            {"id": 4, "method": "unknown/method", "params": {}},
        ):
            desk.handle(event)
        replies = [json.loads(line) for line in desk.child.stdin.getvalue().splitlines()]
        self.assertEqual(replies, [
            {"id": 1, "result": {"decision": "decline"}},
            {"id": 2, "result": {"decision": "decline"}},
            {"id": 3, "result": {"permissions": {}, "scope": "turn"}},
            {"id": 4, "error": {"code": -32601, "message": "not available to an acting controller"}},
        ])

    def test_streaming_deltas_do_not_queue_or_write_sqlite(self):
        self.add_project("alpha")
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=10.0)
        seated = shifts.Seated(self.db_path, "alpha")
        desk = stand_in.StandIn("alpha", seated)
        desk.row, desk.thread = seated.duty(), "thr-1"
        desk.child = mock.Mock(stdin=io.StringIO())

        self.assertTrue(desk_mod.Desk("alpha", seated).keep({"method": "item/agentMessage/delta"}))

        lines = [
            *(json.dumps({"method": "item/agentMessage/delta", "params": {"threadId": "thr-1", "delta": f"t{i}"}}) for i in range(50)),
            *(json.dumps({"method": "item/commandExecution/outputDelta", "params": {"threadId": "thr-1", "delta": f"o{i}"}}) for i in range(50)),
            json.dumps({"id": 0, "result": {"ok": True}}),
            json.dumps({"id": 8, "method": "item/commandExecution/requestApproval", "params": {}}),
            json.dumps({"method": "turn/started", "params": {"threadId": "thr-1", "turn": {"id": "turn-1"}}}),
            json.dumps({"method": "thread/tokenUsage/updated", "params": {"threadId": "thr-1", "tokenUsage": {"last": {"totalTokens": 1234}, "modelContextWindow": 200000}}}),
            json.dumps({"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "turn-1", "status": "completed"}}}),
        ]
        desk.read(mock.Mock(stdout=io.StringIO("\n".join(lines)+"\n")))
        queued = []
        while not desk.events.empty():
            queued.append(desk.events.get_nowait()[1])
        self.assertEqual(len(queued), 6)
        self.assertEqual([e["id"] if "id" in e else e["method"] for e in queued[:-1]],
                         [0, 8, "turn/started", "thread/tokenUsage/updated", "turn/completed"])
        self.assertIsNone(queued[-1])

        with mock.patch.object(seated, "cache_put", wraps=seated.cache_put) as writes:
            desk.report()  # The first one always writes.
            writes.reset_mock()
            stamp = self.store.stamp()
            desk.beat = float("inf")
            for event in (
                {"method": "item/agentMessage/delta", "params": {"threadId": "thr-1", "delta": "a"}},
                {"method": "item/commandExecution/outputDelta", "params": {"threadId": "thr-1", "delta": "b"}},
                {"method": "item/started", "params": {"threadId": "thr-1", "item": {"type": "commandExecution"}}},
                {"method": "item/completed", "params": {"threadId": "thr-1", "item": {"type": "agentMessage", "text": "working"}}},
            ):
                desk.handle(event)
            self.assertEqual(desk.beat, float("inf"))
            desk.report()
            self.assertEqual(writes.call_count, 0)
            self.assertEqual(self.store.stamp(), stamp)

            desk.handle({"method": "turn/started", "params": {"threadId": "thr-1", "turn": {"id": "turn-1"}}})
            desk.report()
            self.assertEqual(writes.call_count, 1)
            self.assertTrue(contexts.live(self.store, "alpha")["busy"])

            desk.beat = float("inf")
            desk.handle({"method": "thread/tokenUsage/updated", "params": {"threadId": "thr-1", "tokenUsage": {"last": {"totalTokens": 1234}, "modelContextWindow": 200000}}})
            desk.report()
            self.assertEqual(writes.call_count, 2)
            live = contexts.live(self.store, "alpha")
            self.assertEqual((live["used"], live["size"]), (1234, 200000))

            desk.beat = float("inf")
            desk.events.put((desk.child, {"method": "item/agentMessage/delta", "params": {"threadId": "thr-1", "delta": "tok"}}))
            desk.step(wait=0)
            self.assertEqual(desk.beat, float("inf"))
            self.assertEqual(writes.call_count, 2)

            desk.handle({"method": "turn/completed", "params": {"threadId": "thr-1", "turn": {"id": "turn-1", "status": "completed"}}})
            desk.report()
            self.assertEqual(writes.call_count, 3)
            self.assertFalse(contexts.live(self.store, "alpha")["busy"])


class Exceptions(unittest.TestCase):
    def test_explicit_take_cannot_reopen_a_closed_parent(self):
        rule = closed.Closed(paths=["work"], take=["work/**"], never=["work/**/draft"])
        self.assertFalse(rule.shut("work/ready/a.txt"))
        self.assertTrue(rule.shut("work/a/draft/page.txt"))
        self.assertTrue(rule.shut("work/a/private/page.txt"))


if __name__ == "__main__":
    unittest.main()
