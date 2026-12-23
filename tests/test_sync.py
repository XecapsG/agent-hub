"""Bound history and live synchronization."""
import json
import unittest
from unittest.mock import Mock, patch

from controller import feed, session
from controller.gateway import Gateway
from hub.store import Problem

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
