"""Upload filename cleaning and saving."""
import base64
from email.message import Message
import io
from pathlib import Path
import re
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ground

from controller import gateway, uploads
from hub.store import SCHEMA, Problem, Store


class UploadTests(unittest.TestCase):
    def test_retry_after_a_cut_or_lost_receipt(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/"test.sqlite3")
        gate = gateway.Gateway(lambda body: iter([dict(thread="one", state="idle")]))
        ticket = gate.status("owner")["ticket"]

        def post(body, key, *, check=False, actor="owner", name="movie.mp4"):
            headers = Message()
            for field, value in {"Content-Type": "application/octet-stream", "Content-Length": "0" if check else "10",
                                 "X-Ticket": ticket, "X-Name": name, "X-Upload": key}.items():
                headers[field] = value
            if check:
                headers["X-Check"] = "1"
            page = Mock(headers=headers, actor=actor, rfile=io.BytesIO(body))
            page.server.store = store
            page.entrance.return_value = gate
            gateway.OwnerHandler.upload(page)
            return page.reply.call_args.args

        data = b"0123456789"
        for n in range(1, 11):
            key = f"10000000-0000-4000-8000-{n:012d}"
            first = post(data[:n], key)
            if n < 10:
                self.assertEqual(first[0], 400)
                self.assertEqual(post(b"", key, check=True), (200, {"missing": True}))
            reply = post(data, key)
            self.assertEqual(reply[0], 200)
            if n == 10:
                self.assertEqual(reply, first)
            self.assertEqual(post(b"", key, check=True), reply)
            self.assertEqual(uploads.path(store, reply[1]).read_bytes(), data)
        self.assertEqual(post(b"", key, check=True, actor="other")[0], 409)
        self.assertEqual(post(b"", key, check=True, name="other")[0], 400)
        self.assertEqual(post(data[::-1], key)[0], 400)
        self.assertEqual(post(data, "invalid")[0], 400)
        self.assertEqual(len(list(uploads.folder(store).glob("*/*"))), 10)
        with store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM uploads").fetchone()[0], 10)

    def test_file_would_exceed_limit_with_space_still_free(self):
        store = self.drafts(["kept.pdf"])
        with store.db() as db:
            db.execute("UPDATE uploads SET size=?", (uploads.QUOTA-10,))
            uploads.check_space(db, 10)
            with self.assertRaises(Problem) as error:
                uploads.check_space(db, 11)
            self.assertEqual(error.exception.status, 413)
            self.assertRegex(str(error.exception), r"would exceed 20 GB|\u5c06\u8d85\u8fc7 20")
            self.assertEqual(db.execute("SELECT size FROM uploads").fetchone()[0], uploads.QUOTA-10)

    def drafts(self, names):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        store = SimpleNamespace(path=root/"hub.sqlite3", db=lambda *args: db)
        for index, name in enumerate(names, 1):
            ident = f"{index:016x}"
            file = uploads.folder(store)/ident/name
            file.parent.mkdir(parents=True)
            file.write_bytes(b"x")
            db.execute("INSERT INTO uploads(id,seat,name,size,sha256,at) VALUES(?,'host',?,1,'',1)", (ident, name))
        db.commit()
        return store

    def test_only_expired_drafts_lose_their_files(self):
        store = self.drafts(["sent", "old", "fresh"])
        with store.db(True) as db:
            db.execute("UPDATE uploads SET message=1 WHERE name='sent'")
            db.execute("UPDATE uploads SET at=2 WHERE name='fresh'")
        with patch.object(uploads.time, "time", return_value=uploads.UNSENT+2):
            uploads.prune(store)
        self.assertEqual({p.name for p in uploads.folder(store).glob("*/*")}, {"sent", "fresh"})

    def test_pending_refuses_a_link_or_a_short_file(self):
        store = self.drafts(["draft"])
        ident = "0000000000000001"
        place = uploads.folder(store)/ident/"draft"
        original = store.path.parent/"original"
        place.rename(original)
        ground.link(place, original)
        with self.assertRaises(Problem) as error:
            uploads.pending(store, "host", [ident])
        self.assertEqual(error.exception.status, 409)
        place.unlink()
        place.touch()
        with self.assertRaises(Problem) as error:
            uploads.pending(store, "host", [ident])
        self.assertEqual(error.exception.status, 409)

    def test_prune_does_not_follow_a_moved_folder(self):
        store = self.drafts(["draft"])
        root = uploads.folder(store)
        moved = root.rename(store.path.parent/"moved")
        ground.link(root, moved)
        with self.assertRaises(OSError):
            uploads.prune(store)
        self.assertEqual((moved/"0000000000000001"/"draft").read_bytes(), b"x")
        with store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM uploads").fetchone()[0], 1)

    def test_save_refuses_a_linked_folder(self):
        store = self.drafts([])
        moved = store.path.parent/"moved"
        moved.mkdir()
        ground.link(uploads.folder(store), moved)
        with self.assertRaises(OSError):
            uploads.save(store, "host", "draft", 1, io.BytesIO(b"x"))
        self.assertEqual(list(moved.iterdir()), [])

    def test_files_keep_the_owners_order(self):
        store = self.drafts(["a", "b"])
        rows = uploads.pending(store, "host", ["0000000000000002", "0000000000000001"])
        self.assertEqual([r["name"] for r in rows], ["b", "a"])
        for count, status in ((3, 409), (11, 400)):
            with self.assertRaises(Problem) as error:
                uploads.pending(store, "host", [f"{n:016x}" for n in range(1, count+1)])
            self.assertEqual(error.exception.status, status)

    def test_clean_handles_dot_names_and_windows_rules_unconditionally(self):
        cases = (
            (". ..", "file"),
            (". .", "file"),
            (" . . . ", "file"),
            ("...", "file"),
            (". .a.b", "a.b"),
            (". .env", "env"),
            ('a:b*c?d"e<f>g|h/i\\j.txt', "a_b_c_d_e_f_g_h_i_j.txt"),
            ("report.", "report"),
            ("report. ", "report"),
            ("CON.txt", "_CON.txt"),
            (". CON.txt", "_CON.txt"),
            ("CON . .txt", "_CON.txt"),
            ("con.tar.gz", "_con.tar.gz"),
            ("NUL.", "_NUL"),
            ("COM\u00b9.log", "_COM\u00b9.log"),
            ("a"*159+"..!@#", "a"*159),
            ("CON"+" "*200+".txt", "_CON.txt"),
            ("archive.tar.gz", "archive.tar.gz"),
            ("photo (1).png", "photo (1).png"),
        )
        for given, expected in cases:
            self.assertEqual(uploads.clean(given), expected, given)

    def test_save_stores_dot_and_windows_filenames(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/"hub.sqlite3")
        for name in (". ..", ". .", ". .a.b", "CON.txt", 'a:b?.txt', "report."):
            row = uploads.save(store, "host", name, 4, io.BytesIO(b"data"))
            saved = uploads.path(store, row)
            self.assertTrue(saved.is_file(), name)
            self.assertEqual(saved.read_bytes(), b"data")
            self.assertNotIn(row["name"], (".", ".."))
            self.assertFalse(row["name"].startswith("."))
            self.assertFalse(row["name"].endswith("."))

    def test_shown_requires_dot_for_raster_extension(self):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/"hub.sqlite3")
        for name in ("png", "jpg", "jpeg", "webp", "PNG", "WEBP", ".png", ".jpg", ".jpeg", ".webp"):
            row = uploads.save(store, "host", name, 10, io.BytesIO(b"hello text"))
            with store.db() as db:
                row = dict(db.execute("SELECT * FROM uploads WHERE id=?", (row["id"],)).fetchone())
            self.assertEqual(uploads.shown(store, row), {"name": row["name"], "size": 10, "upload": True}, name)
            stored, = uploads.pending(store, "host", [row["id"]])
            self.assertEqual(uploads.content(store, stored), ("text/plain", b"hello text"), name)
        pic = uploads.save(store, "host", "photo.png", len(png), io.BytesIO(png))
        self.assertEqual(uploads.shown(store, pic), {"name": "photo.png", "size": len(png), "upload": True, "image": True, "width": 1, "height": 1})
        for name in ("a.jpg", "b.JPEG", "c.webp"):
            row = uploads.save(store, "host", name, 4, io.BytesIO(b"data"))
            self.assertTrue(uploads.shown(store, row).get("image"), name)


class CodexTextTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/"hub.sqlite3")

    def picked(self, *pairs):
        ids = [uploads.save(self.store, "host", name, len(data), io.BytesIO(data))["id"] for name, data in pairs]
        return uploads.pending(self.store, "host", ids)

    def test_pending_markdown_keeps_unicode_order_and_boundaries(self):
        first = "# \u7ed3\u8bba\r\n\n"+("Compare \u4f60 and \u6211.\n"*620)
        self.assertGreater(len(first.encode()), 11000)
        rows = self.picked(("client \u6587\u6863.MD", first.encode()), ("table.csv", b"value\n23\n"))
        self.picked(("other.txt", b"Other upload"))
        sent, states = uploads.codex_parts(self.store, rows[::-1])
        self.assertEqual(states, ("text", "text"))
        self.assertTrue(sent.startswith("\n\n"+uploads.CODEX_HEAD))
        self.assertIn("client \u6587\u6863.MD", sent)
        self.assertIn(first, sent)
        self.assertLess(sent.index("value\n23\n"), sent.index("[End attachment 1 "))
        self.assertLess(sent.index("[End attachment 1 "), sent.index(first))
        self.assertNotIn("Other upload", sent)
        self.assertNotIn(str(self.root), sent)
        for row in rows:
            self.assertNotIn(row["id"], sent)
        self.assertEqual(uploads.codex_parts(self.store, []), ("", ()))

    def test_only_current_selected_uploads_and_no_path_inputs(self):
        rows = self.picked(("one.txt", b"first"), ("two.txt", b"second"))
        with patch.object(uploads, "content", side_effect=AssertionError("No file should be read")):
            for change in (dict(seat="other"), dict(message=1), dict(id="../bad"),
                           dict(name="../other.txt"), dict(name="/unrelated.txt")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    uploads.codex_parts(self.store, [rows[0], dict(rows[1], **change)])
        with self.assertRaises(Problem):
            uploads.pending(self.store, "other", [rows[0]["id"]])

    def test_clear_notice_for_each_unsupported_or_changed_file(self):
        rows = self.picked(("slides.pdf", b"fake PDF"), ("invalid.txt", b"n\x00t"), ("invalid.md", b"\xff"),
                           ("modified.txt", b"before"), ("valid.txt", b"user text"))
        uploads.path(self.store, rows[3]).write_bytes(b"change")
        sent, states = uploads.codex_parts(self.store, rows)
        self.assertEqual(states, ("format", "format", "format", "missing", "text"))
        self.assertIn("slides.pdf", sent)
        self.assertNotIn("fake PDF", sent)
        self.assertIn("File missing or changed", sent)
        self.assertNotIn("\nchange\n", sent)
        self.assertIn("user text", sent)

    def test_deleted_and_replaced_files_are_unavailable(self):
        rows = self.picked(("one.txt", b"first text"))
        path = uploads.path(self.store, rows[0])
        path.unlink()
        self.assertEqual(uploads.codex_parts(self.store, rows)[1], ("missing",))
        other = self.root/"outside"
        other.write_bytes(b"first text")
        path.symlink_to(other)
        sent, states = uploads.codex_parts(self.store, rows)
        self.assertNotIn("first text", sent)
        self.assertEqual(states, ("missing",))

    def test_text_limit_is_combined_and_never_splits_a_file(self):
        rows = self.picked(("first.txt", b"first"), ("second.md", b"second"), ("third.txt", b"ok"))
        with patch.object(uploads, "INLINE_BYTES", 7):
            sent, states = uploads.codex_parts(self.store, rows)
        self.assertEqual(states, ("text", "size", "text"))
        self.assertIn("\nfirst\n", sent)
        self.assertNotIn("\nsecond", sent)
        self.assertIn("text limit", sent)
        self.assertIn("\nok\n", sent)

    def test_no_credentials_by_filename_or_payload(self):
        rows = self.picked(("credentials.txt", b"sample one"), (".env.txt", b"sample two"),
                           ("sample.md", b"password = example-only"), ("config.txt", b"example marker"))
        # Use an inert marker in this portable test. The file checker owns the key format.
        with patch.object(uploads, "KEY", re.compile("example marker")):
            sent, states = uploads.codex_parts(self.store, rows)
        self.assertEqual(states, ("sensitive",)*4)
        for marker in ("sample one", "sample two", "example-only", "example marker", "credentials.txt"):
            self.assertNotIn(marker, sent)


if __name__ == "__main__":
    unittest.main()
