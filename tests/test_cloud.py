import unittest
from hub import machine

if machine.WINDOWS:
    raise unittest.SkipTest("Linux backup jobs require systemd and POSIX file locks")

from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from hub import cloud
from ops import cloud_copy as job


class Cloud(unittest.TestCase):
    def test_disabled_api_on_scheduled_copy(self):
        drive = job.Drive("one", 5)
        drive.token = "access"
        with patch.object(cloud, "request", return_value=(403, {}, b'{"error":{"details":[{"reason":"SERVICE_DISABLED"}]}}')):
            with self.assertRaisesRegex(cloud.Stop, "^api$"):
                drive.quota()

    def test_incomplete_device_reply_keeps_web_app(self):
        cloud.action(dict(action="app", file=self.web()), self.back)
        with patch.object(cloud, "oauth", return_value=dict(device_code="device", expires_in=60)):
            with self.assertRaisesRegex(cloud.Stop, "google"):
                cloud.action(dict(action="connect", client_id="other", client_secret="test"))
        self.assertTrue(cloud.status()["web"])
        self.assertEqual(cloud.read("client")["client_id"], "id")

    def test_disk_full_when_replacing_app(self):
        cloud.action(dict(action="app", file=self.web()), self.back)
        cloud.action(dict(action="connect"), self.back)
        save = cloud.save
        def write(name, value):
            if name == "pending":
                raise OSError("full")
            save(name, value)
        with patch.object(cloud, "save", write), self.assertRaises(OSError):
            cloud.action(dict(action="app", file=self.web(client_id="new")), self.back)
        self.assertEqual(cloud.read("client")["client_id"], "id")

    def test_old_install(self):
        epoch = self.sign_in()
        (self.private/"client").unlink()  # Older installs kept the app only in auth.
        with patch.object(cloud, "oauth", return_value=dict(error="invalid_grant")), self.assertRaisesRegex(cloud.Stop, "login"):
            cloud.refresh(epoch)
        self.assertTrue(cloud.status()["client"])
        with patch.object(cloud, "oauth", return_value=dict(device_code="device", user_code="AB", expires_in=60)):
            self.assertEqual(cloud.action(dict(action="connect"))["code"], "AB")

    def test_full_disk_keeps_reason_for_replacing_app(self):
        epoch = self.sign_in()
        save = cloud.save

        def write(name, value):
            if name == "status":
                raise OSError("full")
            save(name, value)

        with patch.object(cloud, "oauth", return_value=dict(error="invalid_client")):
            with patch.object(cloud, "save", write), self.assertRaises(OSError):
                cloud.refresh(epoch)
            # The next scheduled run can now write again.
            with self.assertRaisesRegex(cloud.Stop, "login"):
                cloud.refresh(epoch)
        self.assertFalse(cloud.status()["connected"])
        self.assertFalse(cloud.status()["client"])
        self.assertFalse(cloud.read("auth"))

    def test_changed_secret(self):
        epoch = self.sign_in()
        cloud.update(good=int(cloud.time.time()))
        with patch.object(cloud, "oauth", return_value=dict(error="invalid_client")), self.assertRaises(cloud.Stop):
            cloud.refresh(epoch)
        with patch.object(cloud, "installed", return_value=True):
            self.assertEqual(cloud.warning(None), {"cloud_late": True})
        self.assertFalse(cloud.status()["connected"])
        self.assertFalse(cloud.status()["client"])
        self.assertTrue(cloud.action(dict(action="app", file=self.web()), self.back)["web"])

    back = "https://hub.example.com/ultra"

    def web(self, **fields):
        return json.dumps({"web": dict(client_id="id", client_secret="test", redirect_uris=[self.back]) | fields})

    def test_app_fields(self):
        for fields in (dict(redirect_uris=self.back), dict(redirect_uris=None), dict(client_secret="  ")):
            with self.subTest(fields=fields), self.assertRaisesRegex(cloud.Stop, "file"):
                cloud.action(dict(action="app", file=self.web(**fields)), self.back)

    def test_web_return_shows_space_before_the_first_copy(self):
        cloud.action(dict(action="app", file=self.web()), self.back)
        cloud.action(dict(action="connect"), self.back)
        with (patch.object(cloud, "oauth", return_value=dict(access_token="a", refresh_token="r")),
              patch.object(cloud, "request", return_value=(200, {}, b'{"storageQuota":{"usage":"12","limit":"80"}}'))):
            answer = cloud.action(dict(action="return", state=cloud.read("pending")["state"], code="code"), self.back)
        self.assertEqual((answer["usage"], answer["limit"]), (12, 80))

    def test_incomplete_exchange(self):
        cloud.action(dict(action="app", file=self.web()), self.back)
        for reply in (dict(refresh_token="r"), dict(access_token="a"), dict(access_token="a", refresh_token="r", scope=None),
                      dict(access_token="a", refresh_token="r", scope="other")):
            with self.subTest(reply=reply), patch.object(cloud, "oauth", return_value=reply), patch.object(cloud, "request") as drive:
                cloud.action(dict(action="connect"), self.back)
                answer = cloud.action(dict(action="return", state=cloud.read("pending")["state"], code="code"), self.back)
                self.assertEqual((answer["connected"], answer["error"]), (False, "google"))
                drive.assert_not_called()
                self.assertFalse(cloud.read("pending"))

    def test_form_address(self):
        from hub import server
        with patch.object(cloud, "installed", return_value=True):
            result = server.api(None, {"owners": ["owner"]}, "owner", "POST", "/api/cloud", dict(action="disconnect"))
        self.assertEqual(result.get("back"), server.ORIGIN+"/ultra")

    def test_restart_picks_up_wait_without_a_page(self):
        from hub import server
        from unittest.mock import MagicMock
        with (patch.object(cloud, "installed", return_value=True),
              patch.object(cloud, "oauth", return_value=dict(user_code="AB", device_code="device", expires_in=300)),
              patch.object(server, "Sampler"), patch.object(server.threading, "Thread") as worker):
            request = dict(action="connect", client_id="id", client_secret="test")
            reply = cloud.action(request)
            server.serve(None, {}, tcp="127.0.0.1:8080", local=MagicMock())
            worker.assert_called_once_with(target=cloud.finish, args=(reply["id"],), daemon=True)
            worker.return_value.start.assert_called_once()
            worker.reset_mock()
            cloud.action(dict(action="disconnect"))
            server.serve(None, {}, tcp="127.0.0.1:8080", local=MagicMock())
            worker.assert_not_called()

    def test_two_forms_keep_one_live_code(self):
        from hub import server
        def connect(client="id"):
            return server.api(None, {"owners":["owner"]}, "owner", "POST", "/api/cloud",
                              dict(action="connect", client_id=client, client_secret="test"))
        with (patch.object(cloud, "installed", return_value=True),
              patch.object(cloud, "oauth", return_value=dict(user_code="AB", device_code="device", expires_in=300)) as provider,
              patch.object(server.threading, "Thread") as worker, patch.object(cloud.time, "time", return_value=100) as now):
            first = connect()
            self.assertEqual(connect()["id"], first["id"])
            self.assertEqual(connect("other"), {"fault":"settings"})
            self.assertEqual(provider.call_count, 1)
            worker.return_value.start.assert_called_once()
            now.return_value += 301
            self.assertNotEqual(connect()["id"], first["id"])
            self.assertEqual(provider.call_count, 2)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.private = self.root/"private"
        self.enterContext(patch.object(cloud, "HOME", self.private))

    def test_private_settings_survive_a_failed_sync(self):
        self.private.mkdir()
        self.private.chmod(0o755)
        cloud.private(self.private)
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o700)
        link = self.root/"link"
        link.symlink_to(self.private)
        with self.assertRaisesRegex(cloud.Stop, "settings"):
            cloud.private(link)
        cloud.save("status", {"good": 1})
        for calls, good in (([OSError()], 1), ([None, OSError()], 2)):
            with patch.object(os, "fsync", side_effect=calls), self.assertRaises(OSError):
                cloud.save("status", {"good": 2})
            self.assertEqual(cloud.read("status")["good"], good)
            self.assertEqual(list(self.private.iterdir()), [self.private/"status"])

    def test_only_google_over_https_and_no_repeat_after_lost_write(self):
        with patch.object(cloud.http.client, "HTTPSConnection") as connect, patch.object(cloud.time, "sleep"):
            for address in ("https://example.com/", "http://www.googleapis.com/"):
                with self.assertRaisesRegex(cloud.Stop, "google"):
                    cloud.request("GET", address)
            connect.assert_not_called()
            conn = connect.return_value
            conn.request.side_effect = OSError()
            for method, attempts in (("POST", 1), ("GET", 6)):
                conn.reset_mock()
                with self.assertRaisesRegex(cloud.Stop, "google"):
                    cloud.request(method, job.API+"files?q=one")
                self.assertEqual(conn.request.call_count, attempts)
                self.assertEqual(conn.request.call_args.args[1], "/drive/v3/files?q=one")

    def test_refresh_cannot_clear_a_new_login(self):
        epoch = self.sign_in()
        with patch.object(cloud, "request", return_value=(200, {}, b'{"access_token":"sample"}')):
            self.assertEqual(cloud.refresh(epoch), "sample")
        with patch.object(cloud, "oauth", return_value={}), self.assertRaisesRegex(cloud.Stop, "google"):
            cloud.refresh(epoch)
        def late(*args, **kwargs):
            cloud.update(epoch="new")
            return dict(error="invalid_grant")
        with patch.object(cloud, "oauth", side_effect=late) as provider:
            for _ in range(2):
                with self.assertRaises(cloud.Stop):
                    cloud.refresh(epoch)
            provider.assert_called_once()
        self.assertTrue(cloud.status()["connected"])
        self.assertTrue(cloud.read("auth"))

    def test_disabled_and_missing_inputs(self):
        self.assertEqual(job.main(["--unknown"]), 2)
        with patch.object(job.os, "umask"), patch.object(cloud, "request") as network:
            cloud.update(enabled=True)
            self.assertEqual(job.run(), 1)
            self.assertEqual(cloud.status()["error"], "login")
            self.sign_in()
            cloud.update(confirmed=True)
            for value in (None, "bad"):
                if value:
                    cloud.save("key", value)
                self.assertEqual(job.run(), 1)
                self.assertEqual(cloud.status()["error"], "restore_key")
            network.assert_not_called()

    def test_job_lock_never_waits_for_another_job(self):
        import fcntl
        with patch.object(fcntl, "flock") as lock, cloud.lock("job", blocking=False):
            self.assertEqual(lock.call_args.args[1], fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_write_rate_limit_and_permission_error(self):
        from unittest.mock import Mock
        with patch.object(cloud.http.client, "HTTPSConnection") as connect, patch.object(cloud.time, "sleep"):
            conn = connect.return_value
            conn.getresponse.side_effect = [Mock(status=403, read=lambda: b"rateLimitExceeded"),
                                            Mock(status=403, read=lambda: b"forbidden")]
            self.assertEqual(cloud.request("POST", job.API)[2], b"forbidden")
            self.assertEqual(conn.request.call_count, 2)

    def test_next_copy_and_safe_status(self):
        self.sign_in()
        cloud.update(project="old", error="internal")
        with patch.object(cloud, "datetime") as clock:
            for hour, day in ((12, 1), (13, 2)):
                clock.now.return_value = datetime(2026, 1, 1, hour, tzinfo=timezone.utc)
                status = cloud.status()
                self.assertEqual(status["next"], datetime(2026, 1, day, 13, tzinfo=timezone.utc).timestamp())
                self.assertEqual((status["project"], status["error"]), ("", ""))
        self.assertEqual(cloud.action(dict(action="pause"))["next"], 0)
        cloud.save("status", "broken")
        with self.assertRaisesRegex(cloud.Stop, "settings"):
            cloud.status()

    def test_old_code_and_invalid_settings(self):
        with patch.object(cloud, "oauth") as provider:
            for body in (dict(action="unknown"), dict(action="connect", client_id="x"*1025, client_secret="test")):
                with self.assertRaisesRegex(cloud.Stop, "settings"):
                    cloud.action(body)
            provider.assert_not_called()
            provider.return_value = dict(user_code="AB", device_code="sample", expires_in=60)
            with patch.object(cloud.time, "time", return_value=1):
                cloud.action(dict(action="connect", client_id="id", client_secret="test"))
            self.assertEqual(cloud.read("pending")["poll"], 6)
            self.assertNotIn("code", cloud.action(dict(action="status")))
            self.assertNotIn("away", cloud.action(dict(action="status")))

    def test_setup_address(self):
        back = "https://hub.example.com/ultra"
        key = cloud.action({"action": "show"}, back)["key"]
        reply = cloud.action({"action": "confirm", "last": key.split("-")[-1]}, back)
        self.assertEqual(reply.get("back"), back)
        self.assertEqual(cloud.action({"action": "disconnect"}, back).get("back"), back)

    def test_key(self):
        self.assertFalse(cloud.status()["confirmed"])
        key = cloud.action({"action":"show"})["key"]
        self.assertEqual(len(key.replace("-", "")), 64)
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.private/"key").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(key, json.dumps(cloud.status()))
        status = dict(enabled=True, paused=False, connected=True, confirmed=False)
        with patch.object(cloud, "status", return_value=status), patch.object(cloud, "recovery_key") as read, patch.object(job.os, "umask"):
            self.assertEqual(job.run(), 1)
            read.assert_not_called()
        with self.assertRaises(cloud.Stop):
            cloud.action({"action":"show"})
        with self.assertRaises(cloud.Stop):
            cloud.action({"action":"confirm","last":"oops"})
        self.assertTrue(cloud.action({"action":"confirm","last":key.split("-")[-1]})["confirmed"])

    def test_confirmation_with_full_width_digits(self):
        cloud.action({"action": "show"})
        with self.assertRaisesRegex(cloud.Stop, "key"):
            cloud.action({"action": "confirm", "last": "\uff11"*8})
        self.assertFalse(cloud.status()["confirmed"])

    def test_sources(self):
        import sqlite3
        folder = self.root/"project"
        folder.mkdir()
        (folder/"ok").write_text("saved")
        (folder/"omit").write_text("skip")
        (folder/"link").symlink_to(self.root)
        with sqlite3.connect(self.root/"db") as db:
            db.execute("create table items(n)")
            db.execute("insert into items values(1)")
        out = self.root/"stage"
        out.mkdir()
        job.stage(out, [{"name":"docs","path":str(folder),"exclude":["omit"]},
                        {"name":"database","path":str(self.root/"db"),"sqlite":True}])
        self.assertEqual(list((out/"docs").iterdir()), [out/"docs/ok"])
        with sqlite3.connect(out/"database") as restored:
            self.assertEqual(restored.execute("select n from items").fetchone(), (1,))
        with patch.object(job, "MAX", 1), self.assertRaisesRegex(cloud.Stop, "large"):
            job.stage(out, [{"name":"big","path":str(folder)}])

    def test_resume(self):
        self.private.mkdir()
        self.enterContext(patch.object(job, "REPO", self.root))
        self.enterContext(patch.object(job, "CHUNK", 4))
        (self.root/"config").write_bytes(b"firstday")
        calls, down = [], []
        def send(method, url, body=None, headers=None, **kwargs):
            calls.append((method, headers, body))
            if method == "POST":
                return 200, {"Location":"https://www.googleapis.com/session"}, b""
            if down and down.pop():
                raise cloud.Stop("google")
            if not body:
                return 308, {"Range":"bytes=0-3"}, b""
            return 200, {}, b'{"id":"ok","size":"8","md5Checksum":"md"}'
        with patch.object(job.time, "sleep") as pause:
            # One short fault: the same run asks how far it got and goes on.
            d = job.Drive("one", 5)
            d.send = send
            down[:] = [True]
            self.assertEqual(d.upload("config", "root", [8,"md"]), "ok")
            self.assertEqual([x[2] for x in calls[1:]], [b"firs", b"", b"tday"])
            self.assertEqual([c.args[0] for c in pause.call_args_list], [2])
            # The line stays down: this run ends, the next one goes on with the same file.
            calls.clear()
            down[:] = [True]*7
            with self.assertRaisesRegex(cloud.Stop, "google"):
                d.upload("config", "root", [8,"md"])
            self.assertEqual([x[2] for x in calls[1:]], [b"firs"]+[b""]*6)
            self.assertEqual(sum(c.args[0] for c in pause.call_args_list[1:]), 126)
            calls.clear()
            d = job.Drive("one", 5)
            d.send = send
            self.assertEqual(d.upload("config", "root", [8,"md"]), "ok")
            self.assertEqual([x[2] for x in calls], [b"", b"tday"])
            # A status probe alone is no progress. Keep backing off until a block gets through.
            pause.reset_mock()
            down[:] = [True, False, True]
            self.assertEqual(d.upload("config", "root", [8,"md"]), "ok")
            self.assertEqual([c.args[0] for c in pause.call_args_list], [2, 4])

    def test_deletion(self):
        mirror = {"owned":{"old":"1"}, "dropped":{"old":["1",2,"md"]}}
        remote = {"old":["1",2,"md"],"new":["2",1,"aa"],"more":["3",1,"bb"]}
        local = {"new":[1,"aa"],"more":[1,"bb"]}
        self.assertEqual(job.removals(mirror, remote, local), ["old"])
        remote["old"][0] = "changed"
        self.assertEqual(job.removals(mirror, remote, local), [])
        remote["old"][0] = "1"
        with self.assertRaisesRegex(cloud.Stop, "verify"):
            job.removals(mirror, remote, local | {"missing":[1,"cc"]})
        del remote["more"]
        del local["more"]
        with self.assertRaisesRegex(cloud.Stop, "delete"):
            job.removals(mirror, remote, local)

    def test_empty_install(self):
        from types import SimpleNamespace
        with patch.object(cloud, "ROOT", self.root):
            self.assertFalse(cloud.installed(SimpleNamespace(path=self.root/"data/hub.sqlite3")))

    def test_drive_needs_all_parts(self):
        disk, repo = self.root/"disk", self.root/"repo"
        for path in (disk, repo):
            path.mkdir(mode=0o700)
        units = self.root/"systemd/user"
        with (patch.object(cloud, "ROOT", self.root), patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root)),
              patch.multiple(job, DISK=disk, REPO=repo), patch.object(job.second, "mounted", return_value=True)):
            for path, text in [(self.root/"config/cloud.json", '{"sources":[]}'),
                               (self.root/"ops/cloud_copy.py", ""), (self.root/"data/second-copy.json", '{"good":1}'),
                               (units/(cloud.SLUG+"-cloud.service"), ""), (units/(cloud.SLUG+"-cloud.timer"), ""),
                               (units/"timers.target.wants"/(cloud.SLUG+"-cloud.timer"), ""),
                               (self.root/".work/cloud/bin/restic", "")]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                self.assertFalse(cloud.ready())
            path.chmod(0o700)
            self.assertFalse(cloud.ready())
            hub = self.root/"config/hub.json"
            hub.write_text(json.dumps({"copy_folder": str(disk)}))
            self.assertTrue(cloud.ready())
            repo.chmod(0o755)
            self.assertFalse(cloud.ready())

    def test_owner(self):
        self.enterContext(patch.object(cloud, "ready", return_value=True))
        from hub import server
        from types import SimpleNamespace
        from hub.store import Problem
        store = SimpleNamespace(path=cloud.ROOT/"data/hub.sqlite3")
        cfg = {"owners":["owner@example.com"]}
        for actor, method in [("guest@example.com","POST"), ("owner@example.com","GET")]:
            with self.assertRaises(Problem):
                server.api(store, cfg, actor, method, "/api/cloud", {"action":"show"})
        state = server.api(store, cfg, "owner@example.com", "POST", "/api/cloud", {"action":"status"})
        self.assertFalse(state["enabled"])

    def sign_in(self):
        with patch.object(cloud, "oauth", side_effect=[
            dict(user_code="ABCD",device_code="device",expires_in=300,interval=5),
            dict(error="authorization_pending"), dict(error="slow_down"), dict(refresh_token="private-refresh")
        ]) as oauth, patch.object(cloud.time, "time") as clock:
            clock.return_value = 100
            result = cloud.action(dict(action="connect",client_id="id",client_secret="private-secret"))
            poll = dict(action="poll",id=result["id"])
            self.assertEqual(result["code"],"ABCD")
            for at in [101,105,110,119]:
                clock.return_value = at
                self.assertTrue(cloud.action(poll)["wait"])
            self.assertEqual(oauth.call_count, 3)
            clock.return_value = 120
            self.assertTrue(cloud.action(poll)["connected"])
        return cloud.read("status")["epoch"]

    def test_lost_poll_reply_keeps_other_form_waiting(self):
        reply = dict(user_code="AB", device_code="device", expires_in=300, interval=10)
        with (patch.object(cloud, "oauth", side_effect=[reply, cloud.Stop("google"),
                                                       dict(error="authorization_pending")]) as provider,
              patch.object(cloud.time, "time", return_value=100) as clock):
            first = cloud.action(dict(action="connect", client_id="id", client_secret="test"))
            poll = dict(action="poll", id=first["id"])
            clock.return_value = 110
            with self.assertRaisesRegex(cloud.Stop, "google"):
                cloud.action(poll)
            self.assertTrue(cloud.action(poll)["wait"])
            self.assertEqual(provider.call_count, 2)
            clock.return_value = 120
            self.assertTrue(cloud.action(poll)["wait"])
            self.assertEqual(provider.call_count, 3)

    def test_short_poll_interval(self):
        reply = dict(user_code="ABCD", device_code="sample", expires_in=300, interval=1)
        with patch.object(cloud, "oauth", return_value=reply), patch.object(cloud.time, "time", return_value=100):
            cloud.action(dict(action="connect", client_id="demo", client_secret="sample"))
            self.assertEqual(cloud.read("pending")["poll"], 101)

    def test_login(self):
        epoch = self.sign_in()
        self.assertTrue(cloud.status()["late"])
        self.assertFalse(cloud.action(dict(action="pause"))["late"])
        with self.assertRaisesRegex(cloud.Stop, "paused"):
            cloud.refresh(epoch)
        cloud.action(dict(action="resume"))
        with patch.object(cloud,"oauth",return_value=dict(error="invalid_grant")), self.assertRaisesRegex(cloud.Stop,"login"):
            cloud.refresh(cloud.read("status")["epoch"])
        self.assertTrue(cloud.status()["late"])
        self.assertFalse(cloud.status()["connected"])
        self.assertFalse(cloud.read("auth"))
        self.assertFalse(cloud.action(dict(action="disconnect"))["late"])

    def test_limits(self):
        self.sign_in()
        drive = job.Drive(cloud.read("status")["epoch"], 5)
        with patch.object(drive, "api", return_value=dict(storageQuota=dict(limit=20_000_000_000,usage=1))):
            with self.assertRaisesRegex(cloud.Stop,"free"):
                drive.quota()
        drive.budget(job.DAY+1)  # The first copy goes up in one run.
        cloud.update(good=1)
        self.enterContext(patch.object(job, "utc", return_value=datetime(2026, 1, 1)))
        drive.budget(job.DAY,True)
        with self.assertRaisesRegex(cloud.Stop,"daily"):
            job.Drive(drive.epoch,5).budget(1)
        with self.assertRaisesRegex(cloud.Stop, "paused"):
            drive.guard()

    def test_retry(self):
        from unittest.mock import Mock
        conn = Mock()
        conn.getresponse.side_effect = [Mock(status=403,read=lambda:b"userRateLimitExceeded"),
                                        Mock(status=429),Mock(status=503),Mock(status=200,read=lambda:b"ok")]
        with patch.object(cloud.http.client,"HTTPSConnection",return_value=conn), patch.object(cloud.time,"sleep") as sleep:
            self.assertEqual(cloud.request("GET",job.API)[2],b"ok")
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[1,2,4])

    def test_cli(self):
        from hub.__main__ import main
        import contextlib
        import io
        self.sign_in()
        buf = io.StringIO()
        with patch.object(cloud,"ready",return_value=True), patch.object(cloud,"read",wraps=cloud.read) as read, contextlib.redirect_stdout(buf):
            main(["cloud"])
        self.assertEqual([call.args for call in read.call_args_list],[("status",)])
        self.assertNotIn("private",buf.getvalue())

    def test_health(self):
        from hub import dashboard, health
        from hub.store import Store
        store = Store(self.root/"hub.sqlite3")
        self.enterContext(patch.object(cloud,"installed",return_value=True))
        self.enterContext(patch.object(health,"sessions",side_effect=lambda *a,**k:{"sessions":[]}))
        self.assertNotIn("cloud_late",health.route(store,[]))
        self.sign_in()
        cloud.update(good=int(cloud.time.time())-259201)
        self.assertTrue(health.route(store,[])["cloud_late"])
        self.assertTrue(dashboard.health(store)["cloud_late"])
        cloud.update(good=int(cloud.time.time()))
        self.assertNotIn("cloud_late",health.route(store,[]))
        (self.private/"auth").unlink()
        self.assertTrue(health.route(store,[])["cloud_late"])

    def test_disconnect(self):
        epoch = self.sign_in()
        cloud.save("sessions", {"config":{"url":"session"}})
        cloud.action(dict(action="disconnect"))
        self.assertFalse(cloud.read("sessions"))
        self.assertFalse(cloud.read("auth"))
        with self.assertRaisesRegex(cloud.Stop,"paused"):
            job.Drive(epoch,5).guard()

    def test_denied(self):
        for error, label in [("access_denied","denied"), ("expired_token","expired")]:
            with patch.object(cloud,"oauth",side_effect=[dict(user_code="AB",device_code="device",expires_in=20),
                                                         dict(error=error)]), patch.object(cloud.time,"time") as clock:
                clock.return_value = 1
                reply = cloud.action(dict(action="connect",client_id="id",client_secret="test"))
                clock.return_value = 9
                state = cloud.action(dict(action="poll",id=reply["id"]))
                self.assertEqual(state["error"],label)
                self.assertFalse(state["connected"])
                self.assertFalse(cloud.read("pending"))
                self.assertTrue(state["client"])

    def test_a_personal_app_brings_the_owner_back(self):
        from urllib.parse import parse_qs, urlsplit
        back = "https://hub.example.ts.net:8443/ultra"
        def file(kind="web", **more):
            return json.dumps({kind: dict(client_id="id", client_secret="hidden", project_id="personal-mode-app-1", redirect_uris=[back]) | more})
        act = lambda **body: cloud.action(body, back)
        for bad, error in [("", "file"), ("[]", "file"), ('{"web":{}}', "file"), (None, "file"), (file(client_secret=5), "file"),
                           (file(project_id="a b"), "file"), (file("installed", redirect_uris=["http://localhost"]), "kind"), (file(redirect_uris=["https://hub.example.ts.net/ultra"]), "address")]:
            with self.assertRaisesRegex(cloud.Stop, "^"+error):
                act(action="app", file=bad)
        self.assertFalse(cloud.status()["client"])
        state = act(action="app", file=file())
        self.assertEqual((state["web"], state["project"], state["connected"]), (True, "personal-mode-app-1", False))

        def way():
            went = act(action="connect")
            asked = {k: v[0] for k, v in parse_qs(urlsplit(went["go"]).query).items()}
            self.assertNotIn("hidden", json.dumps(went))
            self.assertEqual((asked["client_id"], asked["redirect_uri"], asked["scope"], asked["access_type"]), ("id", back, cloud.SCOPE, "offline"))
            self.assertTrue(act(action="status")["away"])
            return asked
        with patch.object(cloud, "oauth") as token:
            for wrong in ("", "x", None):
                way()
                with self.assertRaisesRegex(cloud.Stop, "expired"):
                    act(action="return", code="code", state=wrong)
            token.assert_not_called()
            asked = way()  # Refused at Google: no code comes back.
            self.assertEqual(act(action="return", state=asked["state"])["error"], "denied")
            asked = way()
            with patch.object(cloud.time, "time", return_value=cloud.time.time()+1801), self.assertRaisesRegex(cloud.Stop, "expired"):
                act(action="return", code="code", state=asked["state"])
            token.assert_not_called()
            asked = way()
            token.return_value = dict(refresh_token="refresh", access_token="access", scope=cloud.SCOPE)
            with patch.object(cloud, "request", return_value=(403, {}, b'{"error":{"errors":[{"reason":"accessNotConfigured"}]}}')):
                state = act(action="return", code="code", state=asked["state"])
            self.assertEqual((state["connected"], state["error"]), (True, "api"))
            sent = token.call_args.kwargs
            self.assertEqual((sent["redirect_uri"], sent["client_secret"], sent["grant_type"]), (back, "hidden", "authorization_code"))
            import base64, hashlib
            self.assertEqual(base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).decode().rstrip("="), asked["code_challenge"])
            token.reset_mock()
            self.assertTrue(act(action="return", code="code", state=asked["state"])["connected"])  # The same address opened again.
            token.assert_not_called()
        self.assertEqual(cloud.read("auth"), dict(client_id="id", client_secret="hidden", refresh_token="refresh"))
        act(action="disconnect")
        self.assertEqual((cloud.status()["client"], cloud.status()["web"], cloud.read("auth")), (False, False, {}))

    def test_a_restart_leaves_a_way_through_google_alone(self):
        back = "https://hub.example/ultra"
        cloud.action(dict(action="app", file=json.dumps({"web": dict(client_id="id", client_secret="hidden", redirect_uris=[back])})), back)
        cloud.action(dict(action="connect"), back)
        self.assertIsNone(cloud.read("pending").get("id"))
        self.assertFalse(cloud.action(dict(action="poll", id="old"), back)["connected"])
        with patch.object(cloud, "oauth") as asked:
            cloud.finish("old")
            asked.assert_not_called()

    def test_a_code_that_ran_out_needs_no_new_secret(self):
        with self.assertRaisesRegex(cloud.Stop, "settings"):
            cloud.action(dict(action="connect", client_id="", client_secret=""))
        code = dict(user_code="AB", device_code="device", expires_in=20)
        with patch.object(cloud, "oauth", side_effect=[code, dict(error="expired_token"), code, code, dict(refresh_token="refresh")]) as asked:
            with patch.object(cloud.time, "time") as clock:
                clock.return_value = 1
                reply = cloud.action(dict(action="connect", client_id="id", client_secret="test"))
                clock.return_value = 9
                cloud.action(dict(action="poll", id=reply["id"]))
                cloud.action(dict(action="connect", client_id="", client_secret=""))
                self.assertEqual(asked.call_args.kwargs["client_id"], "id")
                cloud.action(dict(action="disconnect"))  # The button beside the code.
                self.assertTrue(cloud.status()["client"])
                reply = cloud.action(dict(action="connect"))
                clock.return_value = 18
                cloud.action(dict(action="poll", id=reply["id"]))
        self.assertTrue(cloud.status()["connected"])
        self.assertNotIn("test", json.dumps(cloud.status()))
        cloud.action(dict(action="disconnect"))
        self.assertFalse(cloud.status()["client"])

    def test_full_disk_stops_polling_at_expiry(self):
        with cloud.lock():
            cloud.save("pending", dict(id="old", poll=5, until=10))
        with (patch.object(cloud.time, "time", return_value=11),
              patch.object(cloud.time, "sleep", side_effect=[None, AssertionError("retried after expiry")]),
              patch.object(cloud, "save", side_effect=OSError("disk full")),
              patch.object(cloud, "oauth") as ask):
            cloud.finish("old")
            ask.assert_not_called()

    def test_the_sign_in_ends_well_with_the_form_closed(self):
        with (patch.object(cloud, "oauth", side_effect=[dict(user_code="AB-CD", device_code="device", expires_in=1800), dict(error="authorization_pending"),
                                                        cloud.Stop("google"), dict(refresh_token="refresh")]) as asked,
              patch.object(cloud.time, "time") as clock, patch.object(cloud.time, "sleep", side_effect=lambda s: setattr(clock, "return_value", clock.return_value+s))):
            clock.return_value = 100
            reply = cloud.action(dict(action="connect", client_id="id", client_secret="test"))
            again = cloud.action(dict(action="status"))
            self.assertEqual((again["code"], again["id"]), ("AB-CD", reply["id"]))
            cloud.finish("another")
            self.assertEqual(asked.call_count, 1)
            cloud.finish(reply["id"])
        self.assertTrue(cloud.status()["connected"])
        self.assertNotIn("code", cloud.action(dict(action="status")))

    def test_key_file_loss(self):
        self.test_key()
        (self.private/"key").unlink()
        with self.assertRaises(cloud.Stop):
            cloud.action(dict(action="show",again=True))

    def test_live_wal(self):
        import sqlite3
        from contextlib import closing
        db = self.root/"live"
        out = self.root/"out"
        out.mkdir()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("pragma journal_mode=wal")
            conn.execute("create table changes(n)")
            conn.execute("insert into changes values(42)")
            conn.commit()
            before = {p:job.stamp(p) for p in self.root.glob("live*")}
            job.stage(out,[dict(name="db",path=str(db),sqlite=True)])
            self.assertEqual(before, {p:job.stamp(p) for p in self.root.glob("live*")})
            with closing(sqlite3.connect(out/"db")) as restored:
                self.assertEqual(restored.execute("select n from changes").fetchone(), (42,))

    def test_gate(self):
        with patch.object(job.os,"umask"), patch.object(cloud,"request") as network:
            self.assertEqual(job.run(),0)
            self.sign_in()
            self.assertEqual(job.run(),1)
            self.assertEqual(cloud.status()["error"],"key")
            network.assert_not_called()

    def test_integrity(self):
        with self.assertRaisesRegex(cloud.Stop,"verify"):
            job.removals({},{"config":["id",4,"bad"]},{"config":[4,"ok"]})
        self.sign_in()
        drive = job.Drive(cloud.read("status")["epoch"],5)
        foreign = dict(name="config", id="id", parents=["root"], size=4, md5Checksum="ok", mimeType="text/plain")
        with patch.object(drive, "api", return_value={"files":[foreign]}):
            with self.assertRaisesRegex(cloud.Stop,"verify"):
                drive.scan("root")

    def test_executable(self):
        file = self.root/"tool"
        file.write_text("program")
        file.chmod(0o700)
        out = self.root/"out"
        job.stage(out,[dict(name="tool",path=str(file))])
        self.assertEqual((out/"tool").stat().st_mode & 0o700,0o700)

    def test_invalid_key(self):
        self.test_key()
        (self.private/"key").write_text("invalid")
        with self.assertRaisesRegex(cloud.Stop,"key"):
            cloud.action(dict(action="show",again=True))

    def test_restore(self):
        """Run a fake executable and a fake paged Drive. Restore only from downloaded objects."""
        import subprocess
        from test_second_copy import Disk
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        day = fixture.run_day()
        self.enterContext(patch.object(job, "utc", return_value=datetime.fromisoformat(day.name)))
        self.sign_in()
        self.test_key()
        saved_key = cloud.recovery_key().encode()
        repo, disk, project = self.root/"repo", fixture.disk, self.root/"project"
        project.write_text("mine")
        binary = self.root/"restic"
        binary.write_text("""#!/usr/bin/python3 -B
import sys, json, hashlib
from pathlib import Path
repo = Path(sys.argv[2])
# A key check for the fake only. It does not model encryption.
key_record = repo/"keys"/("0"*64)
data = repo/"data"/"aa"/("a"*64)
if sys.argv[3]=="restore":
    if hashlib.sha256(sys.stdin.buffer.read()).hexdigest() != key_record.read_text():
        sys.exit(1)
    dest = Path(sys.argv[-1])
    for name,value in json.loads(data.read_text()).items():
        (dest/name).parent.mkdir(exist_ok=True,parents=True)
        (dest/name).write_bytes(bytes.fromhex(value))
    sys.exit()
assert sys.argv[3]=="--password-file"
assert Path(sys.argv[4]).stat().st_mode & 0o777 == 0o600
op = sys.argv[6]
if op=="init":
    (repo/"config").write_text("test")
    for i,kind in enumerate(["keys","snapshots","index"]):
        (repo/kind).mkdir()
        (repo/kind/(str(i)*64)).write_text(kind)
    key_record.write_text(hashlib.sha256(Path(sys.argv[4]).read_bytes()).hexdigest())
elif op=="backup":
    data.parent.mkdir(parents=True,exist_ok=True)
    data.write_text(json.dumps({str(p):p.read_bytes().hex() for p in Path(".").rglob("*") if p.is_file()}))
elif op=="forget":
    assert sys.argv[-6:]==["--keep-daily","14","--keep-weekly","8","--keep-monthly","12"]
else:
    assert op=="check" and "--read-data" in sys.argv
    (repo.parent/"checked").touch()
""")
        binary.chmod(0o700)
        for key, value in dict(REPO=repo,DISK=disk,BIN=binary).items():
            self.enterContext(patch.object(job,key,value))
        self.enterContext(patch.object(job.second, "mounted", return_value=True))
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text(json.dumps({"sources":[dict(name="extra",path=str(project))]}))
        self.enterContext(patch.object(job, "ROOT", self.root))
        server = FakeDrive()
        with patch.object(cloud,"request",side_effect=server), patch.object(cloud,"refresh",return_value="access"):
            with patch.object(job.os,"umask"):
                self.assertEqual(job.main([]), 0)
            self.assertTrue((self.root/"checked").exists())
            self.assertTrue(cloud.read("status")["checked"])
            self.assertTrue(cloud.status()["good"])
            local = job.inventory()
            drive = job.Drive(cloud.read("status")["epoch"],5)
            self.assertEqual(server.uploads[-2:],["2"*64,"1"*64])
            self.assertEqual(server.downloads,5)
            drive.sync(local)
            self.assertEqual(len(server.uploads),5)
            self.assertEqual(server.downloads,5)
            # Add one owned object, then remove it through a successful prune.
            old = repo/"snapshots"/("9"*64)
            old.write_text("older")
            drive.sync(job.inventory())
            def prune(*args, **kwargs):
                if args[0] == "forget":
                    old.unlink()
            with patch.object(job, "restic", side_effect=prune):
                current = job.backup({"sources":[dict(name="extra",path=str(project))]})
            again = job.Drive(drive.epoch,5)
            again.sync(current)
            self.assertEqual(server.removed,["9"*64])
        downloaded = self.root/"download"
        out = self.root/"restore"
        for uid,content in server.content.items():
            path = downloaded/server.relative(uid)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(content)
        command = [binary,"-r",downloaded,"restore","latest","--target",out]
        self.assertNotEqual(subprocess.run(command, input=b"wrong").returncode, 0)
        self.assertFalse(out.exists())
        subprocess.run(command, input=saved_key, check=True)
        (out/"second").rename(out/day.name)
        fixture.copy.restore(out, day.name, self.root/"recovered")
        self.assertEqual((self.root/"recovered/data/uploads/file").read_bytes(), fixture.upload.read_bytes())
        self.assertEqual((out/"extra").read_text(),"mine")


class CloudChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.private = self.root/"private"
        self.enterContext(patch.object(cloud, "HOME", self.private))
        self.enterContext(patch("os.fsync"))

    def world(self, names):
        import hashlib
        cloud.update(epoch="one", connected=True, confirmed=True)
        self.enterContext(patch.object(job, "REPO", self.root))
        self.enterContext(patch.object(job.time, "sleep"))
        self.enterContext(patch.object(cloud, "refresh", return_value="access"))
        server = FakeDrive()
        self.enterContext(patch.object(cloud, "request", server))
        local = {}
        for name in names:
            path = self.root/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"abcd")
            local[name] = [4, hashlib.md5(b"abcd").hexdigest()]
        return server, local

    def test_cloud_calendar(self):
        self.play_days(21)

    def play_days(self, count):
        import hashlib
        import zlib
        from contextlib import contextmanager

        server, _ = self.world([])
        repo, source = self.root/"repo", self.root/"notes"
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text("{}")
        cloud.update(enabled=True, shown=True)
        cloud.save("auth", {"ok":True})
        key = "-".join(["aaaaaaaa"]*8)
        cloud.save("key", key)
        self.enterContext(patch.object(job, "ROOT", self.root))
        self.enterContext(patch.object(job, "REPO", repo))
        self.enterContext(patch.object(job.os, "umask"))
        self.enterContext(patch.object(job, "CHUNK", 64))
        clock = self.enterContext(patch.object(cloud, "datetime"))
        server.page = 1000
        server.files["other"] = dict(name="notes", parents=["root"])
        server.content["other"] = b"personal"
        history, days = {}, {}
        start = datetime(2026, 1, 1, 13, tzinfo=timezone.utc)

        @contextmanager
        def stage(config):
            with tempfile.TemporaryDirectory(dir=self.root) as folder:
                job.stage(Path(folder), [dict(name="notes", path=str(source))])
                yield Path(folder)

        def write(name, data):
            path = repo/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        def restic(op, *args, cwd=None):
            if op == "init":
                write("config", b"v2")
                write("keys/"+64*"0", b"key")
            elif op == "backup":
                data = (cwd/"notes").read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                ident = f"{i:064x}"
                days[now.date()] = ident
                write("data/aa/"+ident, data)
                write("index/"+ident, digest.encode())
                write("snapshots/"+ident, ident.encode())
            elif op == "forget":
                self.assertEqual(args[-6:], ("--keep-daily","14","--keep-weekly","8","--keep-monthly","12"))
                for day in days.keys()-job.second.keep(days):
                    ident = days.pop(day)
                    for prefix in ("snapshots/", "index/", "data/aa/"):
                        (repo/(prefix+ident)).unlink()

        def files():
            return {str(server.relative(k)):v for k,v in server.content.items()
                    if server.files[k]["parents"] != ["root"] and not server.files[k].get("trashed")}

        def restore(remote, day):
            ident = f"{day:064x}"
            self.assertEqual(remote["config"], b"v2")
            self.assertEqual(remote["keys/"+64*"0"], b"key")
            pack = remote["snapshots/"+ident].decode()
            data = remote["data/aa/"+pack]
            self.assertEqual(hashlib.sha256(data).hexdigest().encode(), remote["index/"+pack])
            self.assertEqual(data, history[day])

        def request(method, url, body, headers, guard):
            if method == "DELETE":
                restore(files(), i)
            if (i, method) in {(29,"GET"), (32,"POST")}:
                raise cloud.Stop("google")
            if i == 105 and method == "PUT":
                if body:
                    server(method, url, body, headers, guard)
                raise cloud.Stop("google")
            result = server(method, url, body, headers, guard)
            if i == 116 and method == "DELETE":
                raise cloud.Stop("google")
            if "alt=media" in url:
                reads.append(str(server.relative(url.split("?")[0].split("/")[-1])))
            return result

        self.enterContext(patch.object(job, "staged", stage))
        self.enterContext(patch.object(job, "restic", restic))
        self.enterContext(patch.object(cloud, "request", request))
        self.enterContext(patch.object(job, "utc", lambda:now))
        self.enterContext(patch.object(job.time, "time", lambda:now.timestamp()))
        good = size = last = 0
        for i in range(count):
            now = start+timedelta(days=i)
            clock.now.return_value = now
            history[i] = bytes([i%251])*(1+i*47%179)
            source.write_bytes(history[i])
            before, reads = files(), []
            if i == 2:
                source.unlink()
            if i == 4:
                (self.private/"key").unlink()
            if i == 5:
                cloud.save("key", key)
            if i == 7:
                server.usage = 30_000_000_000
            if i == 8:
                server.usage = 0
            if i == 35:
                cloud.action(dict(action="pause"))
            if i == 65:
                cloud.action(dict(action="resume"))
            if i == 90:
                cloud.update(connected=False)
            if i == 97:
                cloud.update(connected=True, epoch="two")
            if i in (12, 145):
                uid = cloud.read("mirror")["owned"]["data/aa/"+f"{last-1:064x}"]
                server.files[uid]["trashed"] = True
            if i == 210:
                uid = cloud.read("mirror")["owned"]["index/"+f"{last-1:064x}"]
                del server.files[uid], server.content[uid]
            if i == 250:
                uid = cloud.read("mirror")["owned"]["data/aa/"+f"{last-1:064x}"]
                server.files[uid]["parents"] = ["root"]
                moved = uid
            old = files()
            expected = {2:"source", 4:"restore_key", 7:"free", 10:"daily", 16:"large"}.get(i, "")
            if 90 <= i < 97:
                expected = "login"
            if i in (29, 32, 105, 116):
                expected = "google"
            off = 22 <= i < 27
            if not off:
                with patch.object(job, "DAY", 64 if i == 10 else job.DAY), patch.object(job, "MAX", 1 if i == 16 else job.MAX):
                    self.assertEqual(job.run(), int(bool(expected)), (i, cloud.status()["error"]))
            remote = files()
            if not expected and not off and not 35 <= i < 65:
                due = {(start.toordinal()+d)%30 for d in range(last+1, i+1)}
                self.assertCountEqual(reads, [n for n in remote if not good or zlib.crc32(n.encode())%30 in due])
                last, good = i, int(now.timestamp())
                size = sum(map(len, remote.values()))
                self.assertEqual({n.split("/")[1] for n in remote if n.startswith("snapshots/")}, set(days.values()))
                self.assertEqual(remote.keys(), job.inventory().keys())
            elif off or 35 <= i < 65:
                self.assertEqual(before, remote)
            status = cloud.status()
            self.assertEqual((status["good"],status["size"],status["error"]), (good,size,expected), i)
            self.assertEqual(len(reads), len(set(reads)))
            restore(remote, last)
            self.assertEqual(server.content["other"], b"personal")
            if i >= 250:
                self.assertEqual(server.content[moved], history[248])
            sent = cloud.read("sent")
            if sent["day"] == now.date().isoformat():
                self.assertLessEqual(sent["bytes"], sum(v[0] for n,v in job.inventory().items() if n not in old), i)
                if i == 10:
                    self.assertEqual(sent["bytes"], 64)

    def test_backlog_over_four_days(self):
        server, local = self.world(["config","data/aa/a","index/b","snapshots/c"])
        cloud.update(good=1)
        with patch.object(job, "DAY", 5), patch.object(job, "utc") as clock:
            for day in range(1, 5):
                clock.return_value = datetime(2026, 1, day)
                drive = job.Drive("one", 5)
                drive.quota()
                if day < 4:
                    with self.assertRaisesRegex(cloud.Stop, "daily"):
                        drive.sync(local)
                    self.assertEqual(cloud.status()["good"], 1)
                else:
                    drive.sync(local)
                self.assertEqual(cloud.read("sent")["bytes"], 4)
        self.assertEqual(server.uploads, ["config","a","b","c"])
        self.assertGreater(cloud.status()["good"], 1)

    def test_retained_space(self):
        server, local = self.world(["config","keys/a"])
        job.Drive("one", 5).sync({"config":local["config"]})
        with patch.object(job, "MAX", 7), self.assertRaisesRegex(cloud.Stop, "large"):
            job.Drive("one", 5).sync({"keys/a":local["keys/a"]})
        self.assertEqual(server.uploads, ["config"])

    def test_old_and_new_fit_separately(self):
        server, local = self.world(["config", "keys/a", "snapshots/b", "snapshots/c"])
        new = local.pop("snapshots/c")
        job.Drive("one", 5).sync(local)
        mirror = cloud.read("mirror")
        old = "snapshots/b"
        mirror["dropped"] = {old:[mirror["owned"][old], *local.pop(old)]}
        cloud.save("mirror", mirror)
        local["snapshots/c"] = new
        for _ in range(2):
            with patch.object(job, "MAX", 12), self.assertRaisesRegex(cloud.Stop, "large_history"):
                job.Drive("one", 5).sync(local)
        self.assertFalse(server.removed)
        self.assertEqual(len(server.uploads), 3)

    def test_report_after_upload(self):
        server, local = self.world(["config"])
        drive = job.Drive("one", 5)
        drive.quota()
        drive.sync(local)
        self.assertEqual(cloud.status()["usage"], server.usage)

    def test_free_space_changes(self):
        server, local = self.world(["config","keys/a"])
        drive = job.Drive("one", 5)
        drive.quota()
        server.usage = 9_999_999_996
        with self.assertRaisesRegex(cloud.Stop, "free"):
            drive.sync(local)
        self.assertEqual(list(server.content.values()), [b"abcd"])

    def test_bad_download_after_success(self):
        server, local = self.world(["config","keys/a"])
        job.Drive("one", 5).sync(local)
        cloud.update(good=123)
        server.content[next(iter(server.content))] = b"oops"
        later = job.utc()+timedelta(days=30)
        with patch.object(job, "utc", return_value=later), self.assertRaisesRegex(cloud.Stop, "verify"):
            job.Drive("one", 5).sync(local)
        self.assertEqual(cloud.status()["good"], 123)

    def test_every_file_is_read_back_once_a_month(self):
        server, local = self.world([f"data/aa/{n:02}" for n in range(60)])
        start, reads = job.utc(), []
        for day in [0, 0, *range(1, 11), *range(15, 31)]:  # Twice on one day, and four days without a run.
            with patch.object(job, "utc", return_value=start+timedelta(days=day)):
                before = server.downloads
                job.Drive("one", 5).sync(local)
            reads.append(server.downloads-before)
        self.assertEqual(reads[:2], [60, 0])
        self.assertEqual(sum(reads[2:]), 60)
        self.assertLess(max(reads[2:]), 30)

    def test_failed_first_status_write_does_not_skip_new_files(self):
        server, local = self.world(["config", "snapshots/a"])
        update = cloud.update

        def full(**changes):
            if "good" in changes:
                raise OSError("disk full")
            update(**changes)

        with patch.object(cloud, "update", full), self.assertRaises(OSError):
            job.Drive("one", 5).sync({"config":local["config"]})
        self.assertFalse(cloud.status()["good"])
        job.Drive("one", 5).sync(local)
        self.assertEqual(server.downloads, 3)

    def test_trash_during_download(self):
        server, local = self.world(["config"])
        def move(*args):
            result = server(*args)
            if server.downloads:
                server.files["1"]["trashed"] = True
            return result
        with patch.object(cloud, "request", move), self.assertRaisesRegex(cloud.Stop, "verify"):
            job.Drive("one", 5).sync(local)
        self.assertFalse(cloud.status()["good"])

    def test_missing_root(self):
        server, local = self.world(["config"])
        job.Drive("one", 5).sync(local)
        server.files["1"].update(name="renamed", parents=["elsewhere"])
        job.Drive("one", 5).sync(local)
        with patch.object(cloud, "request", return_value=(404, {}, b"")), self.assertRaisesRegex(cloud.Stop, "verify"):
            job.Drive("one", 5).sync(local)
        self.assertEqual(server.uploads, ["config"])

    def test_prune_order(self):
        # If a DELETE loses its reply, remaining snapshots still need their packs.
        names = ["data/aa/a", "index/b", "snapshots/c"]
        dropped = {n:[str(i),1,"md"] for i,n in enumerate(names)}
        mirror = dict(owned={n:r[0] for n,r in dropped.items()}, dropped=dropped)
        remote = dropped | {str(i):["id",1,"md"] for i in range(6)}
        self.assertEqual(job.removals(mirror, remote, {}), names[::-1])

    def test_leftover_snapshot(self):
        server, local = self.world(["config","snapshots/a","data/aa/b","index/c"])
        job.Drive("one", 5).sync(local)
        # Power loss after local prune, before its deletion list was saved.
        del local["snapshots/a"]
        cloud.update(good=123)
        with self.assertRaisesRegex(cloud.Stop, "verify"):
            job.Drive("one", 5).sync(local)
        self.assertEqual(cloud.status()["good"], 123)
        self.assertFalse(server.removed)

    def test_power_cut_during_the_prune(self):
        from contextlib import nullcontext
        server, local = self.world(["config","snapshots/a","snapshots/b","data/aa/b","index/c","index/d","keys/e"])
        job.Drive("one", 5).sync(local)
        cut = True
        def restic(op, *args, **kwargs):
            if op == "forget" and cut:
                local.pop("snapshots/a")
                raise KeyboardInterrupt
        with (patch.object(job, "staged", return_value=nullcontext(self.root)), patch.object(job, "restic", restic),
              patch.object(job, "inventory", lambda: dict(local)), patch.object(cloud, "private")):
            drive = job.Drive("one", 5)
            with self.assertRaises(KeyboardInterrupt):
                job.backup({})
            cut = False
            drive = job.Drive("one", 5)
            drive.sync(job.backup({}))
        self.assertEqual(server.removed, ["a"])
        self.assertNotIn("before", cloud.read("mirror"))

    def test_lost_final_reply(self):
        server, local = self.world(["config"])
        def lost(method, *args):
            if method == "PUT":
                if not server.content:
                    server(method, *args)
                raise cloud.Stop("google")
            return server(method, *args)
        with patch.object(cloud, "request", lost), self.assertRaisesRegex(cloud.Stop, "google"):
            job.Drive("one", 5).sync(local)
        self.assertFalse(cloud.status()["good"])
        job.Drive("one", 5).sync(local)
        self.assertTrue(cloud.status()["good"])
        self.assertEqual(server.uploads, ["config"])
        self.assertEqual(server.downloads, 1)

    def test_lost_snapshot_reply_before_prune(self):
        server, local = self.world(["config", "index/a", "data/aa/a", "snapshots/b", "snapshots/c"])
        def lost(method, url, body, headers, guard):
            if method == "PUT" and server.uploads[-1] == "c":
                if body:
                    server(method, url, body, headers, guard)
                raise cloud.Stop("google")
            return server(method, url, body, headers, guard)
        with patch.object(cloud, "request", lost), self.assertRaisesRegex(cloud.Stop, "google"):
            job.Drive("one", 5).sync(local)
        job.Drive("one", 5).sync(local)
        name = "snapshots/c"
        mirror = cloud.read("mirror")
        self.assertIn(name, mirror["owned"])
        mirror["dropped"] = {name:[mirror["owned"][name], *local[name]]}
        cloud.save("mirror", mirror)
        del local[name]
        job.Drive("one", 5).sync(local)
        self.assertEqual(server.removed, ["c"])
        self.assertEqual(server.uploads.count("c"), 1)

    def test_failed_delete_is_not_a_mass_removal(self):
        server, local = self.world(["config", "index/a", "snapshots/b", "snapshots/c"])
        job.Drive("one", 5).sync(local)
        mirror = cloud.read("mirror")
        mirror["dropped"] = {"snapshots/b":[mirror["owned"]["snapshots/b"], *local.pop("snapshots/b")]}
        cloud.save("mirror", mirror)
        def refuse(method, *args):
            return (403, {}, b"forbidden") if method == "DELETE" else server(method, *args)
        with patch.object(cloud, "request", refuse), self.assertRaisesRegex(cloud.Stop, "google"):
            job.Drive("one", 5).sync(local)
        self.assertFalse(server.removed)

    def test_move_during_cleanup(self):
        server, local = self.world(["config", "index/a", "snapshots/b", "snapshots/c"])
        job.Drive("one", 5).sync(local)
        cloud.update(good=123)
        mirror = cloud.read("mirror")
        mirror["dropped"] = {"snapshots/b":[mirror["owned"]["snapshots/b"], *local.pop("snapshots/b")]}
        cloud.save("mirror", mirror)
        def move(method, *args):
            result = server(method, *args)
            if method == "DELETE":
                server.files[mirror["owned"]["snapshots/c"]]["parents"] = ["elsewhere"]
            return result
        with patch.object(cloud, "request", move), self.assertRaisesRegex(cloud.Stop, "verify"):
            job.Drive("one", 5).sync(local)
        self.assertEqual(cloud.status()["good"], 123)

    def test_drive_write_errors(self):
        self.world([])
        for method, code, body, reason in [
                ("POST", 403, b'{"error":{"errors":[{"reason":"storageQuotaExceeded"}]}}', "free"),
                ("PUT", 403, b'SERVICE_DISABLED', "api"),
                ("DELETE", 403, b'insufficientFilePermissions', "verify")]:
            with self.subTest(method=method), patch.object(cloud, "request", return_value=(code, {}, body)):
                with self.assertRaisesRegex(cloud.Stop, reason):
                    job.Drive("one", 5).send(method, job.API)

    def test_second_job(self):
        cloud.update(enabled=True, connected=True, confirmed=True, epoch="one")
        cloud.save("auth", {"ok":True})
        with cloud.lock("job"), patch.object(job.os, "umask"), patch.object(job, "backup") as backup:
            self.assertEqual(job.run(), 1)
            backup.assert_not_called()
        self.assertFalse(cloud.status()["error"])

    def test_key_suffix(self):
        key = cloud.action(dict(action="show"))["key"]
        cloud.save("key", key+"x")
        with self.assertRaisesRegex(cloud.Stop, "key"):
            cloud.recovery_key()

    def test_public_key_file(self):
        cloud.action(dict(action="show"))
        (self.private/"key").chmod(0o644)
        with self.assertRaisesRegex(cloud.Stop, "key"):
            cloud.recovery_key()

    def test_shared_settings(self):
        self.private.mkdir()
        cloud.save("auth", {})
        (self.private/"auth").chmod(0o640)
        with self.assertRaisesRegex(cloud.Stop, "settings"):
            cloud.read("auth")

    def test_retry_checks_pause(self):
        from unittest.mock import Mock
        conn = Mock()
        conn.getresponse.side_effect = [Mock(status=503), Mock(status=200)]
        guard = Mock(side_effect=[None, cloud.Stop("paused")])
        with patch.object(cloud.http.client, "HTTPSConnection", return_value=conn), patch.object(cloud.time, "sleep"):
            with self.assertRaisesRegex(cloud.Stop, "paused"):
                cloud.request("GET", job.API, guard=guard)
        self.assertEqual(conn.request.call_count, 1)

    def test_oauth_bad_status(self):
        with patch.object(cloud, "request", return_value=(500, {}, b'{"device_code":"test"}')):
            with self.assertRaisesRegex(cloud.Stop, "google"):
                cloud.oauth("device/code")

    def test_old_job_after_resume(self):
        cloud.update(connected=True, confirmed=True, epoch="one")
        drive = job.Drive("one", 5)
        cloud.action(dict(action="pause"))
        cloud.action(dict(action="resume"))
        with self.assertRaisesRegex(cloud.Stop, "paused"):
            drive.guard()

    def test_incomplete_drive_listing_stops_before_upload(self):
        drive = job.Drive("one", 5)
        with patch.object(drive, "api", return_value=dict(files=[], incompleteSearch=True)), self.assertRaisesRegex(cloud.Stop, "verify"):
            drive.scan("root")
        with patch.object(drive, "api", return_value=dict(files=[])), self.assertRaisesRegex(cloud.Stop, "verify"):
            drive.scan("root", depth=3)
        with self.assertRaisesRegex(cloud.Stop, "verify"):
            job.identifier("bad id")
        with self.assertRaisesRegex(cloud.Stop, "settings"):
            job.Drive("one", 0)

    def test_recheck_the_root_and_each_file_before_deletion(self):
        server, local = self.world(["config", "index/a", "snapshots/b"])
        drive = job.Drive("one", 5)
        drive.sync(local)
        mirror = cloud.read("mirror")
        root = server.files[mirror["root"]]
        for change in (dict(mimeType="text/plain"), dict(appProperties={}), dict(trashed=True)):
            with patch.dict(root, change), self.assertRaisesRegex(cloud.Stop, "verify"):
                drive.check_root(mirror["root"])
        name = "snapshots/b"
        uid = mirror["owned"][name]
        mirror["dropped"] = {name: [uid, *local.pop(name)]}
        cloud.save("mirror", mirror)
        api = drive.api
        for change in (dict(trashed=True), dict(parents=["other"]), dict(name="other"),
                       dict(appProperties={}), dict(size=1), dict(md5Checksum="other")):
            def changed(path, *args, **kwargs):
                reply = api(path, *args, **kwargs)
                return reply | change if path == "files/"+uid else reply
            with self.subTest(change=change), patch.object(drive, "api", changed), self.assertRaisesRegex(cloud.Stop, "verify"):
                drive.sync(local)
            self.assertFalse(server.removed)
        drive.quota()
        drive.sync(local)
        self.assertEqual(server.removed, ["b"])
        self.assertEqual(cloud.status()["usage"], server.usage)

    def test_a_lost_upload_reply_needs_the_same_file_id(self):
        server, local = self.world(["config", "snapshots/a", "index/b"])
        job.Drive("one", 5).sync(local)
        name = "snapshots/a"
        mirror = cloud.read("mirror")
        uid = mirror["owned"].pop(name)
        cloud.save("mirror", mirror)
        parent, = server.files[uid]["parents"]
        key = [parent, *local.pop(name)]
        for code, ident in ((404, ""), (410, ""), (308, ""), (201, "other"), (201, uid)):
            cloud.save("sessions", {name: dict(key=key, url=job.API)})
            drive = job.Drive("one", 5)
            send = drive.send
            def reply(method, *args, **kwargs):
                if method == "PUT":
                    return code, {}, json.dumps(dict(id=ident)).encode()
                return send(method, *args, **kwargs)
            with patch.object(drive, "send", reply):
                if ident == uid:
                    drive.sync(local)
                else:
                    with self.assertRaisesRegex(cloud.Stop, "verify"):
                        drive.sync(local)
                    self.assertFalse(server.removed)
        self.assertEqual(server.removed, ["a"])

    def test_only_owned_files_may_be_removed(self):
        remote = {"old": ["one", 2, "md"], "a": ["a", 1, "a"], "b": ["b", 2, "b"]}
        mirror = dict(owned={"old": "other"}, dropped={"old": remote["old"]})
        self.assertEqual(job.removals(mirror, remote, {}), [])

    def test_upload_checks_the_final_reply(self):
        server, local = self.world(["config"])
        drive = job.Drive("one", 5)
        start = (200, {"Location": job.API}, b"")
        bad = (201, {}, b'{"size":4,"md5Checksum":"wrong","id":"other"}')
        for replies, reason in (([(500, {}, b"")], "google"), ([start, bad], "verify")):
            with patch.object(drive, "send", side_effect=replies), self.assertRaisesRegex(cloud.Stop, reason):
                drive.upload("config", "root", local["config"])
            self.assertFalse(drive.owned)
        cloud.save("sessions", {})
        drive.sync(local)
        self.assertEqual(server.downloads, 1)

    def test_api_errors_and_pause_during_send(self):
        self.world([])
        drive = job.Drive("one", 5)
        with patch.object(drive, "send", return_value=(500, {}, b"{}")), self.assertRaisesRegex(cloud.Stop, "google"):
            drive.api("files")
        with patch.object(cloud, "request", return_value=(401, {}, b"")), self.assertRaisesRegex(cloud.Stop, "google"):
            drive.send("GET", job.API)
        with patch.object(job.time, "sleep", side_effect=lambda _: cloud.update(paused=True)):
            with self.assertRaisesRegex(cloud.Stop, "paused"):
                drive.send("PUT", job.API, charge=1)
        with self.assertRaisesRegex(cloud.Stop, "paused"):
            drive.send("GET", job.API)

    def test_duplicate_across_pages(self):
        drive = job.Drive("one", 5)
        item = drive.metadata("config", "root") | dict(id="id", mimeType="text/plain", size=1, md5Checksum="md")
        pages = [dict(files=[item], nextPageToken="next"), dict(files=[item | dict(id="other")])]
        with patch.object(drive, "api", side_effect=pages), self.assertRaisesRegex(cloud.Stop, "verify"):
            drive.scan("root")

    def test_retained_again(self):
        mirror = dict(owned={"old":"1"}, dropped={"old":["1",2,"md"]})
        self.assertEqual(job.removals(mirror, mirror["dropped"], {"old":[2,"md"]}), [])

    def test_charged_twice(self):
        cloud.update(good=1, connected=True, confirmed=True, epoch="one")
        drive = job.Drive("one", 5)
        def reply(method, url, body, headers, guard):
            guard()
            return (401 if headers["Authorization"]=="Bearer first" else 200), {}, b""
        with patch.object(cloud, "request", reply), patch.object(cloud, "refresh", side_effect=["first","next"]), \
                patch.object(job.time, "sleep"), patch.object(job, "utc") as clock:
            clock.return_value.date.return_value.isoformat.return_value = "2026-01-01"
            self.assertEqual(drive.send("PUT", job.API, b"abc", charge=3)[0], 200)
        self.assertEqual(cloud.read("sent")["bytes"], 6)

    def test_expired_upload(self):
        self.private.mkdir()
        (self.root/"config").write_bytes(b"test")
        for status in (404, 410):
            cloud.save("sessions", {"config":dict(key=["root",4,"md"], url=job.API)})
            drive = job.Drive("one", 5)
            with patch.object(job, "REPO", self.root), patch.object(drive, "send", return_value=(status, {}, b"")):
                with self.assertRaisesRegex(cloud.Stop, "google"):
                    drive.upload("config", "root", [4,"md"])
            self.assertFalse(cloud.read("sessions"))

    def test_impossible_upload_offset(self):
        self.private.mkdir()
        (self.root/"config").write_bytes(b"test")
        drive = job.Drive("one", 5)
        replies = [(200, {"Location":job.API}, b""), (308, {"Range":"bytes=0-2"}, b"")]
        with patch.object(job, "REPO", self.root), patch.object(job, "CHUNK", 2), \
                patch.object(drive, "send", side_effect=replies), self.assertRaisesRegex(cloud.Stop, "verify"):
            drive.upload("config", "root", [4,"md"])

    def test_missing_snapshot(self):
        (self.root/"config").touch()
        with patch.object(job, "REPO", self.root), self.assertRaisesRegex(cloud.Stop, "restic"):
            job.inventory()

    def test_extra_file_in_repo(self):
        (self.root/"note").touch()
        with patch.object(job, "REPO", self.root), self.assertRaisesRegex(cloud.Stop, "disk"):
            job.inventory()

    def test_journal(self):
        db = self.root/"db"
        db.write_bytes(b"db")
        (self.root/"db-journal").touch()
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.database(db, self.root/"out", 1024)

    def test_journal_appears(self):
        db = self.root/"db"
        db.write_bytes(b"db")
        def copy(*args):
            (self.root/"db-journal").touch()
        with patch.object(job, "copy_once", copy), self.assertRaises(job.Changed):
            job.database(db, self.root/"out", 1024)

    def test_future_copy_is_late(self):
        self.private.mkdir()
        cloud.save("auth", {"ok":True})
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with patch.object(cloud, "datetime") as clock:
            clock.now.return_value = now
            for age, late in [(-31, True), (-30, False), (259200, False), (259201, True)]:
                cloud.update(enabled=True, connected=True, good=int(now.timestamp())-age)
                self.assertEqual(cloud.status()["late"], late)

    def test_uncertain_folder_creation(self):
        from unittest.mock import Mock
        conn = Mock()
        conn.getresponse.side_effect = [Mock(status=503, read=lambda:b""), Mock(status=200, read=lambda:b"{}")]
        with patch.object(cloud.http.client, "HTTPSConnection", return_value=conn), patch.object(cloud.time, "sleep"):
            with self.assertRaisesRegex(cloud.Stop, "google"):
                cloud.request("POST", job.API+"files")
        self.assertEqual(conn.request.call_count, 1)

    def test_empty_database(self):
        db = self.root/"empty"
        db.touch()
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.database(db, self.root/"copy", 1024)

    def test_repeated_drive_page(self):
        drive = job.Drive("one", 5)
        page = dict(files=[], nextPageToken="same")
        with patch.object(drive, "api", side_effect=[page, page, dict(files=[])]):
            with self.assertRaisesRegex(cloud.Stop, "verify"):
                drive.scan("root")

    def test_wrong_parent_or_trashed(self):
        drive = job.Drive("one", 5)
        item = drive.metadata("config", "root") | dict(id="id", mimeType="text/plain", size=1, md5Checksum="md")
        for changes in [dict(trashed=True), dict(parents=["elsewhere"])]:
            with patch.object(drive, "api", return_value=dict(files=[item | changes])):
                with self.assertRaisesRegex(cloud.Stop, "verify"):
                    drive.scan("root")

    def test_dead_session_after_disconnect(self):
        drive = job.Drive("one", 5)
        cloud.update(epoch="one", connected=True)
        cloud.action({"action":"disconnect"})
        with self.assertRaisesRegex(cloud.Stop, "paused"):
            drive.save_sessions({"config":{}})
        self.assertFalse(cloud.read("sessions"))

    def test_daily_limit_after_clock_rollback(self):
        cloud.update(good=1)
        drive = job.Drive("one", 5)
        with patch.object(job, "utc") as clock:
            clock.return_value = datetime(2026, 1, 2)
            drive.budget(job.DAY, True)
            clock.return_value = datetime(2026, 1, 1)
            with self.assertRaisesRegex(cloud.Stop, "daily"):
                drive.budget(1, True)
            clock.return_value = datetime(2026, 1, 2)
            with self.assertRaisesRegex(cloud.Stop, "daily"):
                drive.budget(1, True)

    def test_quota_after_new_login(self):
        cloud.update(epoch="one")
        drive = job.Drive("one", 5)
        def late(*args, **kwargs):
            cloud.update(epoch="two", usage=2)
            return dict(storageQuota=dict(limit=30_000_000_000, usage=1))
        with patch.object(drive, "api", late), self.assertRaisesRegex(cloud.Stop, "paused"):
            drive.quota()
        self.assertEqual(cloud.status()["usage"], 2)

    def test_monthly_sample_after_new_login(self):
        import hashlib
        cloud.update(epoch="one", connected=True, confirmed=True)
        drive = job.Drive("one", 5)
        drive.mirror["root"] = "root"
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        record = [1, hashlib.md5(b"x").hexdigest()]
        def late(*args):
            cloud.update(epoch="two")
            return 200, {}, b"x"
        with patch.object(drive, "api", return_value=root), patch.object(drive, "send", late), \
                patch.object(drive, "scan", return_value={"config":["id", *record]}):
            with self.assertRaisesRegex(cloud.Stop, "paused"):
                drive.sync({"config":record})
        self.assertNotIn("sample", cloud.read("status"))

    def test_staging_disk_full(self):
        import errno
        import sqlite3
        self.enterContext(patch.object(job, "ROOT", self.root))
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text("{}")
        cloud.update(enabled=True, connected=True, confirmed=True, epoch="one", good=42)
        cloud.save("auth", {"ok": True})
        cloud.save("key", "-".join(["aaaaaaaa"]*8))
        full = sqlite3.OperationalError()
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        for error in (full, OSError(errno.ENOSPC, "full")):
            with (self.subTest(error=type(error)), patch.object(job.os, "umask"), patch.object(job, "Drive") as drive,
                  patch.object(job, "backup", side_effect=error)):
                self.assertEqual(job.run(), 1)
                drive.return_value.sync.assert_not_called()
                self.assertEqual(cloud.status()["good"], 42)
                self.assertEqual(cloud.status()["error"], "full")

    def test_late_job_error_after_disconnect(self):
        self.enterContext(patch.object(job, "ROOT", self.root))
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text("{}")
        cloud.update(enabled=True, connected=True, confirmed=True, epoch="one")
        cloud.save("auth", {"ok":True})
        cloud.save("key", "-".join(["aaaaaaaa"]*8))
        def late():
            cloud.action(dict(action="disconnect"))
            raise cloud.Stop("google")
        with patch.object(job.os, "umask"), patch.object(job.Drive, "quota", side_effect=late):
            self.assertEqual(job.run(), 1)
        self.assertEqual(cloud.status()["error"], "")

    def test_prune_after_drive_was_opened(self):
        cloud.update(epoch="one", connected=True, confirmed=True, sample="2026-01")
        cloud.save("mirror", dict(root="root", owned={"old":"id"}))
        drive = job.Drive("one", 5)
        # The local backup records this prune between the two quota checks.
        cloud.save("mirror", cloud.read("mirror") | dict(dropped={"old":["id",1,"md"]}))
        import hashlib
        digest = hashlib.md5(b"x").hexdigest()
        remote = {"old":["id",1,"md"], "a":["a",1,digest], "b":["b",1,digest]}
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        old = drive.metadata("old", "root") | dict(size=1, md5Checksum="md")
        with patch.object(drive, "api", side_effect=[root, root, old, root]), patch.object(job, "utc") as clock, \
                patch.object(drive, "scan", side_effect=[remote]*3+[{"a":remote["a"],"b":remote["b"]}]), patch.object(drive, "send", side_effect=[(200,{},b"x")]*2+[(204,{},b"")]) as send:
            clock.return_value = datetime(2026, 1, 1)
            drive.sync({"a":[1,digest], "b":[1,digest]})
        send.assert_called_with("DELETE", job.API+"files/id")
        self.assertEqual(send.call_count, 3)
        self.assertEqual(cloud.read("mirror")["owned"], {})

    def test_restart_after_completed_put_and_delete(self):
        import hashlib
        digest = hashlib.md5(b"x").hexdigest()
        cloud.update(epoch="one", connected=True, confirmed=True, sample="2026-01")
        cloud.save("sessions", {"config":dict(key=["root",1,digest], url="unused")})
        cloud.save("mirror", dict(root="root", owned={"old":"id"}, dropped={"old":["id",1,"md"]}))
        drive = job.Drive("one", 5)
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        with patch.object(drive, "api", return_value=root), patch.object(job, "utc") as clock, \
                patch.object(drive, "send", return_value=(200,{},b"x")), \
                patch.object(drive, "scan", return_value={"config":["new",1,digest]}):
            clock.return_value = datetime(2026, 1, 1)
            drive.sync({"config":[1,digest]})
        self.assertEqual(cloud.read("mirror")["dropped"], {})
        self.assertEqual(cloud.read("mirror")["owned"], {})
        self.assertEqual(cloud.read("sessions"), {})

    def test_daily_progress(self):
        self.private.mkdir()
        cloud.update(good=1, connected=True, confirmed=True, epoch="one")
        drive = job.Drive("one", 5)
        drive.mirror["root"] = "root"
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        drive.folders["snapshots"] = "folder"
        sent = []
        def upload(name, parent, record):
            drive.budget(record[0], True)
            sent.append(name)
            return "id"
        with patch.object(drive, "api", return_value=root), patch.object(drive, "scan", return_value={}), \
                patch.object(drive, "upload", upload), patch.object(job, "utc") as clock:
            clock.return_value.date.return_value.isoformat.return_value = "2026-01-01"
            with self.assertRaisesRegex(cloud.Stop, "daily"):
                drive.sync({"config":[job.DAY,"md"], "snapshots/a":[1,"md"]})
        self.assertEqual(sent, ["config"])
        self.assertEqual(cloud.read("sent")["bytes"], job.DAY)

    def test_drive_free_reserve(self):
        self.private.mkdir()
        cloud.update(epoch="one")
        drive = job.Drive("one", 5)
        drive.mirror["root"] = "root"
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        with patch.object(drive, "api", return_value=dict(storageQuota=dict(limit=20_000_000_000,usage=0))):
            drive.quota()
        with patch.object(drive, "api", return_value=root), patch.object(drive, "scan", return_value={}), \
                patch.object(drive, "upload", return_value="id") as upload:
            with self.assertRaisesRegex(cloud.Stop, "free"):
                drive.sync({"config":[1,"md"]})
            upload.assert_not_called()

    def test_disconnect_at_finish(self):
        self.private.mkdir()
        cloud.update(epoch="one", connected=True, confirmed=True, sample="2026-01")
        drive = job.Drive("one", 5)
        drive.mirror["root"] = "root"
        root = dict(mimeType=job.FOLDER, appProperties=dict(cloudCopy=drive.tag))
        guard = drive.guard
        def disconnect():
            guard()
            cloud.action({"action":"disconnect"})
        with patch.object(drive, "api", return_value=root), patch.object(drive, "scan", return_value={}), \
                patch.object(drive, "guard", disconnect), patch.object(job, "utc") as clock:
            clock.return_value = datetime(2026, 1, 1)
            with self.assertRaisesRegex(cloud.Stop, "paused"):
                drive.sync({})
        self.assertEqual(cloud.status()["good"], 0)


