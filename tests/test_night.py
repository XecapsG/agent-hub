"""Long runs with a private test database."""
from contextlib import closing
import io
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from controller import seat, temporary, uploads
from hub import client, dashboard, files, machine
from hub.store import Problem, Store


class Night(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")

    def interrupted_commit(self, table):
        connect = sqlite3.connect

        class Interrupted(sqlite3.Connection):
            def __exit__(self, *args):
                changed = self.total_changes
                super().__exit__(*args)
                if changed and self.execute("SELECT 1 FROM "+table).fetchone():
                    raise MemoryError

        return patch("sqlite3.connect", lambda *a, **kw: connect(*a, factory=Interrupted, **kw))

    def test_upload_interrupted_after_commit(self):
        with self.interrupted_commit("uploads"), self.assertRaises(MemoryError):
            uploads.save(self.store, "host", "a.txt", 4, io.BytesIO(b"data"))
        with self.store.db() as db:
            row = db.execute("SELECT * FROM uploads").fetchone()
        self.assertTrue(uploads.intact(self.store, row))

    def test_wallpaper_interrupted_after_commit(self):
        from hub import wallpapers
        from test_wallpapers import body
        with self.interrupted_commit("wallpapers"), self.assertRaises(MemoryError):
            wallpapers.add(self.store, body())
        picture, = wallpapers.own(self.store)
        for suffix in ("-l", "-l-small"):
            self.assertTrue(wallpapers.file(self.store, picture["id"]+suffix))

    def test_queue_forgets_finished_ids_only(self):
        log = seat.Log(self.store)
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(role,text,at,final,delivered) VALUES('owner','a',?,1,?)",
                           [(i, i) for i in range(300)] + [(301, None), (302, None)])
        # A hook in another process has confirmed the first 300.
        log.held.update(range(1, 302))
        self.assertEqual(log.claim()["id"], 302)
        self.assertEqual(len(log._waiting()[1]), 5)  # The chat twice, the time and the two that still wait.
        self.assertIsNone(log.waiting())

    def test_installer_reads_binary_data_and_windows_line_endings(self):
        folder = client.folder(self.store)
        folder.mkdir()
        (folder/"latest.yml").write_bytes(b"version: 1.2.3\r\nsize: 5\r\n")
        setup = folder/client.SETUP
        data = b"MZ\x1a\r\n"
        setup.write_bytes(data)
        self.assertEqual(client.installer(self.store), {"version": "1.2.3", "size": 5})
        file, mime = client.download(self.store, "/client/"+client.SETUP)
        with file:
            self.assertEqual(file.read(), data)
        setup.write_bytes(data[:-1])
        self.assertEqual(client.installer(self.store), {})

    def test_poll_drops_even_a_short_list_of_confirmed_receipts(self):
        log = seat.Log(self.store)
        with self.store.db(True) as db:
            db.executemany("INSERT INTO seat_messages(role,text,at,final,delivered) VALUES('owner','a',?,1,?)",
                           [(i, i) for i in range(40)] + [(41, None)])
        log.held.update(range(1, 42))
        self.assertIsNone(log.claim())
        self.assertEqual(log.held, {41})

    def test_hourly_pass_reuses_only_an_unchanged_verified_day(self):
        sampler = dashboard.Sampler(self.store, {})
        with patch.object(self.store, "_check_backup", wraps=self.store._check_backup) as check:
            for _ in range(24):
                sampler.backup_pass()
            self.assertLessEqual(check.call_count, 2)
            checked = check.call_count
            today = self.store.backup()
            self.assertEqual(check.call_count, checked+1)
        sampler.backup_pass()
        journal = Path(str(today)+"-journal")
        journal.touch()
        with self.assertRaises(sqlite3.DatabaseError):
            sampler.backup_pass()
        journal.unlink()
        sampler.backup_pass()
        today.write_bytes(b"")
        with self.assertRaises(sqlite3.DatabaseError):
            sampler.backup_pass()

    def test_two_uploads_share_the_limit(self):
        def other(size):
            uploads.save(self.store, "host", "b.txt", 4, io.BytesIO(b"keep"))
            return b"late"

        stream = io.BytesIO()
        stream.read = other
        with patch.object(uploads, "QUOTA", 5), self.assertRaises(Problem) as error:
            uploads.save(self.store, "host", "a.txt", 4, stream)
        self.assertEqual(error.exception.status, 413)
        self.assertEqual([p.read_bytes() for p in uploads.folder(self.store).glob("*/*")], [b"keep"])

    def test_upload_sync_error_does_not_publish(self):
        self.check_sync_error(0)

    @unittest.skipIf(machine.WINDOWS, "Windows cannot fsync directories")
    def test_upload_folder_sync_errors_do_not_publish(self):
        for step in range(1, 4):
            self.check_sync_error(step)

    def check_sync_error(self, step):
        with self.subTest(step=step), patch("os.fsync", side_effect=[None]*step+[OSError(28, "full")]):
            with self.assertRaises(OSError):
                uploads.save(self.store, "host", "a.txt", 4, io.BytesIO(b"data"))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM uploads").fetchone()[0], 0)
        self.assertEqual(list(uploads.folder(self.store).iterdir()), [])

    def test_missing_or_empty_hub_with_backups_needs_restore(self):
        kept = self.store.backup()
        for missing in (True, False):
            with self.subTest(missing=missing):
                if missing:
                    self.store.path.unlink()
                else:
                    self.store.path.write_bytes(b"")
                with self.assertRaises(sqlite3.DatabaseError):
                    Store(self.store.path)
                self.assertTrue(kept.is_file())

    def test_restart_after_old_version_enabled_wal(self):
        with self.store.db() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            db.execute("INSERT INTO cache VALUES('saved',1,'42')")
        again = Store(self.store.path)
        self.assertEqual(again.cache("saved"), (1, 42))
        with again.db() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")

    def test_empty_file_while_running_is_not_a_backup(self):
        self.store.path.write_bytes(b"")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup()
        self.assertEqual(list((self.root/"backups").iterdir()), [])

    def test_copy_during_a_write_has_only_committed_rows(self):
        self.store.cache_put("first", 1, "old")
        with sqlite3.connect(self.store.path) as writer:
            self.addCleanup(writer.close)
            writer.execute("UPDATE cache SET at=2 WHERE name='first'")
            writer.execute("INSERT INTO cache VALUES('second',2,'2')")
            copy = self.store.backup()
        self.assertEqual(self.store.cache("second"), (2, 2))
        restored = Store(copy)
        self.assertEqual(restored.cache("first"), (1, "old"))
        self.assertEqual(restored.cache("second"), (None, None))

    def test_bad_index_cannot_replace_the_last_good_copy(self):
        self.store.cache_put("fixtureKey", 1, "value")
        with patch("hub.store.date") as calendar:
            calendar.today.return_value.isoformat.return_value = "2000-01-01"
            kept = self.store.backup(keep=1)
        # Change one of the two keys in the closed file. The pages still parse.
        path = self.store.path
        data = path.read_bytes()
        self.assertEqual(data.count(b"fixtureKey"), 2)
        path.write_bytes(data.replace(b"fixtureKey", b"fixtureBad", 1))
        with self.store.db() as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup(keep=1)
        self.assertEqual(list(kept.parent.iterdir()), [kept])

    def test_existing_copy_must_have_no_device_tables(self):
        today = self.store.backup()
        for table in ("devices", "device_code", "device_home"):
            with self.subTest(table=table), closing(sqlite3.connect(today)) as db:
                db.execute(f"CREATE TABLE {table}(id INTEGER)")
                with self.assertRaises(sqlite3.DatabaseError):
                    self.store.backup()
                db.execute(f"DROP TABLE {table}")

    def test_backup_rejects_orphan_picture(self):
        with self.store.db() as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO seat_files VALUES(42,1,x'00')")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup()
        self.assertEqual(list((self.root/"backups").iterdir()), [])

    def test_daily_name_cannot_point_to_another_copy(self):
        today = self.store.backup()
        other = today.rename(self.root/"manual.sqlite3")
        today.symlink_to(other)
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup()

    def test_daily_copy_with_a_journal_cannot_expire_good_days(self):
        with patch("hub.store.date") as calendar:
            calendar.today.return_value.isoformat.return_value = "2000-01-01"
            kept = self.store.backup()
        today = self.store.backup()
        for suffix in ("-wal", "-journal"):
            journal = Path(str(today)+suffix)
            journal.touch()
            with self.subTest(suffix=suffix), self.assertRaises(sqlite3.DatabaseError):
                self.store.backup(keep=1)
            self.assertTrue(kept.exists())
            journal.unlink()

    def test_old_journals_stay_with_their_copies(self):
        today = self.store.backup()
        good = today.with_name("hub-2000-01-02.sqlite3")
        good.write_bytes(today.read_bytes())
        for day, suffix in (("01", "-wal"), ("03", "-journal")):
            old = today.with_name(f"hub-2000-01-{day}.sqlite3")
            old.write_bytes(today.read_bytes())
            Path(str(old)+suffix).touch()
        self.store.backup(keep=2)
        self.assertEqual(len(list(today.parent.glob("*.sqlite3"))), 4)
        self.assertTrue(good.is_file())

    def test_only_daily_names_count_toward_retention(self):
        folder = self.root/"backups"
        folder.mkdir()
        manual = folder/"hub-test-db-01.sqlite3"
        manual.write_text("keep")
        self.store.backup(keep=1)
        self.assertTrue(manual.is_file())

    def test_bad_existing_day_cannot_expire_a_good_day(self):
        with patch("hub.store.date") as calendar:
            calendar.today.return_value.isoformat.return_value = "2000-01-01"
            kept = self.store.backup()
        today = self.store.backup()
        today.write_bytes(b"")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup(keep=1)
        self.assertTrue(kept.exists())

    @unittest.skipIf(machine.WINDOWS, "Windows cannot fsync directories")
    def test_sync_the_new_name_before_expiring_an_old_day(self):
        with patch("hub.store.date") as calendar:
            calendar.today.return_value.isoformat.return_value = "2000-01-01"
            kept = self.store.backup()
        with patch("os.fsync", side_effect=[None, OSError(28, "full")]), self.assertRaises(OSError):
            self.store.backup(keep=1)
        self.assertTrue(kept.exists())

    @unittest.skipIf(machine.WINDOWS, "Windows cannot fsync directories")
    def test_first_backup_directory_full(self):
        with patch("os.fsync", side_effect=[None, OSError(28, "full")]), self.assertRaises(OSError):
            self.store.backup()
        with patch("os.fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.store.backup()
        self.assertTrue(self.store.backup().is_file())

    def test_second_writer_cannot_clear_a_live_part(self):
        def during_sync(fd):
            with patch("os.fsync"), self.assertRaises(BlockingIOError):
                self.store.backup()

        with patch("os.fsync", side_effect=during_sync):
            self.assertTrue(self.store.backup().is_file())

    def test_backup_survives_clock_correction(self):
        from datetime import date
        with patch("hub.store.date") as calendar:
            for day in range(1, 8):
                calendar.today.return_value = date(2030, 1, day)
                newest = self.store.backup()
            calendar.today.return_value = date(2029, 12, 31)
            today = self.store.backup()
            self.assertTrue(today.is_file())
            self.assertTrue(newest.is_file())
            self.assertEqual(len(list(today.parent.glob("*.sqlite3"))), 7)
            with patch("os.fsync", side_effect=AssertionError("copied twice")):
                self.assertEqual(self.store.backup(), today)


class Workers(unittest.TestCase):
    def test_long_poll_runs_once_after_sleep(self):
        sampler = dashboard.Sampler(None, {})
        calls, waits = [], []
        with patch("hub.machine.up", return_value=100) as boot:
            def sample():
                calls.append(boot.return_value)
                if len(calls) == 2:
                    sampler.stop.set()

            def wait(seconds):
                waits.append(seconds)
                boot.return_value += 8*3600+seconds
                return sampler.stop.is_set()

            sampler.stop.wait = wait
            sampler.loop(sample, 300)
        self.assertLessEqual(calls[1]-calls[0]-8*3600, 60)
        self.assertEqual(len(waits), 1)

    def test_outage_logs_once_and_rearms(self):
        sampler = dashboard.Sampler(None, {})
        calls = []

        def sample():
            calls.append(1)
            if len(calls) == 101:
                return
            if len(calls) == 102:
                sampler.stop.set()
            raise OSError(28, "full")

        with patch.object(dashboard.logging, "exception") as logged:
            sampler.loop(sample, 0)
        self.assertEqual(len(calls), 102)
        self.assertEqual(logged.call_count, 2)

    def test_files_retry_after_thread_shortage(self):
        cache = files.Kept()
        with patch("threading.Thread.start", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            cache.get("list", lambda: 1)
        self.assertEqual(cache.get("list", lambda: 2, patience=1)[1:], (2, False))

    def test_no_queue_without_a_worker(self):
        with patch.object(temporary, "_spawner_queue", None):
            with patch("threading.Thread.start", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                temporary._spawn(lambda: None)
            self.assertIsNone(temporary._spawner_queue)

    def test_failed_reader_closes_its_new_child(self):
        child = Mock()
        child.poll.return_value = None
        with patch("threading.Thread.start", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            temporary.PipeClient(child)
        child.terminate.assert_called_once()
        child.wait.assert_called_once()
        child.stdin.close.assert_called_once()
        child.stdout.close.assert_called_once()

    def test_failed_timer_can_be_scheduled_again(self):
        rooms = temporary.Consultations()
        rooms.rooms["one"] = temporary.Room("test", 0, dirty=True)
        with patch("threading.Timer.start", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            rooms.schedule()
        with patch("threading.Timer.start") as start:
            rooms.schedule()
            start.assert_called_once()
