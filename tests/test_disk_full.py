"""Disk pressure with a private database and no sockets."""
import errno
import io
from email.message import Message
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from controller import gateway, seat
from hub.config import english
from hub.store import Store


class Full(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")

    def test_send(self):
        log = seat.Log(self.store)
        payload = dict(text="a"*16000, said="b"*16000, request="one")
        connect = sqlite3.connect

        def capped(*args, **kw):
            db = connect(*args, **kw)
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={pages}")
            return db

        with patch("sqlite3.connect", capped), self.assertRaises(sqlite3.OperationalError) as caught:
            log.add("owner", payload["text"], said=payload["said"])
        self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        failure = seat.failed(caught.exception, payload)
        self.assertFalse(failure["attempted"])
        self.assertNotIn("locked", failure)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM seat_messages").fetchone()[0], 0)
        self.assertTrue(log.add("owner", payload["text"], said=payload["said"]))
        self.assertIn("disk is full", english(failure["error"]))

    def test_upload(self):
        page = Mock(actor="owner", rfile=io.BytesIO(b"ok"), headers=Message())
        for key, value in [("Content-Type", "application/octet-stream"), ("Content-Length", "2"),
                           ("X-Name", "note"), ("X-Ticket", "test")]:
            page.headers[key] = value
        page.entrance.return_value.upload.side_effect = OSError(errno.ENOSPC, "full")
        gateway.OwnerHandler.upload(page)
        status, data = page.reply.call_args.args
        self.assertEqual(status, 503)
        self.assertIn("disk is full", english(data["error"]))

    def test_decision(self):
        page = Mock(path="/controller/decide", headers=Message(), rfile=io.BytesIO(b"{}"))
        page.headers["Content-Type"] = "application/json"
        page.headers["Content-Length"] = "2"
        failure = sqlite3.OperationalError()
        failure.sqlite_errorcode = sqlite3.SQLITE_FULL
        with patch.object(gateway.asks, "decide", side_effect=failure):
            gateway.OwnerHandler.answer_post(page)
        status, data = page.reply.call_args.args
        self.assertEqual(status, 503)
        self.assertIn("disk is full", english(data["error"]))

    def test_background_writes_leave_space_for_chat(self):
        from hub import dashboard, thumbnails
        sampler = dashboard.Sampler(self.store, {})
        with patch("shutil.disk_usage") as usage, patch.object(thumbnails, "collect") as collect:
            usage.return_value.free = self.store.path.stat().st_size + 4096
            sampler.preview_pass()
            with self.subTest(job="preview"):
                collect.assert_not_called()
            with self.subTest(job="backup"), self.assertRaises(OSError) as caught:
                sampler.backup_pass()
            self.assertFalse(list((self.root/"backups").iterdir()))
            self.assertEqual(caught.exception.errno, errno.ENOSPC)
        sampler.backup_pass()
        self.assertTrue(self.store.backup().is_file())

    def test_forecast(self):
        from hub import storage, morning
        day = 86400
        gb = 10**9
        start = 1800000000

        def sample(i, free):
            now = start + i*day
            folders = [dict(name="archive", bytes=900*gb), dict(name="renders", bytes=(1+i*100)*gb),
                       dict(name=".env", bytes=(1+i*200)*gb)]
            self.store.size_put("lab", str(i), now, (901+i*100)*gb, folders)
            disk = dict(path="/", total=5000*gb, used=(5000-free)*gb, free=free*gb)
            data = dict(projects=[dict(name="lab")], storage=dict(disks=[disk]))
            with self.store.db(True) as db:
                storage.measure(db, data, now)
            self.store.cache_put("overview", now, data)
            return disk

        def publish(i):
            now = start+i*day
            with patch.dict(morning.SETTINGS, morning={"at": "08:00", "zone": "UTC"}):
                with self.store.db(True):
                    report = morning.text(self.store, morning.hour(now)[1], now, ([], []))
            return [row["leader"] for row in morning.rows(report) if row["kind"] == "disk"]

        for i in range(8):
            disk = sample(i, 1700-100*i)
            self.assertEqual(disk["warning"], i > 3)
        self.assertEqual((disk["daily"], disk["days"]), (100*gb, 10))
        self.assertTrue(storage.warnings(self.store, start+7*day, day="preview"))
        with self.assertRaises(RuntimeError), self.store.db(True):
            self.assertTrue(storage.warnings(self.store, start+7*day, day="aborted"))
            raise RuntimeError("report interrupted")
        with self.subTest(reason="folder"):
            self.assertEqual(publish(7), ["lab/renders"])
        sample(8, 900)
        self.store = Store(self.store.path)
        with self.subTest(reason="repeat"):
            self.assertEqual(publish(8), [])
            self.assertEqual(storage.warnings(self.store, start+8*day, day="next"), [])
        self.assertTrue(storage.warnings(self.store, start+8*day))
        self.assertFalse(sample(9, 2000)["warning"])
        self.assertFalse(sample(10, 400)["warning"])  # The sudden swing rules out a date.
        self.assertEqual(publish(10), [])

    def test_picture_waits_without_ending_the_terminal(self):
        from controller import terminal
        term = terminal.Terminal("host", self.store, run=Mock())
        term.report = Mock()
        term.screen = Mock(return_value="")
        term.until = Mock(return_value=True)
        number = term.log.add("owner", "picture", [b"test"])
        with (patch.object(terminal.hook, "catch_up"), patch.object(terminal, "field", side_effect=lambda _: term.typed[1] if term.typed else ""),
              patch.object(terminal.contexts, "live", return_value={"busy": True}),
              patch.object(terminal.media, "mime", return_value="image/png"),
              patch.object(seat, "INBOX", self.root/"pictures")):
            with patch.object(Path, "write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
                term.step(0)
            term.run_tool.assert_not_called()
            self.assertEqual(term.log.waiting(), number)
            term.step(0)
            self.assertEqual((seat.INBOX/f"host-{number}-0.png").read_bytes(), b"test")
            self.assertEqual(sum("send-keys" in c.args[0] for c in term.run_tool.call_args_list), 1)
