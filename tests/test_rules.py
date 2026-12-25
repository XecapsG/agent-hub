"""Only temporary stores. Rules never modify provider or project settings."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import contextlib
import io
import json
import tempfile
import unittest

from hub import rules
from hub.__main__ import main
from hub.server import api
from hub.store import Problem,Store


class RulesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root/"data"/"hub.sqlite3")
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners": ["owner"], "sign_in": "tailscale"}')
        self.data={"category":"Working together","title":"Review changes","status":"On trial",
                   "body":"Check first, then publish.","source":"This meeting","note":"First version"}

    def call(self,method,path="",body=None):
        return api(self.store,{},"owner",method,"/api/rules"+path,body or {})

    def test_server_and_cli_share_rules(self):
        count=len(self.call("GET")["items"])
        self.assertEqual(count,len(rules.DEFAULTS))
        item=self.call("POST",body=self.data)
        path="/"+str(item["id"])
        self.call("PATCH",path,{**self.data,"version":1,"status":"Confirmed","note":"Agreed"})
        history=self.call("GET",path)["history"]
        self.assertEqual([h["status"] for h in history],["Confirmed","On trial"])
        text=io.StringIO()
        with contextlib.redirect_stdout(text): self.assertEqual(main(["rules"],root=self.root),0)
        rows=json.loads(text.getvalue())
        self.assertEqual(len(rows),count+1)
        self.assertEqual(rows[-1],history[0])
        self.assertNotIn("actor",rows[-1])

    def test_links_name_the_repository_as_it_is_called_now(self):
        text=json.dumps([rules.DEFAULTS,rules.ROUTING,rules.REVIEW_SOURCE])
        self.assertNotIn("/Agent_Hub/",text)

    def test_conflicts_and_archive(self):
        key=self.call("POST",body=self.data)["id"]
        def update(_):
            try:return self.call("PATCH","/"+str(key),{**self.data,"status":"Archived","version":1})["version"]
            except Problem as e:return e.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(update,range(2))),[2,409])
        self.assertEqual(self.call("GET")["items"][-1]["status"],"Archived")

    def test_no_arbitrary_fields_or_empty_reason(self):
        for fields in ({"command":"x"},{"status":"Forced"},{"body":"  "},{"note":""},{"title":"x"*141}):
            with self.assertRaises(Problem):self.call("POST",body={**self.data,**fields})

    def test_to_be_confirmed_status_can_be_saved(self):
        item=self.call("POST",body={**self.data,"status":"To be confirmed"})
        self.assertEqual(item["version"],1)
        path="/"+str(item["id"])
        self.call("PATCH",path,{**self.data,"version":1,"status":"On trial","note":"Tried"})
        self.call("PATCH",path,{**self.data,"version":2,"status":"To be confirmed","note":"Re-check"})
        history=self.call("GET",path)["history"]
        self.assertEqual([h["status"] for h in history],["To be confirmed","On trial","To be confirmed"])
