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
from hub import client, machine, names, projects, system, targets
from hub.config import ROOT, load_config
from hub.names import HOST
from hub.dashboard import Sampler, brief, dashboard, health
from hub.markdown import progress, render
from hub import markdown, server
from hub.server import ASSETS, Handler
from hub.store import Problem, REQUEST_FIELDS, Store
import ground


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


class MarkdownTests(unittest.TestCase):
    def test_plan_link_keeps_parentheses_in_the_path_like_chat(self):
        url = "https://example.com/a(b)"
        self.assertEqual(render(f"[open]({url})"), f'<p><a href="{url}" rel="noreferrer">open</a></p>')
        self.assertEqual(render(f"[open]({url}"), f"<p>[open]({url}</p>")

    def test_plan_links_with_a_user_or_bad_port_stay_text(self):
        for host in ("user@example.com", "example.com:x", "example.com:65536"):
            text = f"[open](https://{host})"
            self.assertEqual(render(text), f"<p>{text}</p>")

    def test_markup_inside_a_plan_line_stays_text(self):
        line = '<start> **<bold>** [<label>](https://example.com/a"b)'
        self.assertEqual(render(line), '<p>&lt;start&gt; <strong>&lt;bold&gt;</strong> '
                         '<a href="https://example.com/a&quot;b" rel="noreferrer">&lt;label&gt;</a></p>')


class BootTests(unittest.TestCase):
    def test_boot_cursors_are_per_reader(self):
        from hub.dashboard import boot_cursor
        self.assertNotEqual(boot_cursor("one"), boot_cursor("two"))


