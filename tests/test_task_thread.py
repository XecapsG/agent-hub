"""The owner's task page, with made-up messages, decisions and results only."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from controller.seat import Log, follow
from hub import alignment, asks, collaboration, extras, reports, targets, todos
from hub.server import api
from hub.store import Store


class TaskThread(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(home/"test.sqlite3")
        self.enterContext(targets.TARGETS.attached(self.store, home))
        self.cfg = {"project_root": str(home), "owners": ["test"]}
        self.args = self.store, self.cfg, "test"
        self.chat = Log(self.store, "host")
        self.original = self.chat.add("owner", "Translated", said="My own words")
        todos.add(self.store, "test", ["One", "Two"], self.original)
        self.followup = self.chat.add("owner", "Also check the edge")
        todos.change(self.store, "test", "note", ["T1"], message=self.followup)

    def get(self, path="collaboration/host/T1", **headers):
        return api(*self.args, "GET", "/api/"+path, headers)

    def test_only_explicit_links_newest_first(self):
        tasks = ["T2", "T1"]
        old = asks.add(*self.args, "host", "Which side?", ["Left", "Right"], tasks=tasks)["id"]
        asks.decide(*self.args, {"answers": [{"id": old, "choice": 2, "words": "At noon"}]})
        new = asks.add(*self.args, "host", "Which size?", tasks=["T1"])["id"]
        result = reports.add(*self.args, "host", "Result", "We checked", tasks=tasks, link="usage")["id"]
        reports.add(*self.args, "host", "Other", "Unrelated", tasks=["T10"], link="usage")
        asks.withdraw(self.store, "host", asks.add(*self.args, "host", "Gone?", tasks=["T1"])["id"])
        with self.store.db(True) as db:
            db.execute("INSERT INTO asks(seat,question,options,tasks,at,actor) SELECT 'other',question,options,tasks,at,actor FROM asks WHERE id=?", (new,))
            db.execute("INSERT INTO reports(space,title,summary,tasks,link,at,actor,digest) "
                       "SELECT 'other','Foreign','',tasks,'',at,actor,'else' FROM reports WHERE id=?", (result,))
        card = self.get()
        thread = card["thread"]
        self.assertEqual([(i["kind"], i["id"]) for i in thread], [
            ("report", result), ("ask", new), ("ask", old), ("message", self.followup), ("origin", self.original)])
        self.assertEqual(thread[-1]["text"], "My own words")
        self.assertEqual(thread[0].get("summary"), "We checked")
        self.assertEqual([i["state"] for i in thread if i["kind"] == "ask"], ["open", "held"])
        self.assertEqual(thread[2]["choice"], "Right")
        self.assertEqual(thread[2]["words"], "At noon")
        self.assertEqual(reports.unread(self.store)["host"], 2)
        public = collaboration.detail(self.store, self.cfg, "host", "T1")
        self.assertNotIn("thread", public)
        self.assertEqual(public["revision"], card["revision"])
        self.assertNotIn("My own words", json.dumps(public))

    def test_claim_alone_cannot_confirm_a_decision(self):
        for message in (self.original, self.followup):
            self.chat.arrived(message)
        number = asks.add(*self.args, "host", "Which day?", tasks=["T1"])["id"]
        asks.decide(*self.args, {"answers": [{"id": number, "choice": None, "words": "Friday"}]})
        with patch("controller.bridge.there", return_value=True):
            asks.release(self.store, now=time.time()+100)

        def check(state):
            self.assertEqual(self.get("asks")["decided"][0]["state"], state)
            self.assertEqual(self.get()["thread"][0]["state"], state)

        check("queued")
        item = self.chat.claim()
        check("sent")
        self.assertIsNone(self.get("asks")["decided"][0]["delivered"])
        self.chat.arrived(item["id"])
        check("delivered")

    def test_settled_decision_keeps_tasks_after_recent_page(self):
        number = asks.add(*self.args, "host", "Keep it?", tasks=["T1"])["id"]
        asks.decide(*self.args, {"answers": [{"id": number, "choice": None, "words": "Keep it"}]})
        self.assertEqual(self.get("asks")["decided"][0]["tasks"], [{"id": "T1", "title": "One"}])
        with self.store.db(True) as db:
            db.execute("UPDATE asks SET decider='chat' WHERE id=?", (number,))
            db.executemany("INSERT INTO asks(seat,question,options,tasks,at,actor,decided,decider) "
                           "VALUES('host','Other?','[]','[]',1,'test',?,'chat')", [(time.time()+i,) for i in range(asks.RECENT)])
        self.assertNotIn(number, [i["id"] for i in self.get("asks")["decided"]])
        self.assertEqual(self.get("asks", entry=str(number))["decided"][-1]["id"], number)
        self.assertEqual(self.get()["thread"][0]["state"], "chat")

    def test_chat_links_and_correction(self):
        def links():
            return {m["text"]: m.get("tasks", []) for t in self.chat.page()["turns"] for m in t["messages"]}
        self.assertEqual(links(), {"Translated": ["T1", "T2"], "Also check the edge": ["T1"]})
        alignment.align(*self.args, "host", self.followup, ["T1"])
        self.assertEqual(links(), {"Translated": ["T2"], "Also check the edge": ["T1"]})
        self.assertEqual([i["text"] for i in self.get()["thread"]], ["Also check the edge"])
        alignment.align(*self.args, "host", 0, ["T2"])
        self.assertEqual(self.get("collaboration/host/T2")["thread"], [])

    def test_link_arrives_after_the_message_without_replaying_it(self):
        with patch.object(self.chat, "holds", side_effect=[True, False]), patch.object(self.chat, "more", return_value={}):
            events = follow(self.chat, "fixture", poll=0)
            next(events)
            todos.change(self.store, "test", "note", ["T2"], message=self.followup)
            self.assertEqual(next(events).get("taskLinks", {}).get(self.followup), ["T1", "T2"])

    def test_board_question_and_child_chat_stay_in_their_workspace(self):
        now = time.time()
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,purpose,model,effort,colour,state,at,actor,changed) "
                       "VALUES('maps','Maps','map-folder',1,'','','',0,'open',1,'me',1)")
        path = Path(self.cfg["project_root"])/"map-folder"/extras.extra("maps").board
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"tasks": [{"id": "T1", "state": "active", "updatedAt": now, "createdAt": now,
                                              "pendingDecision": {"question": "Map?", "at": now}}]}))
        other = Log(self.store, "maps").add("owner", "Do not infer this by time")
        from controller import bridge
        bridge.open_session(self.store, "test", "maps", "sketch", "Sketch", "gemini", "Draw")
        ask = asks.add(*self.args, "sketch", "Size?", tasks=["T1"])["id"]
        key = next(i for i in self.get("asks")["boards"] if i["space"] == "maps")["key"]
        asks.put_off(*self.args[:2], ask, True)
        def items():
            return self.get("collaboration/maps/T1")["thread"]
        self.assertEqual([(i["id"], i["state"]) for i in items()], [(ask, "later"), (key, "open")])
        self.assertEqual(items()[0]["seat"], "sketch")
        asks.resolve(*self.args, ask, True, 0)
        asks.decide(*self.args, {"answers": [{"key": key, "choice": 0, "words": ""}]})
        with patch.object(asks, "boards", side_effect=AssertionError("read unrelated boards")):
            self.assertEqual([i["state"] for i in items()], ["held", "resolved"])
        self.assertTrue(items()[0].get("currentBoard"))
        self.assertNotIn("currentBoard", items()[1])
        self.assertFalse(any(i["kind"] == "ask" for i in self.get()["thread"]))
        alignment.align(*self.args, "maps", other, ["T1"])
        self.assertEqual(items()[-1]["kind"], "origin")
