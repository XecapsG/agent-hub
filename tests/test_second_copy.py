import unittest
from hub import machine

if machine.WINDOWS:
    raise unittest.SkipTest("Linux backup jobs require systemd and POSIX file locks")

import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from hub import cloud, dashboard, health  # cloud takes the home folder when it loads. In a test that could be a scratch one.
from hub.store import Store

ROOT = Path(__file__).resolve().parents[1]


class Drill(unittest.TestCase):
    def test_five_recoveries_in_a_disposable_home(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        scratch = home/"scratch"
        scratch.mkdir()
        # An accidental import of the installation settings would fail on this checkout.
        for name in ("hub", "ops", "tools", "config"):
            (home/name).mkdir()
        for path in (ROOT/"hub").glob("*.py"):
            shutil.copyfile(path, home/"hub"/path.name)
        for name in ("ops/second_copy.py", "ops/cloud_copy.py", "tools/restore_drill.py"):
            shutil.copyfile(ROOT/name, home/name)
        (home/"config/hub.json").write_text("invalid")
        original = home/"data/hub.sqlite3"
        original.parent.mkdir()
        original.write_bytes(b"leave alone")
        env = dict(HOME=str(home), TMPDIR=str(scratch), GIT_DIR=str(home/"elsewhere"), PATH="/usr/bin:/bin")
        done = subprocess.run(["/usr/bin/python3", "-I", "-B", home/"tools/restore_drill.py"],
                              cwd=home, env=env, text=True, capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([line for line in done.stdout.splitlines() if line.startswith("PASS")],
                         ["PASS deleted", "PASS half written", "PASS database damaged",
                          "PASS one folder missing", "PASS wrong version"])
        self.assertEqual(original.read_bytes(), b"leave alone")
        self.assertFalse((home/"elsewhere").exists())
        self.assertEqual(list(scratch.iterdir()), [])


class Warning(unittest.TestCase):
    def test_off_then_late(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)/"hub.sqlite3")
            self.assertNotIn("second_copy", dashboard.health(store))
            self.assertNotIn("copy_late", health.route(store, []))
            path = Path(folder)/"second-copy.json"
            path.write_text(json.dumps(dict(good=100, days=1, bytes=32, at=110, error="disk")))
            with patch("time.time", return_value=172900):
                self.assertFalse(health.route(store, []).get("copy_late"))
            with patch("time.time", return_value=172901):
                self.assertTrue(health.route(store, [])["copy_late"])
                self.assertEqual(dashboard.health(store)["second_copy"]["days"], 1)
            path.write_text("{")
            self.assertTrue(health.route(store, [])["copy_late"])


class Disk(unittest.TestCase):
    def test_failed_status_sync_keeps_only_last_status(self):
        path = self.disk/"status"
        path.write_text("old")
        with patch.object(self.copy, "sync", side_effect=OSError):
            with self.assertRaises(OSError):
                self.copy.save(path, {"good": 10})
        self.assertEqual(path.read_text(), "old")
        self.assertEqual(list(self.disk.iterdir()), [path])

    def setUp(self):
        from ops import second_copy as copy
        self.copy = copy
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        base = Path(room.name)
        self.root, self.disk, self.units = base/"hub", base/"disk", base/"units"
        self.disk.mkdir(mode=0o700)
        self.units.mkdir()
        (self.units/"agents-hub.service").write_text("unit")
        for name in ("data/backups", "data/uploads", "config", "private", ".work/keys"):
            (self.root/name).mkdir(parents=True)
        self.upload = self.root/"data/uploads/file"
        self.upload.write_text("first")
        (self.root/"private/link").symlink_to(self.units)
        (self.root/".work/keys/file").write_text("closed")
        self.db = self.root/"data/backups/hub-2026-01-02.sqlite3"
        with sqlite3.connect(self.db) as db:
            db.execute("create table seat_messages(id)")
        self.db.with_suffix(".part").write_text("unfinished")
        (self.root/"data/hub.sqlite3").write_text("live")
        self.git("init", "-q", "-b", "master")
        self.git("add", "config", "data/uploads/file")
        self.git("-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-qm", "first")
        self.git("branch", "other")
        self.today = date(2026, 1, 3)
        self.enterContext(patch.object(copy, "date", wraps=date)).today.return_value = self.today

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True)

    def run_day(self, n=0):
        return self.copy.backup(self.root, self.disk, self.units, self.today+timedelta(days=n),
                                mounted=lambda root, disk: disk == self.disk and disk != root)

    def test_unsupported_disk_preserves_day(self):
        first = self.run_day()
        sync = self.copy.sync
        def folder_sync(path):
            if Path(path).is_dir() and self.disk in Path(path).parents:
                raise OSError
            sync(path)
        for fault, word in ((patch.object(os, "link", side_effect=OSError), "hard links"),
                            (patch.object(self.copy, "sync", side_effect=folder_sync), "sync")):
            with fault, self.assertRaisesRegex(self.copy.Stop, word):
                self.run_day(1)
            self.assertEqual(list(self.disk.iterdir()), [first])
        self.disk.chmod(0o755)
        with self.assertRaisesRegex(self.copy.Stop, "private"):
            self.run_day(1)
        self.disk.chmod(0o700)
        with patch.object(shutil, "disk_usage", return_value=(100, 99, 1)), self.assertRaisesRegex(self.copy.Stop, "space"):
            self.run_day(1)
        self.copy.verify(first, self.copy.manifest(first)["files"])

    def test_disk_limits_and_paths(self):
        for total, floor in ((10**11, 20*10**9), (10**12, 50*10**9)):
            with patch.object(shutil, "disk_usage", return_value=(total, 0, floor)):
                self.copy.room(self.disk)
                with self.assertRaises(self.copy.Stop):
                    self.copy.room(self.disk, 1)
        alias = self.disk.parent/"alias"
        alias.symlink_to(self.disk)
        self.root.chmod(0o700)
        nested = self.root/"nested"
        nested.mkdir(mode=0o700)
        for path in (alias, nested):
            with self.assertRaises(self.copy.Stop):
                self.copy.destination(self.root, path, lambda *_: True)
        self.disk.chmod(0o702)
        self.assertFalse(self.copy.private_parent(self.disk))

    def test_foreign_owner_and_missing_space(self):
        with patch.object(os, "getuid", return_value=os.getuid()+1):
            other = SimpleNamespace(stat=lambda: SimpleNamespace(st_uid=os.getuid()+1, st_mode=0o700))
            self.assertFalse(self.copy.private_parent(other))
            with patch.object(self.copy, "private_parent", return_value=True), self.assertRaisesRegex(self.copy.Stop, "private"):
                self.copy.destination(self.root, self.disk, lambda *_: True)
        with patch.object(self.copy, "room", side_effect=self.copy.Stop("space")), self.assertRaises(self.copy.Stop):
            self.copy.destination(self.root, self.disk, lambda *_: True)

    def test_prune_keeps_a_day_with_a_missing_file(self):
        day = self.run_day()
        (day/"second_copy.py").unlink()
        with patch.object(self.copy, "keep", return_value=set()):
            self.copy.prune(self.disk, self.today+timedelta(days=1))
        self.assertTrue(day.is_dir())

    def test_stacked_disk_and_virtual_device(self):
        stack = self.disk/"stack"
        (stack/"slaves").mkdir(parents=True)
        self.assertEqual(self.copy.drives(stack), set())
        drive = self.disk/"drive"
        (drive/"slaves").mkdir(parents=True)
        (drive/"device").mkdir()
        (stack/"slaves"/"part").symlink_to(drive)
        self.assertEqual(self.copy.drives(stack), {drive})

    def test_file_and_directory_sync(self):
        dest = self.disk/"file"
        def check(fd):
            self.assertEqual(os.fstat(fd).st_size, self.upload.stat().st_size)
            raise OSError("full")
        with patch.object(os, "fsync", check), self.assertRaises(OSError):
            self.copy.transfer(self.upload, dest)
        with patch.object(os, "fsync", side_effect=[None, OSError("full")]), self.assertRaises(OSError):
            self.copy.save(self.disk/"status", {})

    def test_room_for_files_and_bundle_but_not_on_rescue(self):
        with patch.object(self.copy, "room", side_effect=self.copy.Stop("space")):
            self.copy.transfer(self.upload, self.disk/"rescued", reserve=False)
            with self.assertRaises(self.copy.Stop):
                self.copy.transfer(self.upload, self.disk/"new")
            with self.assertRaises(self.copy.Stop):
                self.copy.bundle(self.root, self.disk/"bundle")

    def test_changed_private_name_stays_private(self):
        for path in (self.root/"private/uploads/note", self.root/"data/other/note"):
            with self.assertRaisesRegex(self.copy.Stop, r"^Changed twice: private file [0-9a-f]{12}$"):
                self.copy.transfer(path, self.disk/"new")
        pipe = self.disk/"pipe"
        os.mkfifo(pipe)
        with self.assertRaises(self.copy.Stop), self.copy.reader(pipe):
            pass

    def test_same_drive(self):
        drive = self.disk/"drive"
        (drive/"slaves").mkdir(parents=True)
        (drive/"device").mkdir()
        for name in ("p1", "p2"):
            (drive/name).mkdir()
            (drive/name/"partition").touch()
        parts = [self.copy.drives(drive/name) for name in ("p1", "p2")]
        self.assertEqual(parts, [{drive}, {drive}])
        with patch.object(Path, "is_mount", return_value=True), patch.object(self.copy, "drives", side_effect=parts):
            self.assertFalse(self.copy.mounted(self.root, self.disk))

    def test_copy_needs_a_mount_other_than_root(self):
        for mounted in (True, False):
            with (self.subTest(mounted=mounted),
                  patch.object(self.copy, "drives", side_effect=[{"backup"}, {"home"}, {"home"}]),
                  patch.object(Path, "is_mount", autospec=True, side_effect=lambda p: p == Path("/") or mounted and p == self.disk)):
                self.assertEqual(self.copy.mounted(self.root, self.disk), mounted)

    def test_shared_parent(self):
        mount = self.disk/"shared"
        mount.mkdir()
        mount.chmod(0o777)
        folder = mount/"copy"
        folder.mkdir(mode=0o700)
        with self.assertRaisesRegex(self.copy.Stop, "private"):
            self.copy.destination(self.root, folder, lambda *_: True)

    def test_folder_with_trailing_slash_matches_the_timer(self):
        settings = {"copy_folder": str(self.disk)+"/"}
        self.assertEqual(self.copy.configured(self.root, settings), str(self.disk))
        self.assertIs(self.copy.configured(self.root, {"copy_folder": False}), False)

    def test_old_install_reads_the_destination_from_the_copy_command(self):
        unit = self.root/"config/systemd/studio-copy.service"
        unit.parent.mkdir()
        unit.write_text("[Service]\nExecStart=/usr/bin/python3 -m ops.second_copy /srv/copy\n")
        self.assertEqual(self.copy.configured(self.root, {"slug": "studio"}), "/srv/copy")

    def test_off_despite_old_status(self):
        from hub import config
        self.run_day()
        (self.root/"config/hub.json").write_text("{}")
        with patch.object(config, "ROOT", self.root):
            store = SimpleNamespace(path=self.root/"data/hub.sqlite3")
            self.assertIsNone(health.second_copy(store, 0))
            (self.root/"data/second-copy.json").write_text("{")
            self.assertIsNone(health.second_copy(store, 0))

    def test_candidate(self):
        from controller import setup
        line = f"4 3 8:1 / {self.disk} rw - ext4 /dev/sample rw"
        with (patch.object(setup, "ROOT", self.root), patch.object(Path, "read_text", return_value=line),
              patch.object(self.copy, "mounted", return_value=True),
              patch.object(shutil, "disk_usage", return_value=(10**11, 0, 20*10**9)) as space):
            self.assertIsNone(setup.candidate("studio"))
            space.return_value = (10**11, 0, 30*10**9)
            self.assertEqual(setup.candidate("studio"), self.disk/"studio-copy")

    def test_setup_keeps_existing_units_and_reports_timer_failure(self):
        from controller import setup, workspaces
        from hub import names
        data = {"copy_folder": str(self.disk)}
        with (patch.multiple(setup, ROOT=self.root, UNITS=self.units), patch.object(setup, "given", return_value=data),
              patch.object(names, "SLUG", "studio"), patch.object(self.copy, "mounted", return_value=True),
              patch.object(workspaces, "systemctl", return_value=1) as run, patch.object(setup, "write") as write):
            with patch.dict(data, copy_folder="relative"), self.assertRaises(setup.Stop):
                setup.copy_setup()
            unit = self.units/"studio-copy.service"
            unit.write_text("keep")
            with self.assertRaises(setup.Stop):
                setup.copy_setup()
            run.assert_not_called()
            write.assert_not_called()
            unit.unlink()
            with self.assertRaises(setup.Stop):
                setup.copy_setup()
            run.assert_called_once_with("daemon-reload")

    def test_offer(self):
        from controller import setup, workspaces
        from hub import names
        (self.root/"ops").mkdir()
        (self.root/"ops/second_copy.py").touch()
        folder = self.disk/"studio-copy"
        path = self.root/"config/hub.json"
        path.write_text('{"slug":"studio"}')
        with (patch.object(setup.config, "spoken", "en"), patch.object(setup, "ROOT", self.root),
              patch.object(setup, "SETTINGS", path),
              patch.object(setup, "UNITS", self.units), patch.object(names, "SLUG", "studio"),
              patch.object(setup, "candidate", return_value=folder),
              patch.object(self.copy, "mounted", return_value=True),
              patch.object(workspaces, "systemctl", return_value=0) as run,
              patch.object(setup, "yes", return_value=False) as ask, patch.object(setup, "say") as say):
            setup.copy_setup()
            setup.copy_setup()
            ask.assert_called_once()
            run.assert_not_called()
            self.assertFalse(folder.exists())
            path.write_text('{"slug":"studio"}')
            ask.return_value = True
            # The settings fit, but the first unit does not. A rerun must still work.
            sync = os.fsync
            def full(fd):
                if Path(f"/proc/self/fd/{fd}").resolve().parent == self.units:
                    raise OSError("disk full")
                sync(fd)
            with patch.object(os, "fsync", full), self.assertRaises(OSError):
                setup.copy_setup()
            self.assertFalse((self.units/"studio-copy.service").exists())
            run.assert_not_called()
            setup.copy_setup()
            self.assertEqual(setup.given()["copy_folder"], str(folder))
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(FileExistsError):
                setup.write(self.units/"studio-copy.service", "another setup", exclusive=True)
            self.assertIn(str(folder), (self.units/"studio-copy.service").read_text())
            self.assertIn("Persistent=true", (self.units/"studio-copy.timer").read_text())
            run.assert_any_call("enable", "--now", "studio-copy.timer")
            self.run_day()
            with patch("time.time", return_value=int((self.disk/self.today.isoformat()/"manifest.json").stat().st_mtime)+7200):
                setup.copy_check(setup.given())
            self.assertIn("2 h", str(say.call_args_list))
            self.assertNotIn("Check the disk", say.call_args.args[0])
            with patch.object(health, "copy_status", return_value={"error": "disk"}):
                setup.copy_check(setup.given())
                self.assertIn("Check the disk", say.call_args.args[0])
            with patch.object(setup.config, "spoken", "zh"):
                setup.copy_check(setup.given())
                self.assertTrue(any(ord(c) > 127 for c in say.call_args.args[0]))

            run.reset_mock()
            say.reset_mock()
            with patch.object(self.copy, "mounted", return_value=False):
                setup.copy_setup()
                run.assert_not_called()
                self.assertIn("mount", str(say.call_args_list))

    def test_guide(self):
        commands = []
        for name in ("README.md", "README.zh.md"):
            guide = ((ROOT/"docs/public" if (ROOT/"tools/public_copy.py").exists() else ROOT)/name).read_text()
            commands.append(guide.split("<!-- disk restore -->\n```bash\n")[1].split("```")[0])
        self.assertEqual(*commands)
        day = self.run_day()
        home = self.disk.parent/"home"
        home.mkdir()
        subprocess.run(["bash", "-c", commands[0]], cwd=home, env=dict(os.environ, HOME=str(home)),
                       input=f"{self.disk}\n{day.name}\n", text=True, check=True)
        clone = home/"agent-hub"
        self.assertEqual((clone/"data/hub.sqlite3").read_bytes(), self.db.read_bytes())
        self.assertEqual((clone/"data/uploads/file").read_text(), "first")
        self.assertTrue((clone/".work/keys/file").is_file())

    def test_restore_daily_files(self):
        import io
        from controller import seat, uploads
        from empty_db import fresh_store
        from hub import client, wallpapers
        from test_wallpapers import body

        store = fresh_store(self.root/"data/live.sqlite3")
        upload = uploads.save(store, "host", "sample.txt", 5, io.BytesIO(b"first"))
        number = seat.Log(store).add("owner", "sample", attached=[upload["id"]])
        picture = wallpapers.add(store, body())["picture"]["id"]+"-l"
        client.folder(store).mkdir()
        for name, _ in client.FILES.values():
            (client.folder(store)/name).write_text(name)
        extra = ("data/films/movie.webm", "private/rules", seat.pin("host").relative_to(seat.ROOT))
        for name in extra:
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("saved")
        with patch("hub.store.date", wraps=date) as calendar:
            calendar.today.return_value = self.today
            daily = store.backup()

        # Missing or damaged files must stop publication, even a same-size edit to an attachment.
        for path, bad in ((uploads.path(store, upload), b"other"),
                          (wallpapers.folder(store)/(picture+"-small.webp"), b"x")):
            original = path.read_bytes()
            path.unlink()
            with self.assertRaises(self.copy.Stop):
                self.run_day()
            path.write_bytes(bad)
            with self.assertRaises(self.copy.Stop):
                self.run_day()
            path.write_bytes(original)

        into = self.disk.parent/"restored"
        self.copy.restore(self.disk, self.run_day().name, into)
        shutil.copyfile(into/daily.relative_to(self.root), into/"data/hub.sqlite3")
        restored = Store(into/"data/hub.sqlite3")
        with restored.db() as db:
            row, = uploads.of(db, number)
            self.assertEqual(uploads.path(restored, row).read_bytes(), b"first")
        for suffix in ("", "-small"):
            self.assertEqual(wallpapers.file(restored, picture+suffix), wallpapers.file(store, picture+suffix))
        for route, (name, _) in client.FILES.items():
            with client.download(restored, route)[0] as stream:
                self.assertEqual(stream.read().decode(), name)
        for name in extra:
            self.assertEqual((into/name).read_text(), "saved")

    def test_setup_units_follow_the_installed_slug(self):
        from controller import setup, workspaces
        from hub import names
        settings = self.root/"config/hub.json"
        settings.write_text(json.dumps({"slug": "studio", "copy_folder": str(self.disk)}))
        installed = self.units/"systemd/user"
        with patch.multiple(setup, ROOT=self.root, UNITS=installed), patch.object(setup, "yes", return_value=True), \
                patch.object(names, "SLUG", "studio"), patch.object(names, "SEAT", "studio-seat"), \
                patch.object(workspaces, "systemctl", return_value=0), patch("builtins.print"):
            page = setup.units()
        override = installed/(page+".d")/"local.conf"
        override.parent.mkdir()
        override.write_text("[Service]\nCPUWeight=500\n")
        expected = {p.relative_to(installed) for p in installed.rglob("*") if p.is_file()}
        self.assertEqual(len(expected), 3)
        (installed/"other-hub.service").touch()
        # Run the same argument and directory selection as the scheduled job.
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.units)}), patch("sys.argv", ["copy", str(self.disk)]), \
                patch.object(self.copy, "__file__", self.root/"ops/second_copy.py"), patch.object(self.copy, "backup") as backup, patch("os.umask"), patch("os.nice"), \
                patch("os.sched_setaffinity"), patch("subprocess.run"):
            self.copy.main()
        self.units = backup.call_args.args[2]
        self.assertEqual(self.units, installed)
        into = self.disk.parent/"recovered"
        self.copy.restore(self.disk, self.run_day().name, into)
        self.assertEqual((into/"config/hub.json").read_bytes(), settings.read_bytes())
        self.assertEqual({p.relative_to(into/"units") for p in (into/"units").rglob("*") if p.is_file()}, expected)
        for name in expected:
            self.assertEqual((into/"units"/name).read_bytes(), (installed/name).read_bytes())

    def test_journal_appears_during_copy(self):
        items = self.copy.sources(self.root, self.units)
        self.assertEqual(next(items)[1], self.db)
        Path(str(self.db)+"-journal").touch()
        with self.assertRaises(self.copy.Stop):
            list(items)

    def test_no_read_of_a_database_with_a_journal(self):
        Path(str(self.db)+"-wal").touch()
        with self.assertRaises(self.copy.Stop):
            next(self.copy.sources(self.root, self.units))

    def test_timer_respects_the_current_destination(self):
        folder = self.root/"config/hub.json"
        folder.write_text('{"copy_folder":false}')
        with (patch("sys.argv", ["copy", str(self.disk)]), patch.object(self.copy, "__file__", self.root/"ops/second_copy.py"),
              patch("os.umask"), patch("os.nice"), patch("os.sched_setaffinity"), patch("subprocess.run"),
              patch.object(self.copy, "backup") as backup, patch.dict(os.environ, XDG_CONFIG_HOME="relative")):
            self.copy.main()
            backup.assert_not_called()
            folder.write_text(json.dumps({"copy_folder": str(self.disk)}))
            with self.assertRaises(self.copy.Stop):
                self.copy.main()

    def test_bad_unit_prefix_and_linked_units(self):
        settings = self.root/"config/hub.json"
        settings.write_text('{"slug":"bad name"}')
        with self.assertRaises(self.copy.Stop):
            list(self.copy.sources(self.root, self.units))
        settings.write_text("{}")
        (self.root/"config/systemd").symlink_to(self.units)
        with self.assertRaises(self.copy.Stop):
            list(self.copy.sources(self.root, self.units))

    def test_daily_with_journal_cannot_publish(self):
        # The recovery guide refuses this file. A WAL can contain the last committed rows.
        with sqlite3.connect(self.db) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO seat_messages VALUES(1)")
            db.commit()
            self.assertTrue(Path(str(self.db)+"-wal").stat().st_size)
            with self.assertRaises(self.copy.Stop):
                self.run_day()
        self.assertFalse(list(self.disk.iterdir()))

    def test_stalled_daily_job_cannot_refresh_health(self):
        self.db.rename(self.db.with_name("hub-2025-12-30.sqlite3"))
        with self.assertRaises(self.copy.Stop):
            self.run_day()
        self.assertFalse(list(self.disk.iterdir()))
        self.assertFalse(json.loads((self.root/"data/second-copy.json").read_text())["good"])

    def test_day(self):
        day = self.run_day()
        self.assertFalse((day/"private/link").exists())
        self.assertFalse((day/"data/hub.sqlite3").exists())
        self.assertEqual((day/"units/agents-hub.service").read_text(), "unit")
        self.assertEqual((day/".work/keys/file").stat().st_mode & 0o777, 0o600)
        self.assertEqual(list((day/"data/backups").iterdir()), [day/"data/backups"/self.db.name])
        # Checking the same day again makes no newer copy, so its age stays.
        os.utime(day/"manifest.json", (1000, 1000))
        self.assertEqual(self.run_day(), day)
        self.assertEqual(json.loads((self.root/"data/second-copy.json").read_text())["good"], 1000)

    def test_clock_correction_keeps_the_current_database(self):
        future = self.db.with_name("hub-2026-01-04.sqlite3")
        shutil.copyfile(self.db, future)
        files = dict(self.copy.sources(self.root, self.units))
        self.assertEqual(files.get("data/backups/"+self.db.name), self.db)
        self.db.unlink()
        with self.assertRaises(self.copy.Stop):
            dict(self.copy.sources(self.root, self.units))

    def test_guards(self):
        with self.assertRaises(self.copy.Stop):
            self.copy.backup(self.root, self.disk, self.units, self.today)
        self.disk.chmod(0o755)
        with self.assertRaises(self.copy.Stop):
            self.run_day()
        self.disk.chmod(0o700)
        with patch("shutil.disk_usage", return_value=(10**12, 0, 30*10**9)):
            with self.assertRaises(self.copy.Stop):
                self.run_day()
        with patch("shutil.disk_usage", return_value=(10**11, 0, 19*10**9)):
            with self.assertRaises(self.copy.Stop):
                self.run_day()
        fd = os.open(self.disk, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.run_day()
        finally:
            os.close(fd)

    def test_changes(self):
        a = self.run_day()/"data/uploads/file"
        b = self.run_day(1)/"data/uploads/file"
        self.assertTrue(a.samefile(b))
        self.upload.write_text("other")
        c = self.run_day(2)/"data/uploads/file"
        self.assertFalse(a.samefile(c))
        self.assertEqual(a.read_text(), "first")
        self.db.write_text("broken")
        with self.assertRaises(self.copy.Stop):
            self.run_day(3)
        self.assertFalse((self.disk/"2026-01-06").exists())
        self.assertEqual(c.read_text(), "other")
        self.assertTrue(json.loads((self.root/"data/second-copy.json").read_text())["good"])

    def test_future_day_does_not_push_out_a_recent_day(self):
        future = self.run_day(16)
        recent = [self.run_day(n) for n in range(2, 16)]
        self.assertTrue(future.is_dir())
        self.assertEqual(sum(path.is_dir() for path in recent), 14)

    def test_publish_syncs_tree_before_pruning(self):
        synced = []
        def sync(path):
            p = Path(path)
            if p.is_dir() and p.is_relative_to(self.disk):
                synced.append(p)
        with patch.object(self.copy, "sync", sync), patch.object(self.copy, "prune"):
            day = self.run_day()
        self.assertEqual(synced[-1], self.disk)
        self.assertEqual(synced[-2].name, day.name)
        self.assertIn(synced[-2]/"data/uploads", synced[:-2])
        (day/"data/uploads/file").write_text("wrong")
        with self.assertRaises(self.copy.Stop):
            self.run_day()

    def test_unfinished_day_stays_in_place(self):
        day = self.disk/self.today.isoformat()
        day.mkdir()
        with self.assertRaises(self.copy.Stop):
            self.run_day()
        self.assertEqual(list(day.iterdir()), [])

    def test_bad_index_cannot_pass_verification(self):
        with sqlite3.connect(self.db) as db:
            db.execute("create unique index ids on seat_messages(id)")
            db.execute("insert into seat_messages values('fixtureKey')")
        self.db.write_bytes(self.db.read_bytes().replace(b"fixtureKey", b"fixtureBad", 1))
        with self.assertRaisesRegex(self.copy.Stop, "Bad daily database"):
            self.run_day()

    def test_restore_outside_disk_only(self):
        day = self.run_day()
        with self.assertRaises(self.copy.Stop):
            self.copy.restore(self.disk, day.name, self.disk/"other")
        into = self.disk.parent/"rescued"
        with patch.object(self.copy, "verify", side_effect=self.copy.Stop("bad")), self.assertRaises(self.copy.Stop):
            self.copy.restore(self.disk, day.name, into)
        self.assertFalse(into.exists())
        with patch.object(self.copy, "sync", wraps=self.copy.sync) as sync:
            self.copy.restore(self.disk, day.name, into)
        self.assertEqual(sync.call_args.args, (into.parent,))
        self.assertEqual(self.copy.manifest(into, day.name), self.copy.manifest(day))

    def test_manifest_and_required_files(self):
        day = self.run_day()
        data = self.copy.manifest(day)
        for change in (dict(day="2001-01-01"), dict(format="other"), dict(files=[])):
            self.copy.save(day/"manifest.json", data | change)
            with self.assertRaises(self.copy.Stop):
                self.copy.manifest(day)
        files = data["files"]
        with self.assertRaises(self.copy.Stop):
            self.copy.verify(day, files | {"missing": [1, "digest"]})
        other = self.db.with_name("hub-2000-01-01.sqlite3").name
        extra = day/"data/backups"/other
        shutil.copyfile(self.db, extra)
        with self.assertRaises(self.copy.Stop):
            self.copy.verify(day, files | {"data/backups/"+other: self.copy.measure(extra)})
        extra.unlink()
        (day/"second_copy.py").unlink()
        del files["second_copy.py"]
        with self.assertRaises(self.copy.Stop):
            self.copy.verify(day, files)

    def test_prune_keeps_changed_days(self):
        day = self.run_day()
        path = day/"data/uploads/file"
        with patch.object(self.copy, "keep", return_value=set()):
            path.write_text("other")
            self.copy.prune(self.disk, self.today+timedelta(days=1))
            self.assertEqual(path.read_text(), "other")
            path.write_text("first")
            extra = day/"empty"
            extra.mkdir()
            self.copy.prune(self.disk, self.today+timedelta(days=1))
            self.assertTrue(extra.is_dir())
            extra.rmdir()
            self.copy.prune(self.disk, self.today)
            self.assertTrue(day.is_dir())
            expired = self.disk/(".expired-"+day.name)
            expired.mkdir()
            self.copy.prune(self.disk, self.today+timedelta(days=1))
            self.assertTrue(day.is_dir())

    def test_bad_git_exit_and_last_allowed_day(self):
        self.db.rename(self.db.with_name("hub-2026-01-01.sqlite3"))
        self.assertTrue(list(self.copy.sources(self.root, self.units)))
        with patch.object(self.copy, "GIT", ["/usr/bin/false"]), self.assertRaises(self.copy.Stop):
            self.copy.bundle(self.root, self.disk/"bundle")

    def test_retention(self):
        dates = [self.today-timedelta(days=n) for n in range(500)]
        keep = self.copy.keep(dates)
        self.assertTrue(set(dates[:14]) <= keep)
        self.assertEqual(len({d.isocalendar()[:2] for d in keep if d in dates[:50]}), 8)
        self.assertEqual(len({(d.year, d.month) for d in keep}), 12)
        first = self.run_day()
        foreign = self.disk/"2020-01-01"
        shutil.copytree(first, foreign)
        extra = first/"unrelated"
        extra.touch()
        for n in range(1, 18):
            self.run_day(n)
        self.assertTrue(extra.exists())
        self.assertTrue(foreign.exists())
        self.assertFalse((self.disk/"2026-01-05").exists())

    def test_restore(self):
        day = self.run_day()
        into = self.disk.parent/"empty"
        into.mkdir()
        self.copy.restore(self.disk, day.name, into)
        self.assertEqual((into/"data/uploads/file").read_text(), "first")
        self.assertEqual((into/"data/backups"/self.db.name).read_bytes(), self.db.read_bytes())
        with self.assertRaises(self.copy.Stop):
            self.copy.restore(self.disk, day.name, into)
        with self.assertRaises(self.copy.Stop):
            self.copy.restore(self.disk, "../hub", into.parent/"other")
        (day/"data/uploads/file").write_text("wrong")
        with self.assertRaises(self.copy.Stop):
            self.copy.restore(self.disk, day.name, into.parent/"other")
        self.assertFalse((into.parent/"other").exists())

    def test_standalone(self):
        day = self.run_day()
        into = self.disk.parent/"rescue"
        shutil.rmtree(self.root)
        subprocess.run(["/usr/bin/python3", "-I", "-B", day/"second_copy.py", self.disk,
                        "--restore", day.name, into], check=True)
        clone = into.parent/"new"
        subprocess.run(["git", "clone", "-q", "-b", "master", into/"hub.bundle", clone], check=True)
        subprocess.run(["git", "-C", clone, "rev-parse", "--verify", "origin/other"], check=True)
        self.assertEqual((clone/"data/uploads/file").read_text(), "first")
        shutil.copyfile(into/"data/backups"/self.db.name, clone/"data/hub.sqlite3")
        with sqlite3.connect(clone/"data/hub.sqlite3") as db:
            self.assertEqual(db.execute("select count(*) from seat_messages").fetchone(), (0,))

    def test_retry(self):
        dest = self.disk/"out"
        stream = self.copy.stream
        def changing(src, *args, **kwargs):
            record = stream(src, *args, **kwargs)
            self.upload.write_text(self.upload.read_text()+"!")
            return record
        with patch.object(self.copy, "stream", changing):
            with self.assertRaisesRegex(self.copy.Stop, "Changed twice: file"):
                self.copy.transfer(self.upload, dest)
        self.assertFalse(dest.exists())
        self.assertEqual(self.upload.read_text(), "first!!")

    def test_interruption_and_newest(self):
        older = self.db.with_name("hub-2026-01-01.sqlite3")
        older.write_text("old")
        first = self.run_day()
        with patch.object(self.copy, "bundle", side_effect=OSError("private data")):
            with self.assertRaisesRegex(self.copy.Stop, "^OSError$"):
                self.run_day(1)
        self.assertEqual([first], list(self.disk.iterdir()))
        self.assertNotIn("private data", (self.root/"data/second-copy.json").read_text())
        self.assertTrue(self.run_day(1).is_dir())
        self.copy.restore(self.disk, first.name, self.disk.parent/"saved")

    def test_refuse_links_and_signins(self):
        (self.root/"data/wallpapers").symlink_to(self.units)
        with self.assertRaises(self.copy.Stop):
            self.run_day()
        (self.root/"data/wallpapers").unlink()
        with sqlite3.connect(self.db) as db:
            db.execute("create table devices(id)")
        with self.assertRaises(self.copy.Stop):
            self.run_day()
        self.assertEqual(list(self.disk.iterdir()), [])

    def test_a_folder_on_the_way_need_not_be_listed(self):
        # Under the service even "/" cannot be opened for reading, only passed.
        way = self.disk.parent/"way"
        way.mkdir()
        (way/"file").write_text("words")
        way.chmod(0o311)
        self.addCleanup(way.chmod, 0o700)
        with self.copy.reader(way/"file") as f:
            self.assertEqual(f.read(), b"words")
        (self.disk.parent/"link").symlink_to(way)
        with self.assertRaises(OSError), self.copy.reader(self.disk.parent/"link"/"file"):
            pass

    @unittest.skipUnless((ROOT/"private").is_dir() or (ROOT/"config/systemd").exists(), "Private services only")
    def test_units(self):
        from configparser import ConfigParser
        from shlex import split
        from controller import desk
        from demo.__main__ import arguments
        from ops import cloud_copy

        def unit(name):
            path = ROOT/"config/systemd"/(cloud.SLUG+"-"+name)
            config = ConfigParser(interpolation=None, strict=name != "seat@.service")  # Two Environment lines.
            config.read_string(path.read_text())
            return config

        def service(name):
            section = unit(name+".service")["Service"]
            self.assertEqual(section["WorkingDirectory"], "%h/"+cloud.SLUG+"-hub")
            return section, split(section["ExecStart"])

        for name, hour in (("copy", "11:30"), ("cloud", "13:00")):
            timer = unit(name+".timer")
            target = cloud.SLUG+"-"+name+".service"
            self.assertEqual(timer["Timer"].get("Unit", target), target)
            self.assertTrue(timer.getboolean("Timer", "Persistent"))
            self.assertEqual(timer["Timer"]["OnCalendar"], f"*-*-* {hour}:00 UTC")
            self.assertEqual(timer["Install"]["WantedBy"], "timers.target")
            job, command = service(name)
            self.assertEqual(split(job["ExecStartPre"]), ["/usr/bin/python3", "-I", "-B", "-c",
                                                          "import time; time.sleep(max(0, 75 - time.monotonic()))"])
            self.assertEqual(job["Type"], "oneshot")
            self.assertEqual(job["ProtectSystem"], "strict")
            self.assertEqual(job["CPUQuota"], "100%")
            self.assertEqual(job["MemoryMax"], "2G")
            self.assertIn("TimeoutStartSec", job)
            writable = {Path(p.lstrip("-").replace("%h", str(Path.home()))) for p in job["ReadWritePaths"].split()}
            self.assertEqual(len(writable), len(job["ReadWritePaths"].split()))
            if name == "copy":
                self.assertEqual(writable, {cloud_copy.DISK, Path.home()/(cloud.SLUG+"-hub")/"data"})
                self.assertEqual(command, ["/usr/bin/python3", "-I", "-B", str(Path(self.copy.__file__).relative_to(ROOT)), str(cloud_copy.DISK)])
            else:
                self.assertEqual(writable, {cloud_copy.DISK, cloud_copy.REPO, cloud.HOME})
                self.assertEqual(command, ["/usr/bin/python3", "-s", "-E", "-B", "-m", cloud_copy.__name__])
                self.assertIn(cloud.SLUG+"-copy.service", unit("cloud.service")["Unit"]["After"].split())

        seat, command = service("seat@")
        self.assertEqual(seat["Restart"], "on-failure")
        self.assertEqual(command, ["/usr/bin/python3", "-B", "-m", desk.__name__, "%i"])
        with patch.object(desk, "missing", return_value=""), patch.object(desk, "work") as work, \
                patch.dict(os.environ, {cloud.SLUG.upper()+"_SEAT": ""}), patch("sys.argv", [command[-2], "host"]):
            self.assertEqual(desk.main(), 0)
            work.assert_called_once_with("host", desk.Desk, desk.anew)
        demo, command = service("demo")
        self.assertEqual(demo["Restart"], "always")
        self.assertEqual(command[:2], [demo["WorkingDirectory"]+"/bin/hub", "demo"])
        self.assertTrue(os.access(ROOT/"bin/hub", os.X_OK))
        self.assertTrue(arguments(command[2:]).owners)
        speech, command = service("speech")
        self.assertEqual(speech["Restart"], "on-failure")
        self.assertEqual(command, [speech["WorkingDirectory"]+"/.work/speech/venv/bin/python", "-I", "-B", "controller/speech_engine.py"])
        self.assertTrue((ROOT/command[-1]).is_file())
        # The recognizer must bind the same installation socket as its client.
        engine = (ROOT/command[-1]).read_text()
        self.assertIn("from controller.speech import PROMPT, SOCKET", engine)
        self.assertNotRegex(engine, r"(?m)^SOCKET *=")

    def test_damaged_previous_file(self):
        prior = self.run_day()/"data/uploads/file"
        prior.write_text("wrong")
        new = self.run_day(1)/"data/uploads/file"
        self.assertEqual(new.read_text(), "first")
        self.assertEqual(prior.read_text(), "wrong")

    def test_truncated_bundle(self):
        self.enterContext(patch("os.fsync"))
        self.enterContext(patch("time.sleep"))
        day = self.run_day()
        bundle = day/"hub.bundle"
        bundle.write_bytes(bundle.read_bytes()[:-20])
        files = self.copy.manifest(day)["files"]
        files["hub.bundle"] = self.copy.measure(bundle)
        with self.assertRaisesRegex(self.copy.Stop, "Invalid Git bundle"):
            self.copy.verify(day, files)

    def test_bad_old_record(self):
        self.enterContext(patch("os.fsync"))
        self.enterContext(patch("time.sleep"))
        prior, dest = self.disk/"old", self.disk/"new"
        prior.write_text("other")
        self.copy.transfer(self.upload, dest, (prior, []))
        self.assertEqual(dest.read_text(), "first")
        self.assertEqual(prior.read_text(), "other")

    def test_nested_holds(self):
        path = self.root/".work/seats/project/hold"
        path.parent.mkdir(parents=True)
        path.write_text("hold")
        self.assertEqual(dict(self.copy.sources(self.root, self.units))[".work/seats/project/hold"], path)

    def test_unlisted_link(self):
        (self.disk/"link").symlink_to(self.upload)
        with self.assertRaisesRegex(self.copy.Stop, "Unexpected link"):
            self.copy.inventory(self.disk)

    def test_recent_days_in_same_week(self):
        dates = [date(2026, 1, 20)-timedelta(days=n) for n in range(14)]
        self.assertEqual(self.copy.keep(dates), set(dates))
