"""Adding, furnishing and opening project workspaces without systemd or a live AI."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from controller import desk, seat, setup, workspaces
from hub import collaboration, engines
from hub.store import Problem, Store
from hub.targets import BUILT_IN, TARGETS, Target


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.projects = self.root/"projects"
        self.projects.mkdir()
        self.store = Store(self.root/"hub.sqlite3")
        self.cfg = {"project_root": str(self.projects), "home": str(self.projects), "exclude": [], "projects": {},
                    "address": "http://127.0.0.1:8190", "sign_in": "device", "owners": ["me"]}
        self.enterContext(TARGETS.attached(self.store, self.projects))
        self.enterContext(patch.object(seat, "LOCKS", self.root/"locks"))
        self.enterContext(patch.object(seat, "pin", lambda target: self.root/"seats"/target/"session"))
        self.enterContext(patch.object(desk, "folder", lambda root: self.root/"claude"/Path(root).name))

    def submit(self, title, folder, fresh=True, purpose=None):
        model, effort = engines.DEFAULT
        return workspaces.submit(self.store, self.cfg, "owner", {
            "title": title, "folder": folder, "fresh": fresh, "purpose": purpose or "Build "+title,
            "model": model, "effort": effort}, asked=True)["id"]

    def test_project_brief_disk_full(self):
        ident = self.submit("Kestrel", "kestrel-ws")
        note = seat.pin(ident).with_name("first.md")
        write = Path.write_text

        def full(path, text, **options):
            if path == note:
                path.write_bytes(b"partial\xc3")
                raise OSError(28, "full")
            return write(path, text, **options)

        with patch.object(Path, "write_text", full), patch("os.replace", side_effect=OSError(28, "full")), self.assertRaises(Problem):
            workspaces.furnish(self.store, self.cfg, ident)
        workspaces.furnish(self.store, self.cfg, ident)
        self.assertIn("Kestrel", note.read_text())

    def test_quiet_pin_disk_full(self):
        ident = self.submit("Kestrel", "kestrel-ws")
        workspaces.furnish(self.store, self.cfg, ident)
        pin = seat.pin(ident)
        old = pin.read_text()
        session = desk.folder(self.projects/"kestrel-ws")/(old+".jsonl")
        session.parent.mkdir(parents=True)
        session.touch()
        write = Path.write_text

        def full(path, text, **options):
            if path == pin:
                write(path, "")
                raise OSError(28, "full")
            return write(path, text, **options)

        row = workspaces.find(self.store, ident)
        with patch.object(Path, "write_text", full), patch("os.replace", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            workspaces.prepare(self.store, self.cfg, row, lambda _: None)
        self.assertEqual(pin.read_text(), old)
        workspaces.prepare(self.store, self.cfg, row, lambda _: None)
        self.assertEqual(len(pin.read_text()), 36)
        self.assertNotEqual(pin.read_text(), old)

    def test_opening_a_quiet_project_clears_quiet_and_answers(self):
        ident = self.submit("Kestrel", "kestrel-ws", purpose="I will say so in my first message.")
        workspaces.furnish(self.store, self.cfg, ident)
        old_sid = seat.pin(ident).read_text().strip()
        jsonl = desk.folder(self.projects/"kestrel-ws")/(old_sid+".jsonl")
        jsonl.parent.mkdir(parents=True, exist_ok=True)
        jsonl.write_text("")
        workspaces.close_project(self.store, ident, say=lambda _: None, run=lambda *_: 0)
        self.assertTrue(seat.pin(ident).with_name("quiet").exists())
        # Resubmitting the closed quiet project with a new title and purpose must refresh first.md on reopen.
        self.assertEqual(self.submit("Kestrel Two", "kestrel-ws", fresh=False, purpose="Build a weather radar."), ident)

        def fake_run(*args):
            if args[0] == "enable":
                # A real Desk only introduces itself and answers when quiet is gone (Desk.start).
                if not desk.Desk(ident, self.store).quiet():
                    seat.Log(self.store, ident).add("agent", "Ready.")
            return 0

        workspaces.open_project(self.store, self.cfg, ident, say=lambda _: None, run=fake_run, patience=0, poll=0)
        self.assertEqual(workspaces.find(self.store, ident)["state"], "open")
        self.assertFalse(seat.pin(ident).with_name("quiet").exists())
        self.assertFalse(seat.pin(ident).with_name("again.md").exists())
        self.assertNotEqual(seat.pin(ident).read_text().strip(), old_sid)
        first = seat.pin(ident).with_name("first.md").read_text()
        self.assertIn("Kestrel Two", first)
        self.assertIn("Build a weather radar.", first)
        self.assertNotIn("I will say so in my first message.", first)

        # A quiet project that already had conversation keeps its session and gets again.md when reopened.
        spoken = self.submit("Heron", "heron-ws")
        workspaces.furnish(self.store, self.cfg, spoken)
        kept_sid = seat.pin(spoken).read_text().strip()
        kept_jsonl = desk.folder(self.projects/"heron-ws")/(kept_sid+".jsonl")
        kept_jsonl.parent.mkdir(parents=True, exist_ok=True)
        kept_jsonl.write_text("{}\n")
        seat.Log(self.store, spoken).add("agent", "Earlier answer.")
        workspaces.close_project(self.store, spoken, say=lambda _: None, run=lambda *_: 0)

        def fake_resume(*args):
            if args[0] == "enable" and not desk.Desk(spoken, self.store).quiet():
                seat.Log(self.store, spoken).add("agent", "Back.")
            return 0

        workspaces.open_project(self.store, self.cfg, spoken, say=lambda _: None, run=fake_resume, patience=0, poll=0)
        self.assertEqual(seat.pin(spoken).read_text().strip(), kept_sid)
        self.assertTrue(seat.pin(spoken).with_name("again.md").exists())
        self.assertFalse(seat.pin(spoken).with_name("quiet").exists())

    def test_reopening_an_alive_quiet_project_does_not_wait_for_an_answer(self):
        ident = self.submit("Finch", "finch-ws")
        workspaces.furnish(self.store, self.cfg, ident)
        old_sid = seat.pin(ident).read_text().strip()
        jsonl = desk.folder(self.projects/"finch-ws")/(old_sid+".jsonl")
        jsonl.parent.mkdir(parents=True, exist_ok=True)
        jsonl.write_text("")
        calls, notes = [], []
        with patch.object(seat, "alive", return_value=True):
            workspaces.open_project(self.store, self.cfg, ident, say=notes.append,
                                    run=lambda *args: (calls.append(args), 0)[1], patience=0, poll=0)
        self.assertEqual(calls, [])
        self.assertEqual(seat.pin(ident).read_text().strip(), old_sid)
        self.assertTrue(seat.pin(ident).with_name("quiet").exists())
        self.assertEqual(workspaces.find(self.store, ident)["state"], "open")

    def test_furnish_failure_marks_failed_and_setup_stops_cleanly(self):
        folder = self.projects/"broken-ws"
        board = folder/collaboration.BOARD
        board.parent.mkdir(parents=True)
        board.write_text("{not json")
        ident = self.submit("Broken", "broken-ws", fresh=False)

        with self.assertRaises(Problem):
            workspaces.furnish(self.store, self.cfg, ident)
        row = workspaces.find(self.store, ident)
        self.assertEqual(row["state"], "failed")
        self.assertIn("Existing file format invalid", row["note"])
        self.assertNotIn(ident, TARGETS)
        # Resubmitting the folder works again once the row is no longer wedged in opening.
        self.assertEqual(self.submit("Broken", "broken-ws", fresh=False), ident)

        out = io.StringIO()
        with (patch.object(setup, "furnished", return_value=True),
              patch.object(setup, "answers", return_value=True),
              redirect_stdout(out)):
            with self.assertRaises(setup.Stop) as first:
                setup.begin(self.store, self.cfg, services=False, ready=True)
            self.assertIn("Existing file format invalid", str(first.exception))
            self.assertEqual(workspaces.find(self.store, ident)["state"], "failed")
            # Re-running setup does not print a false checkmark for the failed project.
            out.seek(0)
            out.truncate(0)
            with self.assertRaises(setup.Stop):
                setup.begin(self.store, self.cfg, services=False, ready=True)
            self.assertNotIn("✓ Broken", out.getvalue())

            # Once the board is fixed, setup finishes cleanly.
            board.write_text(json.dumps({"tasks": [], "events": []}))
            setup.begin(self.store, self.cfg, services=False, ready=True)
            self.assertEqual(workspaces.find(self.store, ident)["state"], "open")
            self.assertTrue(TARGETS[ident].ready)

    def test_setup_stops_cleanly_when_furnishing_a_builtin_workspace_fails(self):
        folder = self.projects/"linked-ws"
        folder.mkdir()
        (folder/collaboration.BOARD).parent.symlink_to(self.projects)
        fake = Target("linked", "controller", "Linked controller", "Linked", folder)
        with (patch.dict(BUILT_IN, {"linked": fake}),
              patch.object(setup, "controllers", return_value=[fake]),
              patch.object(setup, "yes", return_value=True),
              redirect_stdout(io.StringIO()),
              self.assertRaises(setup.Stop)):
            setup.begin(self.store, self.cfg, services=False, ready=True)

    def test_quietly_rolls_back_when_service_exits_after_acquiring_lock(self):
        # Briefly holds the lock during start, then exits before the stability check finishes.
        calls, sleeps = [], []
        run = lambda *args: (calls.append(args), 0)[1]
        states = iter([False, True, False, False])
        with (patch.object(seat, "alive", side_effect=lambda _: next(states, False)),
              patch.object(workspaces, "waits"),
              patch.object(workspaces.time, "sleep", side_effect=sleeps.append)):
            with self.assertRaises(Problem):
                workspaces.quietly("host", lambda _: None, run, patience=5, settle=1)
        self.assertEqual(sleeps, [1])
        self.assertIn(("disable", "--now", workspaces.unit("host")), calls)

        # Lock stays held, but systemd says the unit is not active.
        calls2 = []
        run2 = lambda *args: (calls2.append(args), 3 if args[:1] == ("is-active",) else 0)[1]
        states2 = iter([False, True, True, False])
        with (patch.object(seat, "alive", side_effect=lambda _: next(states2, False)),
              patch.object(workspaces, "waits"),
              patch.object(workspaces.time, "sleep")):
            with self.assertRaises(Problem):
                workspaces.quietly("host", lambda _: None, run2, patience=5, settle=1)
        self.assertIn(("is-active", "--quiet", workspaces.unit("host")), calls2)
        self.assertIn(("disable", "--now", workspaces.unit("host")), calls2)

        # Stays alive and active: succeeds without disabling.
        calls3 = []
        run3 = lambda *args: (calls3.append(args), 0)[1]
        states3 = iter([False, True, True])
        with (patch.object(seat, "alive", side_effect=lambda _: next(states3, True)),
              patch.object(workspaces, "waits"),
              patch.object(workspaces.time, "sleep")):
            workspaces.quietly("host", lambda _: None, run3, patience=5, settle=1)
        self.assertIn(("is-active", "--quiet", workspaces.unit("host")), calls3)
        self.assertNotIn(("disable", "--now", workspaces.unit("host")), calls3)

        # open_project(quiet=True) marks the project failed instead of open when the service dies right after lock acquisition.
        ident = self.submit("Swift", "swift-ws")
        proj_calls = []
        proj_run = lambda *args: (proj_calls.append(args), 0)[1]
        proj_states = iter([False, False, True])
        with (patch.object(seat, "alive", side_effect=lambda _: next(proj_states, False)),
              patch.object(workspaces.time, "sleep")):
            with self.assertRaises(Problem):
                workspaces.open_project(self.store, self.cfg, ident, say=lambda _: None, run=proj_run, quiet=True)
        self.assertEqual(workspaces.find(self.store, ident)["state"], "failed")
        self.assertIn(("disable", "--now", workspaces.unit(ident)), proj_calls)

    def test_open_and_close_project_without_systemd(self):
        def missing(*args):
            raise FileNotFoundError("systemctl")

        for label, no_systemd in (("missing", missing), ("inactive", lambda *args: 1)):
            with self.subTest(mode=label):
                ident = self.submit(f"NoSys {label}", f"nosys-{label}")
                notes = []
                workspaces.open_project(self.store, self.cfg, ident, say=notes.append, run=no_systemd)
                self.assertEqual(workspaces.find(self.store, ident)["state"], "open")
                self.assertTrue((self.projects/f"nosys-{label}"/collaboration.BOARD).is_file())
                self.assertTrue(seat.pin(ident).is_file())
                self.assertFalse(seat.pin(ident).with_name("quiet").exists())
                self.assertTrue(any(f"-m controller.desk {ident}" in line for line in notes), notes)
                self.assertFalse(any("Stopped, and no longer starts with the computer" in line for line in notes), notes)

                # While the manual controller.desk process holds the lock, close refuses and stop returns False immediately.
                with patch.object(seat, "alive", return_value=True), patch.object(workspaces.time, "sleep", side_effect=AssertionError("slept")):
                    self.assertFalse(workspaces.stop(ident, no_systemd))
                    with self.assertRaises(Problem) as exc:
                        workspaces.close_project(self.store, ident, say=lambda _: None, run=no_systemd)
                self.assertIn("Workspace not closed", str(exc.exception))
                self.assertEqual(workspaces.find(self.store, ident)["state"], "open")

                # Once the manual process is stopped, stop and close succeed cleanly.
                self.assertTrue(workspaces.stop(ident, no_systemd))
                closed = []
                workspaces.close_project(self.store, ident, say=closed.append, run=no_systemd)
                self.assertEqual(workspaces.find(self.store, ident)["state"], "closed")
                self.assertFalse(any("Stopped, and no longer starts with the computer" in line for line in closed), closed)

                # A failed project can also be closed without systemd.
                workspaces.mark(self.store, ident, state="failed", note="earlier error")
                workspaces.close_project(self.store, ident, say=lambda _: None, run=no_systemd)
                self.assertEqual(workspaces.find(self.store, ident)["state"], "closed")

                # Quiet open without systemd sets the quiet marker and prints the manual command.
                qid = self.submit(f"Quiet {label}", f"quiet-{label}")
                qnotes = []
                workspaces.open_project(self.store, self.cfg, qid, say=qnotes.append, run=no_systemd, quiet=True)
                self.assertEqual(workspaces.find(self.store, qid)["state"], "open")
                self.assertTrue(seat.pin(qid).with_name("quiet").exists())
                self.assertTrue(any(f"-m controller.desk {qid}" in line for line in qnotes), qnotes)

        # Losing the service connection after the first probe is not a successful close.
        probes = iter([0, 1])
        def lost(*args):
            return next(probes) if args == ("show-environment",) else 1
        with self.assertRaises(Problem):
            workspaces.close_project(self.store, qid, say=qnotes.append, run=lost)
        self.assertEqual(workspaces.find(self.store, qid)["state"], "open")

        # With systemd available, a failed stop rollback does not print a false "Stopped" line.
        fid = self.submit("Broken Unit", "broken-unit")
        fnotes = []
        broken_systemd = lambda *args: 0 if args == ("show-environment",) else 1
        with self.assertRaises(Problem):
            workspaces.open_project(self.store, self.cfg, fid, say=fnotes.append, run=broken_systemd)
        self.assertEqual(workspaces.find(self.store, fid)["state"], "failed")
        self.assertFalse(any("Stopped, and no longer starts with the computer" in line for line in fnotes), fnotes)


if __name__ == "__main__":
    unittest.main()
