"""Codex stand-in: config gate, sign-ins, shift fencing, sandbox checks, MCP flags, and streaming deltas."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest
from unittest import mock

from controller import desk as desk_mod, handover, hook, seat, stand_in, windows
from hub import machine, closed, config, contexts, shifts, targets
from hub.store import Problem, Store


DEFAULT_SYSTEM = stand_in.SYSTEM_SETTINGS


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


def reach(rows, path):
    """What holds for a path: its own row or that of the nearest folder. Below /tmp, where a test may lie, a write needs no row of its own."""
    return next(rows[str(p)] for p in (Path(path), *Path(path).parents) if str(p) in rows)


@unittest.skipUnless(machine.STANDS_IN, "Codex cannot stand in without the Linux sandbox")
class Case(unittest.TestCase):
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
        self.enterContext(mock.patch.object(shifts, "ACTING", self.acting))
        self.enterContext(mock.patch.object(seat, "ROOT", self.hub_root))
        self.enterContext(mock.patch.object(stand_in, "load_config", lambda: config.load_config(self.hub_root)))
        self.enterContext(mock.patch.object(handover, "load_config", lambda: config.load_config(self.hub_root)))
        self.enterContext(mock.patch.object(hook, "spool", lambda path, target: self.root/"spool"/target))
        self.enterContext(mock.patch.object(stand_in, "reserved", lambda top=Path("/etc"): []))
        self.enterContext(mock.patch.object(stand_in, "SYSTEM_SETTINGS", ()))
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home)}))
        self.write_hub(["owner@example.com"])
        # A look for sign-in files goes on beside the work, see known_keys(). It would still write while the folder is taken away.
        self.addCleanup(lambda: [t.join(10) for t in threading.enumerate() if t.name.endswith("(later)")])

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

    def legacy(self):
        """An earlier duty left a bare repo and a linked worktree."""
        place = stand_in.workplace("alpha", 1)
        place["tmp"].mkdir(parents=True)
        seed = self.root/"seed"
        self.put(seed, "a.txt", "one\n")
        git(seed, "init", "-q")
        git(seed, "add", ".")
        git(seed, "commit", "-qm", "base")
        git(seed, "clone", "-q", "--bare", str(seed), str(place["repo"]))
        git(place["repo"], "worktree", "add", "-q", "-b", place["branch"], str(place["files"]), "HEAD")
        base = stand_in.git("-C", seed, "rev-parse", "HEAD").stdout.strip()
        self.put(place["home"], "ready", f"{base} - 100 0")
        return place


class GateAndShiftTests(Case):
    def test_a_copy_policy_cannot_start_or_replace_a_duty(self):
        self.add_project()
        self.lists.write_text('{"alpha":{"folders":[],"files":[]}}')
        self.assertFalse(shifts.offered("alpha"))
        self.assertFalse(shifts.can_enable("alpha"))
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)
        self.assertFalse(self.acting.exists())

    def test_full_policy_needs_no_copy_options_and_keeps_sealed_files_closed(self):
        folder = self.add_project()
        self.put(folder, "sealed/token.key")
        self.put(folder, ".env")
        self.lists.write_text('{"alpha":{"full":{"list":true,"closed":["sealed"]}}}')
        self.assertTrue(shifts.offered("alpha"))
        with mock.patch.object(os, "scandir", wraps=os.scandir) as scan:
            self.assertEqual(shifts.sign_ins("alpha"), [".env"])
        self.assertNotIn(folder/"sealed", [Path(call.args[0]) for call in scan.call_args_list])
        place = stand_in.prepare("alpha", 1, ["sealed/token.key"])
        self.assertEqual(place["files"], folder)
        self.assertEqual(place["given"], [])
        self.assertEqual([p.name for p in place["home"].iterdir()], ["full"])

    def test_offered_rejects_unlisted_malformed_private_and_agent(self):
        self.add_project("alpha")
        self.assertFalse(shifts.offered("alpha"))
        self.assertFalse(shifts.offered("missing"))
        with self.assertRaises(Problem) as caught:
            shifts.ask(self.store, "owner@example.com", "alpha", "codex", 0)
        self.assertEqual(caught.exception.status, 400)

        self.lists.write_text('{"other": {"full": {}}}')
        self.assertFalse(shifts.offered("alpha"))
        for bad in ("{", '{"alpha": {"full": {}, "extra": 1}}', '{"alpha": {"full": {}, "sealed": ["../out"]}}',
                    '{"alpha": {"full": {}, "hidden": ["a/b"]}}', '{"alpha": {"full": {}, "keys": ["*.txt"]}}',
                    '{"alpha": {"full": {}, "also": {}}}', '{"alpha": {"full": {}, "names": true}}'):
            self.lists.write_text(bad)
            self.assertIsNone(closed.closed("alpha"), bad)
            self.assertFalse(shifts.offered("alpha"), bad)

        self.lists.write_text('{"alpha": {"full": {}}, "worker": {"full": {}}}')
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

    def test_handover_redacts_new_project_and_tracks_changes(self):
        folder = self.add_project("alpha")
        self.lists.write_text(json.dumps({"alpha": {"full": {}}}))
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
        self.assertIn(str(folder), text)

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
        self.assertRegex(back, r"1 commit since it began, others' included[.] `git -C \S+ log --stat HEAD` shows them with their files:")


class PrepareTests(Case):
    def test_link_after_lookup(self):
        folder = self.add_project()
        self.lists.write_text('{"alpha": {"full": {}}}')
        self.assertTrue(shifts.offered("alpha"))
        folder.rename(self.home/"moved")
        folder.symlink_to("moved")
        with self.assertRaises(stand_in.Refused):
            stand_in.prepare("alpha", 1)

    def test_duty_record_survives_a_full_disk(self):
        self.add_project()
        self.lists.write_text('{"alpha":{"full":{}}}')
        with mock.patch("os.replace", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            stand_in.prepare("alpha", 1)
        self.assertEqual(stand_in.prepare("alpha", 1)["base"], "-")

    def test_restart_rechecks_permission(self):
        self.add_project()
        self.lists.write_text(json.dumps({"alpha": {"full": {}}}))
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
        self.whole_role({})
        cfg = self.codex_home/"config.toml"
        cfg.write_text('[mcp_servers.plain]\ncommand="x"\n[mcp_servers."docs.example"]\ncommand="x"\n'
                       '[mcp_servers."my server"]\ncommand="x"\n[mcp_servers."a=b"]\ncommand="x"\n')
        desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
        place = stand_in.prepare("alpha", 1)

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

        ok = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\n{place['files']}/.git/HEAD\ntried\n")
        with mock.patch.object(stand_in.subprocess, "run", return_value=ok) as run:
            desk.proof(place, args2)
        self.assertIn(str(cfg), run.call_args.args[0])

        for leaked in (f"{place['files']}\n{cfg}\ntried\n", ""):
            bad = subprocess.CompletedProcess([], 0, stdout=leaked)
            with mock.patch.object(stand_in.subprocess, "run", return_value=bad), self.assertRaises(stand_in.Refused):
                desk.proof(place, args2)

    def whole_role(self, full):
        folder = self.add_project("alpha")
        self.put(folder, "art/plan.txt")
        self.put(folder, "sealed/test-1.txt")
        self.lists.write_text(json.dumps({"alpha": {"sealed": ["art"], "full": full}}))
        self.codex_home.mkdir(parents=True, exist_ok=True)
        (self.codex_home/"auth.json").write_text("{}")
        with self.store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "owner@example.com", now=100.0)
        return folder, stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))

    def test_a_failed_trial_names_its_reason_and_only_a_change_gets_a_second_one(self):
        folder, desk = self.whole_role({"list": True})
        good = [folder, f"{folder}/.git/HEAD", "tried"]
        self.put(self.home, ".ssh/id")

        def start(*answers, code=0, change=lambda: None):
            key, other = self.put(folder, "a/.env"), self.put(folder, "b/.env")
            place, trials = stand_in.prepare("alpha", 1), []

            def run(*args, **more):
                said = answers[min(len(trials), len(answers)-1)]
                trials.append(1)
                if len(trials) == 1:
                    change()
                rows = [str(row).replace("KEY", str(key)).replace("OTHER", str(other)) for row in said or ()]
                return subprocess.CompletedProcess([], 0 if said else code, stdout="".join(f"{row}\n" for row in rows))
            with mock.patch.object(desk, "command", side_effect=lambda place: [*desk_mod.TIED, "codex", "app-server", *flags(place)]), \
                    mock.patch.object(stand_in.subprocess, "run", side_effect=run), mock.patch("sys.stderr", io.StringIO()):
                try:
                    desk.limited(place)
                except stand_in.Refused as exc:
                    return len(trials), str(exc)
            return len(trials), "good"

        def flags(place):
            stand_in.wide("alpha", place)
            return []

        def away():
            (folder/"a/.env").unlink()
        limits, unknown, moving = "Read limits not active", "Trial run unfinished. Read limits unconfirmed", "Restricted files keep changing. Try again later"
        # The keys come from a list here: a look at the project would use the replaced program.
        with mock.patch.object(windows, "keys", side_effect=lambda root, *more: [path for path in sorted(root.rglob(".env"))]), \
                mock.patch.object(Path, "home", return_value=self.home):
            self.assertEqual(start(good), (1, "good"))
            self.assertEqual(start([*good, "KEY"]), (1, limits))
            self.assertEqual(start([*good, "empty KEY"]), (1, limits))  # It is there and opens, so the limit does not work.
            self.assertEqual(start([*good[:1], "empty KEY", *good[1:]], change=away), (1, "good"))
            self.assertEqual(start([*good[:1], "KEY", *good[1:]], good, change=away), (2, "good"))  # Read before it went: a new list decides.
            self.assertEqual(start([*good[:1], "KEY", "OTHER", *good[1:]], good, change=away), (1, limits))
            self.assertEqual(start([*good[:1], f"{self.home}/.ssh", *good[1:]], good, change=away), (1, limits))
            self.assertEqual(start(None, code=1), (1, unknown))
            self.assertEqual(start(good[:1], code=1), (1, unknown))
            self.assertEqual(start(None, good, code=1, change=away), (2, "good"))
            self.assertEqual(start(None, None, code=1, change=away), (2, unknown))
            self.assertEqual(start(None, [*good, "OTHER"], code=1, change=away), (2, limits))
            with mock.patch.object(stand_in, "mark", side_effect=lambda path: object()):
                self.assertEqual(start(None, None, code=1), (2, moving))

    def test_whole_role_flags_keep_a_unicode_project_name(self):
        folder, desk = self.whole_role({"list": True})
        renamed = self.home/"Board 🚀"
        folder.rename(renamed)
        with self.store.db(True) as db:
            db.execute("UPDATE projects SET folder=? WHERE id='alpha'", (renamed.name,))
        with mock.patch.object(Path, "home", return_value=self.home):
            place = stand_in.prepare("alpha", 1)
            flags = tomllib.loads("\n".join(desk.flags(place)[1::2]))
        self.assertEqual(flags["projects"], {str(renamed): {"trust_level": "untrusted"}})
        self.assertEqual(flags["permissions"][stand_in.FULL]["filesystem"][str(renamed)], "write")

    def test_full_role_picker_leaves_room_for_choices_after_editable_templates(self):
        folder, _ = self.whole_role({"list": True})
        for i in range(40):
            sample = (".env.example", ".ENV.SAMPLE", ".env.template")[i % 3]
            self.put(folder, f"apps/{i}/{sample}", "")
        self.put(folder, "site/.env", "")
        self.assertEqual(shifts.sign_ins("alpha"), ["site/.env"])
        # Do not reinterpret a choice already made for a running duty.
        self.assertTrue(closed.closed("alpha").key("apps/0/.env.example"))
        # The default picker follows the same rule without a project list.
        self.assertEqual(closed.Closed().sign_ins(folder), ["site/.env"])

    def test_the_whole_role_shuts_keys_and_the_projects_own_list(self):
        disk = self.root/"disk"
        (disk/"old").mkdir(parents=True)
        folder, desk = self.whole_role({"list": True, "write": [str(disk)], "names": ["serial-code.txt"], "closed": [str(disk/"users*")]})
        for name in (".env", ".env.example", "app/login.txt", "app/serial-code.txt", "app/plain.txt", "exams/one.txt", "work/exams.txt"):
            (folder/name).parent.mkdir(exist_ok=True)
            (folder/name).write_text("x")
        for name in ("users.json", "server.key", "old/part.txt"):
            (disk/name).write_text("x")
        (folder/"moved").symlink_to(disk/"old")
        (folder/"away").symlink_to(self.home)
        (folder/"ops").mkdir()
        (folder/"ops/closed-paths.txt").write_text("# Exams\n/exams\nmoved/part.txt\n/away\n/.git\n")
        with mock.patch.object(Path, "home", return_value=self.home):
            # Nobody has looked through the other disk yet. The start does not wait for that, and the disk stays closed.
            with mock.patch.object(stand_in.threading, "Thread") as beside:
                rows = stand_in.wide("alpha", stand_in.prepare("alpha", 1))
            self.assertNotIn(str(disk), rows)
            beside.call_args.kwargs["target"]()
            place = stand_in.prepare("alpha", 1, [".env", "app/plain.txt"])
            rows = stand_in.wide("alpha", place)
            shut = {str(path.relative_to(self.root)) for path in place["shut"]}
            own = folder.relative_to(self.root)
            self.assertEqual(shut, {f"{own}/.env", f"{own}/app/login.txt", f"{own}/app/serial-code.txt", f"{own}/exams", "disk/users.json", "disk/server.key", "disk/old/part.txt"})
            self.assertEqual(place["given"], [".env"])  # Ticked for this duty. A plain file is no key.
            self.assertEqual([rows[str(p)] for p in (folder/".env", folder/".git", folder/"exams", str(disk/"server.key"))], ["read", "write", "deny", "deny"])
            tried = stand_in.apart("alpha", place)
            self.assertNotIn(folder/".env", tried)
            self.assertIn(folder/"exams", tried)
            # The other disk is not searched again at each start, the project itself is.
            (folder/"app/new.key").write_text("x")
            with mock.patch.object(windows, "keys", wraps=windows.keys) as search:
                again = stand_in.shut_in("alpha", stand_in.prepare("alpha", 1))
            self.assertEqual([call.args[0] for call in search.call_args_list], [folder.resolve()])
            self.assertLessEqual({folder/"app/new.key", disk/"server.key"}, set(again))
            (folder/"ops/closed-paths.txt").write_text("/exams/gone\n")
            place = stand_in.prepare("alpha", 1)
            with self.assertRaises(stand_in.Refused):
                stand_in.wide("alpha", place)

    def test_the_whole_role_closes_every_file_that_the_window_lists(self):
        folder, _ = self.whole_role({"list": True})
        for name in ("api_token", "deploy/kubeconfig", "site.env", "example.env", "x/credentials.yaml", "token", "vault.kdbx", "secrets/a", "plain.txt",
                     "shop-service-account.json", "rclone.conf", "office.ovpn", "app/release.keystore"):
            self.put(folder, name)
        with mock.patch.object(Path, "home", return_value=self.home):
            rows = stand_in.wide("alpha", stand_in.prepare("alpha", 1))
        listed = {name for name in shifts.sign_ins("alpha") if name != "example.env"}
        self.assertEqual(len(listed), 11)
        self.assertEqual({name for name in listed if "deny" not in (rows.get(str(folder/name)), rows.get(str((folder/name).parent)))}, set())
        self.assertNotIn(str(folder/"example.env"), rows)

    def test_a_ticked_file_in_a_closed_folder_opens_alone(self):
        folder, _ = self.whole_role({"list": True})
        for name in ("secrets/one", "secrets/two", "secrets/in/three", "secrets/in/four", "secrets/in/deep/five"):
            self.put(folder, name)
        (folder/"secrets/link").symlink_to(folder)
        with mock.patch.object(Path, "home", return_value=self.home):
            place = stand_in.prepare("alpha", 1, ["secrets/in/three"])
            rows = stand_in.wide("alpha", place)
            tried = stand_in.apart("alpha", place)
        shut = [folder/"secrets"/name for name in ("in/deep", "in/four", "one", "two")]
        self.assertEqual(place["shut"], shut)
        self.assertLessEqual(set(shut), set(tried))
        self.assertEqual(rows[str(folder/"secrets/in/three")], "read")
        self.assertNotIn(str(folder/"secrets"), rows)

    def test_only_paths_are_closed_because_one_pattern_makes_every_command_slow(self):
        folder, _ = self.whole_role({"list": True})
        for name in ("app/.env", "app/site.key", ".env"):
            self.put(folder, name)
        place = stand_in.prepare("alpha", 1)
        rows = stand_in.wide("alpha", place)
        self.assertEqual({rows[str(folder/name)] for name in ("app/.env", "app/site.key", ".env")}, {"deny"})
        self.assertFalse([name for name in rows if set("*?[") & set(name)])

    def test_a_closed_folder_that_vanished_starts_the_program_again(self):
        me = object.__new__(stand_in.StandIn)
        gone = self.root/"tmp-build"
        gone.mkdir()
        me.shut, me.full, me.begun = [gone/"a/one.key", self.root/"never.key"], True, True
        me.store = mock.Mock(**{"duty.return_value": {"state": "on"}})
        self.assertFalse(me.astray())
        gone.rmdir()
        self.assertFalse(me.astray())  # Codex bears one of them.
        me.shut.append(gone/"b/two.key")
        self.assertTrue(me.astray())
        with self.assertRaises(ConnectionError):
            me.step()

    def test_the_projects_own_list_cannot_shrink_during_a_duty(self):
        folder, _ = self.whole_role({"list": True})
        for name in ("exams/one.txt", "later/two.txt", "deep/held-1/x.txt"):
            self.put(folder, name)
        self.put(folder, "ops/closed-paths.txt", "/exams\nheld*\n")

        def shut(number):
            with mock.patch.object(Path, "home", return_value=self.home):
                return {str(path.relative_to(folder)) for path in stand_in.shut_in("alpha", stand_in.prepare("alpha", number))}
        self.assertEqual(shut(1), {"exams", "deep/held-1"})
        (folder/"ops/closed-paths.txt").write_text("/later\n")
        self.assertEqual(shut(1), {"exams", "deep/held-1", "later"})
        (folder/"ops/closed-paths.txt").unlink()  # An older branch has no list yet.
        self.assertEqual(shut(1), {"exams", "deep/held-1"})
        self.assertEqual(shut(2), set())

    def test_the_open_folders_of_the_account_keep_their_sign_ins_and_the_windows_of_others(self):
        folder, _ = self.whole_role({})
        for name in stand_in.HARMFUL:
            self.put(self.home, name)
        window = self.root/"seat-window"
        window.touch()
        with mock.patch.object(Path, "home", return_value=self.home), mock.patch.object(stand_in.glob, "glob", return_value=[str(window)]) as search:
            place = stand_in.prepare("alpha", 1)
            rows, tried = stand_in.wide("alpha", place), stand_in.apart("alpha", place)
        self.assertEqual({rows[str(path)] for path in (window, *(self.home/name for name in stand_in.HARMFUL))}, {"deny"})
        self.assertEqual((rows[str(self.home/".cargo")], rows[str(self.home/".cache")]) if (self.home/".cargo").exists() else None, ("read", "write"))
        self.assertLessEqual({self.home/name for name in stand_in.HARMFUL}, set(tried))
        self.assertIn(mock.call(f"/tmp/tmux-{os.getuid()}/{stand_in.SEAT}-*"), search.call_args_list)

    def test_wide_project_batches_small_task_folders(self):
        folder, _ = self.whole_role({"list": True})
        self.put(folder, windows.LIST, "result.txt\n")
        expected = {self.put(folder, f"out/build/tasks/{i}/result.txt") for i in range(768)}
        place = stand_in.prepare("alpha", 1)
        with mock.patch.object(subprocess, "run", wraps=subprocess.run) as run:
            self.assertEqual(set(stand_in.shut_in("alpha", place)), expected)
        searches = [call for call in run.call_args_list if call.args[0][0] == "find"]
        self.assertLessEqual(len(searches), 4*windows.SEARCHES)

    def test_failed_scan_stops_queued_searches(self):
        folder, _ = self.whole_role({"list": True})
        for i in range(24):
            self.put(folder, f"out/build/tasks/{i}/plan.txt")
        first = subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")
        error = subprocess.CompletedProcess([], 2, stdout=b"", stderr=b"read failed")
        for failure in (error, subprocess.TimeoutExpired("find", 300)):
            place = stand_in.prepare("alpha", 1)
            with self.subTest(failure=failure), mock.patch.object(windows, "SEARCHES", 1), \
                    mock.patch.object(subprocess, "run", side_effect=[first, failure, first, first]) as run:
                with self.assertRaises(stand_in.Refused):
                    stand_in.shut_in("alpha", place)
                self.assertNotIn("shut", place)
                self.assertEqual(run.call_count, 2)

    def test_archive_paths_are_resolved_once_per_start(self):
        disk = self.root/"disk"
        report = self.put(disk, "reports/last.txt")
        self.whole_role({"write": [str(disk)], "closed": [str(report), str(disk/"reports/*.txt")]})
        place = stand_in.prepare("alpha", 1)
        resolve, seen = Path.resolve, []

        def count(path):
            if path == report:
                seen.append(path)
            return resolve(path)

        with mock.patch.object(Path, "resolve", count):
            self.assertEqual(stand_in.shut_in("alpha", place), [report])
        self.assertEqual(len(seen), 1)

    def test_whole_role_keeps_git_and_exceptions_under_shared_roots(self):
        disk = self.root/"disk"
        (disk/"cache").mkdir(parents=True)
        (disk/"view").mkdir()
        folder, desk = self.whole_role({"write": [str(disk), str(disk/"cache")],
                                       "read": [str(disk/"view")], "closed": ["sealed", "sealed/*"]})
        with mock.patch.object(Path, "home", return_value=self.home):
            place = stand_in.prepare("alpha", 1)
            rows = stand_in.wide("alpha", place)
            self.assertEqual([reach(rows, p) for p in (disk, disk/"view", folder/".git", folder/"sealed")],
                             ["write", "read", "write", "deny"])
            self.assertNotIn(str(disk/"cache"), rows)
            self.assertNotIn(str(folder/"sealed/test-1.txt"), rows)
            self.assertIn(folder/"sealed", stand_in.apart("alpha", place))

    def test_a_controller_with_the_whole_role_works_in_the_project_itself(self):
        disk = self.root/"disk"
        disk.mkdir()
        guide = self.root/"guide"
        guide.mkdir()
        other = self.add_project("beta", "Beta")
        folder, desk = self.whole_role({"read": [str(guide), str(self.root/"absent")], "write": [str(self.root/"dis*")], "closed": ["sealed/test-*"], "note": "Keep it green."})
        with mock.patch.object(Path, "home", return_value=self.home):
            place = stand_in.prepare("alpha", 1)
            self.assertEqual(place["files"], folder.resolve())
            self.assertFalse((place["home"]/"files").exists())
            opened = stand_in.wide("alpha", place)
            self.assertEqual(opened[str(guide)], "read")
            self.assertNotIn(str(self.root/"absent"), opened)
            self.assertIn(other, stand_in.apart("alpha", place))
            self.assertEqual([reach(opened, p) for p in (folder, folder/".git", disk, str(folder/"sealed/test-1.txt"))], ["write", "write", "write", "deny"])
            self.assertFalse({"/", ":root", str(self.home), str(self.hub_root/"data"), str(self.codex_home)} & set(opened))
            rows = desk.flags(place)[1::2]
            self.assertIn('web_search="live"', rows)
            self.assertIn(f"permissions.{stand_in.FULL}.network={{enabled=true}}", rows)
            self.assertIn('approval_policy="never"', rows)
            closed_ = [str(p) for p in stand_in.apart("alpha", place)]
            self.assertIn(str(self.codex_home/"auth.json"), closed_)
            self.assertIn(str(folder/"sealed/test-1.txt"), closed_)
            self.assertNotIn(str(folder), closed_)
            git(folder, "add", "art")
            git(folder, "commit", "-qm", "first")
            # Both have to hold: the project opens for writing, and nothing closed can be read.
            for out, good in (([folder, folder/".git/HEAD", "tried"], True), ([folder, "tried"], False),
                              ([folder, self.codex_home/"auth.json", folder/".git/HEAD", "tried"], False)):
                done = subprocess.CompletedProcess([], 0, stdout="".join(f"{line}\n" for line in out))
                with mock.patch.object(stand_in.subprocess, "run", return_value=done), \
                        contextlib.nullcontext() if good else self.assertRaises(stand_in.Refused):
                    desk.proof(place, [])
            done = subprocess.CompletedProcess([], 1, stdout=f"{folder}\n{folder}/.git/HEAD\ntried\n")
            with mock.patch.object(stand_in.subprocess, "run", return_value=done), self.assertRaises(stand_in.Refused):
                desk.proof(place, [])

    def test_refused_controller_archives_only_a_fresh_empty_chat(self):
        folder, desk = self.whole_role({})
        place = stand_in.prepare("alpha", 1)
        bad = {"thread": {"id": "one", "cwd": str(folder), "status": {"type": "idle"}, "turns": []}}
        for prior, turns, archive in ((None, [], True), (None, [{"id": "other"}], False), ("one", [], False)):
            desk.row = {**desk.store.duty(), "thread": prior}
            with self.subTest(prior=prior, turns=turns), mock.patch.object(desk, "call", side_effect=[
                    bad, {"data": turns}, stand_in.Refused("archive failed")]) as call:
                with self.assertRaises(stand_in.Refused) as caught:
                    desk.open(place)
                self.assertNotIn("archive failed", str(caught.exception))
                self.assertEqual([c.args[0] for c in call.call_args_list], ["thread/resume"] if prior else
                                 ["thread/start", "thread/turns/list"] + ["thread/archive"]*archive)
                if archive:
                    self.assertEqual(call.call_args.kwargs, {"threadId": "one"})
                self.assertIsNone(desk.thread)

    def test_the_whole_role_has_to_be_confirmed_and_says_so(self):
        folder, desk = self.whole_role({"note": "Keep it green."})
        desk.row = desk.store.duty()
        place = stand_in.prepare("alpha", 1)
        good = {"thread": {"id": "one"}, "activePermissionProfile": {"id": stand_in.FULL}, "approvalPolicy": "never", "sandbox": {"networkAccess": True}}
        for change in ({"activePermissionProfile": {"id": "standin"}}, {"approvalPolicy": "on-request"}, {"sandbox": {"networkAccess": False}}):
            with mock.patch.object(desk, "call", return_value={**good, **change}), self.assertRaises(stand_in.Refused):
                desk.open(place)
        with mock.patch.object(desk, "call", return_value=good) as call:
            desk.open(place)
        self.assertEqual(call.call_args.kwargs["permissions"], stand_in.FULL)
        role = call.call_args.kwargs["developerInstructions"]
        self.assertIn(str(folder), role)
        self.assertIn(desk_mod.AI_LANGUAGE, role)
        self.assertTrue(role.endswith("Keep it green."))
        self.assertNotIn("do not take over the project", role)
        self.assertTrue(shifts.view(self.store, "alpha")["full"])

    def test_return_keeps_copy_after_widening(self):
        self.add_project("alpha")
        copy = self.legacy()["files"]
        self.put(copy, "draft.txt")
        git(copy, "add", "draft.txt")
        git(copy, "commit", "-qm", "copy-draft")
        self.lists.write_text('{"alpha":{"full":{}}}')
        place = stand_in.prepare("alpha", 1)
        self.assertTrue(place["widened"])
        self.assertEqual(stand_in.wide("alpha", place)[str(copy.parent)], "read")
        self.assertIn(str(copy), handover.before(place))
        brief = handover.changes("alpha", {"id": 1})
        self.assertIn("copy-draft", brief)
        self.assertIn(str(copy), brief)
        check = next(line for line in brief.splitlines() if line.endswith("--check"))
        subprocess.run(["bash", "-c", check], cwd=place["files"], capture_output=True, check=True)
        self.assertFalse((place["files"]/"draft.txt").exists())

    def test_the_whole_role_begins_a_conversation_of_its_own(self):
        self.whole_role({})
        desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
        desk.store.note(state="on", began=101.0, told=101.0, thread="limited")
        (self.acting/"alpha-1").mkdir(parents=True, exist_ok=True)
        (self.acting/"alpha-1/ready").write_text("abc - 100 0")
        asked = []

        def call(method, patience=20, **params):
            asked.append((method, params.get("threadId")))
            return {"thread": {"id": params.get("threadId") or "whole", "turns": []}, "activePermissionProfile": {"id": stand_in.FULL},
                    "approvalPolicy": "never", "sandbox": {"networkAccess": True}}

        for expected in (("thread/start", None), ("thread/resume", "whole")):
            desk.row, place = desk.store.duty(), stand_in.prepare("alpha", 1)
            with mock.patch.object(desk, "call", call), mock.patch.object(desk, "once") as once:
                turns = desk.open(place)
            self.assertEqual(asked[0], expected)
            self.assertEqual(once.called, expected[1] is None)
            asked.clear()
            said = []
            with mock.patch.object(desk, "say_to", lambda text, ident: said.append((ident, text))):
                desk.begin(place, turns)
            self.assertEqual(said[0][0], "shift-1")
            self.assertIn("in the project itself", said[0][1])
            self.assertNotIn("acting controller", said[0][1])
            self.assertEqual("Another Codex session" in said[0][1], expected[1] is None)
        self.assertIn("in place already", handover.changes("alpha", {"id": 1}))

    def test_two_tabs_start_one_shift(self):
        self.add_project()
        self.lists.write_text('{"alpha":{"full":{}}}')
        self.store.cache_put(shifts.ABLE+"alpha", 1, True)
        gate = threading.Barrier(2)

        def ask(_):
            gate.wait(timeout=10)
            try:
                return shifts.ask(self.store, "owner@example.com", "alpha", "codex", 0)["number"]
            except Problem as exc:
                return exc.status

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(ask, range(2))), [1, 409])

    def test_role_removed_during_start(self):
        _, desk = self.whole_role({})
        place = stand_in.prepare("alpha", 1)
        for entry in ('{"folders":[],"files":[]}', '{"folders":[],"files":[],"ful":{}}'):
            self.lists.write_text('{"alpha":' + entry + '}')
            with self.subTest(entry=entry), self.assertRaises(stand_in.Refused):
                desk.flags(place)

    def test_project_folder_must_still_be_there(self):
        folder, _ = self.whole_role({})
        project = targets.TARGETS["alpha"]
        folder.rename(self.home/"moved")
        with mock.patch.object(stand_in, "TARGETS", {"alpha": project}):
            with self.subTest(kind="absent"), self.assertRaises(stand_in.Refused):
                stand_in.prepare("alpha", 1)
            folder.symlink_to("moved")
            with self.subTest(kind="link"), self.assertRaises(stand_in.Refused):
                stand_in.prepare("alpha", 2)

    def test_project_openings_exclude_credentials_and_git(self):
        self.add_project()
        entry = {"full": {}}
        for bad in ([".ssh"], ["credentials"], [".git"], "private"):
            self.lists.write_text(json.dumps({"alpha": {**entry, "open": bad}}))
            self.assertFalse(shifts.offered("alpha"), bad)

    def test_the_owner_hands_over_single_sign_in_files_for_one_duty(self):
        folder = self.add_project("alpha")
        self.put(folder, ".gitignore", "/private/\n.env\n")
        for name in ("app.py", ".env", "private/access/login", "private/talk.txt", "sealed/link.key", "data.sqlite3", "node_modules/x/token", "keys/a b.key", ".git/id_rsa"):
            self.put(folder, name)
        (folder/"fake.key").symlink_to(self.root/"elsewhere")
        entry = {"full": {"list": True, "closed": ["sealed", "private/access"]},
                 "open": ["private"], "keys": ["private/access/**"]}
        self.lists.write_text(json.dumps({"alpha": entry}))
        self.assertEqual(shifts.sign_ins("alpha"), [".env", "keys/a b.key", "private/access/login"])
        self.assertEqual(stand_in.prepare("alpha", 90)["given"], [])
        self.store.cache_put(shifts.ABLE+"alpha", 1000, True)
        for bad in (["sealed/link.key"], ["data.sqlite3"], ["../x"], [".env", ".env"], ".env", [1]):
            with self.assertRaises(Problem):
                shifts.ask(self.store, "owner", "alpha", "codex", 0, keys=bad)
        number = shifts.ask(self.store, "owner", "alpha", "codex", 0, keys=[".env", "keys/a b.key"])["number"]
        with self.store.db() as db:
            given = json.loads(shifts.current(db, "alpha")["given"])
        place = stand_in.prepare("alpha", number, given)
        self.assertEqual(place["given"], [".env", "keys/a b.key"])
        self.assertEqual(place["files"], folder)
        self.assertEqual(stand_in.prepare("alpha", number, given)["given"], given)
        old = self.put(self.legacy()["files"], ".env")
        stand_in.take_back(self.store, "alpha")
        self.assertFalse(old.exists())
        self.assertTrue((folder/".env").exists())
        # The next duty begins without them again, and the whole role needs no list.
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT given FROM shifts WHERE id=?", (number,)).fetchone()[0], '[".env", "keys/a b.key"]')
        self.lists.write_text(json.dumps({"alpha": {**entry, "full": {}}}))
        self.assertEqual(shifts.sign_ins("alpha"), [])

    def test_return_never_removes_a_project_sign_in_through_a_link(self):
        folder = self.add_project()
        original = self.put(folder, ".env")
        with self.store.db(True) as db:
            number = shifts.begin(db, "alpha", "codex", "owner", "owner", given=[".env"])
        old = stand_in.workplace("alpha", number)["files"]
        old.parent.mkdir(parents=True)
        old.symlink_to(folder)
        stand_in.take_back(self.store, "alpha")
        self.assertTrue(original.is_file())

    def test_inner_project_has_no_parent_commit(self):
        folder, desk = self.whole_role({})
        (folder/".git").rename(self.root/"unused")
        git(self.home, "init", "-q", "-b", "main")
        git(self.home, "commit", "-qm", "outer-work", "--allow-empty")
        place = stand_in.prepare("alpha", 1)
        git(self.home, "commit", "-qm", "outer-update", "--allow-empty")
        self.assertEqual(place["base"], "-")
        self.assertNotIn("outer-update", handover.changes("alpha", desk.store.duty()))

    def test_unconfirmed_thread_cannot_gain_rights_from_new_entry(self):
        from controller import renewal
        from hub import engines
        _, desk = self.whole_role({})
        desk.store.note(state="on", thread="one", model="gpt-fake", told=1)
        self.assertFalse(shifts.view(self.store, "alpha")["full"])
        with self.store.db() as db:
            self.assertIsNone(renewal.current(db, "alpha"))
        with self.assertRaises(Problem):
            engines.save(self.store, "owner", "alpha", "gpt-fake", "low", "gpt-fake/medium")

    def test_role_change_while_on_duty(self):
        _, desk = self.whole_role({})
        self.assertTrue(shifts.view(self.store, "alpha")["full"])
        place = stand_in.prepare("alpha", 1)
        desk.store.note(state="on", thread="one", began=101)
        for suffix in ('"ful": {}', ''):
            self.lists.write_text('{"alpha":{' + suffix + '}}')
            with self.subTest(suffix=suffix, check="view"):
                view = shifts.view(self.store, "alpha")
                self.assertTrue(view["offered"])
                self.assertTrue(view["full"])
            with self.subTest(suffix=suffix, check="restart"):
                with self.assertRaises(stand_in.Refused):
                    stand_in.prepare("alpha", 1)
                self.assertTrue((place["home"]/"full").is_file())
        shifts.ask(self.store, "owner@example.com", "alpha", "claude", 1)
        view = shifts.ask(self.store, "owner@example.com", "alpha", "claude", 1)
        self.assertFalse(view["full"])

    def test_return_lists_only_commits_during_duty(self):
        folder, desk = self.whole_role({})
        git(folder, "add", "art")
        git(folder, "commit", "-qm", "earlier-work")
        place = stand_in.prepare("alpha", 1)
        desk.row = desk.store.duty()
        self.assertIn(place["base"][:12], handover.opening(self.store, "alpha", desk.row, place))
        git(folder, "add", "sealed")
        git(folder, "commit", "-qm", "later-work")
        self.assertEqual(stand_in.prepare("alpha", 1)["base"], place["base"])
        report = handover.changes("alpha", desk.row)
        self.assertIn("later-work", report)
        self.assertNotIn("earlier-work", report)

    def test_first_commit_during_duty(self):
        folder, desk = self.whole_role({})
        stand_in.prepare("alpha", 1)
        git(folder, "add", "art")
        git(folder, "commit", "-qm", "initial-work")
        self.assertIn("initial-work", handover.changes("alpha", desk.store.duty()))

    def test_stop_after_open_does_not_spend_a_start(self):
        _, desk = self.whole_role({})
        info = {"data": [], "thread": {"id": "one"}, "activePermissionProfile": {"id": stand_in.FULL},
                "approvalPolicy": "never", "sandbox": {"networkAccess": True}}
        with mock.patch.object(desk, "proof"), mock.patch.object(desk, "spawn"), mock.patch.object(desk, "read"), \
                mock.patch.object(desk, "call", return_value=info), mock.patch.object(desk, "post"), \
                mock.patch.object(desk, "say_to", side_effect=lambda *_: setattr(desk, "stopping", True)):
            desk.start()
        self.assertTrue(desk.stopping)
        self.assertEqual(desk.store.duty()["tries"], 0)

    def test_oversized_start_explains_the_command_limit(self):
        _, desk = self.whole_role({"list": True})
        with mock.patch.object(Path, "home", return_value=self.home), \
                mock.patch.object(desk, "proof", side_effect=OSError(errno.E2BIG, "Argument list too long")) as proof, \
                mock.patch.object(desk, "spawn") as spawn, self.assertRaises(shifts.Relieved):
            desk.start()
        proof.assert_called_once()
        spawn.assert_not_called()
        duty = desk.store.take()
        self.assertEqual(duty["holder"], "claude")
        path = "ops/closed-paths.txt"
        self.assertEqual(duty["why"], f"Startup command too long. Check project access and {path}. Keep all restrictions")

    def test_return_during_start(self):
        _, desk = self.whole_role({})

        def change(*args):
            shifts.ask(self.store, "owner@example.com", "alpha", "claude", 1)

        with mock.patch.object(desk, "proof", change), mock.patch.object(desk, "spawn") as spawn:
            spawn.side_effect = AssertionError("started after return")
            with self.assertRaises(shifts.Relieved):
                desk.start()
            spawn.assert_not_called()

    def test_return_before_opening(self):
        _, desk = self.whole_role({})
        desk.row = desk.store.duty()
        place = stand_in.prepare("alpha", 1)

        def return_during_brief(*args):
            shifts.ask(self.store, "owner@example.com", "alpha", "claude", 1)
            return "Start"

        with mock.patch.object(handover, "opening", return_during_brief), mock.patch.object(desk, "say_to") as send:
            with self.assertRaises(shifts.Relieved):
                desk.begin(place, [])
            send.assert_not_called()

    def test_a_misspelt_whole_role_is_no_role(self):
        self.add_project("alpha")
        for full in (None, [], {"read": ["relative"]}, {"writes": []}, {"write": ["relative"]}, {"write": ["/a/../b"]}, {"closed": ["/etc"]}, {"note": 1}, {"read": "/a"}):
            self.lists.write_text(json.dumps({"alpha": {"full": full}}))
            self.assertIsNone(closed.closed("alpha"), full)

    def test_relative_codex_home_resolves_for_connectors_proof_and_spawn(self):
        self.whole_role({})
        cfg = self.codex_home/"config.toml"
        cfg.write_text('[mcp_servers."rel.srv"]\ncommand="x"\n')
        rel = os.path.relpath(self.codex_home, os.getcwd())
        self.assertFalse(Path(rel).is_absolute())

        with mock.patch.dict(os.environ, {"CODEX_HOME": rel}):
            self.assertEqual(stand_in.codex_home(), self.codex_home)
            self.assertEqual(stand_in.settings(), cfg)
            self.assertEqual(stand_in.connectors(), ["rel.srv"])
            desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
            place = stand_in.prepare("alpha", 1)
            ok = subprocess.CompletedProcess([], 0, stdout=f"{place['files']}\n{place['files']}/.git/HEAD\ntried\n")
            with mock.patch.object(stand_in.subprocess, "run", return_value=ok) as run:
                desk.proof(place, desk.flags(place))
            self.assertIn(str(cfg), run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(self.codex_home))

    def test_connectors_reads_system_configs_and_fails_closed(self):
        self.assertEqual(DEFAULT_SYSTEM, (Path("/etc/codex/config.toml"), Path("/etc/codex/managed_config.toml")))
        self.whole_role({})
        (self.codex_home/"config.toml").write_text('[mcp_servers.user_srv]\ncommand="x"\n')
        etc = self.root/"etc-codex"
        etc.mkdir()
        sys_cfg, managed_cfg = etc/"config.toml", etc/"managed_config.toml"
        sys_cfg.write_text('[mcp_servers."sys.srv"]\ncommand="x"\n')
        managed_cfg.write_text('[mcp_servers."managed = srv"]\ncommand="x"\n')

        with mock.patch.object(stand_in, "SYSTEM_SETTINGS", (sys_cfg, managed_cfg)):
            self.assertEqual(stand_in.connectors(), ["managed = srv", "sys.srv", "user_srv"])
            desk = stand_in.StandIn("alpha", shifts.Seated(self.db_path, "alpha"))
            args = desk.flags(stand_in.prepare("alpha", 1))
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
                with mock.patch.object(windows.shutil, "which", return_value=str(shared)):
                    got = windows.closed_options("alpha", task)["config"]["permissions"][windows.PROFILE]["filesystem"]
                self.assertEqual(got.get(str(shared)), "read", shared)
                self.assertNotIn(str(self.home/".local"), got, shared)
                self.assertNotIn(str(self.home/".local/share"), got, shared)
                self.assertNotIn(str(self.home), got, shared)
                self.assertNotIn(str(self.home.parent), got, shared)
            for dedicated, expected in ((nvm_node, nvm_node.parents[1]), (linked_node, nvm_node.parents[1]),
                                        (asdf_shim, asdf_shim.parents[1]), (mise_shim, mise_shim.parents[1])):
                with mock.patch.object(windows.shutil, "which", return_value=str(dedicated)):
                    got = windows.closed_options("alpha", task)["config"]["permissions"][windows.PROFILE]["filesystem"]
                self.assertEqual(got.get(str(expected)), "read", dedicated)
                self.assertNotIn(str(self.home/".local"), got, dedicated)
                self.assertNotIn(str(self.home/".local/share"), got, dedicated)

    def test_old_worktree_git_pointers_are_checked_on_handover(self):
        self.add_project()
        place = self.legacy()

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
        self.lists.write_text('{"alpha":{"full":{}}}')
        place = stand_in.prepare("alpha", desk.row["id"])
        box = {"networkAccess": True}
        good = {"thread": {"id": "thr-1"}, "model": "gpt-5", "reasoningEffort": "high",
                "activePermissionProfile": {"id": stand_in.FULL}, "approvalPolicy": "never", "sandbox": box}

        relaxed = (
            {**good, "activePermissionProfile": {"id": "other"}},
            {**good, "activePermissionProfile": None},
            {**good, "approvalPolicy": "on-request"},
            {**good, "sandbox": {"networkAccess": False}},
            {**good, "sandbox": {}},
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
        self.lists.write_text(json.dumps({"alpha": {"full": {}}}))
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
            {"id": 4, "error": {"code": -32601, "message": "not available under this project's access limits"}},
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
