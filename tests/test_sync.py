"""Bound history and live synchronization."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from controller import feed, session
from controller.gateway import Gateway
from hub.store import Problem
from page_words import page_words

THREAD = "owner"
META = {"id":THREAD, "cwd":str(session.ROOT), "status":{"type":"idle"}}
USER = {"id":"u", "type":"userMessage","content":[
    {"type":"text","text":"Hello"}, {"type":"image","url":"excluded"}]}
AGENT = {"id":"a", "type":"agentMessage","text":"Answer","memoryCitation":"excluded"}


def event(method, thread=THREAD, **kwargs):
    return {"method":method,"params":{"threadId":thread,**kwargs}}


class HistoryTests(unittest.TestCase):
    def test_history_is_chronological_and_filters_non_chat(self):
        client = Mock()
        client.call.side_effect = [
            {"nextCursor":"p2","data":[{"id":"b"},{"id":"a"}]},
            {"data":[{"turnId":"a","item":USER},
                     {"turnId":"a","item":{"type":"reasoning","text":"excluded"}}]},
            {"data":[{"turnId":"b","item":AGENT},
                     {"turnId":"b","item":{"type":"commandExecution","output":"excluded"}}]}]
        page = feed.page(client,THREAD,"p1")
        self.assertEqual([t["id"] for t in page["turns"]], ["a","b"])
        self.assertNotIn("excluded",json.dumps(page))
        self.assertEqual(page["cursor"],"p2")
        self.assertEqual(client.call.call_args_list[0].args[1]["cursor"],"p1")
        self.assertEqual(client.call.call_args.args[1]["threadId"],THREAD)

    def test_long_turn_restores_all_items_and_recovers_missed_input(self):
        client=Mock()
        meta={"id":"live","status":"inProgress","items":[]}
        def entry(i,kind="agentMessage"):
            item={"id":i,"type":kind,"text":i,"completedAtMs":50}
            if kind=="userMessage":
                item["content"]=[{"type":"text","text":i}]
            return {"turnId":"live","item":item,"startedAtMs":10}
        client.call.side_effect=[
            {"data":[meta]},
            {"data":[entry("a","userMessage"),entry("b")],"nextCursor":"more"},
            {"data":[entry("b"),entry("c","userMessage"),entry("d")]},
            {"data":[meta]}, {"data":[entry("e")]},
            {"data":[meta]}, {"data":[]},
            {"data":[{"id":"next","status":"inProgress"}]}]
        tail={}
        page=feed.page(client,THREAD,tail=tail)
        self.assertEqual([m["id"] for m in page["turns"][0]["messages"]],list("abcd"))
        self.assertEqual(client.call.call_args_list[0].args[1]["itemsView"],"notLoaded")
        self.assertEqual(client.call.call_args_list[2].args[1]["cursor"],"more")
        self.assertEqual(tail["anchor"],"d")
        delta=feed.reconcile(client,THREAD,"live",tail)["catchup"]
        self.assertEqual([m["id"] for m in delta],["e"])
        self.assertEqual(delta[0]["at"],10)
        self.assertEqual(client.call.call_args_list[4].args[1]["cursor"],{"type":"item","itemId":"d"})
        self.assertEqual(feed.reconcile(client,THREAD,"live",tail)["catchup"],[])
        self.assertIsNone(feed.reconcile(client,THREAD,"live",tail))

    def test_incomplete_items_do_not_advance_catchup_anchor(self):
        client = Mock()
        client.media_root = Path("/project")
        meta = {"id": "live", "status": "inProgress", "items": []}
        question = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hel"}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hello", "questions": question, "completedAtMs": 30}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 35},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "completed", "result": png, "completedAtMs": 40}, "startedAtMs": 35},
            ]},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        self.assertEqual(page["turns"][0]["messages"][1]["complete"], False)
        self.assertEqual(tail["anchor"], "u1")

        first = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[3].args[1]["cursor"], {"type": "item", "itemId": "u1"})
        self.assertEqual(first["catchup"], [{"role": "agent", "id": "a1", "text": "Hello", "at": 20}])
        self.assertEqual(first["questionDrafts"][0]["title"], "Continue?")
        self.assertEqual(tail["anchor"], "t1")

        second = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[5].args[1]["cursor"], {"type": "item", "itemId": "t1"})
        self.assertEqual(second["catchup"][0]["id"], "g1")
        self.assertEqual(second["catchup"][0]["files"], [{"name": "Generated picture", "image": True}])
        self.assertNotIn("complete", second["catchup"][0])
        self.assertEqual(tail["anchor"], "g1")

    def test_initial_status_leaves_anchor_unset_for_incomplete_items(self):
        meta = {"id": "live", "status": "inProgress", "items": []}
        items = [
            {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
            {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Hel"}, "startedAtMs": 20},
            {"turnId": "live", "item": {"id": "t1", "type": "commandExecution", "output": "ok"}, "startedAtMs": 25},
        ]

        def fake_call(method, params):
            if method == "thread/turns/list":
                return {"data": [meta]}
            if params.get("sortDirection") == "desc":
                return {"data": list(reversed(items))[:params["limit"]]}
            after = (params.get("cursor") or {}).get("itemId")
            start = next((i + 1 for i, r in enumerate(items) if r["item"]["id"] == after), 0) if after else 0
            return {"data": [dict(r, item=dict(r["item"])) for r in items[start:]]}

        client = Mock()
        client.media_root = None
        client.call.side_effect = fake_call
        tail = {}
        feed.initial_status(client, THREAD, tail)
        self.assertNotIn("anchor", tail)
        items[1]["item"] = {"id": "a1", "type": "agentMessage", "text": "Full reply", "completedAtMs": 30}
        update = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual([m["id"] for m in update["catchup"]], ["u1", "a1"])
        self.assertEqual(update["catchup"][1]["text"], "Full reply")
        self.assertEqual(tail["anchor"], "t1")

        # Even with has_question=True (limit=24) ending on a completed item, anchor stays unset.
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        client2 = Mock()
        client2.call.side_effect = [
            {"data": [{"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}]},
            {"data": [{"turnId": "live", "completedAtMs": 50, "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q}}]},
        ]
        tail2 = {}
        init = feed.initial_status(client2, THREAD, tail2)
        self.assertNotIn("anchor", tail2)
        self.assertEqual(init["questionDrafts"][0]["title"], "Continue?")

    def test_failed_image_generation_does_not_freeze_catchup_anchor(self):
        client = Mock()
        client.media_root = Path("/project")
        meta = {"id": "live", "status": "inProgress", "items": []}
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Draw"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "failed", "completedAtMs": 20}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "g2", "type": "imageGeneration", "status": "cancelled"}, "startedAtMs": 22},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Could not draw", "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": []},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        self.assertEqual([m["id"] for m in page["turns"][0]["messages"]], ["u1", "a1"])
        self.assertEqual(tail["anchor"], "a1")
        update = feed.reconcile(client, THREAD, "live", tail)
        self.assertEqual(client.call.call_args_list[3].args[1]["cursor"], {"type": "item", "itemId": "a1"})
        self.assertEqual(update["catchup"], [])

    def test_reconcile_omits_unchanged_question_drafts_on_catchup_replay(self):
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        meta = {"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}

        client = Mock()
        client.media_root = None
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Working"}},
                {"turnId": "live", "completedAtMs": 20, "item": {"id": "a1", "type": "agentMessage", "text": "Ask", "questions": q}},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Hi"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 20}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Working"}, "startedAtMs": 25},
            ]},
        ]
        tail = {}
        init = feed.initial_status(client, THREAD, tail)
        self.assertEqual(init["questionDrafts"][0]["title"], "Continue?")
        first = feed.reconcile(client, THREAD, "live", tail)
        self.assertTrue(any(m["role"] == "owner" for m in first["catchup"]))
        self.assertNotIn("questionDrafts", first)
        self.assertEqual(tail["anchor"], "a1")

        client2 = Mock()
        client2.media_root = None
        client2.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Start"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "u3", "type": "userMessage", "content": [{"type": "text", "text": "Yes"}]}, "startedAtMs": 35},
            ]},
        ]
        tail2 = {}
        page = feed.page(client2, THREAD, tail=tail2)
        self.assertEqual(page["questionDrafts"][0]["title"], "Continue?")
        self.assertEqual(tail2["anchor"], "u1")
        again = feed.reconcile(client2, THREAD, "live", tail2)
        self.assertTrue(any(m["role"] == "owner" for m in again["catchup"]))
        self.assertNotIn("questionDrafts", again)
        cleared = feed.reconcile(client2, THREAD, "live", tail2)
        self.assertEqual(cleared["questionDrafts"], [])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_attention_keeps_open_and_dismissed_drafts_across_catchup_replays(self):
        q = [{"question": "Continue?", "options": [{"label": "Yes"}]}]
        meta = {"id": "live", "status": "inProgress", "items": [{"type": "agentMessage", "questions": q}]}
        client = Mock()
        client.media_root = None
        client.call.side_effect = [
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "u1", "type": "userMessage", "content": [{"type": "text", "text": "Start"}]}, "startedAtMs": 10},
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
            ]},
            {"data": [meta]},
            {"data": [
                {"turnId": "live", "item": {"id": "g1", "type": "imageGeneration", "status": "inProgress"}, "startedAtMs": 15},
                {"turnId": "live", "item": {"id": "u2", "type": "userMessage", "content": [{"type": "text", "text": "Steer"}]}, "startedAtMs": 20},
                {"turnId": "live", "item": {"id": "a2", "type": "agentMessage", "text": "Ask", "questions": q, "completedAtMs": 30}, "startedAtMs": 25},
                {"turnId": "live", "item": {"id": "u3", "type": "userMessage", "content": [{"type": "text", "text": "Yes"}]}, "startedAtMs": 35},
            ]},
        ]
        tail = {}
        page = feed.page(client, THREAD, tail=tail)
        again = feed.reconcile(client, THREAD, "live", tail)
        cleared = feed.reconcile(client, THREAD, "live", tail)
        payload = json.dumps({"q": page["questionDrafts"], "again": again, "cleared": cleared})
        static = Path(__file__).resolve().parents[1]/"hub/static"
        script = """
