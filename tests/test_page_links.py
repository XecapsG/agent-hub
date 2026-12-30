"""Follow the files a device requests, including lazy pages, without a network."""
import json
import re
from types import SimpleNamespace
import unittest
from urllib.parse import urljoin

from controller import door
from hub import server


class PageLinks(unittest.TestCase):
    def get(self, path, handler=server.Handler):
        replies = []
        request = object.__new__(handler)
        request.server = SimpleNamespace(cfg={}, store=False)
        request.command, request.path, request.headers, request.actor = "GET", path, {}, "owner"
        request.key, request.door = None, SimpleNamespace(baked=lambda key: "")
        request.reply = lambda *args: replies.append(args)
        request.fail = lambda exc: self.fail(f"{path}: {exc}")
        request.do_GET()
        self.assertEqual(replies[0][0], 200, path)
        return replies[0][1:]

    def test_files(self):
        page = self.get("/ultra")[0].decode()
        device = self.get("/ultra", door.DeviceHandler)[0].decode()
        self.assertIn('name="sign-in"', device)
        prefix = "/v/"+server.build()+"/"
        # A preload alone never applies a style or runs a script.
        needed = set(re.findall(r'<(?:script|link) (?!rel="(?:module)?preload")[^>]*(?:src|href)="([^"]+)"', device+page))
        scripts = re.findall(r'<script [^>]*src="([^"]+)"', page)
        self.assertEqual(scripts, [prefix+"boot.js", prefix+"ultra.js"])
        preloads = set(re.findall(r'rel="modulepreload" href="([^"]+)"', page))
        self.assertIn(scripts[-1], preloads)
        seen = set()
        while needed:
            path = needed.pop()
            if path in seen:
                continue
            seen.add(path)
            body, mime = self.get(path)
            self.assertTrue(body, path)
            ext = path.rsplit(".", 1)[1]
            self.assertEqual(mime, {"js":"text/javascript", "css":"text/css", "png":"image/png",
                                    "webp":"image/webp", "webmanifest":"application/manifest+json"}[ext], path)
            if ext in ("js", "css"):
                name = path.split("/")[-1]
                if (server.STATIC/name).is_file():
                    self.assertTrue(body == (server.STATIC/name).read_bytes(), path)
            if ext == "js":
                source = body.decode()
                imports = re.findall(r'\b(?:from|import)\s*["\x27](\.[^"\x27]+)["\x27]', source)
                if path in preloads:
                    for name in imports:
                        self.assertIn(urljoin(path, name), preloads, path)
                for name in re.findall(r'(?:import|addModule)\(\s*["\x27]([^"\x27?]+)', source):
                    if server.targets.CODED or not name.startswith(("./own-", "./ultra-studio.")):
                        imports.append(name)
                needed.update(urljoin(path, name) for name in imports)
            elif ext == "css":
                needed.update(urljoin(path, name) for name in re.findall(r'url\(["\x27]?([^"\x27)]+)', body.decode()))
            elif ext == "webmanifest":
                manifest = json.loads(body)
                self.assertEqual(self.get(manifest["start_url"])[1], "text/html")
                needed.update(icon["src"] for icon in manifest["icons"])
            elif ext == "png":
                self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")
            else:
                self.assertEqual(body[8:12], b"WEBP")
        self.assertEqual(preloads-seen, set())
        # A deleted import or stylesheet link also leaves a real source file behind.
        reached = {path.split("/")[-1] for path in seen}
        for file in server.STATIC.iterdir():
            if file.suffix in (".js", ".css") and "/"+file.name not in door.OPEN:
                self.assertIn(file.name, reached)

    def test_controls(self):
        page = self.get("/ultra")[0].decode()
        scripts = "\n".join(p.read_text() for p in server.STATIC.glob("*.js"))
        ids = re.findall(r' id="([\w-]+)"', page)
        self.assertEqual(len(ids), len(set(ids)))
        styles = "\n".join(p.read_text() for p in server.STATIC.glob("*.css"))
        # A few IDs only hook up styles or name a dialog for a screen reader.
        made = set(re.findall(r'(?:\bid="|\.id\s*=\s*"|select\(")([\w-]+)"', scripts))
        made.update(re.findall(r'shelf\("\w+","(\w+)"', scripts))
        used = set(re.findall(r'(?:\$|querySelector(?:All)?)\(["\x27]#([\w-]+)', scripts))
        self.assertEqual(used-made-set(ids), set())
        labels = set(re.findall(r'aria-(?:controls|labelledby)="([^"]+)"', page))
        self.assertEqual(labels-set(ids), set())
        for name in set(ids)-used-labels:
            self.assertTrue(re.search(rf"#{re.escape(name)}(?![\w-])", styles), name)
        icons = scripts.split("const icons = {")[1].split("};")[0]
        for key, path in re.findall(r'export const (\w+Path)="([Mm][^"]+)";', scripts):
            icons = icons.replace(":"+key, ':"'+path+'"')
        for icon in re.findall(r'data-icon="(\w+)"', page)+re.findall(r'\bicon\("(\w+)"', scripts):
            self.assertRegex(icons, rf'\b{icon}:"[^"]+"')
        for event in re.findall(r'new (?:Custom)?Event\("(\w+)"', scripts):
            listener = rf'(?:addEventListener|on)\("{event}"|\[[^\]\n]*"{event}"[^\]\n]*\]\)addEventListener'
            self.assertTrue(re.search(listener, scripts), event)

    def test_chat_shell(self):
        chat = (server.STATIC/"chat.js").read_text()
        shell = chat.split("panel.innerHTML = `", 1)[1].split("`;", 1)[0]
        self.assertNotIn("data-studio", set(re.findall(r"data-[\w-]+", chat)))
        self.assertNotRegex(shell, r'class="(?:chat-head|welcome)"[^>]*>\s*<img')
        self.assertNotIn("<small>", shell.split('class="compose-actions"', 1)[1])
        self.assertIn('text.setAttribute("aria-label"', chat)
        self.assertIn('$(".dialogue").setAttribute("aria-label"', chat)

    def test_shared_icon_paths(self):
        scripts = "\n".join((server.STATIC/name).read_text() for name in ("ultra.js", "faces.js", "floating.js", "switcher.js"))
        paths = re.findall(r'"([Mm][0-9][a-zA-Z0-9 .,-]+)"', scripts)
        self.assertGreater(len(paths), 20)
        self.assertEqual([p for p in set(paths) if paths.count(p) > 1], [])

    def test_gallery(self):
        index = json.loads((server.STATIC/"img/bg/index.json").read_text())
        films = server.films()
        paths = [f"/img/face_{model}_{n}.webp" for model, faces in index["faces"].items() for n in faces]
        for picture in index["pictures"]:
            for shape in ("p", "l"):
                if shape not in picture:
                    continue
                paths.extend(f"/img/bg/{picture['id']}-{shape}{size}.webp" for size in ("", "-small"))
                if video := picture[shape].get("video"):
                    for name in (video["file"], *video.get("acts", {}).values()):
                        self.assertIn(name, films)
        for path in paths:
            body, mime = self.get(path)
            self.assertEqual((mime, body[8:12]), ("image/webp", b"WEBP"), path)
