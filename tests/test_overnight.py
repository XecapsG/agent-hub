"""Offline nights. PYTHONPATH=tests:. python3 -B tests/test_overnight.py 400"""
from collections import Counter
from copy import copy
from datetime import date, datetime, timezone
import json
import shutil
import os
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from controller import bridge, desk, hook, seat
from hub import asks, cloud, helpers, morning, reports, shifts, targets, usage, versions
from hub.server import Handler
from hub.store import Problem, Store
from hub import machine

if machine.WINDOWS:
    raise unittest.SkipTest("The overnight run needs Linux backup jobs and file locks")

from ops import cloud_copy as job, second_copy as second
from test_cloud import FakeDrive
from test_shifts import MemorySocket
from test_week import Memory, page as make_page

DUE = 1800000000  # 08:00 UTC
SPACES = ("host", "alpha", "beta")


class World(shifts.Seated, Memory):
    def for_seat(self, name):
        worker = copy(self)
        worker.seat = name
        worker.take()
        return worker


def copies(store, root, wait):
    disk, repo = root/"disk", root/"repo"
    disk.mkdir(mode=0o700)
    (root/"hub/config").mkdir()
    day = datetime.fromtimestamp(time.time(), timezone.utc).date()
    remote = FakeDrive()

    def bundle(source, dest):
        dest.write_bytes(b"bundle")
        return second.measure(dest)

    def restic(command, *args, cwd=None):
        if command == "backup":
            wait()
            # The timer fires again while the cloud job reads its own files.
            second.backup(root/"hub", disk, root/"units", day, second.mounted)
            assert len(second.days(disk)) == 1
            snapshot, = (cwd/"second/data/backups").glob("*.sqlite3")
            assert snapshot.read_bytes() == (store.path.parent/"backups"/snapshot.name).read_bytes()
            for name in ("config", "keys", "snapshots", "index", "data/ab"):
                path = repo/name
                if name != "config":
                    path.mkdir(parents=True)
                    path /= "a"*64
                path.write_bytes(snapshot.read_bytes() if name == "data/ab" else b"ok")

    with (patch("hub.store.date", wraps=date) as local, patch.object(second, "date", local),
          patch.object(second, "room", lambda *a: None), patch.object(second, "bundle", bundle),
          patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)),
          patch.object(job, "DISK", disk), patch.object(job, "REPO", repo),
          patch.object(second, "mounted", lambda *a: True), patch.object(job, "restic", restic),
          patch.object(job, "utc", lambda: datetime.fromtimestamp(time.time(), timezone.utc)),
          patch.object(cloud, "HOME", root/"cloud"), patch.object(cloud, "request", remote),
          patch.object(cloud, "refresh", lambda epoch: "fixture"), patch.object(os, "fsync", lambda fd: None)):
        local.today.return_value = day
        store.backup()
        second.backup(root/"hub", disk, root/"units", day, second.mounted)
        cloud.update(epoch=1, connected=True, confirmed=True)
        files = job.backup({"sources":[]})
        drive = job.Drive(1, 5)
        drive.sync(files)
        drive.sync(files)
        assert len(remote.uploads) == len(files) == remote.downloads
        assert cloud.read("status")["good"] == time.time()


