"""Storage from synthetic samples only."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

import ground

from hub import dashboard, morning, storage, system
from hub.__main__ import main
from hub.dashboard import Sampler
from empty_db import fresh_store
from hub.store import Store

DAY = 86400
NOW = 1800000000


class ForecastTests(unittest.TestCase):
    def test_old_growth_cannot_predict_today(self):
        rows = [dict(at=NOW+i*DAY, bytes=i*10) for i in range(4)]
        self.assertEqual(storage.rate(rows, NOW+4.5*DAY), 10)
        self.assertIsNone(storage.rate(rows, NOW+4.5*DAY+1))

    def test_one_reading_after_a_gap_cannot_refresh_old_growth(self):
        rows = [dict(at=NOW+i*DAY, bytes=i*10) for i in (1, 2, 3, 4, 7)]
        self.assertIsNone(storage.rate(rows, NOW+7*DAY))

    def test_three_short_intervals_are_not_three_days(self):
        rows = [dict(at=NOW+i*DAY/2, bytes=i*10) for i in range(4)]
        self.assertIsNone(storage.rate(rows, NOW+2*DAY))

    def test_disk_warning_shows_free_percentage(self):
        disk = dict(path="/srv", free=9, total=100, days=8, leader="lab")
        self.assertIn(" 9.0%", storage.warning(disk))
        self.assertIn("8.0", storage.warning(disk))
        for free, label in [(0, "0.0%"), (1, "<0.1%"), (9999, ">99.9%"), (10000, "100.0%")]:
            self.assertIn(" "+label, storage.warning(dict(disk, free=free, total=10000)))
            line = f"**Storage**\n- /srv has {label} free · Days left 8.0 · Fastest growth lab"
            self.assertEqual(morning.rows(line)[-1]["free"], label)


class Storage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = fresh_store(self.root/"data/hub.sqlite3")
        (self.root/"config").mkdir()
        (self.root/"config/hub.json").write_text('{"owners":["a@example.com"],"sign_in":"device","project_root":"/srv/home"}')
        self.home, self.extra = self.root/"home", self.root/"ssd"
        for base in self.home, self.extra:
            (base/"lab").mkdir(parents=True)
        (self.home/"other").mkdir()
        self.cfg = dict(project_root=str(self.home), projects={}, exclude=[], disks=["/", str(self.extra)])

    def test_cli_does_not_turn_an_unreliable_estimate_into_a_deadline(self):
        window=dict(span=4*DAY,at=NOW-100,daily=90,spread=10)
        disk=dict(at=NOW,days=66600,disk_window=window)
        self.assertNotIn("66600",storage.forecast(disk,NOW))
        disk["days"]=9.2
        self.assertEqual(storage.forecast(disk,NOW),"about 9 days at this rate")
        for change in ({"span":2*DAY},{"at":NOW-2*DAY},{"daily":-1},{"spread":100}):
            self.assertNotIn("at this rate",storage.forecast(dict(disk,disk_window=window|change),NOW))
        self.assertNotIn("at this rate",storage.forecast(disk,NOW+180))

    def test_size_attempts_skip_unrelated_history(self):
        self.store.cache_put("du/lab", NOW, "done")
        with self.store.db(True) as db:
            db.executemany("INSERT INTO cache VALUES(?,1,'1')", [(f"ask-after/{i}",) for i in range(3000)])
            db.set_progress_handler(lambda: 1, 3000)
            self.assertEqual(self.store.size_attempts(), {"lab": {"attempt_at": NOW, "state": "done"}})

    def sample(self, day, used):
        now = NOW+day*DAY
        disk = dict(path="/", mount="/", at=now, total=1000, used=used, free=1000-used, pct=used/10)
        data = dict(projects=[dict(name="lab"), dict(name="other")], storage=dict(disks=[disk]))
        with patch("hub.dashboard.time.time", return_value=now):
            Sampler(self.store, self.cfg, lambda *_: data).sample()
        return self.store.cache("overview")[1]["storage"]["disks"][0]

    def test_project_card_rechecks_saved_folders_after_restart(self):
        folders = [dict(name="code", bytes=8), dict(name="old", bytes=4)]
        for i in (0, 7):
            with patch("hub.dashboard.time.time", return_value=NOW+i*DAY):
                Sampler(self.store, self.cfg, size_fn=lambda path: (12+i, folders)).size_pass()
        now = NOW+7*DAY
        project = dict(name="lab", at=now, units=[], panes=[], processes=[], proc_ok=False)
        data = dict(projects=[project], services=[], hardware=dict(monitor=dict(latest=None, set=False), boots=[]),
                    storage=dict(disks=[dict(path="/", at=now, parts=[dict(name="lab", at=now, bytes=19, daily=None, folders=folders)])]),
                    spool=dict(failed=0))
        self.store.cache_put("overview", now, data)
        with patch.object(system, "sensitive", side_effect=lambda name: name == "old"):
            page = dashboard.dashboard(Store(self.store.path), dict(thresholds=dict(activity_seconds=600, disk_warn=85)), now)
            self.assertNotIn("old", storage.report(self.store, now, True))
        self.assertEqual(page["storage"]["disks"][0]["parts"][0]["folders"], folders[:1])
        card, = page["projects"]
        self.assertEqual(card["size_attempt"], dict(attempt_at=now, state="Collected"))
        self.assertEqual(card["size"], dict(at=now, bytes=19, growth=7, base_at=NOW, folders=folders[:1]))

    def test_move_during_size(self):
        folder = self.home/"lab"
        self.store.size_put("lab", "2020-01-01", 1577836800, 12, [])

        def measure(path):
            if Path(path) == folder:
                folder.rename(self.home/"moved")
                ground.link(folder, self.home/"moved")
            return 28, []

        Sampler(self.store, self.cfg, size_fn=measure).size_pass()
        self.assertEqual(self.store.sizes()["lab"]["bytes"], 12)

    @unittest.skipIf(ground.machine.WINDOWS, "Uses Linux du and directory change times")
    def test_move_part_during_size(self):
        part = self.home/"lab/big"
        part.mkdir()
        (part/"sample").write_bytes(b"x"*65536)
        moved = self.extra/"lab/big"

        def measure(path):
            reading = system.size_project(path)
            if Path(path) == part.parent:
                part.rename(moved)
                ground.link(part, moved)
            return reading

        with patch("os.path.ismount", return_value=True):
            Sampler(self.store, self.cfg, size_fn=measure).size_pass()
        self.assertNotIn("lab", self.store.sizes())
        with self.store.db() as db:
            self.assertGreaterEqual(storage.history(db, str(moved.parent))[-1]["bytes"], 65536)

    def test_size_after_clock_moves_back_a_day(self):
        for at, size in [(NOW+DAY, 19), (NOW, 12)]:
            with patch("time.time", return_value=at):
                Sampler(self.store, self.cfg, size_fn=lambda path: (size, [])).size_pass()
        disk = self.sample(0, 100)
        self.assertEqual(self.store.size_attempts()["lab"]["attempt_at"], NOW)
        self.assertEqual(self.store.sizes(NOW)["lab"]["bytes"], 12)
        self.assertEqual(next(p["bytes"] for p in disk["parts"] if p["name"] == "lab"), 12)

    def test_drive_letter_copy_stays_on_its_disk(self):
        self.store.size_put("C:/srv/ssd/lab", "2027-01-15", NOW, 12, [])
        data = dict(projects=[dict(name="lab")], storage=dict(disks=[
            dict(path=r"C:\srv\ssd", total=100, used=60, free=40)]))
        with self.store.db(True) as db, patch.object(storage, "Path", PureWindowsPath):
            storage.measure(db, data, NOW)
        self.assertEqual(data["storage"]["disks"][0]["parts"][0]["bytes"], 12)
        self.assertEqual(self.store.sizes(), {})

    def test_mounts(self):
        ground.link(self.extra/"other", self.home/"other")
        calls = []
        def measure(path):
            calls.append(path)
            return 12, [dict(name=name, bytes=1) for name in (".env", "a", "b", "c", "d")]
        with patch("os.path.ismount", return_value=True):
            for _ in range(2):
                Sampler(self.store, self.cfg, size_fn=measure).size_pass()
        self.assertCountEqual(calls, [str(self.home/"lab"), str(self.home/"other"), str(self.extra/"lab")])

        data = dict(projects=[dict(name="lab")], storage=dict(disks=[
            dict(path=path, total=100, used=60, free=40) for path in self.cfg["disks"]]))
        with self.store.db(True) as db:
            storage.measure(db, data, NOW)
        for d in data["storage"]["disks"]:
            self.assertEqual([f["name"] for f in d["parts"][0]["folders"]], ["a", "b", "c"])
        self.assertEqual(set(self.store.sizes()), {"lab", "other"})

    def test_health_dates_copies_on_other_disks(self):
        with patch("os.path.ismount", return_value=True):
            Sampler(self.store, self.cfg, size_fn=lambda path: (12, [])).size_pass()
        with self.store.db(True) as db:
            storage.measure(db, {"storage": {"disks": [dict(path="/", total=100, used=60, free=40)]}}, NOW)
        sizes = dashboard.health(self.store)["sizes"]
        self.assertNotIn("/", sizes)
        self.assertTrue(sizes[(self.extra/"lab").as_posix()]["fresh"])

    def test_offline_disk(self):
        data = system.disks({"disks": ["/srv/archive"]}, NOW,
                            lambda args: "header\n100 90 10 90% /\n" if args[0] == "df" else "{}")
        self.assertNotIn("used", data["disks"][0])

    def test_only_a_near_date_warns(self):
        disk = self.sample(0, 950)
        self.assertFalse(disk["warning"])
        for i in range(1, 4):
            disk = self.sample(i, 950+i)
        self.assertFalse(disk["warning"])  # 47 days, despite less than 5% free.
        self.assertEqual(disk["full_at"], NOW+50*DAY)

    def test_week_uses_net_disk_growth_and_current_free_space(self):
        for i, used in enumerate((100, 140, 180, 220, 260, 320, 380, 450)):
            self.sample(i, used)
        disk = self.sample(7.25, 500)
        self.assertEqual(disk["daily"], 50)
        self.assertEqual(disk["full_at"], NOW+17.25*DAY)
        self.assertEqual(disk["disk_window"]["at"], NOW+7*DAY)
        self.assertTrue(disk["warning"])
        self.assertIn("2027-02-01", storage.report(self.store, NOW+7.25*DAY, True))

    def test_endpoints_can_measure_a_week_but_cannot_forecast(self):
        self.sample(0, 100)
        disk = self.sample(7, 800)
        self.assertEqual(disk["daily"], 100)
        self.assertTrue(disk["disk_window"]["week"])
        self.assertIsNone(disk["full_at"])
        self.assertFalse(disk["warning"])

    def test_short_history_skipping_a_utc_day_cannot_forecast(self):
        # The first 30 hours cross two UTC midnights.
        for day, used in ((0.5, 320), (1.75, 420), (2.75, 500), (3.75, 580)):
            disk = self.sample(day, used)
        self.assertEqual(disk["daily"], 80)
        self.assertIsNone(disk["full_at"])
        self.assertFalse(disk["warning"])

    def test_a_gap_never_adds_an_eighth_day_to_the_average(self):
        for i in (0, 1, 2, 3, 5, 6, 7, 8):
            disk = self.sample(i, 10 if i == 0 else 100+50*i)
        self.assertEqual(disk["disk_window"]["span"], 7*DAY)
        self.assertEqual(disk["daily"], 50)
        self.assertFalse(disk["warning"])

    def test_controller_only_gets_one_warning_per_episode(self):
        def notice(i):
            issue = dict(key="disk//", level="warning", storage=True, title=f"Disk full in {i} days",
                         impact="", action="", actor="", evidence="", at=NOW)
            page = dict(at=NOW, issues=[issue] if i else [], projects=[], plans=[], requests=[])
            with patch.object(dashboard, "dashboard", return_value=page):
                return dashboard.brief(self.store, {}, "reader")

        self.assertIn("Disk full", notice(10))
        self.assertNotIn("Disk full", notice(9))
        notice(None)
        self.assertIn("Disk full", notice(8))

    def test_only_a_fresh_forecast_reaches_the_dashboard(self):
        for i in range(4):
            disk = self.sample(i-3, 700+i*50)
        data = dict(at=NOW, storage=dict(disks=[disk]), projects=[], plans=[], services=[],
                    hardware=dict(monitor=dict(latest=None, set=False), boots=[]), spool=dict(failed=0))
        old = dict(disk, days=None, full_at=None, warning=True)
        data["storage"]["disks"] = [old]
        self.assertFalse(dashboard.blockers(data, dict(thresholds=dict(disk_warn=85)), NOW))
        data["storage"]["disks"] = [disk]
        for offset, expected in ((119, 1), (120, 0), (-31, 0)):
            issues = dashboard.blockers(data, dict(thresholds=dict(disk_warn=85)), NOW+offset)
            self.assertEqual(sum(i["key"] == "disk//" for i in issues), expected)

    def test_future_days_do_not_crowd_out_disk_history(self):
        self.sample(-0.75, 100)
        self.assertEqual(self.sample(-1, 100)["rate_at"], NOW-DAY)
        for day in range(12):
            self.sample(day, 100+day*50)
        disk = self.sample(3, 250)
        self.assertEqual((disk["daily"], disk["rate_at"]), (50, NOW+3*DAY))

    def test_clock_rollback_dates_growth_by_the_last_pair(self):
        for day in (0, 1, 2, 4):
            self.sample(day, 100+day*50)
        disk = self.sample(3, 250)
        self.assertEqual((disk["daily"], disk["rate_at"]), (50, NOW+3*DAY))

    def test_disk_window_dates_only_the_saved_readings(self):
        for day, used in enumerate((200, 250, 310, 350)):
            self.sample(day, used)
        disk = self.sample(3.25, 400)
        self.assertEqual(disk["disk_window"], dict(at=NOW+3*DAY, span=3*DAY, daily=50, spread=20))
        self.assertEqual((disk["days"], disk["warning"]), (12, True))
        # A gap still permits a median, but no date or warning.
        self.sample(5, 450)
        disk = self.sample(6, 500)
        self.assertNotIn("spread", disk["disk_window"])
        self.assertIsNone(disk["full_at"])
        self.assertFalse(disk["warning"])

    def test_project_forecast_keeps_the_age_of_its_input(self):
        for day in range(4):
            self.store.size_put("lab", f"2027-01-0{day+1}", NOW+day*DAY, day*40, [])
        disk = self.sample(4, 500)
        self.assertEqual((disk["daily"], disk["rate_at"]), (40, NOW+3*DAY))
        self.assertEqual(disk["disk_window"], dict(at=NOW+4*DAY, span=0))

    def test_median(self):
        for i, used in enumerate([200, 250, 600, 650, 500, 550]):
            disk = self.sample(i, used)
            if i < 3:
                self.assertIsNone(disk.get("days"))
        self.assertEqual(disk.get("daily"), 50)
        self.assertEqual(disk["days"], 9)
        self.assertFalse(disk["warning"])  # Too variable for a date.

    def test_strict_threshold_and_one_notice_until_a_real_recovery(self):
        for i in range(4):
            disk = self.sample(i, 150+50*i)
        self.assertFalse(disk["warning"])  # Exactly 14 days.
        self.assertTrue(self.sample(3.1, 301)["warning"])
        def publish(i):
            with self.store.db(True):
                return storage.warnings(self.store, NOW+i*DAY, day=str(i))
        self.assertTrue(publish(3.1))
        self.assertFalse(self.sample(6, 450)["warning"])  # A gap, not a recovery.
        for i in range(7, 14):
            self.sample(i, 150+50*i)
        self.assertEqual(publish(13), [])
        self.assertFalse(self.sample(13.1, 300)["warning"])
        self.assertTrue(self.sample(13.2, 301)["warning"])
        self.assertTrue(publish(13.2))

    def test_project_totals_alone_cannot_warn(self):
        for i in range(4):
            for name, step in (("lab", 40), ("other", 10)):
                self.store.size_put(name, f"2027-01-0{i+1}", NOW+i*DAY, 100+step*i, [])
        disk = self.sample(3, 500)  # The first reading of the disk itself.
        self.assertEqual((disk["daily"], disk["days"], disk["leader"], disk["warning"]), (50, None, "lab", False))

    def test_warning(self):
        for i in range(4):
            self.store.size_put("lab", f"2027-01-0{i+1}", NOW+i*DAY, 30*i, [])
            disk = self.sample(i, 400+50*i)
        self.assertEqual(disk.get("leader"), "lab")
        self.assertTrue(disk["warning"])
        now = NOW+3*DAY
        with patch("hub.targets.folders", return_value={"lab": ("team", "Team")}):
            self.assertEqual(storage.warnings(self.store, now, "other"), [])
            self.assertEqual(storage.warnings(self.store, now, "team"), storage.warnings(self.store, now))
            self.assertEqual(storage.warnings(self.store, now+121), [])
        with patch.dict(morning.SETTINGS, morning={"at": "08:00", "zone": "UTC"}), patch.object(morning, "facts", return_value=([], [])):
            due, day = morning.hour(now)
            for _ in range(2):
                morning.step(self.store, self.cfg, due)
            with self.store.db() as db:
                reports = db.execute("SELECT summary FROM reports").fetchall()
            self.assertEqual(len(reports), 1)
            warnings = [r for r in morning.rows(reports[0][0]) if r["kind"] == "disk"]
            self.assertEqual([r["leader"] for r in warnings], ["lab"])
        self.assertFalse(self.sample(4, 200)["warning"])
        self.assertFalse(self.sample(14, 900)["warning"])
        self.assertFalse(self.sample(15, 901)["warning"])

    def test_cli(self):
        self.enterContext(patch("time.time", return_value=NOW))
        self.sample(0, 600)
        at, snap = self.store.cache("overview")
        snap["storage"]["disks"][0]["parts"] = [dict(name=f"project-{n}", bytes=n, at=at, daily=n, folders=[]) for n in range(80)]
        snap["storage"]["disks"][0]["parts"][-1]["name"] += "\nextra"
        self.store.cache_put("overview", at, snap)
        for options in ([], ["--all"]):
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["storage", *options], self.root), 0)
            self.assertIn("400 B", out.getvalue())
            self.assertIn("project-79 extra", out.getvalue())
            if options:
                self.assertEqual(out.getvalue().count("project-"), 80)
            else:
                self.assertIn("--all", out.getvalue())
                self.assertLessEqual(len(out.getvalue()), 1500)

    def test_deep_sizes(self):
        def read(main):
            rows = [(49, "out/run/images"), (50, "out/run"), (main, "out"),
                    (12, "tmp/a/b"), (12, "tmp/a"), (12, "tmp"), (15, ".codex"),
                    (8, "out/.ssh"), (6, "out/private/key"), (100, "")]
            return system.size_project("/srv/lab", lambda *a, **kw: "".join(
                f"{size}\t/srv/lab{'/'+name if name else ''}\0" for size, name in rows))[1]
        self.assertCountEqual([f["name"] for f in read(60)], ["out", "tmp", "out/run", "tmp/a", "out/run/images"])
        self.assertNotIn("out/run/images", [f["name"] for f in read(50)])
        self.assertEqual(storage.visible([dict(name=n) for n in ("out/.ssh", "out/.env.x", "private/a", "a/.codex/b")]), [])

    def test_folder_budget(self):
        import json
        rows = "".join(f"{i}\t/srv/lab/{i}/{'x'*200}\0{i}\t/srv/lab/{i}\0" for i in range(100))
        total, folders = system.size_project("/srv/lab", lambda *a, **kw: rows+"5000\t/srv/lab\0")
        self.assertLessEqual(len(folders), 30)
        self.assertLessEqual(len(json.dumps(folders, ensure_ascii=False).encode()), 16384)
        self.assertIn("99/"+"x"*200, [f["name"] for f in folders])
        # The escaped JSON can be much larger than a valid file name.
        long = "run"+"\x01"*240
        rows = "".join(f"{i}\t/srv/lab/out/{long}{i}/{long}\0{i}\t/srv/lab/out/{long}{i}\0" for i in range(12))
        _, folders = system.size_project("/srv/lab", lambda *a, **kw: rows+"90\t/srv/lab/out\0" "100\t/srv/lab\0")
        self.assertLessEqual(len(json.dumps(folders, ensure_ascii=False).encode()), 16384)
        self.assertNotIn(2, folders[0]["complete"])

    def test_changes_by_disk_and_day(self):
        gb = 10**9
        for key, sizes in [("lab", (10, 70, 0)), ("/srv/lab", (0, 0, 70))]:
            for day, size in zip((0, 6, 7), sizes):
                self.store.size_put(key, f"2027-01-0{day+1}", NOW+day*DAY, size*gb,
                                    [dict(name="out", bytes=size*gb)] if size else [])
        now = NOW+7*DAY
        disks = [dict(path=p, at=now, used=100, total=200, free=100) for p in ("/", "/srv")]
        data = dict(projects=[dict(name="lab")], storage=dict(disks=disks))
        with self.store.db(True) as db:
            storage.measure(db, data, now)
        self.store.cache_put("overview", now, data)
        for disk, sign, week in zip(disks, (-1, 1), (-10, 70)):
            part, = disk["parts"]
            self.assertEqual(part["day"], sign*70*gb)
            self.assertEqual(part["week"], week*gb)
            folder, = part["changes"]
            self.assertEqual((folder["day"], folder["week"]), (part["day"], part["week"]))
        report = storage.report(self.store, now, False)
        for words in ("since yesterday", "in seven days", "-65.19 GiB", "+65.19 GiB"):
            self.assertIn(words, report)
        self.assertNotIn("lab/out", report)
        self.assertIn("hub storage --all", report)
        self.assertIn("lab/out", storage.report(self.store, now, True))
        self.assertEqual(storage.warnings(self.store, now), [])
        # Old growth lines still open in saved reports.
        warning = "lab since yesterday / in seven days · / +65.19 GiB / missing day"
        self.assertEqual(morning.rows("**Storage**\n- "+warning)[-1]["kind"], "growth")
        self.assertIn("missing", storage.report(self.store, now+DAY, True))

    def test_missing_day_and_threshold(self):
        for day, size in ((0, 1), (5, 5), (7, 45)):
            self.store.size_put("lab", str(day), NOW+day*DAY, size*10**9, [])
        part, = self.sample(7, 100)["parts"]
        self.assertIsNone(part["day"])
        self.assertEqual(part["week"], 44*10**9)
        now = NOW+7*DAY
        for size in (15, 14):
            self.store.size_put("lab", "6", now-DAY, size*10**9, [])
            self.sample(7, 100)
            self.assertEqual(storage.warnings(self.store, now), [])

    def test_read_rules_once_per_part(self):
        part = dict(name="lab", at=NOW, folders=[dict(name="out", bytes=1)],
                    changes=[dict(name="out/run", bytes=1)])
        with patch.object(storage, "shut", wraps=storage.shut) as rules:
            storage.refresh(part, NOW)
            self.assertEqual(rules.call_count, 1)

    def test_last_child_removed(self):
        for day, children in enumerate(("8\t/srv/lab/out/run\0", "")):
            rows = children+f"{10-8*day}\t/srv/lab/out\0" "20\t/srv/lab\0"
            result = system.size_project("/srv/lab", lambda *a, **kw: rows)
            self.store.size_put("lab", str(day), NOW+day*DAY, *result)
        part, = self.sample(1, 100)["parts"]
        lost, = [f for f in part["changes"] if f["name"] == "out/run"]
        self.assertEqual((lost["bytes"], lost["day"]), (0, -8))

    def test_dropped_rank_is_not_a_deletion(self):
        for day in range(2):
            rows = "".join(f"{i}\t/srv/lab/{i}\0" for i in range(1+day, 12+day))
            result = system.size_project("/srv/lab", lambda *a, **kw: rows+"100\t/srv/lab\0")
            self.store.size_put("lab", str(day), NOW+day*DAY, *result)
        part, = self.sample(1, 100)["parts"]
        for name in ("2", "12"):
            item, = [f for f in part["changes"] if f["name"] == name]
            self.assertIsNone(item["day"])

    def test_private_parent_after_restart(self):
        from hub import closed
        rules = self.root/"rules.json"
        rules.write_text('{"lab":{"full": {}, "sealed": ["out/local"], "hidden": ["blocked"]}}')
        with patch.object(closed, "LISTS", rules):
            folders = [dict(name=f"out/{n}/a", bytes=1) for n in ("local", "blocked", ".npmrc")]
            self.assertEqual(storage.visible(folders, "lab"), [])
            disk = dict(leader="lab", growth_folder="out/local/a", path="/", free=1, total=20, days=1)
            self.assertNotIn("out/local", storage.warning(disk))
            storage.parts(disk, 0)
            self.assertNotIn("growth_folder", disk)

    def test_private_root_and_unreadable_rules(self):
        from hub import closed
        (self.home/"private").mkdir()
        self.assertNotIn("private", dict(storage.locations(self.cfg)))
        rules = self.root/"lists.json"
        rules.write_text("{")
        with patch.object(closed, "LISTS", rules):
            self.assertIsNone(system.size_project("/srv/lab", lambda *a, **kw: "12\t/srv/lab\0"))
