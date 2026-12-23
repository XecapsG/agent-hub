"""Synthetic message media and non-inference paths."""
import base64
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from controller import feed,media,session
from controller.gateway import Gateway
from controller.transport import Client
from hub.store import Problem

PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
URL = 'data:image/png;base64,' + PNG


class MediaTests(unittest.TestCase):
    def test_input_constraints(self):
        media.validate([URL]*4)
        for invalid in ([URL]*5,[None],"x",["https://example.org/image.png"],
                        ["file:///etc/passwd"],["data:image/jpeg;base64,"+PNG],
                        ["data:image/svg+xml;base64,"+PNG], [URL+"!"]):
            with self.assertRaises(Problem):media.validate(invalid)
        with patch.object(media,'MAX_INPUT',50), self.assertRaises(Problem):
            media.validate([URL])

    def test_local_files_are_project_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            docs=root/"docs"
            docs.mkdir()
            png=docs/"a.png"
            png.write_bytes(base64.b64decode(PNG))
            for link in ("../../x",str(root)+"_other/docs/a.png", "/etc/passwd",
                         "docs/../config/hub.json","docs/.env.md","docs/%2e%2e/a.md",
                         "config/private-links.json","docs/a.js","docs/%00.png","docs/secrets.md"):
                self.assertIsNone(media.relative(link,root))
            ok=media.relative(str(png)+"#L1",root)
            self.assertEqual(media.local_file(root,ok),("image/png",png.read_bytes()))
            (docs/"symlink.png").symlink_to(png)
            (docs/"sub").symlink_to(docs,target_is_directory=True)
            for link in ("docs/symlink.png","docs/sub/a.png"):
                with self.assertRaises(OSError):media.local_file(root,media.relative(link,root))
            html=docs/"report.html"
            html.write_text("<script>no()</script>")
            self.assertEqual(media.local_file(root,media.relative("docs/report.html",root))[0],"text/plain")
            png.write_text("not a png")
            with self.assertRaises(ValueError):media.local_file(root,ok)

    def test_history_only_contains_references(self):
        user={"type":"userMessage","id":"u","content":[{"type":"image","url":URL}]}
        generated={"type":"imageGeneration","id":"g","status":"completed","result":PNG}
        client=Mock()
        for item in (user,generated):
            row=feed.row(item,Path("/project"))
            self.assertEqual(row["files"],[{"name":"Picture" if item==user else "Generated picture","image":True}])
            self.assertNotIn(PNG,json.dumps(row))
            with patch.object(feed,"_items",return_value=[item]):
                result=media.fetch(client,'thread',('t',item['id'],0),Path("/project"))
                self.assertEqual(result,{"mime":"image/png","content":PNG})
                with self.assertRaises(ValueError):media.fetch(client,'thread',('t','other',0),Path("/project"))
        agent={"type":"agentMessage","id":"a","text":"[Report](docs/ok.md) [x](/etc/passwd)"}
        self.assertEqual(len(feed.row(agent,Path("/project"))["files"]),1)

    def test_opaque_owner_bound_handle(self):
        calls=[]
        def fake(payload):
            calls.append(payload)
            if not payload:yield {"thread":"t","state":"idle"}
            elif payload["action"]=="watch":
                yield {"turns":[{"id":"turn","messages":[{"id":"i","files":[{"name":"Picture","image":True}]}]}]}
            else:
                yield {"content":PNG}
        g=Gateway(fake)
        owner={"ticket":g.status('alice')['ticket']}
        other={"ticket":g.status('bob')['ticket']}
        res,=g.stream('alice','watch',owner)
        key=res["turns"][0]["messages"][0]["files"][0]["key"]
        for actor,body in [('bob',{**other,"key":key}),('alice',{**owner,"key":"no"}),('alice',{**owner,"path":"docs/report.md"})]:
            with self.assertRaises(Problem):next(g.stream(actor,"asset",body))
        self.assertEqual(next(g.stream("alice","asset",{**owner,"key":key})),{"content":PNG})
        self.assertEqual(calls[-1]["reference"],("turn","i",0))

    def test_size_comes_from_the_first_bytes(self):
        img=Path(__file__).resolve().parents[1]/"hub/static/img"
        self.assertEqual(media.size(base64.b64decode(PNG)),(1,1))
        # The simple figures of a public copy are smaller.
        self.assertIn(media.size((img/"claude_idle.webp").read_bytes()[:64]),((256,256),(160,160)))
        frame=b"\xff\xc0"+struct.pack(">HBHHB",11,8,20,30,1)+bytes(3)
        self.assertEqual(media.size(b"\xff\xd8"+frame),(30,20))
        # A camera held upright marks its lying picture as turned.
        exif=b"Exif\0\0II*\0\x08\0\0\0\x01\0"+struct.pack("<HHIHH",0x112,3,1,6,0)
        self.assertEqual(media.size(b"\xff\xd8\xff\xe1"+struct.pack(">H",len(exif)+2)+exif+frame),(20,30))
        for broken in (b"",b"text",b"\xff\xd8",b"\xff\xd8\xff\xe1\0\x02",b"RIFF\0\0\0\0WEBPVP8X"):
            self.assertIsNone(media.size(broken))

    def test_listed_pictures_say_their_size_or_that_they_are_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"docs").mkdir()
            (root/"docs/a.png").write_bytes(base64.b64decode(PNG))
            item={"type":"agentMessage","id":"a","text":"![a](docs/a.png) ![b](docs/b.png)"}
            one,two=feed.row(item,root)["files"]
            self.assertEqual((one["width"],one["height"]),(1,1))
            self.assertTrue(two["gone"])
            self.assertNotIn("width",two)

    def test_image_sent_once_as_image_input(self):
        for expected in ("","live"):
            client=Mock()
            state="active" if expected else "idle"
            meta={"thread":{"id":"t","cwd":str(session.ROOT),"status":{"type":state}}}
            methods={"thread/loaded/list":{"data":["t"]},"thread/read":meta,"thread/resume":meta,
                     "thread/turns/list":{"data":[{"id":"live","status":"inProgress"}]},
                     "turn/start":{"turn":{"id":"new"}},"turn/steer":{"turnId":"live"}}
            client.call.side_effect=lambda method,params:methods[method]
            with patch.object(session,"duty",return_value="t"),patch.object(session,"connect") as conn:
                conn.return_value.__enter__.return_value=client
                result,=session.exchange({"thread":"t","text":"","images":[URL],"model":"","effort":"","expectedTurn":expected})
            self.assertTrue(result["accepted"])
            writes=[c.args for c in client.call.call_args_list if c.args[0].startswith("turn/")]
            self.assertEqual(len(writes),1)
            self.assertEqual(writes[0][0],"turn/steer" if expected else "turn/start")
            self.assertEqual(writes[0][1]["input"],[{"type":"image","url":URL}])
            self.assertFalse(any(c.args[0]=="model/list" for c in client.call.call_args_list))

    def test_background_watch_retrieves_no_history_pages(self):
        client=Mock()
        client.call.return_value={"data":[{"id":"old","status":"completed","items":[]}]}
        tail={}
        initial=feed.initial_status(client,"thread",tail)
        self.assertTrue(initial["background"])
        self.assertNotIn("turns",initial)
        self.assertEqual(client.call.call_count,1)
        self.assertEqual(client.call.call_args.args[1]["limit"],1)

    def test_binary_frame_roundtrip(self):
        socket=Mock()
        data=bytes(range(256))*512
        Client(socket,io.BytesIO()).frame(1,data)
        frame=socket.sendall.call_args.args[0]
        self.assertEqual(frame[:2],b"\x81\xff")
        self.assertEqual(int.from_bytes(frame[2:10],"big"),len(data))
        self.assertEqual(bytes(b^frame[10+(i%4)] for i,b in enumerate(frame[14:])),data)
