"""Small RFC 6455 client for the owner's local Codex app-server only."""
import base64
import hashlib
import json
import os
import select
from collections import deque
import socket
import stat
import struct
import time
from contextlib import contextmanager
from pathlib import Path

from hub import machine
from hub.names import SLUG

SOCKET = Path.home()/".codex/app-server-control/app-server-control.sock"
LIMIT = 16 * 1024 * 1024


@contextmanager
def connect(*, experimental=False):
    if not machine.SOCKETS:
        raise FileNotFoundError("no app-server here")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(str(SOCKET))
        uid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != os.getuid() or SOCKET.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise OSError("unsafe control socket")
        with sock.makefile("rb", buffering=0) as reader:
            client = Client(sock, reader)
            client.handshake()
            client.call("initialize", {"clientInfo": {"name": SLUG+"_controller", "version": "2"},
                                       "capabilities": {"experimentalApi": experimental}})
            client.send({"method": "initialized"})
            yield client


class Refused(OSError):
    """Codex answered with an error: what was asked did not happen."""


class Client:
    patience = None  # Seconds one call may take, if the usual few are not enough.

    def __init__(self, sock, reader):
        self.sock = sock
        self.reader = reader
        self.serial = 0
        self.deadline = None
        self.capture = False
        self.pending = deque(maxlen=1024)

    def handshake(self):
        key = base64.b64encode(os.urandom(16))
        self.sock.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\n"
                          b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                          b"Sec-WebSocket-Key: " + key + b"\r\n\r\n")
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        if not self.reader.readline(1024).startswith(b"HTTP/1.1 101 "):
            raise OSError("upgrade rejected")
        headers = {}
        for _ in range(40):
            line = self.reader.readline(4096)
            if line == b"\r\n":
                break
            name, _, value = line.partition(b":")
            headers[name.lower()] = value.strip()
        else:
            raise OSError("invalid headers")
        if headers.get(b"sec-websocket-accept") != accept or headers.get(b"upgrade", b"").lower() != b"websocket":
            raise OSError("invalid handshake")

    def send(self, obj):
        self.frame(1, json.dumps(obj, ensure_ascii=False).encode())

    def limit_wait(self):
        """One call has one deadline, including pongs and partial frames."""
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.sock.settimeout(left)

    def frame(self, opcode, data):
        n = len(data)
        if n < 126:
            size = bytes([n | 128])
        elif n < 65536:
            size = b"\xfe" + struct.pack("!H", n)
        else:
            size = b"\xff" + struct.pack("!Q", n)
        mask = os.urandom(4)
        masked = bytearray(data)
        for i, key in enumerate(mask):
            masked[i::4] = data[i::4].translate(bytes(n ^ key for n in range(256)))
        self.limit_wait()
        self.sock.sendall(bytes([128 | opcode]) + size + mask + masked)

    def read(self, length):
        data = bytearray()
        while len(data) < length:
            self.limit_wait()
            chunk = self.reader.read(length - len(data))
            if not chunk:
                raise OSError("disconnected")
            data.extend(chunk)
        return bytes(data)

    def next_event(self, timeout):
        if self.pending:
            return self.pending.popleft()
        deadline = time.monotonic() + timeout
        while True:
            if not select.select([self.sock], [], [], max(0, deadline - time.monotonic()))[0]:
                return None
            if (event := self.receive(wait=False)) is not None:
                return event
            if time.monotonic() >= deadline:
                return None

    def receive(self, wait=True):
        data = bytearray()
        first = True
        while True:
            flags, size = self.read(2)
            opcode = flags & 15
            if flags & 112 or size & 128 or opcode == 8:
                raise OSError("closed or invalid frame")
            if opcode in (9, 10):
                if size > 125 or not flags & 128:
                    raise OSError("invalid control frame")
                payload = self.read(size)
                if opcode == 9:
                    self.frame(10, payload)
                if first and not wait:
                    return None
                continue
            if opcode != (1 if first else 0):
                raise OSError("expected text")
            first = False
            if size >= 126:
                size = int.from_bytes(self.read(2 if size == 126 else 8), "big")
            if len(data) + size > LIMIT:
                raise OSError("oversized message")
            data.extend(self.read(size))
            if flags & 128:
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    raise ValueError("invalid response")
                return obj

    def call(self, method, params):
        self.serial += 1
        previous = self.sock.gettimeout()
        self.deadline = time.monotonic() + (self.patience or 8)
        try:
            self.send({"method": method, "id": self.serial, "params": params})
            while True:
                msg = self.receive()
                if msg.get("id") == self.serial and "method" not in msg:
                    if isinstance(msg.get("error"), dict) and "result" not in msg:
                        raise Refused("request rejected")
                    if "error" in msg or not isinstance(msg.get("result"), dict):
                        raise ValueError("invalid response")
                    return msg["result"]
                if self.capture and "method" in msg:
                    self.pending.append(msg)
        finally:
            self.deadline = None
            self.sock.settimeout(previous)
