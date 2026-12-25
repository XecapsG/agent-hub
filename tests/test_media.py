"""Synthetic message media and non-inference paths."""
import base64
import io
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock,patch

from controller import feed,media,session
from controller.gateway import Gateway
from controller.transport import Client
from hub import server,thumbnails
from hub.store import Problem
from page_words import page_words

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

    def _sample_pngs(self):
        pack = lambda ihdr, *extra: (thumbnails.MAGIC + thumbnails.chunk(b"IHDR", ihdr)
                                     + b"".join(extra) + thumbnails.chunk(b"IEND", b""))
        palette = pack(
            struct.pack(">IIBBBBB", 8, 8, 8, 3, 0, 0, 0),
            thumbnails.chunk(b"PLTE", b"\xff\x00\x00\x00\xff\x00"),
            thumbnails.chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + bytes([y % 2] * 8) for y in range(8)))),
        )
        low_depth = [
            pack(
                struct.pack(">IIBBBBB", 8, 8, depth, 0, 0, 0, 0),
                thumbnails.chunk(b"IDAT", zlib.compress((b"\x00" + b"\xaa" * depth) * 8)),
            )
            for depth in (1, 2, 4)
        ]
        adam7 = b"".join((b"\x00" + b"\x20\x40\x60" * wp) * hp
                         for wp, hp in ((1, 1), (1, 1), (2, 1), (2, 2), (4, 2), (4, 4), (8, 4)))
        interlaced = pack(
            struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 1),
            thumbnails.chunk(b"IDAT", zlib.compress(adam7)),
        )
        small = (("palette", palette), ("depth1", low_depth[0]), ("depth2", low_depth[1]),
                 ("depth4", low_depth[2]), ("interlaced", interlaced))
        big = pack(
            struct.pack(">IIBBBBB", 2048, 2048, 8, 6, 0, 0, 0),
            thumbnails.chunk(b"IDAT", zlib.compress(b"\x00" * (2048 * (1 + 2048 * 4)), 0)),
        )
        return pack, small, big

    def test_small_palette_low_depth_and_interlaced_png_previews(self):
        pack, small, big = self._sample_pngs()
        for name, data in small:
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    thumbnails.resize(data)
                with patch.object(thumbnails, "host_preview", return_value=b"ok") as host:
                    self.assertEqual(thumbnails.png_preview(data), b"ok")
                host.assert_called_once_with(data, 8)
        # webp_preview() hands png_preview() uncompressed level-0 PNGs over MAX (e.g. 2048x2048).
        self.assertGreater(len(big), thumbnails.MAX)
        with patch.object(thumbnails, "host_preview", return_value=b"ok") as host:
            self.assertEqual(thumbnails.png_preview(big), b"ok")
        host.assert_called_once_with(big, 512)
        plain = pack(
            struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0),
            thumbnails.chunk(b"IDAT", zlib.compress((b"\x00" + b"\x10\x20\x30" * 8) * 8)),
        )
        with patch.object(thumbnails, "host_preview", side_effect=AssertionError("unexpected host_preview")):
            out = thumbnails.png_preview(plain)
        self.assertEqual(struct.unpack(">II", out[16:24]), (8, 8))
        with patch.object(thumbnails, "host_preview", side_effect=AssertionError("unexpected host_preview")):
            for bad in (thumbnails.MAGIC + b"\x00" * 8,
                        pack(struct.pack(">IIBBBBB", 8, 8, 8, 3, 1, 0, 0)),
                        pack(struct.pack(">IIBBBBB", 8, 8, 8, 3, 0, 1, 0))):
                with self.assertRaises(ValueError):
                    thumbnails.png_preview(bad)

    @unittest.skipUnless(Path("/usr/bin/gdk-pixbuf-thumbnailer").is_file(), "needs gdk-pixbuf-thumbnailer")
    def test_host_preview_handles_small_and_large_uncompressed_pngs(self):
        _, small, big = self._sample_pngs()
        for name, data, expected in (*((n, d, 8) for n, d in small), ("webp2048", big, 512)):
            with self.subTest(name):
                out = thumbnails.png_preview(data)
                self.assertTrue(out.startswith(thumbnails.MAGIC))
                w, h, depth, kind, comp, filt, interlace = struct.unpack(">IIBBBBB", out[16:29])
                self.assertEqual((w, h, depth, comp, filt, interlace), (expected, expected, 8, 0, 0, 0))
                self.assertIn(kind, (0, 2, 4, 6))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_scaled_pictures_fall_back_to_jpeg_without_webp(self):
        script = """
        const webpOk=process.argv[2]==="webp";
        const calls=[],uploaded=[];
        let seq=0;
        const elem=(tag="")=>{
          const el={tag,className:"",type:"",title:"",alt:"",src:"",textContent:"",hidden:false,disabled:false,checked:false,value:"",max:0,
            dataset:{},children:[],append(...a){this.children.push(...a);},replaceChildren(...a){this.children=a;},
            setAttribute(){},addEventListener(){},contains(){return false;},querySelectorAll(){return [];},click(){}};
          if(tag==="canvas"){
            el.width=0;el.height=0;
            el.getContext=()=>({imageSmoothingQuality:"",drawImage(){},fillRect(){}});
            el.toBlob=(cb,format,quality)=>{
              calls.push([format,quality,el.width,el.height]);
              const pixels=el.width*el.height;
              if(format==="image/webp"&&webpOk)cb({type:"image/webp",size:Math.round(pixels*.15),data:"data:image/webp;base64,UklGR"});
              else if(format==="image/jpeg")cb({type:"image/jpeg",size:Math.round(pixels*(quality>.9?.31:.1)),data:"data:image/jpeg;base64,/9j/"});
              else cb({type:"image/png",size:pixels*2,data:"data:image/png;base64,iVBOR"});
            };
          }
          return el;
        };
        globalThis.document={documentElement:{lang:"en",classList:{remove(){}}},createElement:elem};
        URL.createObjectURL=()=>"blob:"+ ++seq;
        URL.revokeObjectURL=()=>{};
        globalThis.Image=class{constructor(){this.naturalWidth=4032;this.naturalHeight=3024;}decode(){return Promise.resolve();}};
        globalThis.FileReader=class{readAsDataURL(blob){this.result=blob.data;this.onload();}};
        const {picker}=await import("./media.js");
        const choose=elem("button"),input=elem("input"),tray=elem("div"),original=elem("input"),scale=elem("select"),mode=elem("div");
        scale.value="512";input.files=[];
        const form={...elem("form"),querySelector:s=>({".choose-image":choose,"input[type=file]":input,".attachment-tray":tray,".original input":original,".review-scale":scale,".review-mode":mode})[s]};
        const p=picker(form,elem("div"),()=>{},()=>{},async file=>{uploaded.push(file.name);return {id:"u"+uploaded.length,name:file.name};});
        p.update(true,false);
        const photo=(name,type,byte)=>({name,type,size:4_000_000,lastModified:byte,async arrayBuffer(){return new Uint8Array([byte]).buffer;}});
        input.files=[photo("a.jpg","image/jpeg",1)];
        await input.onchange();
        const at512=p.values();
        scale.value="2048";
        await scale.onchange();
        const at2048=p.values(),scaleAfter=scale.value;
        input.files=[photo("b.jpg","image/jpeg",2)];
        await input.onchange();
        input.files=[photo("c.png","image/png",3)];
        await input.onchange();
        input.files=[photo("d.jpg","image/jpeg",4)];
        await input.onchange();
        const four=p.values();
        p.accepted();
        input.files=[photo("e.png","image/png",5)];
        await input.onchange();
        const smallPng=p.values();
        console.log(JSON.stringify({at512,at2048,scaleAfter,four,smallPng,uploaded,calls}));
        """
        with tempfile.TemporaryDirectory() as folder:
            for name in ("lang.js", "uploads.js", "media.js"):
                shutil.copy(server.STATIC/name, folder)
            (Path(folder)/"package.json").write_text('{"type":"module"}')
            page_words(Path(folder))
            (Path(folder)/"try.js").write_text(script)
            def run(mode):
                out = subprocess.run([shutil.which("node"), "try.js", mode], cwd=folder, capture_output=True, text=True, timeout=30)
                self.assertEqual(out.returncode, 0, out.stderr)
                return json.loads(out.stdout)
            ios = run("ios")
            self.assertEqual(ios["at512"], ["data:image/jpeg;base64,/9j/"])
            self.assertEqual((ios["scaleAfter"], ios["at2048"], ios["uploaded"]), ("2048", ["data:image/jpeg;base64,/9j/"], []))
            self.assertEqual(ios["four"], ["data:image/jpeg;base64,/9j/"] * 4)
            self.assertEqual(ios["smallPng"], ["data:image/png;base64,iVBOR"])
            self.assertEqual(ios["calls"], [
                ["image/webp", 0.92, 512, 384], ["image/jpeg", 0.92, 512, 384],
                ["image/jpeg", 0.92, 2048, 1536], ["image/jpeg", 0.92, 2048, 1536],
                ["image/png", 0.92, 2048, 1536], ["image/jpeg", 0.84, 2048, 1536],
                ["image/jpeg", 0.92, 2048, 1536], ["image/jpeg", 0.84, 2048, 1536],
                ["image/png", 0.92, 512, 384],
            ])
            desktop = run("webp")
            self.assertEqual(desktop["at512"], ["data:image/webp;base64,UklGR"])
            self.assertEqual((desktop["scaleAfter"], desktop["four"], desktop["uploaded"]), ("2048", ["data:image/webp;base64,UklGR"] * 4, []))
            self.assertEqual(desktop["smallPng"], ["data:image/png;base64,iVBOR"])
            self.assertFalse(any(fmt == "image/jpeg" for fmt, *_ in desktop["calls"]))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_show_pictures_uses_blob_mime_extension_for_inline_downloads(self):
        script = """
        const revoked=[],asked=[];
        let seq=0,dialog=null;
        const elem=(tag="")=>{
          const el={tag,className:"",type:"",title:"",alt:"",src:"",href:"",download:"",textContent:"",hidden:false,open:false,
            dataset:{},children:[],firstChild:{},
            classList:{toggle(){},remove(){}},
            append(...a){this.children.push(...a);},setAttribute(){},removeAttribute(){},
            showModal(){this.open=true;},close(){this.open=false;this.onclose?.();},remove(){}};
          if(tag==="dialog")dialog=el;
          return el;
        };
        const find=(el,cls)=>el.className===cls?el:el.children?.reduce((hit,c)=>hit||(c&&typeof c==="object"?find(c,cls):null),null)||null;
        globalThis.document={documentElement:{lang:"en",classList:{remove(){}}},body:elem("body"),createElement:elem};
        globalThis.Image=class{constructor(){Object.assign(this,elem("img"));}};
        URL.createObjectURL=()=>"blob:"+ ++seq;
        URL.revokeObjectURL=u=>revoked.push(u);
        const {showPictures}=await import("./thumbs.js");
        const items=[
          [{file:{name:"Picture",image:true},label:""},{type:"image/webp",size:120}],
          [{file:{name:"Picture",image:true},label:""},{type:"image/jpeg; charset=binary",size:240}],
          [{file:{name:"Picture",image:true},label:""},{type:"image/png",size:90}],
          [{file:{name:"shot.jpg",link:"docs/shot.jpg",image:true},label:"Chart"},{type:"image/jpeg",size:300}],
          [{file:{name:"IMG_001.JPG",upload:true,image:true},label:""},{type:"image/jpeg",size:400}],
        ];
        const blobs=new Map(items.map(([entry,blob])=>[entry.file,blob]));
        await showPictures(items.map(([entry])=>entry),0,async file=>{asked.push(file.name);return blobs.get(file);},()=>"");
        const save=find(dialog,"mp-save");
        const next=dialog.children[1].children.find(el=>el.dataset?.step===1);
        const downloads=[save.download];
        for(let i=0;i<6;i++){await next.onclick();downloads.push(save.download);}
        dialog.close();
        console.log(JSON.stringify({downloads,asked:asked.length,revoked:revoked.length}));
        """
        with tempfile.TemporaryDirectory() as folder:
            for name in ("lang.js", "thumbs.js"):
                shutil.copy(server.STATIC/name, folder)
            (Path(folder)/"package.json").write_text('{"type":"module"}')
            page_words(Path(folder))
            (Path(folder)/"try.js").write_text(script)
            out = subprocess.run([shutil.which("node"), "try.js"], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            got = json.loads(out.stdout)
            self.assertEqual(got, {
                "downloads": ["Picture.webp", "Picture.jpeg", "Picture.png", "shot.jpg", "IMG_001.JPG", "Picture.webp", "Picture.jpeg"],
                "asked": 5,
                "revoked": 5,
            })
