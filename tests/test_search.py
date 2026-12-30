"""The owner can find an old item without opening every page or sending words out."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from controller import chinese, uploads
from hub import asks, search, server
from hub.store import Problem, Store


class SearchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name)/"example.sqlite3")
        self.cfg = {"owners": ["me"]}
        self.enterContext(patch.dict(chinese.SETTINGS, shown="zh", as_is=[], claude_only=[]))
        self.enterContext(patch.object(chinese, "made", side_effect=AssertionError("No translation calls")))

    def find(self, query):
        return server.api(self.store, self.cfg, "me", "POST", "/api/ultra/search", {"query": query})["items"]

    def get(self, path, **headers):
        return server.api(self.store, self.cfg, "me", "GET", "/api/"+path, headers)

    def test_rank_and_old_addresses(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO todos(id,title,state,who,note,at,started,changed,actor) VALUES(233,'Café log-in','done','host','Pick a colour',10,NULL,30,'me')")
            db.execute("INSERT INTO todos(id,title,state,who,note,at,started,changed,actor) VALUES(299,'Review T233','todo','host','',10,NULL,80,'me')")
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES('host','Garden','T233','[]','',20,'me','a')")
            db.executemany("INSERT INTO asks(id,seat,question,options,tasks,at,actor,words,said,decided,decider) "
                           "VALUES(?,'host','Which door?','[]','[]',20,'me',?,?,?,'chat')",
                           [(i, "Open the garden door", "\u82b1\u56ed", i) for i in range(280, 320)])
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('agent','Decision #280: garden T233',700,1)")
        with self.store.db() as db:
            db.execute("PRAGMA query_only=ON")
            for q in ("T233", "T-233", "task 233", "\uff34\uff12\uff13\uff13", "cafe login", "COLOR", "Cafe\u0301 log_in"):
                self.assertEqual(self.find(q)[0]["id"], "T233", q)
            self.assertEqual(self.find("garden")[0]["kind"], "report")
            self.assertEqual([i["id"] for i in self.find("decision #280")], ["280", "1"])
            self.assertEqual(self.find("\u51b3\u5b9a #280")[0]["at"], 280)
            self.assertEqual(self.find("report 1")[0]["kind"], "report")
            self.assertEqual(self.find("\u51b3\u7b56 280")[0]["id"], "280")
            self.assertEqual(self.find("\u82b1\u56ed"), self.find("garden door"))
            self.assertEqual(len(self.find("which")), search.LIMIT)
            self.assertEqual(self.find("which")[0]["id"], "319")
            self.assertIsNone(db.execute("SELECT seen FROM reports").fetchone()[0])
        with patch.object(asks, "boards", return_value=([], [])):
            self.assertNotIn(280, [i["id"] for i in self.get("asks")["decided"]])
            self.assertEqual([i["id"] for i in self.get("asks", entry="280")["decided"]].count(280), 1)
            self.assertEqual(len(self.get("asks", entry="319")["decided"]), asks.RECENT)

    def test_excerpt_uses_original_offsets_after_folding_and_joining(self):
        for prefix, query in (("Stra\u00dfe "*80, "last phrase"), ("colour "*120, "last phrase"),
                              ("A-B "*100, "lastphrase")):
            with self.subTest(query=query, prefix=prefix[:8]):
                with self.store.db(True) as db:
                    db.execute("INSERT OR REPLACE INTO seat_messages(id,role,text,at,final) VALUES(1,'owner',?,30,1)",
                               (prefix+"Last phrase",))
                self.assertIn("Last phrase", self.find(query)[0]["text"])

    def test_chat_original_saved_reading_and_exact_line(self):
        text = "Switch on the desk lamp."
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(role,text,said,at,final) VALUES('owner','Find GPU results','\u8bf7\u6838\u5bf9\u84dd\u8272\u73bb\u7483',10,1)")
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('agent',?,20,1)", (text,))
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('owner',?,30,1)", ("x"*400+" needle",))
            db.execute("INSERT INTO shown VALUES(?,?,30)", (chinese.fingerprint("text", text), "\u6253\u5f00\u53f0\u706f"))
            db.execute("INSERT INTO shown VALUES('orphan','unrelated',30)")
        for q in ("\u8272\u73bb", "gpu \u84dd", "results"):
            self.assertEqual(self.find(q)[0]["id"], "1")
        for q in ("desk lamp", "\u53f0\u706f", "desk \u53f0\u706f"):
            self.assertEqual(self.find(q)[0]["id"], "2")
        self.assertFalse(self.find("unrelated"))
        self.assertIn("needle", self.find("needle")[0]["text"])
        line = self.get("ultra/message/host/2")
        self.assertEqual((line["previous"], line["next"], line["text"], line["reading"]), ("1", "3", text, "\u6253\u5f00\u53f0\u706f"))
        with patch.object(chinese, "alone", return_value=True):
            self.assertFalse(self.find("\u53f0\u706f"))
            self.assertNotIn("reading", self.get("ultra/message/host/2"))

    def test_search_uses_the_same_readings_as_the_chat_and_report(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('agent','Check the table',20,1)")
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES('host','Latest','The archive was restored.','[]','',30,'me','c')")
            for kind, text, result in (("text", "Check the table", "\u68c0\u67e5\u684c\u5b50"),
                                       ("text/chart", "Check the table", "\u68c0\u67e5\u8868\u683c"),
                                       ("gist", "The archive was restored.", "\u5b58\u6863\u672a\u6062\u590d")):
                db.execute("INSERT INTO shown VALUES(?,?,30)", (chinese.fingerprint(kind, text), result))
        with patch.dict(chinese.ROWS, {"host": {"glossary": "A table is a chart.", "glossary_mark": "chart"}}):
            self.assertFalse(self.find("\u684c\u5b50"))
            self.assertEqual(self.find("\u8868\u683c")[0]["id"], "1")
            self.assertEqual(self.get("ultra/message/host/1")["reading"], "\u68c0\u67e5\u8868\u683c")
        self.assertFalse(self.find("\u672a\u6062\u590d"))

    def test_card_and_report_readings(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor) VALUES('host','When to start?','[\"In the morning\",\"At night\"]','[]',12,'me')")
            row = db.execute("SELECT * FROM asks").fetchone()
            key = chinese.card_source(row, chinese.card_lines(row))
            db.execute("INSERT INTO shown VALUES(?,?,12)", (chinese.fingerprint("card", key),json.dumps({
                row["question"]: "\u4f55\u65f6\u5f00\u59cb", "In the morning": "\u65e9\u4e0a", "At night": "\u665a\u4e0a"})))
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) VALUES('host','New trees','Cedar seedlings','[]','',30,'me','b')")
            db.execute("INSERT INTO shown VALUES(?,?,30)", (chinese.fingerprint("gist", "Cedar seedlings"), "\u96ea\u677e Blue-Green"))
        for q in ("when", "\u4f55\u65f6"):
            self.assertEqual(self.find(q)[0]["kind"], "decision")
        with self.store.db(True) as db:
            db.execute("UPDATE asks SET decided=50,choice=1,decider='chat'")
        for q in ("\u4f55\u65f6", "\u65e9\u4e0a", "morning"):
            self.assertEqual([i["at"] for i in self.find(q)], [50], q)
        self.assertFalse(self.find("\u665a\u4e0a"))
        for q in ("cedar", "\u96ea\u677e", "Blue_Green", "bluegreen"):
            self.assertEqual(self.find(q)[0]["kind"], "report")

    def test_missing_upload_rows_do_not_expose_inline_text(self):
        part = uploads.CODEX_HEAD+"fileonly"
        text = f"Owner words\n\n{part}\n[End of attached files, {len(part)} characters, text]"
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('owner',?,20,1)", (text,))
        self.assertFalse(self.find("fileonly"))
        self.assertEqual(self.find("Owner words")[0]["text"], "Owner words")
        self.assertEqual(self.get("ultra/message/host/1")["text"], "Owner words")

    def test_bad_card_reading_keeps_originals_searchable(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor) VALUES('host','When?','[]','[]',12,'me')")
            row = db.execute("SELECT * FROM asks").fetchone()
            key = chinese.fingerprint("card", chinese.card_source(row, chinese.card_lines(row)))
        for bad in ('{"When?":', '{"When?":null}'):
            with self.subTest(bad=bad):
                with self.store.db(True) as db:
                    db.execute("INSERT OR REPLACE INTO shown VALUES(?,?,12)", (key, bad))
                self.assertEqual(self.find("When")[0]["title"], "When?")

    def test_visibility_and_request_bounds(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(role,text,at,final,seat) VALUES('agent','absent',20,1,'closed')")
            db.execute("INSERT INTO seat_messages(role,text,at,final,author) VALUES('owner','absent',20,1,'hub')")
            db.execute("INSERT INTO seat_messages(role,text,at,final) VALUES('owner',?,20,1)", ("hello\n"+uploads.HEAD+"absent",))
            db.execute("INSERT INTO uploads VALUES('example','host','pic',1,'abc',1,3,0)")
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor,withdrawn) VALUES('host','absent','[]','[]',12,'me',13)")
        self.assertFalse(self.find("absent"))
        self.assertEqual(self.get("ultra/message/host/3")["text"], "hello")
        for path in ("closed/1", "host/1", "host/2", "closed/3"):
            with self.assertRaises(Problem):
                self.get("ultra/message/"+path)
        for q in (None, " ", "x"*121, "a "*13, "\x00", 5):
            with self.assertRaises(Problem):
                self.find(q)
        self.cfg["owners"] = []
        with self.assertRaises(Problem):
            self.get("asks", entry="1")
        with self.assertRaises(Problem):
            self.find("hello")
        with self.assertRaises(Problem):
            self.get("ultra/message/host/3")
