"""Pictures in daily databases and on disk. Only temporary stores."""
from datetime import date, timedelta
from hashlib import sha256
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from hub import machine
if machine.WINDOWS:
    raise unittest.SkipTest("There the database keeps the pictures itself")

from controller import media
from controller.seat import Log
from hub import asks, move_pictures, reports, shifts
from hub.store import Store
from ops import second_copy as second


class Pictures(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))/"data"
        self.store = Store(self.root/"hub.sqlite3")
        self.log = Log(self.store)

    def test_one_file_across_reports_questions_and_chat(self):
        before = self.store.path.stat().st_size
        data = b"picture"*100000
        digest = sha256(data).hexdigest()
        picture = dict(name="a.png", mime="image/png", data=data, preview=b"thumb",
                       width=8, height=8, sha256=digest)
        with patch.object(reports, "gather", return_value=[picture]):
            report = reports.add(self.store, {}, "test", "host", "Ready", "Done", link="usage")["id"]
            question = asks.add(self.store, {}, "test", "host", "Which?", complete=True)["id"]
        msg = self.log.add("owner", "Read", [data], ref="send/one")
        for table, number in (("report_pictures", report), ("ask_pictures", question)):
            self.assertEqual(reports.image(self.store, table, number, 0, False), ("image/png", data))
            self.assertEqual(reports.image(self.store, table, number, 0, True), ("image/png", b"thumb"))
        self.assertEqual(self.log.image(msg, 0), data)
        self.assertEqual(self.log.heads(msg), [data[:media.HEAD]])
        self.assertIsNone(Log(self.store, "other").image(msg, 0))
        self.assertTrue(self.log.repeated("one", "Read", [data])["accepted"])
        self.assertTrue(self.log.repeated("one", "Read", [b"other"])["already"])
        self.assertEqual(self.log.claim()["files"], [(0, data)])
        copy = self.store.backup()
        self.assertLess(copy.stat().st_size-before, len(data))
        self.assertEqual({f.name for f in (self.root/"objects").iterdir()}, {digest, sha256(b"thumb").hexdigest()})
        self.assertTrue((copy.parent/"objects"/digest).samefile(self.root/"objects"/digest))
        self.assertEqual(Log(Store(copy)).image(msg, 0), data)

    def test_a_chat_with_an_older_program_gets_the_bytes_until_its_next_start(self):
        def kept(number):
            with self.store.db() as db:
                return db.execute("SELECT typeof(data) FROM seat_files WHERE message=?", (number,)).fetchone()[0]
        first = self.log.add("owner", "One", [b"picture"])
        self.store.cache_put(shifts.ABLE+"host", 100.25, shifts.PIPES)  # What every program before this one notes at its start.
        old = self.log.add("owner", "Two", [b"picture"])
        self.store.cache_put(shifts.FILED+"host", 200.5, True)
        self.store.cache_put(shifts.ABLE+"host", 200.5, shifts.PIPES)
        new = self.log.add("owner", "Three", [b"picture"])
        self.store.cache_put(shifts.ABLE+"host", 300.5, shifts.PIPES)  # The former version came back.
        back = self.log.add("owner", "Four", [b"picture"])
        self.assertEqual([kept(n) for n in (first, old, new, back)], ["text", "blob", "text", "blob"])
        self.assertEqual({self.log.image(n, 0) for n in (first, old, new, back)}, {b"picture"})

    def legacy(self, copies=32768):
        data = b"original"*copies
        digest = sha256(data).hexdigest()
        with self.store.db(True) as db:
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES('host','t','s','[]','',1,'test','id')")
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor) VALUES('host','Which?','[]','[]',1,'test')")
            for table, preview in (("report_pictures", b"small"), ("ask_pictures", None)):
                db.execute(f"INSERT INTO {table} VALUES(1,0,'a.jpg','image/jpeg',?,8,8,?,?)", (digest, data, preview))
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('owner','First',1,1)")
            db.execute("INSERT INTO seat_files VALUES(1,0,?)", (data,))
            db.execute("INSERT INTO seat_files VALUES(1,1,?)", (digest.encode(),))
        return data

    def check_old(self, data):
        self.assertEqual(reports.image(self.store, "report_pictures", 1, 0, True), ("image/png", b"small"))
        self.assertEqual(reports.image(self.store, "ask_pictures", 1, 0, True), ("image/jpeg", data))
        self.assertEqual(reports.image(self.store, "report_pictures", 1, 0, False), ("image/jpeg", data))
        self.assertEqual(self.log.image(1, 0), data)
        self.assertEqual(self.log.image(1, 1), sha256(data).hexdigest().encode())

    def test_only_the_manual_command_moves_old_rows(self):
        data = self.legacy()
        self.store = Store(self.store.path)
        self.check_old(data)
        before = self.store.path.read_bytes()
        self.assertEqual(move_pictures.run(self.store.path), (5, len(data)*3+69))
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse((self.root/"objects").exists())
        copy = self.store.backup()
        n = self.log.add("owner", "Second", [data])
        with patch.object(move_pictures, "DATABASE", self.store.path), patch("sys.argv", ["move_pictures", "--move"]):
            move_pictures.main()
        self.assertEqual(move_pictures.run(self.store.path, move=True), (0, 0))
        self.assertLess(self.store.path.stat().st_size, len(before)-len(data)*2)
        self.check_old(data)
        self.assertEqual(self.log.image(n, 0), data)
        self.assertEqual(len(list((self.root/"objects").iterdir())), 3)
        self.assertEqual(Log(Store(copy)).image(1, 0), data)

    def test_exit_before_and_after_commit(self):
        data = self.legacy(262144)  # Spill changed pages to disk before commit.
        for statement, inline in (("COMMIT", 5), ("VACUUM", 0)):
            pid = os.fork()
            if not pid:
                try:
                    connect = sqlite3.connect

                    def watched(*args, **kwargs):
                        db = connect(*args, **kwargs)
                        db.execute("PRAGMA cache_size=64")
                        db.set_trace_callback(lambda sql: os._exit(77) if sql == statement else None)
                        return db

                    with patch("sqlite3.connect", watched):
                        move_pictures.run(self.store.path, move=True)
                finally:
                    os._exit(2)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 77)
            if inline:
                journal = self.store.path.with_name("hub.sqlite3-journal")
                self.assertGreater(journal.stat().st_size, len(data))
            self.store = Store(self.store.path)
            self.assertEqual(move_pictures.run(self.store.path)[0], inline)
            self.check_old(data)
        before = self.store.path.stat().st_size
        self.assertEqual(move_pictures.run(self.store.path, move=True), (0, 0))
        self.assertLess(self.store.path.stat().st_size, before)
        self.check_old(data)

    def test_move_refuses_a_busy_or_damaged_source(self):
        data = self.legacy()
        with self.store.db(True) as db:
            with self.assertRaises(sqlite3.OperationalError):
                move_pictures.run(self.store.path, move=True)
            db.execute("UPDATE ask_pictures SET sha256='bad'")
        with self.assertRaises(sqlite3.DatabaseError):
            move_pictures.run(self.store.path, move=True)
        self.check_old(data)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT typeof(data) FROM report_pictures").fetchone()[0], "blob")

    def test_failed_sync_and_bad_existing_object_leave_inline_bytes(self):
        data = self.legacy()
        with patch("os.fsync", side_effect=[None, None, OSError(28, "full")]), self.assertRaises(OSError):
            move_pictures.run(self.store.path, move=True)
        self.check_old(data)
        path = self.root/"objects"/sha256(data).hexdigest()
        path.write_bytes(b"bad")
        with self.assertRaises(OSError):
            move_pictures.run(self.store.path, move=True)
        self.assertEqual(path.read_bytes(), b"bad")
        self.check_old(data)
        with patch("os.fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.log.add("owner", "Test", [b"new"])
        self.assertEqual(self.log.newest(), 1)

    def test_corrupt_picture_cannot_be_sent_or_backed_up(self):
        with patch("hub.store.date") as clock:
            clock.today.return_value = date.today()-timedelta(days=1)
            old = self.store.backup()
        number = self.log.add("owner", "Test", [b"old"])
        path = self.root/"objects"/sha256(b"old").hexdigest()
        path.write_bytes(b"bad")
        with self.assertRaises(OSError):
            self.log.image(number, 0)
        self.assertIsNone(self.log.claim())
        self.assertEqual(self.log.handed(), [])
        self.assertEqual(self.log.waiting(), number)
        with self.assertRaises(OSError):
            self.store.backup(keep=1)
        self.assertEqual(list(old.parent.glob("*.sqlite3")), [old])
        self.assertFalse((old.parent/"objects"/path.name).exists())

    def test_scheduled_check_tracks_files_beside_the_database(self):
        self.log.add("owner", "See", [b"photo"])
        copy = self.store.backup(scheduled=True)
        self.store.backup(scheduled=True)
        path, = (copy.parent/"objects").iterdir()
        path.rename(self.root/"saved")
        self.store.backup(scheduled=True)
        self.assertTrue(path.is_file())
        self.store.backup(scheduled=True)
        path.write_bytes(b"other")
        with self.assertRaises(OSError):
            self.store.backup(scheduled=True)

    def test_a_lost_name_leaves_the_daily_picture_intact(self):
        self.log.add("owner", "See", [b"photo"])
        copy = self.store.backup()
        path, = (self.root/"objects").iterdir()
        path.rename(self.root/"saved")
        self.assertEqual(self.store.backup(), copy)
        self.assertEqual(Log(Store(copy)).image(1, 0), b"photo")
        (copy.parent/"objects"/path.name).write_bytes(b"other")
        with self.assertRaises(OSError):
            self.store.backup()

    def test_no_picture_paths_or_links_from_rows(self):
        number = self.log.add("owner", "Test", [b"one"])
        folder = self.root/"objects"
        path, = folder.iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        saved = path.rename(self.root/"saved")
        path.symlink_to(saved)
        with self.assertRaises(OSError):
            self.log.image(number, 0)
        self.assertEqual(self.log.heads(number), [b""])
        with self.assertRaises(OSError):
            self.log.add("owner", "Again", [b"one"])
        with self.store.db(True) as db:
            db.execute("UPDATE seat_files SET data='../saved'")
        with self.assertRaises(OSError):
            self.log.image(number, 0)
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.backup()
        self.assertEqual(saved.read_bytes(), b"one")

    def test_second_disk_shares_and_restores_only_the_day(self):
        data = self.legacy()
        move_pictures.run(self.store.path, move=True)
        copy = self.store.backup()
        (copy.parent/"objects"/("f"*64)).write_bytes(b"stray")
        self.log.add("owner", "Later", [b"later"])
        hub = self.root.parent
        disk = hub/"disk"
        disk.mkdir()
        (hub/"config").mkdir()

        def bundle(root, dest):
            dest.write_bytes(b"fixture")
            return second.measure(dest)

        # No Git repository or real second disk.
        self.enterContext(patch.object(second, "bundle", bundle))
        self.enterContext(patch.object(second, "room"))
        self.enterContext(patch.object(second.subprocess, "run")).return_value.returncode = 0
        first = second.publish(hub, disk, self.root/"units", date.today(), None)
        last = second.publish(hub, disk, self.root/"units", date.today()+timedelta(days=1), first)
        name = "data/objects/"+sha256(data).hexdigest()
        self.assertTrue((first/name).samefile(last/name))
        self.assertEqual(len(list((last/"data/objects").iterdir())), 3)
        into = self.root/"restored"
        second.restore(disk, last.name, into)
        shutil.copyfile(into/"data/backups"/copy.name, into/"data/hub.sqlite3")
        self.store = Store(into/"data/hub.sqlite3")
        self.log = Log(self.store)
        self.check_old(data)
        # Restoring this morning's copy also brings back the day used by the next disk job.
        pinned = self.store.backup().parent/"objects"/sha256(data).hexdigest()
        self.assertTrue(pinned.samefile(into/name))
        files = second.manifest(last)["files"]
        (last/name).write_bytes(b"bad")
        files[name] = second.measure(last/name)
        with self.assertRaises(second.Stop):
            second.verify(last, files)