const el=(tag)=>{
  const e={tag,children:[],dataset:{},textContent:"",value:"",hidden:false,className:"",
    classList:{toggle(){},remove(){}},
    append(...xs){for(const x of xs)if(x&&typeof x==="object"){x.parent=e;e.children.push(x);}},
    replaceChildren(...xs){e.children=[];e.append(...xs);},
    remove(){if(e.parent)e.parent.children=e.parent.children.filter(c=>c!==e);e.parent=null;},
    setAttribute(){},querySelector(){return null;},querySelectorAll(){return [];},
    get isConnected(){return true;}};
  return e;
};
globalThis.Option=class Option{constructor(t="",v=""){this.text=t;this.value=v;this.dataset={};}};
globalThis.Event??=class Event{constructor(t){this.type=t;}};
globalThis.addEventListener=()=>{};
const ids={"#attention":el("button"),"#decisions":Object.assign(el("dialog"),{open:false,showModal(){},close(){}}),
           "#requests":el("div"),"#close-decisions":el("button")};
globalThis.document={documentElement:{lang:"en",dataset:{hub:"agents",prompts:""},classList:{remove(){}}},
  createElement:el,querySelector:s=>ids[s]||null,querySelectorAll:()=>[]};
const {decisions,decisionCounts}=await import("./attention.js");
const {q,again,cleared}=JSON.parse(process.argv[2]);
const filled=[];
const d=decisions("host","Hub",{post:async()=>({ok:true})},text=>{filled.push(text);return true;});
const findBox=()=>ids["#requests"].children[0]?.children.find(c=>c.tag==="details")?.children.find(c=>c.tag==="div");
const findSelect=()=>findBox()?.children.find(c=>c.tag==="label")?.children.find(c=>c.tag==="select");
// 1) Active draft and in-progress selection survive replayed owner catchup.
d.update({questionDrafts:q});
const pick=findSelect();
pick.value="0";
d.update(again);
const same=findSelect();
const kept={count:decisionCounts().host,same:same===pick,value:same?.value};
// 2) Dismissing into the composer stays dismissed across subsequent catchup replays.
await findBox().children.find(c=>c.tag==="div" && c.className==="row").children[0].onclick();
const dismissed=decisionCounts().host;
d.update(again);
const afterReplay=decisionCounts().host;
// 3) Reconcile clearing questionDrafts (owner replied) removes an open draft.
d.update({questionDrafts:q});
d.update(cleared);
const afterClear=decisionCounts().host;
// 4) Live owner message still removes an open draft.
d.update({questionDrafts:q});
d.update({message:{role:"owner",id:"u4",text:"Done"}});
console.log(JSON.stringify({kept,filled,dismissed,afterReplay,afterClear,afterLiveOwner:decisionCounts().host}));
"""
        with tempfile.TemporaryDirectory() as folder:
            for name in ("attention.js", "lang.js", "ui.js", "prompts.js", "shown.js"):
                shutil.copy(static/name, folder)
            (Path(folder)/"targets.js").write_text("export const targets=[];")
            (Path(folder)/"package.json").write_text('{"type":"module"}')
            page_words(Path(folder))
            (Path(folder)/"try.js").write_text(script)
            run = subprocess.run([shutil.which("node"), "try.js", payload], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            out = json.loads(run.stdout)
        self.assertEqual(out, {"kept": {"count": 1, "same": True, "value": "0"}, "filled": ["Continue? Yes"],
                               "dismissed": 0, "afterReplay": 0, "afterClear": 0, "afterLiveOwner": 0})

    def test_turn_completed_catchup_recovers_dropped_completion_and_questions(self):
        client = Mock()
        client.media_root = None
        meta = {"id": "live", "status": "inProgress", "items": []}
        question = [{"question": "Ship it?", "options": [{"label": "Go"}]}]
        client.call.side_effect = [
            {"thread": META, "model": "example", "reasoningEffort": "high"},
            {"data": [meta]},
            {"data": [{"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Part"}, "startedAtMs": 10}]},
            {"data": [{"turnId": "live", "item": {"id": "a1", "type": "agentMessage", "text": "Full answer", "questions": question, "completedAtMs": 90}, "startedAtMs": 10}]},
        ]
        client.next_event.side_effect = [
            event("turn/completed", turn={"id": "live"}),
            event("thread/closed"),
        ]
        with patch.object(feed.time, "monotonic", return_value=0.0):
            data = list(feed.follow(client, THREAD, session.check, lambda: THREAD, mode="visible"))
        self.assertEqual(data[0]["turns"][0]["messages"][0]["complete"], False)
        self.assertEqual(data[1]["state"], "idle")
        self.assertEqual(data[1]["catchup"], [{"role": "agent", "id": "a1", "text": "Full answer", "at": 10}])
        self.assertEqual(data[1]["questionDrafts"][0]["title"], "Ship it?")
        self.assertNotIn("cursor", client.call.call_args_list[3].args[1])

    def test_bad_cursor_and_mismatched_turn_are_rejected(self):
        client=Mock()
        for result in ({"data":[{"turnId":"wrong","item":USER}]},{"data":[],"nextCursor":"again"}):
            client.call.side_effect=[{"data":[{"id":"a"}]},result,result]
            with self.assertRaises(ValueError):
                feed.page(client,THREAD)

    def test_question_replies_only_render_the_answer(self):
        data=[{"questionItemId":"hidden","question":"hidden","answer":"Agreed"}]
        tag="send_user_message_question_reply"
        self.assertEqual(feed.visible_text("<"+tag+">"+json.dumps(data)+"</"+tag+">"),"Agreed")
        self.assertEqual(feed.visible_text("<"+tag+">bad data"),"")

    def test_voice_wrappers_are_not_presented(self):
        self.assertEqual(feed.visible_text("<realtime_delegation><input>Hello</input><transcript_delta>excluded</transcript_delta></realtime_delegation>"),"Hello")
        self.assertEqual(feed.visible_text("<environment_context>private"),"")
        self.assertEqual(feed.visible_text("[COMPLETE] Reply"),"Reply")
        self.assertEqual(feed.visible_text("<realtime_delegation><source>control</source><input>excluded</input>"),"")

    def test_live_events_and_settings(self):
        client = Mock()
        client.call.side_effect = [{"thread":META, "model":"example","reasoningEffort":"high"},{"data":[]}]
        client.next_event.side_effect = [
            event("item/completed","other",turnId="t",item=AGENT),
            event("item/started",turnId="t",item=USER),
            event("item/completed",turnId="t",item={"type":"reasoning","text":"excluded"}),
            event("item/agentMessage/delta",turnId="t",itemId="a",delta="Ans"),
            event("item/completed",turnId="t",item=AGENT),
            event("turn/completed")]
        data = list(feed.follow(client,THREAD,session.check,lambda:THREAD))
        self.assertEqual(len(data),5)
        self.assertEqual(data[-1],{"state":"idle"})
        self.assertEqual((data[0]["model"],data[0]["effort"]),("example","high"))
        self.assertEqual(data[1]["message"]["text"],"Hello")
        self.assertEqual(data[2]["delta"],"Ans")
        self.assertEqual(data[3]["message"]["text"],"Answer")
        self.assertNotIn("excluded",json.dumps(data))

    def test_binding_change_prevents_history(self):
        with patch.object(session,"duty",return_value="other"),patch.object(session,"connect") as connect:
            result,=session.exchange({"action":"history","thread":THREAD,"cursor":"p"})
            self.assertIn("error",result)
            connect.return_value.__enter__.return_value.call.assert_not_called()


class GatewaySyncTests(unittest.TestCase):
    def setUp(self):
        def fake(payload):
            if not payload:
                yield {"thread":THREAD,"state":"idle"}
            elif payload["action"]=="watch":
                yield {"cursor":"private","turns":[]}
            else:
                yield {"cursor":None,"turns":[]}
        self.gateway=Gateway(fake)
        self.auth={"ticket":self.gateway.status("owner")["ticket"]}

    def test_cursor_not_controlled_by_browser(self):
        page,=self.gateway.stream("owner","watch",self.auth)
        self.assertNotEqual(page["cursor"],"private")
        params=dict(self.auth,cursor=page["cursor"])
        self.assertEqual(list(self.gateway.stream("owner","history",params)),[{"turns":[],"cursor":None}])
        for bad in (dict(params,cursor="arbitrary"),dict(params,thread="other"),dict(params,path="/")):
            with self.assertRaises(Problem):
                next(self.gateway.stream("owner","history",bad))
        with self.assertRaises(Problem):
            next(self.gateway.stream("other","history",params))


if __name__ == "__main__":
    unittest.main()