class FakeDrive:
    def __init__(self):
        self.files = {}
        self.page = 2
        self.serial = 0
        self.parts = {}
        self.removed = []
        self.content = {}
        self.uploads = []
        self.downloads = 0
        self.usage = 0

    def relative(self, uid):
        item = self.files[uid]
        parent = item["parents"][0]
        return Path() if parent=="root" else self.relative(parent)/item["name"]

    def __call__(self, method, url, body, headers, guard):
        import hashlib
        from urllib.parse import urlsplit, parse_qs
        guard()
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        uid = parts.path.split("/")[-1]
        if method=="POST":
            self.serial += 1
            uid = str(self.serial)
            data = json.loads(body)
            self.files[uid] = data | dict(id=uid)
            if url==job.UPLOAD:
                self.uploads.append(data["name"])
                return 200,{"Location":job.API+"session/"+uid},b""
            result = self.files[uid]
        elif method=="PUT" and not body and uid in self.content:
            result = self.files[uid]
        elif method=="PUT":
            self.usage += len(body)
            part = self.parts.get(uid, b"")
            if body:
                assert headers["Content-Range"].startswith(f"bytes {len(part)}-")
            body = part+body
            if len(body) < int(headers["Content-Range"].split("/")[-1]):
                self.parts[uid] = body
                return 308, ({"Range":f"bytes=0-{len(body)-1}"} if body else {}), b""
            self.parts.pop(uid, None)
            self.content[uid] = body
            self.files[uid].update(size=len(body),md5Checksum=hashlib.md5(body).hexdigest(),mimeType="application/octet-stream")
            result = self.files[uid]
        elif method=="DELETE":
            self.removed.append(self.files.pop(uid)["name"])
            self.usage -= len(self.content.pop(uid))
            return 204,{},b""
        elif uid=="about":
            result = dict(storageQuota=dict(limit=30_000_000_000, usage=self.usage))
        elif uid=="files":
            parent = query["q"][0].split("'")[1]
            items = [item for item in self.files.values() if item["parents"]==[parent] and not item.get("trashed") and "mimeType" in item]
            n = int(query.get("pageToken",["0"])[0])
            result = dict(files=items[n:n+self.page])
            if n+self.page<len(items):
                result.update(nextPageToken=str(n+self.page))
        elif "alt" in query:
            self.downloads += 1
            return 200,{},self.content[uid]
        else:
            result = self.files[uid]
        return 200,{},json.dumps(result).encode()

