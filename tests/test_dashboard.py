import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import socket
import struct
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from controller import seat, workspaces
from controller.gateway import OwnerHandler
from hub.__main__ import main
from hub import system
from hub.config import ROOT, load_config
from hub.names import HOST
from hub.dashboard import Sampler, brief, dashboard, health
from hub.markdown import progress, render
from hub import server
from hub.server import ASSETS, Handler
from hub.store import Problem, REQUEST_FIELDS, Store


class MemorySocket:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def settimeout(self, value):
        pass

    def makefile(self, mode, size):
        return self.request

    def sendall(self, value):
        self.response.extend(value)


class PeerSocket(socket.socket):
    peer_uid = None

    def getsockopt(self, level, optname, *args):
        if level == socket.SOL_SOCKET and optname == socket.SO_PEERCRED and self.peer_uid is not None:
            return struct.pack("i2I", os.getpid(), self.peer_uid, os.getgid())
        return super().getsockopt(level, optname, *args)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for text in (None, "{}", '{"owners": []}', '{"owners": "me"}'):  # A new installation lets nobody in.
            if text:
                (self.root/"config").mkdir(exist_ok=True)
                (self.root/"config/hub.json").write_text(text)
            with self.assertRaisesRegex(ValueError, "^config/hub.json .*owners.*config/example.json"):
                load_config(self.root)
        # Without a word about who checks the login nothing starts, instead of trusting a header that anybody can send.
        for given in ({}, {"signin": "device"}, {"sign_in": None}, {"sign_in": "Device"}, {"sign_in": ["device"]}, {"sign_in": ""}):
            (self.root/"config/hub.json").write_text(json.dumps({"owners": ["owner@example.invalid"], **given}))
            with self.assertRaisesRegex(ValueError, '"sign_in": "device"'):
                load_config(self.root)
        (self.root/"config/hub.json").write_text('{"owners": ["owner@example.invalid"], "sign_in": "tailscale"}')
        self.cfg = load_config(self.root)
        self.assertEqual(self.cfg["project_root"], str(Path.home()))
        self.store = Store(self.root/"data/test.sqlite")
        self.login = self.cfg["owners"][0]
        self.now = time.time()

    def http(self, method, path, headers=(), data=None):
        payload = json.dumps(data).encode() if data is not None else b""
        lines = [f"{method} {path} HTTP/1.1", *headers]
        if data is not None:
            lines += ["Content-Type: application/json", f"Content-Length: {len(payload)}"]
        sock = MemorySocket(("\r\n".join(lines)+"\r\n\r\n").encode()+payload)
        Handler(sock, ("local",0), SimpleNamespace(cfg=self.cfg, store=self.store))
        head, body = bytes(sock.response).split(b"\r\n\r\n",1)
        self.assertIn(b"X-Frame-Options: DENY", head)
        # With "no-referrer" Safari sends `Origin: null`, and no chat opens on an iPhone.
        self.assertIn(b"Referrer-Policy: same-origin", head)
        self.assertIn(b"Content-Security-Policy: default-src 'self'", head)
        return int(head.split()[1]), body

    def headers(self, write=False):
        return ["Host: localhost:8190", "Tailscale-User-Login: "+self.login]+(["X-Hub: 1"] if write else [])

    def test_auth_and_fixed_assets(self):
        host, login = self.headers()
        for hdrs in ([host],[host,login,login],[host,"Tailscale-User-Login: foreign"],[login],
                     ["Host: foreign",login],[host,host,login],[host,login+", other"]):
            self.assertEqual(self.http("GET","/",hdrs)[0],403)
        for verb in ("POST","PATCH","DELETE","PUT","OPTIONS","HEAD"):
            self.assertEqual(self.http(verb,"/api/plans",self.headers(),{})[0],403)
        self.assertEqual(self.http("POST","/api/plans",[*self.headers(True),"X-Hub: 1"],{})[0],403)
        for path in ASSETS:
            self.assertEqual(self.http("GET",path,self.headers())[0],200)
        self.assertEqual(self.http("GET","/api/dashboard",["Host: "+(HOST or "localhost"),login])[0],200)
        for path in ("/hub/store.py","/../config/hub.json","/api/shell"):
            self.assertEqual(self.http("GET",path,self.headers())[0],404)

    def test_replaced_pages_lead_to_the_new_one(self):
        for path in ("/", "/collaboration", "/?from=bookmark"):
            sock = MemorySocket(("\r\n".join([f"GET {path} HTTP/1.1", *self.headers()])+"\r\n\r\n").encode())
            Handler(sock, ("local",0), SimpleNamespace(cfg=self.cfg, store=self.store))
            head, body = bytes(sock.response).split(b"\r\n\r\n",1)
            self.assertEqual((head.split()[1], body), (b"302", b""))
            self.assertIn(b"\r\nLocation: /ultra\r\n", head)
        for path in ("/app.js", "/home.js", "/collaboration.js", "/index.html"):
            self.assertEqual(self.http("GET",path,self.headers())[0],404)

    def test_page_knows_its_version_and_can_be_installed(self):
        with tempfile.TemporaryDirectory() as folder, patch("hub.server.STATIC", Path(folder)):
            (Path(folder)/"ultra.js").write_text("1")
            first = server.build()
            self.assertEqual(server.build(), first)
            (Path(folder)/"ultra.js").write_text("22")
            self.assertNotEqual(server.build(), first)
        manifest = json.loads(self.http("GET","/app.webmanifest",self.headers())[1])
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/ultra", "standalone"))
        for icon in manifest["icons"]:
            code, body = self.http("GET",icon["src"],self.headers())
            self.assertEqual((code, body[1:4]), (200, b"PNG"))
            self.assertEqual("%dx%d" % struct.unpack(">II", body[16:24]), icon["sizes"])
        self.assertEqual(self.http("GET","/app.webmanifest",["Host: localhost:8190"])[0],403)
        code, body = self.http("GET","/targets.js",self.headers())
        self.assertEqual((code, body[:21]), (200, b"export const targets="))
        self.assertEqual(self.http("GET","/targets.js",["Host: localhost:8190"])[0],403)

    def test_many_connections_can_wait_at_once(self):
        # Nothing accepts here, as on a machine that is too busy for a moment.
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            stack.enter_context(server.UnixServer(folder+"/hub.sock", Handler))
            for _ in range(200):
                client = stack.enter_context(socket.socket(socket.AF_UNIX))
                client.setblocking(False)
                client.connect(folder+"/hub.sock")

    def test_socket_and_lock_folders_are_private(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        seen = []
        run_dir = self.root/"run"
        run_dir.mkdir(mode=0o711)
        run_dir.chmod(0o711)
        def inspect(web):
            seen.append((stat.S_IMODE(run_dir.stat().st_mode), stat.S_IMODE((run_dir/"hub.sock").stat().st_mode)))
        sampler = lambda store, cfg: SimpleNamespace(start=lambda: None, stop=threading.Event())
        with patch.object(server, "Sampler", sampler), patch.object(server.UnixServer, "serve_forever", inspect):
            server.serve(self.store, self.cfg, directory=run_dir, unix_handler=OwnerHandler)
        self.assertEqual(seen, [(0o700, 0o600)])
        for name, hold in (("seat", lambda: seat.exclusive("host")), ("workspaces", workspaces.alone)):
            locks = self.root/name
            with patch.object(seat, "LOCKS", locks), hold():
                self.assertEqual(stat.S_IMODE(locks.stat().st_mode), 0o700, name)

    def test_unix_peer_uid_is_checked_on_all_routes(self):
        def request(handler_cls, method, path, data=None, peer_uid=None, tcp=False):
            payload = json.dumps(data).encode() if data is not None else b""
            lines = [f"{method} {path} HTTP/1.1", "Host: localhost", "Tailscale-User-Login: "+self.login]
            if method != "GET":
                lines.append("X-Hub: 1")
            if data is not None:
                lines += ["Content-Type: application/json", f"Content-Length: {len(payload)}"]
            raw = ("\r\n".join(lines)+"\r\n\r\n").encode()+payload
            if tcp:
                with socket.create_server(("127.0.0.1", 0)) as listener, socket.create_connection(listener.getsockname()) as client:
                    accepted, addr = listener.accept()
                    with accepted:
                        client.sendall(raw)
                        client.shutdown(socket.SHUT_WR)
                        handler_cls(accepted, addr, SimpleNamespace(cfg=self.cfg, store=self.store))
                        accepted.shutdown(socket.SHUT_WR)
                        reply = b"".join(iter(lambda: client.recv(65536), b""))
            else:
                left, right = socket.socketpair(socket.AF_UNIX)
                with right:
                    server_sock = PeerSocket(left.family, left.type, left.proto, fileno=left.detach())
                    server_sock.peer_uid = peer_uid
                    with server_sock:
                        right.sendall(raw)
                        right.shutdown(socket.SHUT_WR)
                        handler_cls(server_sock, ("", 0), SimpleNamespace(cfg=self.cfg, store=self.store))
                        server_sock.shutdown(socket.SHUT_WR)
                        reply = b"".join(iter(lambda: right.recv(65536), b""))
            head, body = reply.split(b"\r\n\r\n", 1)
            return int(head.split()[1]), body

        plan = {"key": "peer-test", "fields": {"title": "Owner plan"}}
        for uid in (None, 0):
            self.assertEqual(request(OwnerHandler, "GET", "/api/dashboard", peer_uid=uid)[0], 200, uid)
        code, raw = request(OwnerHandler, "POST", "/api/plans", plan, peer_uid=0)
        self.assertEqual(code, 200)
        number = json.loads(raw)["id"]

        foreign = os.getuid() + 1
        for handler_cls in (OwnerHandler, Handler):
            for method, path, data in (
                ("GET", "/api/dashboard", None),
                ("GET", "/api/files", None),
                ("GET", "/targets.js", None),
                ("GET", "/ultra", None),
                ("POST", "/api/plans", {"key": "spoofed", "fields": {"title": "Spoofed"}}),
                ("PATCH", f"/api/plans/{number}", {"version": 1, "fields": {"status": "Planned"}}),
                ("DELETE", f"/api/plans/{number}", {"version": 1}),
            ):
                self.assertEqual(request(handler_cls, method, path, data, peer_uid=foreign)[0], 403, (handler_cls.__name__, method, path))
        self.assertEqual(request(OwnerHandler, "GET", "/api/dashboard", tcp=True)[0], 403)
        self.assertEqual(request(OwnerHandler, "POST", "/api/plans", {"key": "tcp", "fields": {"title": "TCP"}}, tcp=True)[0], 403)
        self.assertEqual(len(self.store.plans()), 1)
        self.assertEqual(self.store.detail(number)["version"], 1)

    def test_images_and_refusal_page(self):
        host = "Host: localhost:8190"
        code, body = self.http("GET","/img/codex_idle.webp",self.headers())
        self.assertEqual((code, body[:4]), (200, b"RIFF"))
        self.assertEqual(self.http("GET","/img/codex_idle.webp",[host])[0],403)
        for path in ("/img/../server.py","/img/missing.webp","/img/Codex_idle.webp","/img/codex_idle.png"):
            self.assertEqual(self.http("GET",path,self.headers())[0],404)
        code, body = self.http("GET","/",[host,"Tailscale-User-Login: foreign"])
        self.assertEqual(code,403)
        self.assertIn("No access".encode(), body)
        for path in ("/403.css","/img/bg_403.webp"):
            self.assertEqual(self.http("GET",path,[host])[0],200)
        self.assertEqual(self.http("GET","/api/dashboard",[host])[0],403)
        self.assertEqual(self.http("GET","/app.js",[host])[0],403)

    def test_plan_lifecycle_http_and_persistence(self):
        payload = {"key":"fixture-key","fields":{"title":"Inspection","body":"- [x] Checked\n- [ ] To do","tags":["operations"]}}
        def post(data):
            code, raw = self.http("POST","/api/plans",self.headers(True),data)
            return code,json.loads(raw)
        code, item = post(payload)
        self.assertEqual(code,200)
        self.assertEqual(post(payload)[1]["id"],item["id"])
        self.assertEqual(post({**payload,"fields":{"title":"Different"}})[0],409)
        path="/api/plans/"+str(item["id"])
        def change(data):
            code, raw = self.http("PATCH",path,self.headers(True),data)
            return code,json.loads(raw)
        self.assertEqual(change({"version":1,"fields":{"status":"Planned"}})[1]["version"],2)
        self.assertEqual(change({"version":1,"fields":{"status":"In progress"}}),(409,{"error":"It was changed somewhere else"}))
        code, raw = self.http("DELETE",path,self.headers(True),{"version":2})
        self.assertEqual((code,json.loads(raw)["archived"]),(200,1))
        self.store = Store(self.store.path)
        self.assertEqual(change({"version":3,"archived":False})[1]["archived"],0)
        detail = json.loads(self.http("GET",path,self.headers())[1])
        self.assertEqual(detail["checklist"],[1,2])
        history = detail["history"]
        self.assertEqual(len(history),4)
        self.assertIsNone(history[-1]["before"])
        self.assertEqual(history[-2]["before"]["status"],"Idea")
        self.assertEqual(history[-2]["after"]["status"],"Planned")
        self.assertTrue(all(r["actor"]==self.login for r in history))
        self.assertEqual(len(self.store.plans()),1)
        self.assertEqual(change({"version":4,"fields":{"target":"invalid"}})[0],400)
        self.assertEqual(change({"version":4,"fields":{"bogus":"a"}})[0],400)
        self.assertEqual(self.store.detail(item["id"])["version"],4)

    def test_parallel_create_and_stale_edit(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            def create(_):
                return self.store.save("cli/test",{"title":"one"},key="shared")["id"]
            ids = list(pool.map(create,range(8)))
            self.assertEqual(len(set(ids)),1)
            def write(i):
                try:
                    self.store.save("cli/test",{"body":str(i)},number=ids[0],version=1)
                    return 200
                except Problem as exc:
                    return exc.status
            self.assertEqual(sorted(pool.map(write,range(6))),[200]+[409]*5)
        self.assertEqual(len(self.store.detail(ids[0])["history"]),2)

    def test_markdown_escapes_and_allowlist(self):
        body = "# Title\n- [X] **Done**\n- [ ] Not done\n* `<img src=x>`\n[Guide](https://example.org/a?q=1&b=2)\n<script>x</script>\n[x](javascript:alert(1))\n[x](//outside.test)\n[x](data:text/html,x)\n[x](https://[)"
        out=render(body)
        self.assertIn("<h1>Title</h1>",out)
        self.assertIn("<strong>Done</strong>",out)
        self.assertIn("<code>&lt;img src=x&gt;</code>",out)
        self.assertIn('href="https://example.org/a?q=1&amp;b=2"',out)
        self.assertNotIn("<script>",out)
        self.assertEqual(out.count("href="),1)
        self.assertEqual(progress(body),[1,2])

    def snapshot(self, now):
        boot = {"at":now-200,"kind":"reboot","unclean":True}
        return {"hardware":{"at":now,"monitor":{"latest":{"at":now,"cpu_temp_c":95,"gpu_temp_c":85},"history":[]},"boots":[boot]},
                "storage":{"at":now,"disks":[{"path":"/","pct":85,"at":now}]},
                "services":[{"state":"failed","load":"loaded","scope":"user","unit":"fixture","at":now}],
                "spool":{"failed":1,"at":now},"projects":[],"unmatched":[],"queues":[]}

    def test_host_monitor_row_warns_and_feeds_server_history(self):
        at = system.timestamp("2026-01-02 10:00:00")
        path = self.root/"readings.csv"
        path.write_text(",".join(("utc", *system.METRICS))+"\n"
                        "2026-01-01 11:00:00,86,20,8,40,10,0,500,30\n"
                        "2026-01-02 10:00:00,90.5,25,8,40,10,0,500,30\n"
                        "2026-01-02 10:00:10,85,20\n")
        snap = self.snapshot(at)
        snap["hardware"]["monitor"] = system.monitor(path, at+10)
        self.store.cache_put("overview", at+10, snap)
        data = dashboard(self.store, self.cfg, at+10)
        monitor = data["hardware"]["monitor"]
        self.assertEqual([(s["cpu_temp_c"], s["cpu_util_pct"]) for s in monitor["history"]], [(86,20),(90.5,25)])
        self.assertEqual(monitor["latest"]["at"], at)
        issues = {i["key"]:i for i in data["issues"]}
        self.assertEqual((issues["cpu"]["level"], issues["cpu"]["evidence"], issues["cpu"]["at"]),
                         ("Warning", "90.5 °C", at))
        self.assertNotIn("monitor", issues)
        stale = {i["key"] for i in dashboard(self.store, self.cfg, at+61)["issues"]}
        self.assertIn("monitor", stale)
        self.assertNotIn("cpu", stale)

    def test_only_unseen_boots_in_last_30_days_are_aggregated(self):
        now = self.now
        day = 86400
        snap = self.snapshot(now)
        history = [{"kind":"reboot", "at":now-age, "unclean":unclean}
                   for age, unclean in [(10,False),(60,True),(day,True),(30*day,True),(30*day+1,True)]]
        snap["hardware"]["boots"] = history
        self.store.cache_put("overview", now, snap)

        def web():
            return json.loads(self.http("GET","/api/dashboard",self.headers())[1])

        def report(data):
            return [i for i in data["issues"] if i["key"].startswith("boot/")]

        with patch("hub.dashboard.time.time", return_value=now):
            [issue] = report(web())
            self.assertEqual(issue["at"], now-60)
            self.assertIn("3 unconfirmed starts", issue["evidence"])
            self.http("POST","/api/briefing/seen",self.headers(True),{"until":now-day})
            [issue] = report(web())
            self.assertIn("1 unconfirmed start", issue["evidence"])
            self.http("POST","/api/briefing/seen",self.headers(True),{"until":issue["at"]})
            self.assertEqual(report(web()), [])
            self.assertEqual(web()["hardware"]["boots"], history)
            first = brief(self.store, self.cfg, "boots")
            self.assertEqual(first.count("Power loss"), 1)
            self.assertIn("3 unconfirmed starts", first)
            history.insert(0, {"kind":"reboot", "at":now-5, "unclean":True})
            self.store.cache_put("overview", now, snap)
            self.assertIn("1 unconfirmed start ", brief(self.store, self.cfg, "boots"))
            self.assertNotIn("Power loss", brief(self.store, self.cfg, "boots"))
            self.assertIn("4 unconfirmed starts", brief(self.store, self.cfg, "other-reader"))

    def test_service_alerts_follow_unit_lifecycle(self):
        units = {
            "session-migration": ("oneshot","success","inactive","dead"),
            "waiting": ("simple","success","activating","start"),
            "finishing": ("notify","success","deactivating","stop"),
            "worker": ("exec","success","inactive","dead"),
            "crashed": ("oneshot","exit-code","failed","failed"),
            "failed-job": ("oneshot","timeout","inactive","dead"),
            "skipped": ("oneshot","exec-condition","inactive","dead"),
            "running": ("forking","success","active","running"),
        }
        def run(args):
            if "list-unit-files" in args:
                return "".join(f"{name}.service enabled\n" for name in units)
            props = dict(zip(("Type","Result","ActiveState","SubState"), units[args[-1].removesuffix(".service")]))
            selected = args[args.index("-p")+1].split(",")
            return "\n".join(f"{key}={value}" for key,value in props.items() if key in selected)
        snap = self.snapshot(self.now)
        snap["services"], _, _ = system.services({**self.cfg,"services":[]}, self.now, run)
        self.store.cache_put("overview", self.now, snap)
        data = dashboard(self.store,self.cfg,self.now)
        self.assertEqual(len(data["services"]),len(units))
        self.assertEqual({i["key"] for i in data["issues"] if i["key"].startswith("service/")},
                         {"service/user/"+name+".service" for name in ("worker","crashed","failed-job")})

    def test_thresholds_boot_seen_and_cursor_independence(self):
        now=self.now
        Sampler(self.store,self.cfg,collect_fn=lambda _cfg,_at:self.snapshot(now)).sample()
        for offset in (-2,7,8):
            target=(datetime.fromtimestamp(now).date()+timedelta(days=offset)).isoformat()
            self.store.save("fixture",{"title":f"due{offset}","target":target},key=str(offset))
        data=dashboard(self.store,self.cfg,now)
        issues = {i["key"]:i for i in data["issues"]}
        self.assertEqual(issues["cpu"]["level"],"Critical")
        self.assertEqual(issues["gpu"]["level"],"Warning")
        self.assertIn("disk//",issues)
        self.assertIn("spool",issues)
        self.assertIn("service/user/fixture",issues)
        self.assertIn("plan/1",issues)
        self.assertIn("plan/2",issues)
        self.assertNotIn("plan/3",issues)
        boot=next(i for i in data["issues"] if i["key"].startswith("boot/"))
        self.http("POST","/api/briefing/seen",self.headers(True),{"until":boot["at"]})
        rendered=json.loads(self.http("GET","/api/dashboard",self.headers())[1])
        self.assertNotIn(boot["key"],[i["key"] for i in rendered["issues"]])
        self.assertIn("new or changed · Power loss",brief(self.store,self.cfg,"reader1"))
        second=brief(Store(self.store.path),self.cfg,"reader1")
        self.assertNotIn("Power loss",second)
        self.assertIn("still open · CPU ",second)
        self.assertNotIn("new or changed",second)
        self.assertIn("new or changed · Power loss",brief(self.store,self.cfg,"reader2"))
        data=dashboard(self.store,self.cfg,now+121)
        self.assertIn("monitor",[i["key"] for i in data["issues"]])
        self.assertNotIn("cpu",[i["key"] for i in data["issues"]])

    def test_empty_queue_and_cli_interoperability(self):
        self.assertEqual(json.loads(self.http("GET","/api/dashboard",self.headers())[1])["requests"],[])
        args=["request","add"]
        for k in REQUEST_FIELDS:
            args.extend(["--"+k.replace("_","-"),k])
        # CLI and HTTP point at the same temporary installation.
        self.store=Store(self.root/"data/hub.sqlite3")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(args,root=self.root),0)
        number=json.loads(output.getvalue())["id"]
        self.assertEqual(self.http("PATCH",f"/api/requests/{number}",self.headers(True),{"status":"Under review"})[0],200)
        self.assertEqual(self.store.requests()[0]["status"],"Under review")
        self.assertEqual(self.http("POST","/api/requests",self.headers(True),{})[0],400)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["health"],root=self.root),0)
        self.assertEqual(len(output.getvalue().splitlines()),1)
        self.assertEqual(json.loads(output.getvalue())["integrity"],"ok")
        self.assertFalse(health(self.store)["overview"]["fresh"])

    def test_installed_cli_wrapper_in_separate_processes(self):
        shutil.copytree(ROOT/"hub",self.root/"hub",ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT/"bin",self.root/"bin")
        exe=self.root/"bin/hub"
        def cli(*args):
            return subprocess.check_output([exe,*args],cwd=self.root.parent,text=True)
        created=json.loads(cli("plan","add","A small plan","--key","cli","--tag","fixture"))
        self.assertEqual(json.loads(cli("plan","list"))[0]["id"],created["id"])
        self.assertIn("A small plan",cli("brief","--since-cursor","cli"))
        self.assertNotIn("New or changed",cli("brief","--since-cursor","cli"))
        self.assertEqual(json.loads(cli("health"))["integrity"],"ok")
        self.assertTrue((self.root/"data/hub.sqlite3").is_file())