class CommandChecks(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("hub.__main__.load_config", return_value={"project_root": "/srv"}))
        self.store = self.enterContext(patch("hub.__main__.Store")).return_value
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_oversized_withdraw_id(self):
        with patch("hub.asks.withdraw", return_value={}) as withdraw:
            self.assertEqual(main(["ask", "host", "--withdraw", "9"*30]), 1)
        withdraw.assert_not_called()

    def test_plan_retry_keeps_key_and_target(self):
        self.store.save.return_value = {}
        self.assertEqual(main(["plan", "add", "Review", "--key", "first", "--target", "2027-01-01"]), 0)
        call = self.store.save.call_args
        self.assertEqual((call.kwargs["key"], call.args[1]["target"]), ("first", "2027-01-01"))

    def test_empty_retry_key_cannot_create_a_plan(self):
        self.store.save.return_value = {}
        self.assertEqual(main(["plan", "add", "Review", "--key", ""]), 1)
        self.store.save.assert_not_called()

    def test_add_links_cannot_silently_drop_a_task(self):
        with patch("hub.reports.add_links", return_value={}) as save:
            self.assertEqual(main(["report", "--add", "1", "--task", "A", "--link", "chat/host"]), 1)
        save.assert_not_called()


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for text in (None, "{}", '{"owners": []}', '{"owners": "me"}'):  # A new installation lets nobody in.
            if text:
                (self.root/"config").mkdir(exist_ok=True)
                (self.root/"config/hub.json").write_text(text)
            with self.assertRaisesRegex(ValueError, "^config/hub.json .*owners.*bin.hub(\\.cmd)? setup"):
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

    @unittest.skipUnless(machine.SOCKETS, ground.LINUX_ONLY)
    def test_many_connections_can_wait_at_once(self):
        # Nothing accepts here, as on a machine that is too busy for a moment.
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            stack.enter_context(server.UnixServer(folder+"/hub.sock", Handler))
            for _ in range(200):
                client = stack.enter_context(socket.socket(socket.AF_UNIX))
                client.setblocking(False)
                client.connect(folder+"/hub.sock")

    @unittest.skipIf(machine.WINDOWS, "UNIX sockets and user IDs")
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

    @unittest.skipIf(machine.WINDOWS, "UNIX sockets and user IDs")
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
        self.assertEqual(change({"version":1,"fields":{"status":"In progress"}}),(409,{"error":"A newer version exists. Edits unconfirmed. Copy your changes before "
                                                                                               "checking the new version."}))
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

    def test_retry_after_edit_returns_the_current_plan(self):
        fields = {"title": "First"}
        number = self.store.save("owner", fields, key="request")["id"]
        changed = self.store.save("owner", {"title": "Updated"}, number=number, version=1)
        self.assertEqual(self.store.save("owner", fields, key="request"), changed)
        self.assertEqual(len(self.store.detail(number)["history"]), 2)

    def test_edit_does_not_restore_an_archived_plan(self):
        number = self.store.save("owner", {"title": "Old"}, key="old")["id"]
        self.store.save("owner", {}, number=number, version=1, archive=True)
        self.store.save("owner", {"body": "Correction"}, number=number, version=2)
        self.assertEqual(self.store.detail(number)["archived"], 1)

    def test_growth_uses_a_full_week(self):
        for day, size in ((1, 10), (7, 35), (8, 40)):
            self.store.size_put("lab", f"2026-01-{day:02}", day*86400, size, [])
        row = self.store.sizes()["lab"]
        self.assertEqual((row["growth"], row["base_at"]), (30, 86400))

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

    def test_markdown_links_stay_linear_and_checklists_render_once(self):
        # Nested '[' cannot enter a link label, preventing quadratic backtracking on unmatched '[' runs.
        self.assertEqual(render("[a [Guide](https://example.org)"), '<p>[a <a href="https://example.org" rel="noreferrer">Guide</a></p>')
        with patch.object(markdown, "inline", wraps=markdown.inline) as called:
            out = render("- [x] [a [Guide](https://example.org)")
        self.assertEqual(out, '<ul><li>☑ [a <a href="https://example.org" rel="noreferrer">Guide</a></li></ul>')
        self.assertEqual(called.call_count, 1)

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
            # An older tab cannot rewind this reader or acknowledge a future boot.
            self.http("POST", "/api/briefing/seen", self.headers(True), {"until": now-day})
            self.assertEqual(self.http("POST", "/api/briefing/seen", self.headers(True), {"until": now+31})[0], 400)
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
            "loop": ("simple","exit-code","activating","auto-restart"),
            "scheduled": ("simple","success","activating","auto-restart"),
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
            if "list-units" in args:
                return ""
            props = dict(zip(("Type","Result","ActiveState","SubState"), units[args[-1].removesuffix(".service")]))
            selected = args[args.index("-p")+1].split(",")
            return "\n".join(f"{key}={value}" for key,value in props.items() if key in selected)
        snap = self.snapshot(self.now)
        snap["services"], _, _ = system.services({**self.cfg,"services":[]}, self.now, run, user_units=self.root)
        self.store.cache_put("overview", self.now, snap)
        data = dashboard(self.store,self.cfg,self.now)
        self.assertEqual(len(data["services"]),len(units))
        self.assertEqual({i["key"] for i in data["issues"] if i["key"].startswith("service/")},
                         {"service/user/"+name+".service" for name in ("worker","crashed","failed-job","loop")})

    def test_missing_instance_list_or_status_is_incomplete(self):
        for list_, status in ((None, ""), ("a@one.service loaded active running", None)):
            def run(args):
                return "" if "list-unit-files" in args else list_ if "list-units" in args else status
            self.assertFalse(system.services({"services": []}, 1000, run, self.root)[2])

    @unittest.skipIf(machine.WINDOWS, "systemd and Linux process links")
    def test_user_template_service_instances_are_collected_and_alert(self):
        now = 1_800_000_000.0
        xdg = self.root/"xdg"
        wants = xdg/"systemd/user/default.target.wants"
        wants.mkdir(parents=True)
        host_unit, alpha_unit, beta_unit = names.unit("host"), names.unit("proj-alpha"), names.unit("proj-beta")
        (wants/host_unit).symlink_to(f"../{names.SEAT}@.service")
        (wants/alpha_unit).symlink_to(f"../{names.SEAT}@.service")
        hub_dir = self.root/"agent-hub"
        hub_dir.mkdir()
        self.enterContext(patch.dict(targets.BUILT_IN, host=targets.Target("host", "controller", "Host", "Hub", hub_dir)))
        proj_alpha, proj_beta = self.root/"proj-alpha", self.root/"proj-beta"
        proj_alpha.mkdir()
        proj_beta.mkdir()
        with self.store.db(True) as db:
            for ident, title, colour in (("proj-alpha", "Alpha", 0), ("proj-beta", "Beta", 1)):
                db.execute("INSERT INTO projects(id,title,folder,fresh,made,purpose,model,effort,colour,state,note,at,actor,opened,changed) "
                           "VALUES(?,?,?,1,1,'test','opus','high',?,'open','',?,'owner',?,?)", (ident, title, ident, colour, now, now, now))
        props_by_unit = {
            "agents-hub.service": {"Type": "simple", "Result": "success", "ActiveState": "active", "SubState": "running", "LoadState": "loaded", "UnitFileState": "enabled", "MainPID": "100", "WorkingDirectory": str(hub_dir), "ExecStart": "python -m hub serve"},
            "helper.service": {"Type": "simple", "Result": "success", "ActiveState": "active", "SubState": "running", "LoadState": "loaded", "UnitFileState": "enabled", "MainPID": "303", "WorkingDirectory": str(hub_dir), "ExecStart": "python -m helper"},
            host_unit: {"Type": "simple", "Result": "success", "ActiveState": "inactive", "SubState": "dead", "LoadState": "loaded", "UnitFileState": "enabled", "MainPID": "0", "WorkingDirectory": str(hub_dir), "ExecStart": "/usr/bin/python3 -B -m controller.desk host"},
            alpha_unit: {"Type": "simple", "Result": "success", "ActiveState": "active", "SubState": "running", "LoadState": "loaded", "UnitFileState": "enabled", "MainPID": "202", "WorkingDirectory": str(hub_dir), "ExecStart": "/usr/bin/python3 -B -m controller.desk proj-alpha"},
            beta_unit: {"Type": "simple", "Result": "exit-code", "ActiveState": "failed", "SubState": "failed", "LoadState": "loaded", "UnitFileState": "enabled", "MainPID": "0", "WorkingDirectory": str(hub_dir), "ExecStart": "/usr/bin/python3 -B -m controller.desk proj-beta"},
        }
        queried = []
        def run(args):
            if "list-unit-files" in args:
                return "agents-hub.service enabled enabled\nhelper.service enabled enabled\nwith-default@.service enabled enabled\n"
            if "list-units" in args:
                self.assertIn("--plain", args)
                self.assertIn("--all", args)
                return (f"agents-hub.service loaded active running Hub\n"
                        f"{alpha_unit} loaded active running Chat alpha\n"
                        f"{beta_unit} loaded failed failed Chat beta\n"
                        f"dbus.service loaded active running D-Bus\n")
            unit = args[-1]
            self.assertFalse(unit.endswith("@.service"))
            queried.append(unit)
            selected = args[args.index("-p")+1].split(",")
            return "\n".join(f"{k}={v}" for k, v in props_by_unit[unit].items() if k in selected)
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}):
            rows, associations, ok = system.services({**self.cfg, "services": []}, now, run)
        self.assertTrue(ok)
        self.assertEqual([r["unit"] for r in rows], ["agents-hub.service", "helper.service", host_unit, alpha_unit, beta_unit])
        self.assertEqual(len(queried), 5)
        self.assertEqual(associations[alpha_unit][2], 202)
        snap = self.snapshot(now)
        snap["services"] = rows
        self.store.cache_put("overview", now, snap)
        issues = {i["key"]: i for i in dashboard(self.store, self.cfg, now)["issues"]}
        self.assertEqual(issues["service/user/"+beta_unit]["title"], f"{beta_unit} Failed")
        self.assertEqual(issues["service/user/"+host_unit]["title"], f"{host_unit} Not running")
        self.assertNotIn("service/user/"+alpha_unit, issues)
        fake_proc = self.root/"proc"
        for pid, unit in ((500, alpha_unit), (600, "helper.service")):
            pdir = fake_proc/str(pid)
            pdir.mkdir(parents=True)
            (pdir/"cmdline").write_bytes(b"/usr/local/bin/claude\x00")
            (pdir/"cwd").symlink_to(proj_alpha)
            (pdir/"stat").write_text(f"{pid} (claude) S 1 {pid} {pid} 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 100\n")
            (pdir/"cgroup").write_text(f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}\n")
        proj_rows = [{"name": "proj-alpha", "path": str(proj_alpha), "title": "Alpha"},
                     {"name": "proj-beta", "path": str(proj_beta), "title": "Beta"},
                     {"name": "agent-hub", "path": str(hub_dir), "title": "Agent Hub"}]
        with targets.TARGETS.attached(self.store, self.root):
            projects.collect_projects(proj_rows, associations, now, self.root, run=lambda _args: None, proc=fake_proc)
        alpha, beta, hub_row = proj_rows
        alpha_units = {u["name"]: u for u in alpha["units"]}
        self.assertEqual(set(alpha_units), {alpha_unit, "helper.service"})
        self.assertEqual((alpha_units[alpha_unit]["agent_container"], alpha_units[alpha_unit]["agent_pids"]), (True, [500]))
        self.assertEqual(projects.state(alpha, now, 600)[0], "Running")
        self.assertEqual([(u["name"], u["agent_container"], u["agent_pids"]) for u in beta["units"]], [(beta_unit, True, [])])
        self.assertEqual(projects.state(beta, now, 600)[0], "Disconnected")
        self.assertEqual(projects.session_state(beta, beta["units"][0], now, 600), "Disconnected")
        hub_units = {u["name"]: u for u in hub_row["units"]}
        self.assertNotIn(alpha_unit, hub_units)
        self.assertNotIn(beta_unit, hub_units)
        self.assertEqual((hub_units[host_unit]["agent_container"], hub_units[host_unit]["agent_pids"]), (True, []))
        self.assertEqual(projects.session_state(hub_row, hub_units[host_unit], now, 600), "Disconnected")
        self.assertEqual((hub_units["helper.service"]["agent_container"], hub_units["helper.service"]["agent_pids"]), (False, []))
        self.assertEqual(projects.state(hub_row, now, 600)[0], "Disconnected")

    @unittest.skipIf(machine.WINDOWS, "systemd and Linux process links")
    def test_disabled_static_and_masked_template_services_are_ignored(self):
        now = 1_800_000_000.0
        xdg = self.root/"xdg"
        wants = xdg/"systemd/user/default.target.wants"
        wants.mkdir(parents=True)
        (wants/"masked@one.service").symlink_to("../masked@.service")
        (wants/"timeout@one.service").symlink_to("../timeout@.service")
        closed_unit = names.unit("closed")
        props_by_unit = {
            "masked@one.service": {"Type": "simple", "Result": "success", "ActiveState": "inactive", "SubState": "dead", "LoadState": "masked", "UnitFileState": "masked"},
            "timeout@one.service": None,
            closed_unit: {"Type": "simple", "Result": "exit-code", "ActiveState": "failed", "SubState": "failed", "LoadState": "loaded", "UnitFileState": "disabled"},
            "timer-job@daily.service": {"Type": "simple", "Result": "success", "ActiveState": "inactive", "SubState": "dead", "LoadState": "loaded", "UnitFileState": "static"},
            "dbus-:1.2-org.example@0.service": {"Type": "dbus", "Result": "success", "ActiveState": "inactive", "SubState": "dead", "LoadState": "loaded", "UnitFileState": "static"},
            "runtime@one.service": {"Type": "simple", "Result": "success", "ActiveState": "active", "SubState": "running", "LoadState": "loaded", "UnitFileState": "enabled-runtime"},
        }
        queried = []
        def run(args):
            if "list-unit-files" in args:
                return ""
            if "list-units" in args:
                return (f"{closed_unit} loaded failed failed Closed project\n"
                        "timer-job@daily.service loaded inactive dead Static timer job\n"
                        "dbus-:1.2-org.example@0.service loaded inactive dead D-Bus helper\n"
                        "missing@one.service not-found inactive dead Missing unit\n"
                        "runtime@one.service loaded active running Runtime enabled\n")
            unit = args[-1]
            queried.append(unit)
            selected = args[args.index("-p")+1].split(",")
            self.assertIn("UnitFileState", selected)
            data = props_by_unit[unit]
            return None if data is None else "\n".join(f"{k}={v}" for k, v in data.items() if k in selected)
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}):
            rows, associations, ok = system.services({**self.cfg, "services": []}, now, run)
        self.assertTrue(ok)
        self.assertNotIn("missing@one.service", queried)
        self.assertEqual([(r["unit"], r["state"]) for r in rows], [("timeout@one.service", "unknown"), ("runtime@one.service", "active")])
        self.assertEqual(set(associations), {"timeout@one.service", "runtime@one.service"})
        snap = self.snapshot(now)
        snap["services"] = rows
        self.store.cache_put("overview", now, snap)
        self.assertEqual([i for i in dashboard(self.store, self.cfg, now)["issues"] if i["key"].startswith("service/")], [])

    @unittest.skipIf(machine.WINDOWS, "systemd and Linux process links")
    def test_codex_stand_in_process_stays_with_its_seat_project(self):
        now = 1_800_000_000.0
        hub_dir = self.root/"agent-hub"
        hub_dir.mkdir()
        self.enterContext(patch.dict(targets.BUILT_IN, host=targets.Target("host", "controller", "Host", "Hub", hub_dir)))
        proj_alpha = self.root/"proj-alpha"
        proj_alpha.mkdir()
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,made,purpose,model,effort,colour,state,note,at,actor,opened,changed) "
                       "VALUES('proj-alpha','Alpha','proj-alpha',1,1,'test','opus','high',0,'open','',?,'owner',?,?)", (now, now, now))
        host_unit, alpha_unit = names.unit("host"), names.unit("proj-alpha")
        fake_proc = self.root/"proc/700"
        fake_proc.mkdir(parents=True)
        (fake_proc/"cmdline").write_bytes(b"/usr/local/bin/codex\x00app-server\x00")
        (fake_proc/"cwd").symlink_to(hub_dir/".work/acting/proj-alpha-7/files")
        (fake_proc/"stat").write_text("700 (codex) S 1 700 700 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 100\n")
        (fake_proc/"cgroup").write_text(f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{alpha_unit}\n")
        associations = {
            host_unit: (str(hub_dir), "/usr/bin/python3 -B -m controller.desk host", 0),
            alpha_unit: (str(hub_dir), "/usr/bin/python3 -B -m controller.desk proj-alpha", 202),
        }
        proj_rows = [{"name": "proj-alpha", "path": str(proj_alpha), "title": "Alpha"},
                     {"name": "agent-hub", "path": str(hub_dir), "title": "Agent Hub"}]
        with targets.TARGETS.attached(self.store, self.root):
            unmatched = projects.collect_projects(proj_rows, associations, now, self.root, run=lambda _args: None, proc=fake_proc.parent)
        alpha, hub_row = proj_rows
        self.assertEqual(unmatched, [])
        self.assertEqual([r["pid"] for r in alpha["processes"]], [700])
        self.assertEqual(hub_row["processes"], [])
        self.assertEqual([(u["name"], u["agent_container"], u["agent_pids"]) for u in alpha["units"]], [(alpha_unit, True, [700])])
        self.assertEqual(projects.state(alpha, now, 600)[0], "Running")
        self.assertEqual(projects.session_state(alpha, alpha["units"][0], now, 600), "Running")
        self.assertEqual(projects.state(hub_row, now, 600)[0], "Disconnected")
        snap = self.snapshot(now)
        snap["projects"] = proj_rows
        self.store.cache_put("overview", now, snap)
        issues = {i["key"]: i for i in dashboard(self.store, self.cfg, now)["issues"]}
        self.assertNotIn("agent/proj-alpha", issues)
        self.assertIn("agent/agent-hub", issues)

    @unittest.skipIf(machine.WINDOWS, "systemd and Linux process links")
    def test_builtin_agent_seat_unit_attaches_to_parent_project(self):
        now = 1_800_000_000.0
        hub_dir = self.root/"agent-hub"
        hub_dir.mkdir()
        self.enterContext(patch.dict(targets.BUILT_IN, host=targets.Target("host", "controller", "Host", "Hub", hub_dir)))
        proj_alpha = self.root/"proj-alpha"
        proj_alpha.mkdir()
        with self.store.db(True) as db:
            db.execute("INSERT INTO projects(id,title,folder,fresh,made,purpose,model,effort,colour,state,note,at,actor,opened,changed) "
                       "VALUES('proj-alpha','Alpha','proj-alpha',1,1,'test','opus','high',0,'open','',?,'owner',?,?)", (now, now, now))
        paint_unit, sketch_unit = names.unit("paint"), names.unit("sketch")
        fake_proc = self.root/"proc/800"
        fake_proc.mkdir(parents=True)
        (fake_proc/"cmdline").write_bytes(b"/usr/local/bin/claude\x00")
        (fake_proc/"cwd").symlink_to(hub_dir/"art")
        (fake_proc/"stat").write_text("800 (claude) S 1 800 800 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 100\n")
        (fake_proc/"cgroup").write_text(f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{paint_unit}\n")
        associations = {
            paint_unit: (str(hub_dir), "/usr/bin/python3 -B -m controller.desk paint", 203),
            sketch_unit: (str(hub_dir), "/usr/bin/python3 -B -m controller.desk sketch", 0),
        }
        proj_rows = [{"name": "proj-alpha", "path": str(proj_alpha), "title": "Alpha"},
                     {"name": "agent-hub", "path": str(hub_dir), "title": "Agent Hub"}]
        extra = {
            "paint": targets.Target("paint", "agent", "Art Agent", "Art Agent", hub_dir/"art", parent="host"),
            "sketch": targets.Target("sketch", "agent", "Sketch", "Sketch", self.root/".work/sketch", parent="proj-alpha"),
        }
        with targets.TARGETS.attached(self.store, self.root), patch.dict(targets.BUILT_IN, extra):
            projects.collect_projects(proj_rows, associations, now, self.root, run=lambda _args: None, proc=fake_proc.parent)
        alpha, hub_row = proj_rows
        self.assertEqual([(u["name"], u["agent_container"], u["agent_pids"]) for u in hub_row["units"]], [(paint_unit, True, [800])])
        self.assertEqual(projects.session_state(hub_row, hub_row["units"][0], now, 600), "Running")
        self.assertEqual([(u["name"], u["agent_container"], u["agent_pids"]) for u in alpha["units"]], [(sketch_unit, True, [])])
        self.assertEqual(projects.session_state(alpha, alpha["units"][0], now, 600), "Disconnected")

    def test_missing_configured_hwmon_sensor_is_kept_and_alerts(self):
        now = 1_800_000_000.0
        hwmon = self.root/"hwmon/hwmon0"
        hwmon.mkdir(parents=True)
        (hwmon/"name").write_text("nct6775\n")
        (hwmon/"temp1_label").write_text("Coolant\n")
        (hwmon/"temp1_input").write_text("32000\n")
        cfg = {**self.cfg, "monitor": "", "sensors": [
            {"label": "Coolant", "chip": "nct6775", "sensor": "Coolant", "warn": 45, "crit": 50},
            {"label": "Pump", "chip": "nct6775", "sensor": "fan1", "unit": "rpm", "min": 500},
        ]}
        rows = system.sensors(cfg, now, None, root=hwmon.parent)
        self.assertEqual([(r["label"], r["value"], r["at"]) for r in rows], [("Coolant", 32.0, now), ("Pump", None, None)])
        snap = self.snapshot(now)
        snap["hardware"]["monitor"] = {"latest": None, "board": None, "history": [], "set": False}
        snap["hardware"]["sensors"] = rows
        self.store.cache_put("overview", now, snap)
        issues = {i["key"]: i for i in dashboard(self.store, cfg, now)["issues"]}
        self.assertEqual((issues["sensor/Pump/lost"]["title"], issues["sensor/Pump/lost"]["evidence"], issues["sensor/Pump/lost"]["at"]),
                         ("No reading from Pump", "Nothing was read", now))
        (hwmon/"fan1_input").write_text("0\n")
        rows = system.sensors(cfg, now, None, root=hwmon.parent)
        self.assertEqual((rows[1]["value"], rows[1]["at"]), (0.0, now))
        snap["hardware"]["sensors"] = rows
        self.store.cache_put("overview", now, snap)
        issues = {i["key"]: i for i in dashboard(self.store, cfg, now)["issues"]}
        self.assertNotIn("sensor/Pump/lost", issues)
        self.assertEqual((issues["sensor/Pump"]["title"], issues["sensor/Pump"]["level"], issues["sensor/Pump"]["evidence"]),
                         ("Pump too low", "Critical", "0 rpm"))

    def test_sensor_alerts_handle_stalled_monitor_stale_columns_and_warning_levels(self):
        now = 1_800_000_000.0
        hwmon = self.root/"hwmon/hwmon0"
        hwmon.mkdir(parents=True)
        (hwmon/"name").write_text("nct6775\n")
        (hwmon/"temp1_label").write_text("Water\n")
        (hwmon/"temp1_input").write_text("46000\n")
        (hwmon/"fan1_label").write_text("Pump\n")
        (hwmon/"fan1_input").write_text("2600\n")
        cfg = {**self.cfg, "monitor": str(self.root/"readings.csv"), "monitor_more": ["vrm_c", "flow_rpm"], "sensors": [
            {"label": "Water", "chip": "nct6775", "sensor": "Water", "warn": 45, "crit": 50},
            {"label": "Pump", "chip": "nct6775", "sensor": "Pump", "unit": "rpm", "min": 500, "warn": 2500, "crit": 3000},
            {"label": "Missing fan", "chip": "nct6775", "sensor": "fan2", "unit": "rpm", "min": 300},
            {"label": "VRM", "column": "vrm_c", "warn": 80, "crit": 90},
            {"label": "Flow", "column": "flow_rpm", "unit": "rpm", "min": 400},
        ]}
        def check(latest, board):
            snap = self.snapshot(now)
            snap["hardware"]["monitor"] = {"latest": latest, "board": board, "history": [], "set": True}
            snap["hardware"]["sensors"] = system.sensors(cfg, now, board, root=hwmon.parent)
            self.store.cache_put("overview", now, snap)
            return {i["key"]: i for i in dashboard(self.store, cfg, now)["issues"]}
        # Stalled monitor mutes monitor-backed columns only; live hwmon alerts and missing-chip alerts still fire.
        issues = check({"at": now-600, "cpu_temp_c": 50, "gpu_temp_c": 50}, {"at": now-600, "vrm_c": 95.0, "flow_rpm": 100.0})
        self.assertIn("monitor", issues)
        self.assertEqual(issues["sensor/Water"]["level"], "Warning")
        self.assertEqual((issues["sensor/Pump"]["title"], issues["sensor/Pump"]["level"]), ("Pump too high", "Warning"))
        self.assertEqual(issues["sensor/Missing fan/lost"]["at"], now)
        self.assertNotIn("sensor/VRM", issues)
        self.assertNotIn("sensor/Flow", issues)
        self.assertNotIn("sensor/Flow/lost", issues)
        # Live monitor with a stale monitor_more board row does not misfire for a column sensor without min.
        issues = check({"at": now-5, "cpu_temp_c": 50, "gpu_temp_c": 50}, {"at": now-3600, "vrm_c": 95.0, "flow_rpm": 800.0})
        self.assertNotIn("monitor", issues)
        self.assertNotIn("sensor/VRM", issues)
        self.assertIn("sensor/Flow/lost", issues)
        # Fresh board row fires; Pump with both min and warn/crit escalates only for < min or >= crit.
        (hwmon/"fan1_input").write_text("300\n")
        issues = check({"at": now-5, "cpu_temp_c": 50, "gpu_temp_c": 50}, {"at": now-10, "vrm_c": 95.0, "flow_rpm": 800.0})
        self.assertEqual(issues["sensor/VRM"]["level"], "Critical")
        self.assertNotIn("sensor/Flow/lost", issues)
        self.assertEqual((issues["sensor/Pump"]["title"], issues["sensor/Pump"]["level"]), ("Pump too low", "Critical"))
        (hwmon/"fan1_input").write_text("3100\n")
        issues = check({"at": now-5, "cpu_temp_c": 50, "gpu_temp_c": 50}, {"at": now-10, "vrm_c": 95.0, "flow_rpm": 800.0})
        self.assertEqual((issues["sensor/Pump"]["title"], issues["sensor/Pump"]["level"]), ("Pump too high", "Critical"))
        # Pre-upgrade cached rows without a source tag stay muted while the monitor CSV is stalled.
        snap = self.snapshot(now)
        snap["hardware"]["monitor"] = {"latest": {"at": now-100, "cpu_temp_c": 50, "gpu_temp_c": 50}, "board": None, "history": [], "set": True}
        snap["hardware"]["sensors"] = [
            {"label": "Legacy VRM", "unit": "°C", "value": 95.0, "at": now-100, "warn": 80, "crit": 90},
            {"label": "Legacy Flow", "unit": "rpm", "value": None, "at": None, "min": 400},
        ]
        self.store.cache_put("overview", now, snap)
        issues = {i["key"]: i for i in dashboard(self.store, cfg, now)["issues"]}
        self.assertIn("monitor", issues)
        self.assertNotIn("sensor/Legacy VRM", issues)
        self.assertNotIn("sensor/Legacy Flow/lost", issues)

    def test_desktop_status_reports_bridged_session_state(self):
        from controller import bridge, seat
        clock = [1_800_000_000.0]
        def entry():
            return {row["id"]: row for row in client.status(self.store, now=clock[0])["targets"]}["bridge-test"]
        with targets.TARGETS.attached(self.store, self.root), patch.object(seat, "LOCKS", self.root/"run"), \
                patch("time.time", side_effect=lambda: clock[0]):
            bridge.open_session(self.store, "owner", "host", "bridge-test", "Bridge Test", "gemini")
            self.assertEqual(entry()["state"], "offline")
            bridge.tell(self.store, "bridge-test", "idle")
            self.assertEqual(entry()["state"], "idle")
            bridge.tell(self.store, "bridge-test", "busy")
            self.assertEqual(entry()["state"], "active")
            bridge.tell(self.store, "bridge-test", "idle")
            asked = bridge.Log(self.store, "bridge-test").add("owner", "Check this")
            self.assertEqual(entry()["state"], "active")
            clock[0] += 5
            bridge.Log(self.store, "bridge-test").add("agent", "Done", final=True, answers=asked)
            row = entry()
            self.assertEqual((row["state"], row["answered"]), ("idle", clock[0]))
            clock[0] += bridge.SILENT + 1
            self.assertEqual(entry()["state"], "unknown")
            with patch.object(bridge.Log, "state", side_effect=Problem(404, "closed")):
                self.assertNotIn("bridge-test", [r["id"] for r in client.status(self.store)["targets"]])

    @unittest.skipUnless(machine.zone("Pacific/Honolulu"), "Windows knows no time zones without the package tzdata")
    def test_notice_batch_at_night_and_after_restart(self):
        from hub import asks, overview, todos
        from hub.dashboard import claim_notices
        now = datetime.fromisoformat("2026-11-01T01:30:00-07:00").timestamp()
        enabled = ("question", "finished", "broken")
        with patch("time.time", return_value=now):
            asked = asks.add(self.store, self.cfg, "test", "host", "Which size?")["id"]
            later = asks.add(self.store, self.cfg, "test", "host", "Which day?")["id"]
            asks.put_off(self.store, self.cfg, later, True)
            mid = seat.Log(self.store, "host").add("owner", "Print")
            todos.add(self.store, "test", ["Print"], mid)
            todos.add(self.store, "test", ["Other"], 0)
            todos.change(self.store, "test", "done", ["T1", "T2"])
        tasks, _ = overview.tasks(self.store, self.cfg, "host", now, {})
        space = dict(space="host", finished=[t for t in tasks if t["group"] == "done"])
        def take(at, **kw):
            board = dict(at=at, spaces=[space])
            return claim_notices(self.store, board, dashboard(self.store, self.cfg, at, short=True),
                                 zone="America/Los_Angeles", now=at, **kw)
        self.store.cache_put("overview", now, self.snapshot(now))
        self.assertEqual(take(now), {})
        # Critical CPU and failed service only. Disk warnings, warm GPU and old boot stay on the page.
        self.assertEqual(take(now, enabled=enabled), {"broken": 2})
        self.store = Store(self.store.path)
        self.store.cache_put("overview", now+3600, self.snapshot(now+3600))
        self.assertEqual(take(now+3600, enabled=enabled), {})
        day = datetime.fromisoformat("2026-11-01T08:00:00-08:00").timestamp()
        self.assertEqual(take(day-1, enabled=enabled), {})
        self.assertEqual(take(day, enabled=("finished",)), {"finished": 1})
        with ThreadPoolExecutor(2) as pool:
            batch = list(pool.map(lambda _: take(day, enabled=enabled), range(2)))
        self.assertCountEqual(batch, [{"question": 1}, {}])
        asks.withdraw(self.store, "host", asked)
        self.assertEqual(take(day+1, enabled=enabled), {})

    @unittest.skipUnless(machine.zone("Pacific/Honolulu"), "Windows knows no time zones without the package tzdata")
    def test_notices_recheck_questions_and_never_treat_notes_as_requests(self):
        from hub import asks
        from hub.dashboard import claim_notices
        day = datetime.fromisoformat("2026-12-29T12:00:00+00:00").timestamp()
        with patch("time.time", return_value=day):
            num = asks.add(self.store, self.cfg, "test", "host", "Still needed?")["id"]
            asks.withdraw(self.store, "host", num)
        with self.store.db(True) as db:
            db.execute("INSERT INTO seat_messages(seat,role,author,text,at,final) VALUES('host','owner','hub','Print',?,0)", (day,))
            db.execute("INSERT INTO task_origins VALUES('host','T1',last_insert_rowid(),?,'test')", (day,))
            db.execute("INSERT INTO ask_later VALUES(?,'host',?)", ("a"*64, day))
        space = dict(space="host", board_questions={"a"*64:"Later", "b"*64:"Now"}, finished=[dict(id="T1", group="done", at=day)])
        def take(at, zone="UTC"):
            return claim_notices(self.store, dict(at=at, spaces=[space]), {}, now=day,
                                 enabled=("question", "finished", "broken"), zone=zone)
        self.assertEqual(take(day-600), {})
        self.assertEqual(take(day, "Pacific/Honolulu"), {})
        self.assertEqual(take(day, "Australia/Brisbane"), {})  # 22:00
        self.assertEqual(take(day, "Bad/Zone"), {})
        self.assertEqual(take(day), {"question": 1})
        self.assertEqual(take(day), {})

    def test_broken_incident_needs_a_fresh_recovery(self):
        from hub.dashboard import claim_notices
        at = datetime.fromisoformat("2026-12-29T22:00:00+00:00").timestamp()
        def take(t, *issues):
            return claim_notices(self.store, {}, {"at": t, "issues": issues}, now=t,
                                 enabled=("broken",), zone="UTC")
        crash = dict(key="service/user/print", actor="Owner", level="Warning", failed=True, at=at)
        self.assertEqual(take(at, dict(crash, actor="test agent")), {})
        self.assertEqual(take(at+1, crash), {"broken": 1})
        self.assertEqual(take(at+200, crash), {})  # A stale reading is not a recovery.
        self.assertEqual(take(at+201, dict(crash, at=at+201)), {})
        self.assertEqual(take(at+202), {})
        self.assertEqual(take(at+203, dict(crash, at=at+203)), {"broken": 1})

    def test_thresholds_boot_seen_and_cursor_independence(self):
        now = 1800000000
        self.enterContext(patch("hub.dashboard.time.time", return_value=now))
        Sampler(self.store,self.cfg,collect_fn=lambda _cfg,_at:self.snapshot(now)).sample()
        for offset in (-2,7,8):
            target=(datetime.fromtimestamp(now).date()+timedelta(days=offset)).isoformat()
            self.store.save("fixture",{"title":f"due{offset}","target":target},key=str(offset))
        data=dashboard(self.store,self.cfg,now)
        issues = {i["key"]:i for i in data["issues"]}
        self.assertEqual(issues["cpu"]["level"],"Critical")
        self.assertEqual(issues["gpu"]["level"],"Warning")
        self.assertNotIn("disk//",issues)  # Percentage alone gives no full date.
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
        exe=self.root/"bin"/("hub.cmd" if os.name == "nt" else "hub")
        def cli(*args):
            return subprocess.check_output([exe,*args],cwd=self.root.parent,text=True,encoding="utf-8")
        created=json.loads(cli("plan","add","A small plan","--key","cli","--tag","fixture"))
        self.assertEqual(json.loads(cli("plan","list"))[0]["id"],created["id"])
        self.assertIn("A small plan",cli("brief","--since-cursor","cli"))
        self.assertNotIn("New or changed",cli("brief","--since-cursor","cli"))
        self.assertEqual(json.loads(cli("health"))["integrity"],"ok")
        self.assertTrue((self.root/"data/hub.sqlite3").is_file())

    def test_pet_status_reports_connected_session_states(self):
        from controller import bridge, seat
        from hub import client, targets
        now = 1790000000.0
        clock = [now]
        self.enterContext(targets.TARGETS.attached(self.store, self.root))
        self.enterContext(patch.object(time, "time", side_effect=lambda: clock[0]))
        bridge.open_session(self.store, "cli/test", "host", "bridge-probe", "Bridge Probe", "gemini")
        row = lambda: next(r for r in client.status(self.store, clock[0])["targets"] if r["id"] == "bridge-probe")
        self.assertEqual(row()["state"], "offline")
        bridge.tell(self.store, "bridge-probe", "idle")
        self.assertEqual(row()["state"], "idle")
        code, body = self.http("GET", "/api/pet", self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(next(r for r in json.loads(body)["targets"] if r["id"] == "bridge-probe")["state"], "idle")
        bridge.tell(self.store, "bridge-probe", "busy")
        self.assertEqual(row()["state"], "active")
        bridge.tell(self.store, "bridge-probe", "idle")
        asked = seat.Log(self.store, "bridge-probe").add("owner", "Hello")
        self.assertEqual(row()["state"], "active")
        seat.Log(self.store, "bridge-probe").add("agent", "Hi", final=True, answers=asked)
        self.assertEqual((row()["state"], row()["answered"]), ("idle", now))
        clock[0] = now + bridge.SILENT + 1
        self.assertEqual(row()["state"], "unknown")
        shown = list(targets.shown())
        bridge.close(self.store, "bridge-probe")
        with patch.object(client, "shown", return_value=shown):
            self.assertNotIn("bridge-probe", [r["id"] for r in client.status(self.store, clock[0])["targets"]])