class Sources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root/"source"
        self.source.mkdir()
        self.out = self.root/"out"
        self.out.mkdir()
        self.enterContext(patch.object(cloud, "HOME", self.root/"private"))
        self.enterContext(patch.object(job, "ROOT", self.root))
        self.enterContext(patch.object(job, "DISK", self.root/"disk"))
        self.enterContext(patch.object(job.second, "mounted", return_value=True))
        self.original_day = {name:getattr(job.second,name) for name in ("days","manifest","verify")}
        self.enterContext(patch.object(job.second, "days", return_value={job.utc().date():self.source}))
        self.enterContext(patch.object(job.second, "manifest", return_value={"files":{}}))
        self.enterContext(patch.object(job.second, "verify"))
        job.DISK.mkdir()

    def stage(self, **options):
        return job.stage(self.out,[dict(name="data",path=str(self.source),**options)])

    def test_staging_holds_the_disk_and_checks_the_manifest(self):
        import fcntl
        def stage(*args, **kwargs):
            if kwargs.get("verified"):
                with job.second.directory_lock(job.DISK) as fd, self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return 0
        with (patch.object(job, "stage", stage), patch.object(job.second, "manifest", side_effect=[{}, {"day":"other"}]),
              self.assertRaisesRegex(cloud.Stop, "source"), job.staged({"sources": []})):
            pass

    def test_missing_local_repository_with_old_mirror(self):
        from contextlib import nullcontext
        cloud.private(cloud.HOME)
        cloud.save("mirror", {"root": "existing"})
        with (patch.object(job, "staged", return_value=nullcontext(self.out)), patch.object(job, "REPO", self.root/"repo"),
              patch.object(job, "restic") as restic, self.assertRaisesRegex(cloud.Stop, "disk")):
            job.backup({})
        restic.assert_not_called()

    def test_incomplete_git_tree_scan_blocks_the_bundle(self):
        import io
        from unittest.mock import MagicMock
        entry = b"100644 notes\0"+bytes(20)
        for first, last, data in ((1, 0, b""), (0, 1, b""), (0, 0, b"id blob 0\n\n"),
                                  (0, 0, b"id tree 67108865\n"), (0, 0, b"id tree 13\n"+entry[:13]+b"\n")):
            listing, batch = MagicMock(), MagicMock()
            listing.__enter__.return_value, batch.__enter__.return_value = listing, batch
            listing.stdout, batch.stdout = [b"tree id\n"], io.BytesIO(data)
            listing.wait.return_value, batch.wait.return_value = first, last
            with patch("subprocess.Popen", side_effect=[listing, batch]), self.assertRaisesRegex(cloud.Stop, "source"):
                job.check_trees({"cwd": self.root}, 20)

    def test_git_requires_a_full_local_repository(self):
        metadata = self.source/".git"
        metadata.symlink_to(self.out)
        with patch("subprocess.run") as run, self.assertRaisesRegex(cloud.Stop, "source"):
            job.bundle(self.source, self.out/"copy")
        run.assert_not_called()
        metadata.unlink()
        for status, answer in ((1, b"false"), (0, b"true"), (0, b"false")):
            with patch("subprocess.run") as run, self.assertRaisesRegex(cloud.Stop, "source"):
                run.return_value.returncode = status
                run.return_value.stdout = answer
                job.bundle(self.source, self.out/"copy")
            self.assertEqual(run.call_count, 2 if status == 0 and answer == b"false" else 1)

    def test_multi_block_copy_and_bad_database_index(self):
        import sqlite3
        path = self.source/"notes"
        path.write_bytes(b"x"*(1024*1024+1))
        os.utime(path, (100, 200))
        dest = self.out/"notes"
        job.copy_once(path, dest, job.MAX)
        self.assertEqual(dest.read_bytes(), path.read_bytes())
        self.assertEqual(dest.stat().st_mtime, 200)
        db = self.source/"records"
        with sqlite3.connect(db) as writer:
            writer.execute("create table items(name unique)")
            writer.execute("insert into items values('fixtureKey')")
        db.write_bytes(db.read_bytes().replace(b"fixtureKey", b"fixtureBad", 1))
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.database(db, self.out/"records", job.MAX)

    def test_source_boundaries(self):
        link = self.root/"alias"
        link.symlink_to(self.source)
        cloud.HOME.mkdir()
        (cloud.HOME/"sub").mkdir()
        for path in (link, self.root, cloud.HOME, cloud.HOME/"sub"):
            with self.subTest(path=path), self.assertRaisesRegex(cloud.Stop, "source"):
                job.stage(self.out, [dict(name="extra", path=str(path))])
        for options in (dict(after="marker"), dict(sqlite=1), dict(git="no")):
            with self.subTest(options=options), self.assertRaisesRegex(cloud.Stop, "source"):
                self.stage(**options)
        for pattern in ("", "no/match", "missing"):
            with self.assertRaisesRegex(cloud.Stop, "source"):
                self.stage(newest=pattern)

    def test_copy_limits_before_and_after_read(self):
        source = self.source/"notes"
        source.write_bytes(b"abc")
        os.utime(source, (100, 200))
        with self.assertRaisesRegex(cloud.Stop, "large"):
            job.copy_once(source, self.out/"large", 2)
        self.assertFalse((self.out/"large").exists())
        with patch.object(job, "stamp", return_value=(0, 0, 3, 0, 0)), self.assertRaises(job.Changed):
            job.copy_once(source, self.out/"changed", 3)
        self.assertEqual(self.stage(), 3)
        self.assertEqual((self.out/"data/notes").stat().st_mtime, 200)
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.stamp(self.source)

    def test_unreadable_tree_and_busy_source_stop_the_copy(self):
        def denied(path, onerror):
            onerror(PermissionError())
            return []
        with patch.object(os, "fwalk", denied), self.assertRaisesRegex(cloud.Stop, "source"):
            self.stage()
        (self.source/"busy").touch()
        with patch.object(job, "copy_once", side_effect=job.Changed), patch.object(job.time, "sleep"), self.assertRaisesRegex(cloud.Stop, "source"):
            self.stage()

    def test_database_and_git_sizes_count(self):
        import sqlite3
        from test_second_copy import Disk
        db = self.source/"daily"
        with sqlite3.connect(db) as writer:
            writer.execute("create table data(n)")
        self.assertEqual(job.database(db, self.out/"db", job.MAX), (self.out/"db").stat().st_size)
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        size = job.bundle(fixture.root, self.out/"first")
        self.assertEqual(size, (self.out/"first").stat().st_size)
        with patch.object(job, "MAX", 1), self.assertRaisesRegex(cloud.Stop, "large"):
            job.bundle(fixture.root, self.out/"large")
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.bundle(self.source, self.out/"bad")

    def test_repository_requires_config_and_ignores_locks(self):
        with patch.object(job, "REPO", self.source):
            for folder in ("keys", "index", "snapshots", "data/aa", "locks"):
                path = self.source/folder
                path.mkdir(parents=True)
                (path/("a"*64)).write_bytes(b"x")
            with self.assertRaisesRegex(cloud.Stop, "restic"):
                job.inventory()
            (self.source/"config").touch()
            self.assertEqual(len(job.inventory()), 5)
            scan = os.scandir
            def read(path):
                if path == self.source/"data/bb":
                    raise PermissionError
                return scan(path)
            (self.source/"data/bb").mkdir()
            (self.source/"data/bb"/("b"*64)).touch()
            with patch("os.scandir", read), self.assertRaisesRegex(cloud.Stop, "disk"):
                job.inventory()
            (self.source/"locks/link").symlink_to(self.source)
            with self.assertRaisesRegex(cloud.Stop, "disk"):
                job.inventory()

    def test_restic_failure_stops_the_job(self):
        with patch("subprocess.run") as run, self.assertRaisesRegex(cloud.Stop, "restic"):
            run.return_value.returncode = 1
            job.restic("check")

    def test_private_names(self):
        names = ".env live.env mylogin1.txt file.pem example.key test.p12 db.pass id_notes credentials1 auth.json accounts.json cookies2"
        for name in names.split():
            for value in [name,name.upper()]:
                (self.source/value).touch()
        (self.source/"safe").touch()
        self.stage()
        self.assertEqual(len(list((self.out/"data").iterdir())),1)
        job.stage(self.out,[dict(name="direct",path=str(self.source/"AUTH.JSON"))])
        self.assertFalse((self.out/"direct").exists())
        with self.assertRaises(cloud.Stop):
            job.stage(self.out,[dict(name="second",path=str(self.source))])

    def test_include(self):
        for name in ["a/BRIEF.md","b/other","c/BRIEF.md","x.patch","a/draft.patch"]:
            path = self.source/name
            path.parent.mkdir(exist_ok=True)
            path.touch()
        self.stage(include=["*/BRIEF.md","*.patch"],exclude=["c","draft*"])
        self.assertEqual(sorted(str(p.relative_to(self.out)) for p in self.out.rglob("*")),
                         ["data","data/a","data/a/BRIEF.md","data/x.patch"])

    def test_depth(self):
        deep = self.source/"one/two/three"
        deep.mkdir(parents=True)
        for folder in (self.source, self.source/"one", self.source/"one/two", deep):
            (folder/"NOTE.md").write_text("words")
        walked, real = [], job.os.fwalk
        def walk(*args, **kwargs):
            for step in real(*args, **kwargs):
                walked.append(step[0])
                yield step
        for depth, files, folders in ((1, 1, 1), (2, 2, 2), (9, 4, 4)):
            walked.clear()
            rows, out = [], self.root/f"depth{depth}"
            out.mkdir()
            with patch.object(job.os, "fwalk", walk):
                job.stage(out, [dict(name="data", path=str(self.source), depth=depth, include=["*NOTE.md"])], rows=rows)
            self.assertEqual((rows[0]["files"], len(walked)), (files, folders))
        for wrong in (0, -1, "2", True, 1.5):
            with self.subTest(wrong=wrong), self.assertRaises(cloud.Stop):
                self.stage(depth=wrong)

    def test_newest(self):
        import os
        for n in [1,2,3]:
            folder = self.source/f"{n}-daily"
            folder.mkdir()
            (folder/"item").write_text(str(n))
            os.utime(folder,(n,n))
        (self.source/"4-daily").symlink_to(self.root)
        mark = self.source/"result.json"
        mark.touch()
        os.utime(mark,(3,3))
        self.stage(newest="*-daily",after="result.json")
        self.assertEqual([p.read_text() for p in self.out.rglob("item")],["2"])
        os.utime(mark,(4,4))
        job.stage(self.out,[dict(name="next",path=str(self.source),newest="*-daily",after="result.json")])
        self.assertEqual([p.read_text() for p in (self.out/"next").rglob("item")],["3"])
        with self.assertRaises(cloud.Stop):
            job.stage(self.out,[dict(name="bad",path=str(self.source),newest="*",after="../outside")])

    def test_list(self):
        import contextlib
        import io
        (self.source/"test.key").write_text("day")
        other = self.root/"elsewhere"
        other.write_text("four")
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text(json.dumps(dict(sources=[dict(name="extra",path=str(other))])))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), patch.object(cloud,"request") as request, patch.object(job,"restic") as restic:
            self.assertEqual(job.main(["--list"]),0)
        self.assertEqual(json.loads(stdout.getvalue()),[dict(name="second",files=1,bytes=3,skipped=0),
                                                       dict(name="extra",files=1,bytes=4,skipped=0)])
        self.assertFalse(cloud.HOME.exists())
        self.assertEqual(list(job.DISK.iterdir()),[])
        request.assert_not_called()
        restic.assert_not_called()

    def test_change(self):
        from contextlib import contextmanager
        reader = job.second.reader
        attempts = []
        @contextmanager
        def changing(path):
            with reader(path) as stream:
                yield stream
            if path.name=="busy":
                attempts.append(path)
                if len(attempts)<=3:
                    path.write_bytes(b"x"*len(attempts))
        (self.source/"busy").write_text("first")
        with patch.object(job.second,"reader",changing), patch.object(job.time,"sleep"):
            self.assertEqual(self.stage(),3)
        self.assertEqual(len(attempts),4)
        self.assertEqual((self.out/"data/busy").read_text(),"xxx")

    def test_a_folder_that_vanishes_during_the_walk(self):
        # Workers in a busy project remove folders all the time: between listing and looking, and between looking and opening.
        import shutil
        for name in ("first", "second", "stays"):
            (self.source/name).mkdir()
            (self.source/name/"file").write_text(name)
        for call in ("stat", "open"):
            real, gone = getattr(os, call), self.source/("first" if call == "stat" else "second")
            def removing(path, *args, **kwargs):
                if path == gone.name and gone.exists():
                    shutil.rmtree(gone)
                return real(path, *args, **kwargs)
            out = self.root/("out-"+call)
            out.mkdir()
            rows = []
            with patch.object(job.os, call, removing):
                job.stage(out, [dict(name="data", path=str(self.source))], rows=rows)
            self.assertFalse(gone.exists())
            self.assertEqual((out/"data/stays/file").read_text(), "stays")
            self.assertEqual(rows[0]["skipped"], 0)

    def test_skipped(self):
        from contextlib import contextmanager
        reader = job.second.reader
        @contextmanager
        def changing(path):
            with reader(path) as stream:
                yield stream
            if path.name=="busy":
                path.write_bytes(path.read_bytes()+b"x")
        other = self.root/"extra"
        other.mkdir()
        busy = other/"busy"
        busy.write_text("x")
        config = dict(sources=[dict(name="extra",path=str(other))])
        for n in range(99):
            (self.source/str(n)).touch()
        with patch.object(job.second,"reader",changing), patch.object(job.time,"sleep"), \
                patch.object(job.time,"time",return_value=100) as clock:
            with job.staged(config) as out:
                self.assertFalse((out/"extra/busy").exists())
            state = cloud.status()
            self.assertEqual(state["skipped"],1)
            self.assertEqual(state["skipped_since"],100)
            clock.return_value = 200
            import contextlib
            import io
            from hub.__main__ import main
            output = io.StringIO()
            with patch.object(cloud, "ready", return_value=True), contextlib.redirect_stdout(output):
                main(["cloud"])
            self.assertEqual(json.loads(output.getvalue()),state)
            self.assertNotIn("busy",output.getvalue())
            (self.source/"0").unlink()
            with self.assertRaisesRegex(cloud.Stop,"source"),job.staged(config):
                self.fail()
            self.assertEqual(cloud.status()["skipped_since"],state["skipped_since"])
            (self.source/"busy").touch()
            with self.assertRaisesRegex(cloud.Stop,"source"),job.staged(config):
                self.fail()
            (self.source/"busy").unlink()
        with job.staged(config):
            self.assertEqual(cloud.status()["skipped_since"],0)
            self.assertEqual(cloud.status()["skipped"],0)

    def test_git(self):
        import subprocess
        from test_second_copy import Disk
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.git("worktree","add","-q","--detach",self.root/"tree")
        for name,path in [("repo",fixture.root),("tree",self.root/"tree")]:
            job.stage(self.out,[dict(name=name,path=str(path),git=True)])
            output = subprocess.check_output([*job.second.GIT,"bundle","list-heads",self.out/name])
            for ref in [b"refs/heads/master",b"refs/heads/other"]:
                self.assertIn(ref,output)
        with self.assertRaises(cloud.Stop):
            self.stage(git=True)

    def test_git_private_history(self):
        from test_second_copy import Disk
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        # A tag can point directly to a tree, even without a commit.
        import subprocess
        blob = subprocess.check_output([*job.second.GIT,"rev-parse","HEAD:data/uploads/file"],cwd=fixture.root)
        tree = subprocess.check_output([*job.second.GIT,"mktree"],cwd=fixture.root,
                                       input=b"100644 blob "+blob.strip()+b"\tAUTH.JSON\n")
        fixture.git("update-ref","refs/tags/private",tree.strip().decode())
        with self.assertRaisesRegex(cloud.Stop,"source"):
            job.stage(self.out,[dict(name="repo",path=str(fixture.root),git=True)])

    def test_skip_limits(self):
        for skipped, files in [(20,1980),(1,99)]:
            job.check_skips([dict(skipped=skipped,files=files)])
        for skipped, files in [(21,4000),(1,98)]:
            with self.assertRaisesRegex(cloud.Stop,"source"):
                job.check_skips([dict(skipped=skipped,files=files)])

    def test_marker_include(self):
        folder = self.source/"1-daily"
        folder.mkdir()
        (folder/"notes").touch()
        (folder/"draft").touch()
        self.stage(newest="*-daily",include=["*-daily/notes"])
        self.assertTrue((self.out/"data/1-daily/notes").exists())
        self.assertFalse((self.out/"data/1-daily/draft").exists())

    def test_list_verified_day(self):
        import contextlib
        import io
        import subprocess
        from test_second_copy import Disk
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        from ops import second_copy
        (self.root/"config").mkdir()
        (self.root/"config/cloud.json").write_text('{"sources":[]}')
        # Restore the real disk readers for the dry run.
        for name, fn in self.original_day.items():
            self.enterContext(patch.object(second_copy,name,fn))
        fixture.run_day()
        self.enterContext(patch.object(job, "utc", return_value=datetime.fromisoformat(str(fixture.today))))
        stdout = io.StringIO()
        with patch.object(job,"DISK",fixture.disk), contextlib.redirect_stdout(stdout), patch.object(
                subprocess,"run",wraps=subprocess.run) as run:
            self.assertEqual(job.main(["--list"]),0)
        self.assertEqual(json.loads(stdout.getvalue())[0]["name"],"second")
        git = [c for c in run.call_args_list if c.args[0][0]=="git"]
        self.assertGreaterEqual(len(git),2)
        for call in git:
            self.assertIn("core.hooksPath=/dev/null",call.args[0])
            self.assertEqual(call.kwargs["env"]["GIT_CONFIG_GLOBAL"],"/dev/null")

    def test_staging_of_a_killed_run_is_removed_and_that_of_a_live_one_stays(self):
        disk = self.root/"staging"
        disk.mkdir()
        (disk/".cloud-dead/data").mkdir(parents=True)
        (disk/".cloud-dead/data/file").write_text("half a copy")
        (disk/"2026-01-01").mkdir()
        (disk/".cloud-link").symlink_to(self.source)
        with patch.object(job, "DISK", disk):
            with job.staging() as first:
                (first/"file").write_text("still at work")
                with job.staging() as second:
                    self.assertTrue((first/"file").is_file())
                    self.assertNotEqual(first, second)
                self.assertFalse((disk/".cloud-dead").exists())
        self.assertEqual(sorted(p.name for p in disk.iterdir()), [".cloud-link", "2026-01-01"])
        self.assertTrue(self.source.is_dir())

    def test_busy_database(self):
        path = self.source/"db"
        path.touch()
        with patch.object(job,"copy_once",side_effect=job.Changed) as copy, patch.object(job.time,"sleep"):
            with self.assertRaisesRegex(cloud.Stop,"source"):
                job.stage(self.out,[dict(name="db",path=str(path),sqlite=True)])
            self.assertEqual(copy.call_count,4)

    def test_skipped_page(self):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("needs node")
        page = (Path(__file__).resolve().parents[1]/"hub/static/cloud.js").read_text()
        script = """
const tr=String.raw, age=String, bytes=String, esc=String, when=n=>"time"+n;
const code={}, panel={dataset:{},querySelector:()=>code,replaceChildren(){code.textContent=""}};
const box={isConnected:true,open:true,querySelector:name=>name==="div"?panel:{}};
globalThis.document={documentElement:{dataset:{cloud:"1"}},createElement:()=>box,
  getElementById:()=>({addEventListener(){}})};
const states=[{connected:true,error:"large_history",skipped:37,skipped_since:123},{key:"sample"}];
globalThis.fetch=async()=>{
  if(!states.length)throw Error();
  return {ok:true,json:()=>states.shift()};
};
""" + page[page.index("const errors="):].replace("export ","") + """
backupPart();
await new Promise(setImmediate);
const facts=panel.innerHTML;
const click=cloudAction=>panel.onclick({target:{dataset:{cloudAction}}});
await click("show");
await new Promise(setImmediate);
const shown=code.textContent;
await click("status");
console.log(JSON.stringify([facts,shown,code.textContent]));
"""
        result = subprocess.check_output(["node", "--input-type=module"], input=script, text=True)
        facts, shown, hidden = json.loads(result)
        self.assertIn("Old and new files exceed 25 GB. Backup incomplete. Review retained copies with the host controller.", facts)
        self.assertIn("37", facts)
        self.assertIn("time123", facts)
        self.assertEqual(shown, "sample")
        self.assertFalse(hidden)

    def test_changed_after_disk_check(self):
        from test_second_copy import Disk
        fixture = Disk("test_day")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for name, fn in self.original_day.items():
            self.enterContext(patch.object(job.second, name, fn))
        self.enterContext(patch("os.fsync"))
        self.enterContext(patch("time.sleep"))
        day = fixture.run_day()
        self.enterContext(patch.object(job, "utc", return_value=datetime.fromisoformat(day.name)))
        stage = job.stage
        def changed(*args, **kwargs):
            (day/"data/uploads/file").write_text("wrong")
            return stage(*args, **kwargs)
        with patch.object(job, "DISK", fixture.disk), patch.object(job, "stage", changed):
            with self.assertRaises(job.second.Stop), job.staged({"sources":[]}):
                pass

    def test_exclude_by_path(self):
        for name in ("a", "b"):
            (self.source/name).mkdir()
            (self.source/name/"file").touch()
        self.stage(exclude=["a/file"])
        self.assertFalse((self.out/"data/a/file").exists())
        self.assertTrue((self.out/"data/b/file").is_file())

    def test_other_sources_share_the_daily_copy_size_limit(self):
        (self.source/"note").write_bytes(b"123")
        extra = self.root/"file"
        extra.write_bytes(b"456")
        config = {"sources":[dict(name="extra", path=str(extra))]}
        with patch.object(job, "MAX", 5), self.assertRaisesRegex(cloud.Stop, "large"), job.staged(config):
            pass

    def test_second_copy_can_start_while_restic_reads(self):
        import fcntl
        (self.source/"note").write_text("saved")
        with job.staged({"sources":[]}) as out, job.second.directory_lock(job.DISK) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual((out/"second/note").read_text(), "saved")

    def test_clock_rollback_uses_today_over_a_future_copy(self):
        future = self.root/"future"
        future.mkdir()
        (future/"note").write_text("old")
        (self.source/"note").write_text("current")
        job.second.days.return_value = {date(2026,1,2):future, date(2026,1,1):self.source}
        with patch.object(job, "utc", return_value=datetime(2026,1,1)), job.staged({"sources":[]}) as out:
            self.assertEqual((out/"second/note").read_text(), "current")

    def test_stalled_disk_job(self):
        job.second.days.return_value = {date(2026,1,1):self.source}
        with patch.object(job, "utc", return_value=datetime(2026,1,5)), self.assertRaisesRegex(cloud.Stop, "source"):
            with job.staged({"sources":[]}):
                pass

    def test_mounted_before_staging(self):
        job.second.mounted.return_value = False
        with self.assertRaisesRegex(cloud.Stop, "disk"), job.staged({"sources":[]}):
            pass

    def test_excluded_newest(self):
        for name in ("1", "2"):
            (self.source/name).mkdir()
        self.assertEqual(job.newest(self.source, "*", None, ["2"]), self.source/"1")

    def test_missing_direct_file(self):
        with patch.object(job.time, "sleep"), self.assertRaisesRegex(cloud.Stop, "source"):
            job.stage(self.out, [dict(name="file", path=str(self.source/"gone"))], rows=[])

    def test_exclusions_cannot_be_ignored_on_whole_sources(self):
        path = self.source/"notes"
        path.write_text("omit")
        for name, src, options in (("file", path, {}), ("db", path, {"sqlite": True}),
                                   ("bundle", self.source, {"git": True})):
            with self.subTest(name=name), patch.object(job, "database", return_value=1), \
                    patch.object(job, "bundle", return_value=1), self.assertRaisesRegex(cloud.Stop, "source"):
                job.stage(self.out, [dict(name=name, path=str(src), exclude=["notes"], **options)])
        self.assertFalse(list(self.out.iterdir()))

    def test_file_filter_on_direct_file(self):
        path = self.source/"item"
        path.touch()
        with self.assertRaisesRegex(cloud.Stop, "source"):
            job.stage(self.out, [dict(name="file", path=str(path), include=["*.md"])])
