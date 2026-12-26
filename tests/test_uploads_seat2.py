"""Upload filename cleaning and saving."""
import base64
import io
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ground

from controller import uploads
from hub.store import SCHEMA, Problem, Store


class UploadTests(unittest.TestCase):
    def test_file_would_exceed_limit_with_space_still_free(self):
        store = self.drafts(["kept.pdf"])
        with store.db() as db:
            db.execute("UPDATE uploads SET size=?", (uploads.QUOTA-10,))
            uploads.check_space(db, 10)
            with self.assertRaises(Problem) as error:
                uploads.check_space(db, 11)
            self.assertEqual(error.exception.status, 413)
            self.assertRegex(str(error.exception), r"would exceed|\u4f1a\u8d85\u8fc7")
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


if __name__ == "__main__":
    unittest.main()
