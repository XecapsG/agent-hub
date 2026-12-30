"""All chats of a page through one connection.

Every chat keeps one answer of the server open. A browser without HTTP/2 opens at most six connections to an address, so with
nine chats nothing else would get through. So the page opens one lane with POST /controller/lane and sends the number of the lane
with each POST /controller/watch (X-Lane: lane/request). That request is answered at once, and its events come through the lane,
marked with the number of the request. hub/static/lane.js is the other end.

A lane lives as long as its connection and is never taken up again. When it breaks, every stream in it ends on both sides,
and each chat asks anew and gets its state, as after the end of a connection of its own. So nothing has to be repeated or sorted
out here. A watch without X-Lane works as before, for pages from before this was built.
"""
import io
import json
import queue
import re
import socket
import threading
import zlib

from hub.server import accepts_gzip
from hub.store import Problem

BEAT = 5  # Seconds between two signs of life. Writing is how the server notices that a page is gone.
FULL, PATIENCE = 1000, 60  # Lines that may wait for a slow page, and seconds until it counts as gone.
MARK = re.compile(r"([0-9a-f]{32})/([1-9][0-9]{0,8})")


def packs(headers):
    """Whether this browser unpacks an open answer piece by piece. Chrome and Firefox do. Safari, and so every browser on an iPhone, may hold
    small pieces back, and nobody has tried it here, so it gets the plain text."""
    return accepts_gzip(headers.get("Accept-Encoding", "")) and bool(re.search(r"\b(Chrome|Firefox)/", headers.get("User-Agent", "")))


class Packed:
    """Writes an open answer in gzip. Every piece leaves whole and at once, so none waits for the next one."""

    def __init__(self, write):
        self.out, self.gzip = write, zlib.compressobj(5, zlib.DEFLATED, 31)

    def write(self, data):
        self.out(self.gzip.compress(data)+self.gzip.flush(zlib.Z_SYNC_FLUSH))

    def end(self):
        self.out(self.gzip.flush())


class Lane:
    def __init__(self):
        self.lines, self.gone, self.closed = queue.Queue(FULL), set(), threading.Event()

    def put(self, number, **what):
        """Raises as a broken connection does, once the page no longer wants this stream."""
        line = {"id": number, **what}
        for _ in range(PATIENCE):
            if self.closed.is_set() or number in self.gone:
                raise BrokenPipeError
            try:
                return self.lines.put(line, timeout=1)
            except queue.Full:
                continue
        self.closed.set()
        raise BrokenPipeError


class Writer:
    """Stands in for the connection of one request."""
    closed = False

    def __init__(self, lane, number):
        self.lane, self.number = lane, number

    def write(self, data):
        self.lane.put(self.number, data=bytes(data).decode())
        return len(data)

    def flush(self):
        pass


class Lanes:
    def __init__(self):
        self.lock, self.open = threading.Lock(), {}

    def find(self, actor, name):
        with self.lock:
            lane = self.open.get((actor, name))
        if lane is None or lane.closed.is_set():
            raise Problem(410, "Disconnected. Result unconfirmed. Wait for reconnection.")
        return lane

    def serve(self, actor, name, write, first=0):
        """Everything for one page, until it leaves. The first line says that streams may come, and has at least so many bytes."""
        lane = Lane()
        with self.lock:
            if (actor, name) in self.open:
                raise Problem(409, "Connection in use. No new connection opened. Check the original chat.")
            self.open[actor, name] = lane
        try:
            write(b"{}".ljust(first)+b"\n")
            while not lane.closed.is_set():
                try:
                    line = json.dumps(lane.lines.get(timeout=BEAT), ensure_ascii=False).encode()
                except queue.Empty:
                    line = b""
                write(line+b"\n")
        finally:
            lane.closed.set()
            with self.lock:
                del self.open[actor, name]

    def drop(self, actor, name, number):
        lane = self.find(actor, name)
        lane.gone.add(number)
        # A drop may beat its watch or arrive after it ended. Reconnect before forgetting any unmatched drops.
        if len(lane.gone) >= FULL:
            lane.closed.set()

    def divert(self, handler, mark, work):
        """Answer the request, close its connection and let `work` go on with its answer in the lane."""
        found = MARK.fullmatch(mark)
        if not found:
            raise Problem(400, "Invalid input. Nothing submitted. Check the form entries.")
        lane, number = self.find(handler.actor, found[1]), int(found[2])
        # Read the request before it is answered: whoever sends it may stop at the answer.
        length = handler.headers.get("Content-Length", "")
        if not re.fullmatch("[0-9]{1,5}", length):
            raise Problem(400, "Invalid input. Nothing submitted. Check the form entries.")
        handler.rfile = io.BytesIO(handler.rfile.read(int(length)))
        handler.send_response(202)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        handler.wfile.flush()
        try:
            handler.connection.shutdown(socket.SHUT_WR)
        except OSError:
            pass  # It has read the answer and left at once. Its stream goes through the lane all the same.
        real = handler.wfile
        handler.wfile = Writer(lane, number)
        handler.send_response = lambda code, message=None: lane.put(number, status=code)
        handler.send_header, handler.end_headers = lambda *_: None, lambda: None
        try:
            work()
            lane.put(number, end=True)
        except BrokenPipeError:
            pass  # The page left, or no longer wants this stream.
        finally:
            handler.wfile = real
            lane.gone.discard(number)
