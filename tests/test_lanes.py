"""Many chats through one connection: hub/static/lane.js in Node against the real handler, with breaks and a restart of the server."""
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zlib

from controller import lanes
from controller.gateway import OwnerHandler
from hub.store import Problem

HERE = Path(__file__).resolve().parent
CHATS = [f"chat-{n}" for n in range(9)]


class Truth:
    """What was said in each chat. A stream begins with everything so far and goes on with what is new, like a seat."""
    def __init__(self):
        self.said, self.news, self.streams = {chat: [] for chat in CHATS}, threading.Condition(), 0

    def add(self, chat):
        with self.news:
            self.said[chat].append(f"{chat}, sentence {len(self.said[chat])}")
            self.news.notify_all()

    def stream(self, chat, server):
        with self.news:
            self.streams += 1
            seen = len(self.said[chat])
            first = {"turns": self.said[chat][:]}
        try:
            yield first
            while not server.ended:
                with self.news:
                    self.news.wait_for(lambda: len(self.said[chat]) > seen, .2)
                    more = self.said[chat][seen:]
                    seen += len(more)
                yield from ({"message": text} for text in more) if more else [{"waiting": True}]
        finally:
            with self.news:
                self.streams -= 1


class Server(ThreadingHTTPServer):
    daemon_threads, allow_reuse_address = True, True

    def __init__(self, truth, port=0):
        links = self.links = []
        self.ended, self.dead = False, 0  # Lanes opened before the last freeze bring nothing any more, and nobody says so.
        server = self

        class Handler(OwnerHandler):
            lanes = lanes.Lanes()

            def setup(self):
                super().setup()
                links.append(self.connection)

            def who(self):
                return self.headers.get("X-Who", "owner")

            def trust(self):
                if self.headers.get("X-Hub") != "1":
                    raise Problem(403, "No")

            def entrance(self, target):
                class Gateway:
                    @staticmethod
                    def stream(actor, action, body):
                        if body.get("ticket") != "good":
                            raise Problem(409, "Please connect again.")
                        yield from truth.stream(target, server)
                return Gateway

            def lane(self, body):
                write, real, born = self.wfile.write, self.wfile, server.dead

                class Still:
                    closed = False
                    flush = staticmethod(lambda: None)

                    @staticmethod
                    def write(data):
                        return len(data) if server.dead > born else write(data)
                self.wfile = Still
                try:
                    super().lane(body)
                finally:
                    self.wfile = real
        super().__init__(("127.0.0.1", port), Handler)
        threading.Thread(target=self.serve_forever, args=(.05,), daemon=True).start()

    def cut(self):
        """All connections break at once."""
        for link in self.links:
            try:
                link.shutdown(2)
            except OSError:
                pass
        self.links.clear()

    def end(self):
        self.ended = True
        self.shutdown()
        self.server_close()
        self.cut()


class LaneTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_all_chats_switch_together_after_repeated_resets(self):
        script = """
          let now=1000000;
          let jump=0;
          Date.now=()=>now+jump;
          Object.defineProperty(globalThis,"performance",{value:{now:()=>now}});
          globalThis.fetch=async path=>{
            if(path==="/controller/lane")throw new TypeError("reset");
            return new Response("ok");
          };
          const source=(await import("node:fs")).readFileSync(process.argv[1],"utf8");
          const {stream}=await import("data:text/javascript,"+encodeURIComponent(source));
          const batch=async()=> (await Promise.allSettled(Array.from({length:10},async (_,i)=>{
            const response=await stream("/controller/watch",{near:()=>i===0});
            return response.text();
          }))).filter(r=>r.value==="ok").length;
          const counts=[];
          for(const delay of [0,5000,5000,61000,5000,5000,61000]){
            if(counts.length===4)jump-=180000;
            now+=delay;
            counts.push(await batch());
          }
          console.log(JSON.stringify(counts));
        """
        result = subprocess.check_output(["node", "--input-type=module", "-e", script,
                                          HERE.parent/"hub/static/lane.js"], timeout=10)
        self.assertEqual(json.loads(result), [0, 0, 10, 0, 0, 10, 0])

    def test_canceled_watches_leave_a_shared_lane(self):
        pool, name = lanes.Lanes(), "a"*32
        pool.open["owner", name] = lane = lanes.Lane()
        for n in range(1, 501):
            handler = mock.Mock(actor="owner", headers={"Content-Length": "2"}, rfile=io.BytesIO(b"{}"))
            pool.drop("owner", name, n)  # Even before the watch arrives.
            pool.divert(handler, f"{name}/{n}", lambda: handler.wfile.write(b"late"))
        self.assertTrue(lane.lines.empty())
        self.assertEqual(len(lane.gone), 0)
        self.assertFalse(lane.closed.is_set())
        for n in range(lanes.FULL):
            pool.drop("owner", name, 1000+n)  # Watches that never arrive.
        self.assertTrue(lane.closed.is_set())

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page_forgets_old_drops_between_beats(self):
        script = """
          let now=100000,beat;
          Date.now=()=>now;
          globalThis.setInterval=fn=>{beat=fn;};
          globalThis.fetch=async()=>new Response(new ReadableStream({start(c){c.enqueue(new TextEncoder().encode("{}\\n"));}}));
          const source=(await import("node:fs")).readFileSync(process.argv[1],"utf8")
            .replace("return lane;", "lane.countDrops=()=>dropped.size;lane.closed=()=>ending.signal.aborted;return lane;");
          const {connect}=await import("data:text/javascript,"+encodeURIComponent(source+"\\nexport {connect};"));
          const lane=connect();await lane.ready;
          for(let i=1;i<=500;i++)lane.drop(i);
          now+=5000;beat();
          const recent=lane.countDrops();
          now+=10000;beat();
          now-=180000;beat();
          console.log(JSON.stringify([recent,lane.countDrops(),lane.closed()]));
          lane.lost();
        """
        result = subprocess.check_output(["node", "--input-type=module", "-e", script,
                                          HERE.parent/"hub/static/lane.js"], timeout=10)
        self.assertEqual(json.loads(result), [500, 0, True])

    def test_closed_lane_refuses_a_watch_before_cleanup(self):
        pool = lanes.Lanes()
        pool.open["owner", "page"] = lane = lanes.Lane()
        lane.closed.set()
        with self.assertRaises(Problem) as error:
            pool.find("owner", "page")
        self.assertEqual(error.exception.status, 410)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_nothing_is_lost_or_doubled(self):
        self.talk("node")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_nor_in_a_browser_that_gets_it_packed(self):
        self.talk("Chrome/140")

    def test_a_small_event_is_not_held_back_in_a_packed_lane(self):
        truth = Truth()
        server = Server(truth)
        self.addCleanup(server.end)
        # No sign of life pushes a line out that waits.
        beat = mock.patch.object(lanes, "BEAT", 60)
        beat.start()
        self.addCleanup(mock.patch.stopall)
        truth.said[CHATS[0]] = ["The page asks the server for all that was said. "*4]*200

        def post(path, body, *more):
            link = socket.create_connection(("127.0.0.1", server.server_port), 5)
            self.addCleanup(link.close)
            data = json.dumps(body).encode()
            link.sendall("\r\n".join([f"POST {path} HTTP/1.1", "Host: x", "X-Hub: 1", "Content-Type: application/json", f"Content-Length: {len(data)}", "Accept-Encoding: gzip", *more,
                                      "", ""]).encode()+data)
            return link

        def head(link):
            got = b""
            while b"\r\n\r\n" not in got:
                got += link.recv(1)
            return got
        chrome, name = "User-Agent: Mozilla/5.0 AppleWebKit/537.36 Chrome/140.0 Safari/537.36", "b"*32
        lane = post("/controller/lane", {"lane": name}, chrome)
        self.assertIn(b"Content-Encoding: gzip", head(lane))
        unpack, sizes = zlib.decompressobj(31), []

        def line():
            """What can be read after the pieces that have come, without waiting for a further one."""
            text = b""
            while not text.endswith(b"\n") or not text.strip():
                piece = lane.recv(1 << 20)
                sizes.append(len(piece))
                text += unpack.decompress(piece)
            return [json.loads(one) for one in text.splitlines() if one.strip()]
        self.assertEqual(line(), [{}])
        self.assertIn(b" 202 ", head(post("/controller/watch", {"ticket": "good", "target": CHATS[0]}, chrome, f"X-Lane: {name}/1")))
        sizes.clear()
        rows = []
        while not any("turns" in row.get("data", "") for row in rows):
            rows += line()
        self.assertLess(sum(sizes), 4000)  # Of 40 KB.
        server.ended = True
        while "end" not in rows[-1]:
            rows += line()
        opened = server.RequestHandlerClass.lanes.find("owner", name)
        for n in range(20):
            begun = time.monotonic()
            opened.put(2, data=f"small {n}")
            self.assertEqual(line(), [{"id": 2, "data": f"small {n}"}])
            self.assertLess(time.monotonic()-begun, 1)
        lane.close()
        beat.stop()
        # Safari, every browser on an iPhone, and whoever does not ask for it get plain text.
        for n, agent in enumerate(("Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Version/19.0 Mobile Safari/604.1", "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 CriOS/140.0 Mobile Safari/604.1", "node")):
            plain = post("/controller/lane", {"lane": str(n)*32}, "User-Agent: "+agent)
            self.assertIsNone(re.search(b"Content-Encoding", head(plain)))
            # And at once so much that no browser waits for more.
            with plain.makefile("rb") as file:
                line = file.readline()
            self.assertEqual((json.loads(line), len(line)), ({}, 2049))
            plain.close()
            # The same for a chat on a connection of its own.
            own = post("/controller/watch", {"ticket": "good", "target": CHATS[1]}, "User-Agent: "+agent)
            head(own)
            with own.makefile("rb") as file:
                line = next(row for row in file if row.startswith(b"{"))
            self.assertIn("turns", json.loads(line))
            self.assertGreaterEqual(len(line), 2049)
            own.close()

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_refused_or_silent_lane_does_not_take_the_chat_away(self):
        # As on an iPhone, whose requests the Hub refused: each chat then asks on a connection of its own.
        script = """
          const [,file,kind]=process.argv,later=globalThis.setTimeout,seen=[];
          globalThis.setTimeout=(fn,ms,...more)=>later(fn,ms/100,...more);
          globalThis.fetch=(route,o)=>{seen.push([route,!!o.headers['X-Lane']]);
            if(route!=='/controller/lane')return Promise.resolve(new Response('{"state":"idle"}\\n'));
            if(kind==='refused')return Promise.resolve(new Response('{}',{status:403}));
            if(kind==='closed')return Promise.resolve(new Response(''));
            return new Promise((_,fail)=>{const end=()=>fail(new DOMException('x','AbortError'));o.signal.addEventListener('abort',end);
              if(kind==='empty'){o.signal.removeEventListener('abort',end);_(new Response(new ReadableStream({start(c){o.signal.addEventListener('abort',()=>c.error(new Error('x')));}})));}});};
          const {stream}=await import('data:text/javascript,'+encodeURIComponent((await import('node:fs')).readFileSync(file,'utf8')));
          const ask=()=>stream('/controller/watch',{method:'POST',headers:{},body:'{}'}).then(r=>r.text());
          const said=[...await Promise.all([ask(),ask()]),await ask()];
          console.log(JSON.stringify([said,seen]));process.exit(0);"""
        for kind in ("refused", "closed", "silent", "empty"):
            with self.subTest(kind):
                run = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(HERE.parent/"hub/static/lane.js"), kind], capture_output=True, text=True, timeout=20)
                self.assertEqual(run.stderr, "")
                said, seen = json.loads(run.stdout)
                self.assertEqual((said, seen), (['{"state":"idle"}\n']*3, [["/controller/lane", False]]+[["/controller/watch", False]]*3))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_without_a_lane_the_chats_leave_room_for_everything_else(self):
        # A browser opens six connections at most. One chat is on the screen, first 4, then 5 and 6. Everybody talks without a pause, no answer
        # ever ends by itself, and the one to chat 8 never even begins.
        script = """
          let now=100000;
          Date.now=()=>now;
          Object.defineProperty(globalThis,"performance",{value:{now:()=>now}});
          const timers=new Set();
          const schedule=(fn,ms,repeat=0)=>{const t={fn,at:now+ms,repeat};timers.add(t);return t;};
          globalThis.setTimeout=(fn,ms)=>schedule(fn,ms);
          globalThis.setInterval=(fn,ms)=>schedule(fn,ms,ms);
          globalThis.clearTimeout=globalThis.clearInterval=t=>timers.delete(t);
          async function advance(ms){
            const until=now+ms;
            for(;;){
              await new Promise(r=>setImmediate(r));
              let next;
              for(const t of timers)if(t.at<=until&&(!next||t.at<next.at))next=t;
              if(!next)break;
              now=next.at;
              if(next.repeat)next.at+=next.repeat;else timers.delete(next);
              next.fn();
            }
            now=until;
          }
          let open=0,most=0,lanes=0,shown=4,was=0;const heard=Array(9).fill(0),begun=Array(9).fill(0);
          globalThis.fetch=(route,o)=>{
            if(route==='/controller/lane'){lanes++;return Promise.resolve(new Response('{}',{status:403}));}
            most=Math.max(most,++open);
            const n=JSON.parse(o.body);begun[n]++;
            if(n===8)return new Promise((_,fail)=>o.signal.addEventListener('abort',()=>{open--;fail(new DOMException('x','AbortError'));}));
            return Promise.resolve(new Response(new ReadableStream({start(c){
              const say=()=>c.enqueue(new TextEncoder().encode('{}\\n')),talk=setInterval(say,500);say();
              o.signal.addEventListener('abort',()=>{open--;clearInterval(talk);c.error(new DOMException('x','AbortError'));});}})));};
          const {stream}=await import('data:text/javascript,'+encodeURIComponent((await import('node:fs')).readFileSync(process.argv[1],'utf8')));
          const ending=new AbortController();
          for(let n=0;n<9;n++)(async()=>{while(!ending.signal.aborted){
            try{const answer=await stream('/controller/watch',{method:'POST',headers:{},body:String(n),signal:ending.signal,near:()=>n===shown});
              let some=0;for await(const _ of answer.body)some||=++heard[n];}catch{}
            await new Promise(go=>setTimeout(go,500));}})();
          setTimeout(()=>{shown=5;},15000);setTimeout(()=>{shown=6;was=begun[6];},32500);
          await advance(95000);
          const seen=[most,lanes,heard,begun[6]-was];
          ending.abort();await advance(3000);
          console.log(JSON.stringify([...seen,open]));process.exit(0);"""
        run = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(HERE.parent/"hub/static/lane.js")], capture_output=True, text=True, timeout=20)
        self.assertEqual(run.stderr, "")
        most, tries, heard, near, still = json.loads(run.stdout)
        self.assertEqual(still, 0)
        self.assertLessEqual(most, 5)  # The one that has just left the screen may still be there.
        self.assertGreaterEqual(min(heard[:8]), 2, heard)  # In 95 seconds.
        self.assertEqual(heard[8], 0)
        self.assertIn(tries, (2, 3))  # Asked again after a minute.
        self.assertLessEqual(near, 3)  # The one on the screen keeps its connection for the rest of the minute.

    def talk(self, agent):
        truth, stop = Truth(), threading.Event()
        servers = [Server(truth)]
        port = servers[0].server_port
        self.addCleanup(lambda: servers[-1].end())

        def talk():
            for n in range(10**6):
                if stop.wait(.004):
                    return
                truth.add(CHATS[n*7 % 9])
        talker = threading.Thread(target=talk, daemon=True)
        talker.start()
        node = subprocess.Popen([shutil.which("node"), str(HERE/"lane_check.mjs"), f"http://127.0.0.1:{port}", *CHATS], env={**os.environ, "AGENT": agent}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (node.kill(), node.wait(), node.stdin.close(), node.stdout.close(), node.stderr.close()))
        seen = []
        for line in node.stdout:
            word, _, rest = line.strip().partition(" ")
            seen.append(word)
            if word == "cut":
                servers[-1].cut()
            elif word == "restart":
                servers[-1].end()
                time.sleep(.3)
                servers.append(Server(truth, port))
            elif word == "still":
                servers[-1].dead += 1
            elif word == "quiet":
                stop.set()
                talker.join()
            elif word == "streams":  # Those that nobody listens to have ended on the server as well.
                end = time.monotonic()+12
                while truth.streams != int(rest) and time.monotonic() < end:
                    time.sleep(.05)
                self.assertEqual(truth.streams, int(rest))
            elif word == "have":
                have = json.loads(rest)
                self.assertEqual({chat: have[chat] == truth.said[chat] for chat in CHATS}, dict.fromkeys(CHATS, True))
                break
            node.stdin.write("ok\n")
            node.stdin.flush()
        else:
            self.fail(node.stderr.read())
        self.assertEqual([w for w in seen if w not in ("streams",)], ["cut", "restart", "still", "quiet", "have"])
        self.assertGreater(min(len(rows) for rows in truth.said.values()), 50)

    def test_a_lane_belongs_to_one_person_and_a_slow_page_is_given_up(self):
        all_, name, lines = lanes.Lanes(), "a"*32, []
        ready, received = threading.Event(), threading.Event()

        def write(line):
            if line.strip():  # Heartbeats can arrive before either message.
                lines.append(json.loads(line))
                ready.set()
                if len(lines) == 3:
                    received.set()

        self.enterContext(mock.patch.object(lanes, "BEAT", .05))
        done = threading.Thread(target=all_.serve, args=("owner", name, write), daemon=True)
        done.start()
        self.assertTrue(ready.wait(20))
        lane = all_.find("owner", name)
        self.addCleanup(done.join, 20)
        self.addCleanup(lane.closed.set)
        self.assertRaises(Problem, all_.find, "other", name)
        self.assertRaises(Problem, all_.serve, "owner", name, lines.append)
        lane.put(1, data="one")
        all_.drop("owner", name, 1)
        self.assertRaises(BrokenPipeError, lane.put, 1, data="x")
        lane.put(2, data="two")
        self.assertTrue(received.wait(20))
        lane.closed.set()
        self.assertRaises(BrokenPipeError, lane.put, 2, data="x")
        done.join(lanes.BEAT+2)
        self.assertFalse(done.is_alive() or all_.open)
        self.assertEqual(lines, [{}, {"id": 1, "data": "one"}, {"id": 2, "data": "two"}])
        with mock.patch.multiple(lanes, FULL=1, PATIENCE=1):
            slow = lanes.Lane()
            slow.put(1, data="a")
            self.assertRaises(BrokenPipeError, slow.put, 1, data="b")
            self.assertTrue(slow.closed.is_set())

    def test_a_page_that_leaves_with_the_answer_still_gets_its_stream(self):
        """The request is only a messenger. Its connection may be gone in the moment in which it is answered."""
        all_, name = lanes.Lanes(), "a"*32
        all_.open["owner", name] = lane = lanes.Lane()
        gone = mock.Mock(shutdown=mock.Mock(side_effect=OSError(107, "Transport endpoint is not connected")))
        handler = mock.Mock(actor="owner", headers={"Content-Length": "2"}, rfile=io.BytesIO(b"{}"), connection=gone)
        all_.divert(handler, name+"/7", lambda: handler.wfile.write(b"words"))
        self.assertEqual([lane.lines.get_nowait() for _ in range(lane.lines.qsize())], [{"id": 7, "data": "words"}, {"id": 7, "end": True}])

    def test_node_tests_skip_without_node(self):
        empty = self.enterContext(tempfile.TemporaryDirectory())
        tests = ("test_nothing_is_lost_or_doubled", "test_nor_in_a_browser_that_gets_it_packed",
                 "test_a_refused_or_silent_lane_does_not_take_the_chat_away", "test_without_a_lane_the_chats_leave_room_for_everything_else")
        run = subprocess.run([sys.executable, "-B", "-m", "unittest", *(f"test_lanes.LaneTests.{name}" for name in tests)],
                             cwd=HERE.parent, capture_output=True, text=True, timeout=30,
                             env={**os.environ, "PATH": empty, "PYTHONPATH": f"{HERE.parent}{os.pathsep}{HERE}"})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("OK (skipped=4)", run.stderr)


if __name__ == "__main__":
    unittest.main()
