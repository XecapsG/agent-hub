"""Upload filename cleaning and saving."""
import io
from pathlib import Path
import tempfile
import unittest

from controller import uploads
from hub.store import Store


class UploadTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
