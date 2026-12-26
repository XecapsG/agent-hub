"""Synthetic message media and non-inference paths."""
import base64
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock,patch

from controller import feed,media,session,uploads
from controller.gateway import Gateway
from controller.transport import Client
from hub import machine,server,thumbnails
from hub.store import Problem,Store
from page_words import page_words

PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
URL = 'data:image/png;base64,' + PNG


class MediaTests(unittest.TestCase):
    def test_inline_image_also_obeys_the_file_limit(self):
        with patch.object(media, "MAX_FILE", len(base64.b64decode(PNG))-1), self.assertRaises(ValueError):
            media.inline(URL)

    def test_png_filters_restore_the_actual_pixels(self):
        header = thumbnails.chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
        def png(rows):
            return thumbnails.MAGIC+header+thumbnails.chunk(b"IDAT", zlib.compress(bytes(rows), 2))+thumbnails.chunk(b"IEND", b"")
        # First row uses Sub. Paeth on the next row picks the top pixel, then the left.
        self.assertEqual(thumbnails.resize(png([1, 10, 20, 4, 30, 10])), png([0, 10, 30, 0, 40, 50]))

    def test_filtered_preview_keeps_pixels_without_the_extra_bytes(self):
        header = thumbnails.chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 128, 8, 0, 0, 0, 0))
        # A horizontal ramp with each row one step brighter, stored with the PNG Sub filter.
        rows = b"".join(bytes([1, y])+b"\1"*511 for y in range(128))
        source = (thumbnails.MAGIC+header+thumbnails.chunk(b"tEXt", b"Note\0omit")
                  + thumbnails.chunk(b"IDAT", zlib.compress(rows))+thumbnails.chunk(b"IEND", b""))
        result = thumbnails.resize(source)
        self.assertLess(len(result), len(source))
        self.assertNotIn(b"tEXt", result)
        self.assertEqual(zlib.decompress(result[41:-16]), rows)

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

    def test_local_file_refuses_a_rewrite_during_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, path = Path(tmp), Path("note.txt")
            (root/path).write_bytes(b"first")
            with (root/path).open("rb", buffering=0) as file:
                def read(limit):
                    head = file.read(2)
                    (root/path).write_bytes(b"second")
                    return head + file.read(limit-2)

                with patch.object(media, "opened") as opened:
                    opened.return_value.__enter__.return_value = Mock(fileno=file.fileno, read=read)
                    with self.assertRaises(ValueError):
                        media.local_file(root, path)

    def test_uploads_refuse_links_tampering_and_oversized_files(self):
        raw = base64.b64decode(PNG)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root/"hub.sqlite3")
            outside = root/"outside.png"
            outside.write_bytes(raw)
            saved = uploads.save(store, "host", "pic.png", len(raw), io.BytesIO(raw))
            with store.db() as db:
                row = dict(db.execute("SELECT * FROM uploads WHERE id=?", (saved["id"],)).fetchone())
            place = uploads.path(store, row)
            self.assertEqual(uploads.content(store, row), ("image/png", raw))
            self.assertEqual((uploads.shown(store, row)["width"], uploads.shown(store, row)["height"]), (1, 1))
            # Larger raster uploads still measure in shown() while preview stays bounded by MAX_FILE.
            with patch.object(media, "MAX_FILE", len(raw)-1):
                self.assertEqual((uploads.shown(store, row)["width"], uploads.shown(store, row)["height"]), (1, 1))
                with self.assertRaises(Problem) as exc:
                    uploads.content(store, row)
                self.assertEqual(exc.exception.status, 413)
            # Symlink to an outside file is never followed by shown() or content().
            place.unlink()
            place.symlink_to(outside)
            self.assertNotIn("width", uploads.shown(store, row))
            with self.assertRaises(OSError):
                uploads.content(store, row)
            # Symlink on the per-upload folder is also refused.
            place.unlink()
            place.parent.rmdir()
            outside_dir = root/"outside-dir"
            outside_dir.mkdir()
            (outside_dir/"pic.png").write_bytes(raw)
            place.parent.symlink_to(outside_dir)
            self.assertNotIn("width", uploads.shown(store, row))
            with self.assertRaises(OSError):
                uploads.content(store, row)
            place.parent.unlink()
            place.parent.mkdir(mode=0o700)
            # Hard link is refused.
            os.link(outside, place)
            self.assertNotIn("width", uploads.shown(store, row))
            with self.assertRaises(ValueError):
                uploads.content(store, row)
            # Modified content fails the stored sha256 check.
            place.unlink()
            place.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                uploads.content(store, row)
            # On-disk growth past MAX_FILE is refused even when the DB size column is smaller.
            with patch.object(media, "MAX_FILE", len(raw)+10):
                place.write_bytes(b"x"*(len(raw)+20))
                with self.assertRaises(ValueError):
                    uploads.content(store, row)

    @unittest.skipIf(machine.WINDOWS, "Windows has no POSIX FIFO files")
    def test_fifo_does_not_block_shown_or_content(self):
        raw = base64.b64decode(PNG)
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/"hub.sqlite3")
            saved = uploads.save(store, "host", "pic.png", len(raw), io.BytesIO(raw))
            with store.db() as db:
                row = dict(db.execute("SELECT * FROM uploads WHERE id=?", (saved["id"],)).fetchone())
            place = uploads.path(store, row)
            place.unlink()
            os.mkfifo(place)
            self.assertNotIn("width", uploads.shown(store, row))
            with self.assertRaises(ValueError):
                uploads.content(store, row)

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

    def test_linked_picture_revision_changes_on_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"docs").mkdir()
            path = root/"docs/a.png"
            item = {"type":"agentMessage","id":"a","text":"![a](docs/a.png)"}
            path.write_bytes(base64.b64decode(PNG))
            before = feed.row(item, root)["files"][0]
            # Change one pixel without changing the dimensions.
            data = path.read_bytes()
            start = data.index(b"IDAT")-4
            end = data.index(b"IEND")-4
            replacement = thumbnails.chunk(b"IDAT", zlib.compress(b"\0\xff\xff"))
            path.write_bytes(data[:start]+replacement+data[end:])
            os.utime(path, (100, 100))
            after = feed.row(item, root)["files"][0]
            self.assertNotEqual(before.get("revision"), after.get("revision"))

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

    @unittest.skipIf(machine.WINDOWS, "Needs Linux memory files and /proc")
    @unittest.skipUnless(Path("/usr/bin/gdk-pixbuf-thumbnailer").is_file(), "needs gdk-pixbuf-thumbnailer")
    def test_host_preview_handles_small_and_large_uncompressed_pngs(self):
        _, small, big = self._sample_pngs()
        self.assertEqual(struct.unpack(">II", thumbnails.host_preview(big)[16:24]), (512, 512))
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
        p.update(false,false);
        if(!original.disabled||!choose.disabled)throw Error("offline picker enabled");
        p.update(true,true);
        if(!choose.disabled)throw Error("can add while sending");
        input.files=[{name:"waiting.txt",size:1}];
        await input.onchange();
        if(!p.pending()||uploaded.length)throw Error("did not wait for send");
        tray.children.at(-1).children.at(-1).onclick();
        if(p.pending())throw Error("could not remove waiting file");
        p.update(true,false);
        let opened=false;
        input.click=()=>{opened=true;};
        choose.onclick();
        if(!opened||original.disabled||choose.disabled)throw Error("picker unavailable");
        const photo=(name,type,byte)=>({name,type,size:4_000_000,lastModified:byte,async arrayBuffer(){return new Uint8Array([byte]).buffer;}});
        input.files=[photo("a.jpg","image/jpeg",1)];
        const pending=input.onchange();
        if(!p.pending())throw Error("unfinished photo ready to send");
        await pending;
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
    def test_ios_jpeg_fallback_paints_white_background_for_later_transparent_images(self):
        script = """
        const webpOk=process.argv[2]==="webp";
        const encodes=[];
        let seq=0;
        const elem=(tag="")=>{
          const el={tag,className:"",type:"",title:"",alt:"",src:"",textContent:"",hidden:false,disabled:false,checked:false,value:"",max:0,
            dataset:{},children:[],append(...a){this.children.push(...a);},replaceChildren(...a){this.children=a;},
            setAttribute(){},addEventListener(){},contains(){return false;},querySelectorAll(){return [];},click(){}};
          if(tag==="canvas"){
            let w=0,h=0,ops=[];
            const ctx={imageSmoothingQuality:"",globalCompositeOperation:"source-over",fillStyle:"#000",
              drawImage(){ops.push(["draw"]);},
              fillRect(x,y,rw,rh){ops.push(["fill",ctx.globalCompositeOperation,ctx.fillStyle,x,y,rw,rh]);}};
            const reset=()=>{ops=[];ctx.globalCompositeOperation="source-over";ctx.fillStyle="#000";};
            Object.defineProperty(el,"width",{get:()=>w,set:v=>{w=v;reset();}});
            Object.defineProperty(el,"height",{get:()=>h,set:v=>{h=v;reset();}});
            el.getContext=()=>ctx;
            el.toBlob=(cb,format,quality)=>{
              encodes.push({format,quality,ops:ops.slice()});
              const pixels=w*h;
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
        scale.value="2048";input.files=[];
        const form={...elem("form"),querySelector:s=>({".choose-image":choose,"input[type=file]":input,".attachment-tray":tray,".original input":original,".review-scale":scale,".review-mode":mode})[s]};
        const p=picker(form,elem("div"),()=>{},()=>{},async file=>({id:"u1",name:file.name}));
        p.update(true,false);
        const photo=(name,type,byte)=>({name,type,size:4_000_000,lastModified:byte,async arrayBuffer(){return new Uint8Array([byte]).buffer;}});
        input.files=[photo("first.jpg","image/jpeg",1)];
        await input.onchange();
        input.files=[photo("alpha.webp","image/webp",2)];
        await input.onchange();
        input.files=[photo("alpha.png","image/png",3)];
        await input.onchange();
        console.log(JSON.stringify(encodes));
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
            white = ["fill", "destination-over", "#fff", 0, 0, 2048, 1536]
            self.assertEqual(ios, [
                {"format": "image/webp", "quality": 0.92, "ops": [["draw"]]},
                {"format": "image/jpeg", "quality": 0.92, "ops": [["draw"], white]},
                {"format": "image/jpeg", "quality": 0.92, "ops": [["draw"], white]},
                {"format": "image/png", "quality": 0.92, "ops": [["draw"]]},
                {"format": "image/jpeg", "quality": 0.84, "ops": [["draw"], white]},
            ])
            desktop = run("webp")
            self.assertEqual(desktop, [
                {"format": "image/webp", "quality": 0.92, "ops": [["draw"]]},
                {"format": "image/webp", "quality": 0.92, "ops": [["draw"]]},
                {"format": "image/png", "quality": 0.92, "ops": [["draw"]]},
                {"format": "image/webp", "quality": 0.84, "ops": [["draw"]]},
            ])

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
        dialog.onclick({target:save});
        if(!dialog.open)throw Error("download closed preview");
        find(dialog,"mp-close").onclick();
        const totals={downloads,asked:asked.length,revoked:revoked.length};
        let finish;
        const first=showPictures(items.slice(0,2).map(([entry])=>entry),0,file=>file===items[0][0].file?
          new Promise(resolve=>{finish=resolve;}):blobs.get(file),()=>"");
        await dialog.children[1].children.find(el=>el.dataset?.step===1).onclick();
        finish(items[0][1]);
        await first;
        if(find(dialog,"mp-save").download!=="Picture.jpeg")throw Error("late picture replaced next download");
        find(dialog,"mp-close").onclick();
        console.log(JSON.stringify(totals));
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