def night(seed, store, root, counts, phone):
    rng = Random(seed)
    now = DUE-14*3600
    boot = now-86400
    cfg = {"project_root": str(root), "owners":["owner"]}
    chats = {s: targets.Target(s, "controller", s, s, root/s) for s in (*SPACES, "quiet")}
    expected, sent = [], []
    starts = Counter()

    def wait(*args):
        assert not store.conn.in_transaction
        counts["wait"] += 1
        return True

    def get(path):
        sock = MemorySocket(f"GET /api/{path} HTTP/1.1\r\nHost: localhost\r\nTailscale-User-Login: owner\r\n\r\n".encode())
        Handler(sock, ("local", 0), SimpleNamespace(store=store, cfg=cfg))
        head, body = bytes(sock.response).split(b"\r\n\r\n", 1)
        assert head.split()[1] == b"200", head
        return json.loads(body)

    def boards(*args, **kwargs):
        wait()
        return {"spaces":[dict(space=s, questions=1, today=1) for s in SPACES]}

    class Worker(desk.Desk):
        def run(self):
            starts[self.target, boot] += 1
            with self_test.assertRaises(BlockingIOError), seat.exclusive(self.target, patience=0):
                pass
            deliver(self.log)

    def deliver(log):
        while item := log.claim(check_stop=True):
            wait()
            sent.append(item["id"])
            log.add("agent", f"Received {item['id']}", answers=item["id"])
        assert not log.open()

    def enqueue(name, key):
        log = seat.Log(store, name)
        number = log.add("owner", key, ref="send/"+key, new_only=True)
        assert log.add("owner", key, ref="send/"+key, new_only=True) is None
        assert log.repeated(key, key)["turn"] == f"m{number}"
        return number

    self_test = unittest.TestCase()
    with (patch.dict(targets.BUILT_IN, chats, clear=True), patch.object(seat, "LOCKS", root/"locks"),
          patch.object(time, "time", lambda: now), patch.object(time, "monotonic", lambda: now-boot),
          patch.object(time, "clock_gettime", lambda clock: now-boot), patch.object(time, "sleep", wait),
          patch.object(seat, "alive", wait), patch.object(bridge, "there", wait),
          patch.object(asks, "pending", lambda *a: []), patch.object(morning.overview, "summary", boards),
          patch.dict(morning.SETTINGS, morning={"at":"08:00", "zone":"UTC"}),
          patch.dict(usage.PAID, hide=[]), patch.object(usage, "balance", lambda **kw: None),
          patch.object(versions, "committed", lambda path: "a"*40)):
        with store.db(True) as db:
            for i, name in enumerate(SPACES):
                live = [hook.helper(str(n), "task", f"Worker {n}") for n in range(i, 20, 3)]
                hook.helpers(db, name, now, live=live)
        assert sum(helpers.rows(store, s, now)[1] for s in SPACES) == 20
        expected.extend(enqueue(s, s) for s in SPACES)
        question = asks.add(store, cfg, "test", "alpha", "Which size?", ["Small","Large"])["id"]
        choice = {"answers":[dict(id=question, choice=1, words="")]}
        assert asks.decide(store, cfg, "owner", choice)["saved"] == [question]
        assert not asks.decide(store, cfg, "owner", choice)["saved"]
        asks.release(store)
        assert not store.conn.execute("SELECT message FROM asks").fetchone()[0]
        waiting = asks.add(store, cfg, "test", "beta", "Which day?")["id"]
        assert asks.add(store, cfg, "test", "beta", "Which day?") == {"id": waiting, "waiting": 1, "updated": [], "kind": ""}
        log = seat.Log(store, "beta")
        item = log.claim()
        sent.append(item["id"])
        log.arrived(item["id"])
        part = dict(hook_event_name="MessageDisplay", prompt_id="one", message_id="reply")
        with store.db(True) as db:
            hook.handle(db, "beta", dict(part, index=0, delta="All "))
        now += rng.randint(60, 600)
        proof = versions.Proof(root)
        Store.__init__(store, store.path)
        assert store.conn.execute("SELECT 1 FROM sqlite_master WHERE name='origin_unlinked'").fetchone()
        end = dict(hook_event_name="Stop", prompt_id="one", last_assistant_message="All done")
        finish = [end, dict(part, index=1, delta="done", final=True)]
        rng.shuffle(finish)
        with store.db(True) as db:
            for event in finish:
                hook.handle(db, "beta", event)
        now += 1800
        proof.step()
        assert len(proof.file.read_text().splitlines()) == 1
        usage.observe_claude(store, {"seven_day":(100,DUE-3600)})
        assert "claude" in usage.spent(store)
        old = store.for_seat("alpha")
        with store.db(True) as db:
            shifts.begin(db, "alpha", "codex", "owner", "test")
        with self_test.assertRaises(shifts.Relieved):
            seat.Log(old, "alpha").add("agent", "Late")
        store.cache_put(seat.STOPS+"host", now, True)
        cancelled = enqueue("host", "Stop this")
        assert seat.Log(store).stop(f"m{cancelled}") == {"stopped":True}
        events = ["copy", "restart", "release", "publish", "return", "send"]
        rng.shuffle(events)
        counts["copy before restart"] += events.index("copy") < events.index("restart")
        for event in events:
            now += rng.randint(600, 4500)
            if event == "copy":
                copies(store, root, wait)
            elif event == "restart":
                boot = now-10
                image = store.conn.serialize()
                store.conn.close()
                store.restart(image)
                with patch.object(seat, "own_store", lambda s: store.for_seat(s)), patch.object(desk.signal, "signal"), patch.object(desk, "CLAUDE", Path(__file__)):
                    desk.work("host", Worker)
            elif event == "release":
                asks.release(store, now)
                asks.release(store, now)
                expected.append(store.conn.execute("SELECT message FROM asks WHERE id=?", (question,)).fetchone()[0])
            elif event == "send":
                expected.append(enqueue(rng.choice(SPACES), "Follow up"))
            elif event == "publish":
                reports.add(store, cfg, "test", "beta", "Review", "Checked", link="usage")
                with self_test.assertRaises(Problem):
                    reports.add(store, cfg, "test", "beta", "Review", "Checked", link="usage")
            else:
                worker = store.for_seat("alpha")
                worker.note(state="on", began=now)
                deliver(seat.Log(worker, "alpha"))
                with store.db(True) as db:
                    shifts.begin(db, "alpha", "claude", "owner", "test")
                store.for_seat("alpha").note(state="on", began=now)
            counts[event] += 1
        assert list(starts.values()) == [1]
        with store.db(True) as db:
            for name in SPACES:
                hook.helpers(db, name, now, live=[])
        now = DUE-1200
        usage.observe_claude(store, {"seven_day":(3,DUE+604800)})
        assert "claude" not in usage.spent(store)
        morning.step(store, cfg)
        morning.step(store, cfg)
        requests = store.conn.execute("SELECT id,seat FROM seat_messages WHERE author='hub'").fetchall()
        assert sorted(r["seat"] for r in requests) == sorted(SPACES)
        expected.extend(r["id"] for r in requests)
        order = list(SPACES)
        rng.shuffle(order)
        for name in order:
            deliver(seat.Log(store, name))
        assert sorted(expected) == sorted(sent)
        counts["sent"] += len(sent)
        for i, name in enumerate(order):
            now = DUE + (i-1)*60
            morning.step(store, cfg)
            morning.write(store, cfg, "test", name, {"done":[f"Checked {name}"]})
        now = DUE+59*60
        page = get("reports")
        opened = get("asks")["asked"]
        assert len(page["items"]) == sum(page["unread"].values()) == 2
        report, = [r for r in page["items"] if r.get("morning")]
        for words in ["Which day?", "Review (report", *(f"Checked {s}" for s in SPACES)]:
            assert report["summary"].count(words) == 1
        assert "Which size?" not in report["summary"]
        assert [q["id"] for q in opened] == [waiting]
        assert shifts.view(store, "alpha")["holder"] == "claude"
        quota = usage.quota(store)["claude"]
        assert quota["old"] and quota["left"] == 97
        assert seat.Log(store).reached()[cancelled]["step"] == "stopped"
        chats = {}
        for name in SPACES:
            assert helpers.rows(store, name, now)[1] == 0
            chats[name] = turns = seat.Log(store, name).page()["turns"]
            texts = [m["text"] for turn in turns for m in turn["messages"]]
            assert texts.count("All done") == int(name == "beta")
        if phone:
            window = usage.report(store, now, short=True)["limits"]["claude"]["windows"][0]
            phone.write(json.dumps(dict(seed=seed, step=1, event="phone", now=now, q=quota, w=window,
                                        chats=chats, counts=page["unread"], unread=2, late=[False],
                                        open=opened, dates=[r["at"] for r in page["items"]]))+"\n")
        now += 60
        morning.step(store, cfg)
        assert len(reports.listing(store)["items"]) == 2


def run(n):
    counts = Counter()
    with tempfile.TemporaryDirectory() as folder:
        with Store(Path(folder)/"fixture.db").db() as db:
            db.execute("DROP INDEX origin_unlinked")
            image = db.serialize()
        if shutil.which("node"):
            make_page(Path(folder))
            with subprocess.Popen(["node","page.js"], cwd=folder, stdin=subprocess.PIPE, text=True) as proc:
                nights(folder, image, n, counts, proc.stdin)
                proc.stdin.close()
                assert proc.wait(timeout=20) == 0
        else:
            nights(folder, image, n, counts, None)
    return counts


def nights(folder, image, n, counts, phone):
    for seed in range(n):
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            root = Path(tmp)
            store = World.__new__(World)
            store.path = root/"hub/data/hub.sqlite3"
            store.path.parent.mkdir(parents=True)
            store.restart(image)
            try:
                night(seed, store, root, counts, phone)
            except Exception as exc:
                raise AssertionError(f"night {seed}") from exc
            finally:
                store.conn.close()


class Night(unittest.TestCase):
    def test_night(self):
        self.assertEqual(run(10)["restart"], 10)


if __name__ == "__main__":
    print(run(int(sys.argv[1])))
