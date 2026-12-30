"""Heavy jobs share a fixed number of slots."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import unittest

try:
    import fcntl
except ImportError:  # On Windows, where this class is left out.
    fcntl = None

from hub import machine
import ground

TOOL = str(Path(__file__).resolve().parents[1]/"bin/heavy")


@unittest.skipIf(machine.WINDOWS, ground.LINUX_ONLY)
class HeavyTests(unittest.TestCase):
    def setUp(self):
        # The last note of a job may still be written while the folder goes away.
        folder = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        self.env = {**os.environ, "HEAVY_DIR": folder+"/slots", "HEAVY_SLOTS": "2", "HEAVY_MOST": "4", "HEAVY_BUSY": "0",
                    "HEAVY_PAUSE": "50", "HEAVY_SHM": folder, "HEAVY_SPARE": "0"}
        self.memory = Path(folder)
        for name in ("HEAVY_SLOT", "HEAVY_TMP", "TMPDIR"):
            self.env.pop(name, None)
        # Wait for detached helpers before TemporaryDirectory removes the folder.
        self.addCleanup(self.folders, 0)

    def folders(self, number):
        """Wait until so many folders of jobs are there."""
        end = time.monotonic()+20
        while len(found := list(self.memory.glob("heavy.*"))) != number and time.monotonic() < end:
            time.sleep(.02)
        self.assertEqual(len(found), number)
        return found

    def running(self, number, env):
        """Wait until so many run."""
        end = time.monotonic()+20
        while True:
            said = subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout
            if f"jobs running: {number}," in said or time.monotonic() > end:
                self.assertIn(f"jobs running: {number},", said)
                return
            time.sleep(.02)

    def proc(self, slots):
        """/proc, or a folder in its place with the locks of this test. Inside a container the kernel leaves out every lock whose taker has ended, as the
        `flock` of the tool has, and some have no such list at all."""
        probe = self.memory/"probe"
        with probe.open("w") as file:
            subprocess.run(["flock", "0"], stdin=file, check=True)
            info = probe.stat()
            try:
                if f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino} " in Path("/proc/locks").read_text():
                    return lambda: "/proc"
            except OSError:
                pass

        def made():
            rows = []
            for path in (*slots.glob("slot-*"), *(slots/"line").glob("*")):
                try:
                    with path.open() as file:
                        info = os.fstat(file.fileno())
                        try:
                            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        except BlockingIOError:
                            rows.append(f"{len(rows)+1}: FLOCK  ADVISORY  WRITE 1 {os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino} 0 EOF\n")
                except FileNotFoundError:
                    pass
            (self.memory/"locks").write_text("".join(rows))
            return self.memory
        return made

    def hold(self, env, count, script='while [ ! -e "$1" ]; do sleep .05; done', *extra):
        """Start `count` jobs that wait for a gate file, and always release and reap them."""
        gate = Path(env["HEAVY_DIR"]+f".gate-{time.monotonic_ns()}")
        jobs = [subprocess.Popen([TOOL, "sh", "-c", script, "_", str(gate), *extra], env=env, stderr=subprocess.DEVNULL) for _ in range(count)]

        def clean():
            gate.touch()
            for job in jobs:
                if job.poll() is None:
                    job.kill()
                job.wait()
        self.addCleanup(clean)
        return gate, jobs

    def test_settings_survive_setup_formatting(self):
        import json
        import shutil
        from controller import setup
        tool = self.memory/"bin/heavy"
        tool.parent.mkdir()
        shutil.copy(TOOL, tool)
        settings = self.memory/"config/hub.json"
        settings.parent.mkdir()
        config = {"slug": "studio", "heavy": {"always": 1, "most": 2, "spare": 17}}
        env = {"HOME": str(self.memory), "PATH": "/usr/bin:/bin", "HEAVY_PAUSE": "1"}
        for text in (setup.printed(config), json.dumps(config)):
            with self.subTest(text=text):
                settings.write_text(text)
                status = subprocess.check_output([tool, "--status"], env=env, text=True, timeout=15)
                self.assertIn("always allowed: 1, up to 2 ", status)
                self.assertIn("17 GB of memory", status)
                self.assertTrue((self.memory/".local/run/studio-hub-heavy/slot-2").exists())
                self.assertFalse((self.memory/".local/run/agents-hub-heavy").exists())

    def test_queue_after_power_loss(self):
        line = Path(self.env["HEAVY_DIR"])/"line"
        line.mkdir(parents=True)
        (line/"1000000000000000-11").touch()
        with (line/"1000000000000001-12").open("w") as live:
            fcntl.flock(live, fcntl.LOCK_EX)
            for expected in (1, 0):
                status = subprocess.check_output([TOOL, "--status"], env=self.env, text=True, timeout=10)
                self.assertTrue(status.strip().endswith(f"waiting: {expected}"), status)
                fcntl.flock(live, fcntl.LOCK_UN)
        self.assertEqual(len(list(line.iterdir())), 2)

    def test_zero_maximum_refuses_work_instead_of_waiting_forever(self):
        env = {**self.env, "HEAVY_MOST": "0"}
        check = subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("maximum", check.stderr)
        job = subprocess.run([TOOL, "true"], env=env, capture_output=True, timeout=5)
        self.assertEqual(job.returncode, check.returncode)

    def test_lower_maximum_caps_the_busy_slots(self):
        env = {**self.env, "HEAVY_MOST": "1"}
        status = subprocess.check_output([TOOL, "--status"], env=env, text=True, timeout=15)
        self.assertIn("always allowed: 1, up to 1 ", status)
        gate, jobs = self.hold(env, 2)
        self.running(1, env)
        gate.touch()
        self.assertEqual([job.wait(15) for job in jobs], [0, 0])
        self.assertFalse((Path(env["HEAVY_DIR"])/"slot-2").exists())

    def test_only_two_run_at_once_and_exit_codes_pass_through(self):
        log = Path(self.env["HEAVY_DIR"]+".log")
        gate, jobs = self.hold(self.env, 5, 'echo + >> "$2"; while [ ! -e "$1" ]; do sleep .05; done; echo - >> "$2"', str(log))
        self.running(2, self.env)
        end = time.monotonic()+20
        while (not log.exists() or len(log.read_text().split()) < 2) and time.monotonic() < end:
            time.sleep(.02)
        time.sleep(.5)
        self.assertIn("jobs running: 2,", subprocess.run([TOOL, "--status"], env=self.env, capture_output=True, text=True).stdout)
        gate.touch()
        self.assertEqual([j.wait(20) for j in jobs], [0]*5)
        running = most = 0
        for line in log.read_text().split():
            running += 1 if line == "+" else -1
            most = max(most, running)
        self.assertEqual((running, most), (0, 2))
        self.assertEqual(subprocess.run([TOOL, "sh", "-c", "exit 7"], env=self.env).returncode, 7)

    def test_more_jobs_start_while_the_machine_has_room(self):
        env = {**self.env, "HEAVY_BUSY": "100000"}
        gate, jobs = self.hold(env, 6)
        self.running(4, env)
        time.sleep(.4)
        self.assertIn("jobs running: 4,", subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout)
        gate.touch()
        self.assertEqual([j.wait(30) for j in jobs], [0]*6)

    def machine(self, busy=0, low=0, disk=0, free=90):
        """An invented computer: so many cores at normal work, at low priority and waiting for the disk, and GB of free memory."""
        proc, threads = self.memory/"proc", 8
        # Keep quarters exact even when the test runs on one CPU.
        nproc = self.memory/"nproc"
        nproc.write_text(f"#!/bin/sh\necho {threads}\n")
        nproc.chmod(0o700)
        proc.mkdir(exist_ok=True)
        (proc/"meminfo").write_text(f"MemTotal: 1 kB\nMemAvailable: {free*2**20} kB\n")
        shares, ticks, stop = [busy, low, 0, threads-busy-low-disk, disk, 0, 0, 0, 0, 0], [1000]*10, threading.Event()

        def run():
            while not stop.is_set():
                for i, share in enumerate(shares):
                    ticks[i] += share*10
                (proc/"new").write_text("cpu  "+" ".join(map(str, ticks))+"\ncpu0 1 1\n")
                (proc/"new").replace(proc/"stat")
                stop.wait(.005)
        clock = threading.Thread(target=run)
        clock.start()
        self.addCleanup(clock.join)
        self.addCleanup(stop.set)
        while not (proc/"stat").exists():
            time.sleep(.005)
        return {**self.env, "PATH": str(self.memory)+os.pathsep+self.env["PATH"],
                "HEAVY_PROC": str(proc), "HEAVY_BUSY": str(threads*3//4), "HEAVY_SPARE": "24"}, threads

    def most(self, env, want):
        """How many of six jobs run at once."""
        gate, jobs = self.hold(env, 6)
        if want > 2:
            self.running(want, env)
        else:
            end = time.monotonic()+20
            while time.monotonic() < end:
                said = subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout
                seen = re.search(r"jobs running: (\d+),.*waiting:\s*(\d+)", said)
                if seen and int(seen[1]) >= want and int(seen[1])+int(seen[2]) >= 6:
                    break
                time.sleep(.02)
            # Wait past two 0.3 s checks so a broken limit would start an extra job.
            time.sleep(1)
        said = subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout
        gate.touch()
        self.assertEqual([j.wait(30) for j in jobs], [0]*6)
        return int(re.search(r"jobs running: (\d+)", said)[1]), said

    def test_a_busy_disk_does_not_count_as_a_busy_machine(self):
        env, threads = self.machine(busy=2, disk=4)
        found, said = self.most(env, 4)
        self.assertEqual(found, 4)
        self.assertIn(f"busy cores: 2.0, free memory: 90 GB, threads: {threads}", said)

    def test_work_at_low_priority_counts(self):
        env, _ = self.machine(busy=2, low=4)
        self.assertEqual(self.most(env, 2)[0], 2)

    def test_no_extra_job_without_enough_memory(self):
        env, _ = self.machine(free=23)
        self.assertEqual(self.most(env, 2)[0], 2)

    def test_the_fixed_slots_need_no_reading(self):
        env = {**self.env, "HEAVY_PROC": str(self.memory/"nowhere")}
        self.assertEqual([subprocess.run([TOOL, "sh", "-c", "exit 4"], env=env, stderr=subprocess.DEVNULL).returncode for _ in range(2)], [4, 4])
        self.assertIn("busy cores: unknown", subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout)

    def test_waiting_jobs_start_in_the_order_they_came(self):
        env, log = {**self.env, "HEAVY_SLOTS": "1", "HEAVY_MOST": "1"}, Path(self.env["HEAVY_DIR"]+".log")
        start = lambda *job: subprocess.Popen([TOOL, *job], env=env, stderr=subprocess.PIPE, text=True)
        gate = Path(self.env["HEAVY_DIR"]+".gate")
        holder = start("sh", "-c", f"while [ ! -e {gate} ]; do sleep .05; done")
        while not list(Path(self.env["HEAVY_DIR"]).glob("slot-1")):
            time.sleep(.02)
        jobs = []
        for number in range(6):
            jobs.append(start("sh", "-c", f"echo {number} >> {log}; sleep .05"))
            jobs[-1].stderr.readline()  # It says that it waits.
        # A waiting job that is stopped does not hold up the ones behind it.
        jobs[2].kill()
        jobs[2].wait()
        self.assertIn("waiting: 6", subprocess.run([TOOL, "--status"], env=env, capture_output=True, text=True).stdout)
        gate.touch()
        late = start("sh", "-c", f"echo late >> {log}")
        self.assertEqual([j.wait(30) for j in (holder, *jobs[:2], *jobs[3:], late)], [0]*7)
        self.assertEqual(log.read_text().split(), ["0", "1", "3", "4", "5", "late"])
        self.assertEqual(list((Path(self.env["HEAVY_DIR"])/"line").iterdir()), [])
        for job in (holder, *jobs, late):
            job.stderr.close()

    def test_the_page_can_tell_whose_jobs_run_and_wait(self):
        from hub.resources import queue
        env, folder = {**self.env, "HEAVY_SLOTS": "1", "HEAVY_MOST": "1"}, Path(self.env["HEAVY_DIR"])
        proc, begin = self.proc(folder), time.time_ns() / 1e9
        first = subprocess.Popen([TOOL, "sleep", "60"], env=env)
        self.addCleanup(first.wait)
        self.addCleanup(first.kill)
        self.running(1, env)
        second = subprocess.Popen([TOOL, "true"], env=env, stderr=subprocess.PIPE, text=True)
        second.stderr.readline()
        end = time.monotonic()+20
        # Both locks must have reached the same sample. The running PID may
        # already be visible a tick before the waiting ticket appears.
        while (line := queue(proc(), folder)) and not (line["running"] and line["running"][0][0] and line["waiting"]) and time.monotonic() < end:
            time.sleep(.02)
        # The job took over the process of the tool, so its number is the one the caller knows.
        self.assertEqual([[pid for pid, _ in line[k]] for k in ("running", "waiting")], [[first.pid], [second.pid]])
        # The shell and filesystem can stamp a job between two ticks of time.time().
        end = time.time_ns() / 1e9
        self.assertTrue(all(begin-1 <= at <= end for k in line for _, at in line[k]))
        first.kill()
        self.assertEqual(second.wait(20), 0)
        second.stderr.close()
        # The number of the last job stays in the file and means nothing without its lock.
        self.assertEqual(queue(proc(), folder), {"running": [], "waiting": []})
        self.assertIsNone(queue(proc(), folder/"nowhere"))

    def test_jobs_above_the_fixed_number_start_one_by_one(self):
        env, log = {**self.env, "HEAVY_BUSY": "100000", "HEAVY_PAUSE": "700"}, Path(self.env["HEAVY_DIR"]+".log")
        # Nobody ends before all have begun, else two free slots would let the last two start together.
        jobs = [subprocess.Popen([TOOL, "sh", "-c", f"date +%s%N >> {log}; while [ $(wc -l < {log}) -lt 4 ]; do sleep .05; done"], env=env, stderr=subprocess.DEVNULL)
                for _ in range(4)]
        self.assertEqual([j.wait(30) for j in jobs], [0]*4)
        times = sorted(int(t)/1e9 for t in log.read_text().split())
        self.assertGreater(times[3]-times[2], .5)

    def test_job_inside_a_job_does_not_wait_for_itself(self):
        env = {**self.env, "HEAVY_SLOTS": "1"}
        self.assertEqual(subprocess.run([TOOL, TOOL, "true"], env=env, timeout=10).returncode, 0)

    def test_a_job_gets_its_own_folder_and_it_goes_with_the_job(self):
        said = subprocess.run([TOOL, "sh", "-c", 'echo x > "$TMPDIR/a"; echo "$TMPDIR"; exit 3'], env=self.env, capture_output=True, text=True)
        self.assertEqual(said.returncode, 3)
        self.assertTrue(said.stdout.startswith(str(self.memory/"heavy.")), said.stdout)
        self.folders(0)

    def test_no_temporary_path_after_a_skipped_move(self):
        move = self.memory/"mv"
        move.write_text('#!/bin/sh\ncase "$*" in *"/.heavy."*) exit 0;; esac\nexec /bin/mv "$@"\n')
        move.chmod(0o700)
        env = {**self.env, "PATH": str(self.memory)+os.pathsep+self.env["PATH"]}
        said = subprocess.run([TOOL, "sh", "-c", 'echo "${TMPDIR:-}"'], env=env, text=True, capture_output=True, check=True)
        self.assertEqual(said.stdout.strip(), "")
        self.assertEqual(list(self.memory.glob(".heavy.*")), [])

    def test_job_mark_only_reads_the_revision(self):
        git = self.memory/"git"
        git.write_text('#!/bin/sh\necho "$*" >> "$HEAVY_DIR/calls"\n')
        git.chmod(0o700)
        env = {**self.env, "PATH": str(self.memory)+os.pathsep+self.env["PATH"]}
        subprocess.run([TOOL, "true"], env=env, check=True)
        self.folders(0)
        line, = (Path(env["HEAVY_DIR"])/"calls").read_text().splitlines()
        self.assertTrue(line.endswith("rev-parse HEAD"))
        for flag in ("--no-optional-locks", "core.fsmonitor=false", "core.hooksPath=/dev/null"):
            self.assertIn(flag, line.split())

    def test_the_folder_stays_while_a_child_works_and_goes_after_a_kill(self):
        ready = self.memory/"ready"
        job = subprocess.Popen([TOOL, "sh", "-c", f"sleep 60 & : >{ready}; wait"], env=self.env, start_new_session=True)
        self.addCleanup(job.wait)
        self.running(1, self.env)
        self.folders(1)
        end = time.monotonic()+20
        while not ready.exists() and time.monotonic() < end:
            time.sleep(.02)
        job.kill()
        job.wait(20)
        time.sleep(.3)
        self.folders(1)
        os.killpg(job.pid, 9)
        self.folders(0)
        self.running(0, self.env)

    def test_disk_or_a_folder_of_its_own_is_respected(self):
        for more, want in (({"HEAVY_TMP": "disk"}, ""), ({"TMPDIR": "/var/tmp"}, "/var/tmp"), ({"HEAVY_SPARE": "9000000"}, "")):
            said = subprocess.run([TOOL, "sh", "-c", 'echo "${TMPDIR:-}"'], env={**self.env, **more}, capture_output=True, text=True)
            self.assertEqual(said.stdout.strip(), want)

    def test_leftovers_go_but_a_folder_in_use_stays(self):
        (self.memory/"heavy.aaaaaa").mkdir()
        (self.memory/"heavy.aaaaaa/file").write_text("x")
        gate, (job,) = self.hold(self.env, 1)
        self.running(1, self.env)
        end = time.monotonic()+20
        while (self.memory/"heavy.aaaaaa").exists() and time.monotonic() < end:
            time.sleep(.02)
        self.assertFalse((self.memory/"heavy.aaaaaa").exists())
        mine, = self.folders(1)
        subprocess.run([TOOL, "true"], env=self.env, check=True)
        self.assertTrue(mine.is_dir())
        gate.touch()
        self.assertEqual(job.wait(20), 0)
        self.folders(0)

    def test_the_note_of_a_job_has_no_arguments(self):
        for word in ("secret-word", "secret-word", "other"):
            subprocess.run([TOOL, "true", word], env=self.env, check=True)
        jobs, end = Path(self.env["HEAVY_DIR"])/"jobs", time.monotonic()+20
        while (not jobs.exists() or len(jobs.read_text().splitlines()) < 3) and time.monotonic() < end:
            time.sleep(.02)
        lines = [line.split(" ", 4) for line in jobs.read_text().splitlines()]
        self.assertNotIn("secret", jobs.read_text())
        self.assertEqual([line[4] for line in lines], [os.getcwd()]*3)
        self.assertEqual(len({line[3] for line in lines}), 2)

    def test_a_finished_job_does_not_recreate_its_note_file(self):
        ready, gate, slots = self.memory/"ready", self.memory/"gate", Path(self.env["HEAVY_DIR"])
        job = subprocess.Popen([TOOL, "sh", "-c", f": >{ready}; while [ ! -e {gate} ]; do sleep .05; done"], env=self.env)
        self.addCleanup(job.wait)
        self.addCleanup(gate.touch)
        end = time.monotonic()+20
        while not ready.exists() and time.monotonic() < end:
            time.sleep(.02)
        self.assertTrue(ready.exists())
        self.assertTrue((slots/"jobs").exists())
        for path in (*slots.glob("slot-*"), slots/"jobs"):
            path.unlink()
        (slots/"line").rmdir()
        gate.touch()
        self.assertEqual(job.wait(20), 0)
        self.folders(0)
        self.assertEqual(list(slots.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
