"""Bounded PNG, JPEG and WebP triage previews. No request opens an original image."""
import base64
from collections import OrderedDict
import ctypes
import os
import resource
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import zlib

from . import deliveries

MAGIC = b"\x89PNG\r\n\x1a\n"
MAX = 16*1024*1024


def key(space, item):
    return "triage/v2/"+space+"/"+item["pin"]


def chunk(tag, data):
    return struct.pack(">I", len(data))+tag+data+struct.pack(">I", zlib.crc32(tag+data))


def resize(data, size=512):
    if not data.startswith(MAGIC) or data[12:16] != b"IHDR" or len(data) > MAX:
        raise ValueError()
    w, h, depth, kind, compression, filtering, interlace = struct.unpack(">IIBBBBB", data[16:29])
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(kind)
    if (not channels or depth not in (8, 16) or not 0 < w <= 8192 or not 0 < h <= 8192
            or w*h > 12_000_000 or compression or filtering or interlace):
        raise ValueError()
    step = depth//8
    stride = channels*step
    length = w*stride
    encoded = bytearray()
    offset = 8
    while offset+12 <= len(data):
        n, tag = struct.unpack(">I4s", data[offset:offset+8])
        if tag == b"IDAT":
            encoded.extend(data[offset+8:offset+8+n])
        offset += n+12
    decompressor = zlib.decompressobj()
    expected = (length+1)*h
    stream = decompressor.decompress(encoded, expected+1)
    if not decompressor.eof or len(stream) != expected:
        raise ValueError()
    ratio = min(1, size/max(w, h))
    width, height = max(1, round(w*ratio)), max(1, round(h*ratio))
    rows, previous, pos = bytearray(), bytearray(length), 0
    for y in range(h):
        start = y*(length+1)
        mode = stream[start]
        line = bytearray(stream[start+1:start+length+1])
        if mode > 4:
            raise ValueError()
        if mode:
            for i in range(length):
                a, b = line[i-stride] if i >= stride else 0, previous[i]
                if mode == 4:
                    c = previous[i-stride] if i >= stride else 0
                    pa, pb, pc = abs(b-c), abs(a-c), abs(a+b-2*c)
                    delta = a if pa <= pb and pa <= pc else b if pb <= pc else c
                else:
                    delta = a if mode == 1 else b if mode == 2 else (a+b)//2
                line[i] = (line[i]+delta) & 255
        if y == pos*h//height:
            rows.append(0)
            for x in range(width):
                j = (x*w//width)*stride
                rows.extend(line[j:j+stride:step])
            pos += 1
        previous = line
    header = struct.pack(">IIBBBBB", width, height, 8, kind, 0, 0, 0)
    # The host already filtered the pixels. Reuse those rows only when no pixel changed.
    body = zlib.compress(rows, 2)
    if depth == 8 and ratio == 1:
        body = min(body, zlib.compress(stream), zlib.compress(rows), key=len)
    return MAGIC+chunk(b"IHDR", header)+chunk(b"IDAT", body)+chunk(b"IEND", b"")


def host_preview(data, size=512):
    """Use the host image thumbnailer, with anonymous in-memory files only."""
    source = os.memfd_create("source")
    try:
        output = os.memfd_create("preview")
        try:
            if os.write(source, data) != len(data):
                raise ValueError()
            os.lseek(source, 0, os.SEEK_SET)
            subprocess.run(["/usr/bin/gdk-pixbuf-thumbnailer", "-s", str(size),
                            f"/proc/self/fd/{source}", f"/proc/self/fd/{output}"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           pass_fds=(source, output), timeout=12, check=True,
                           env={"LANG": "C", "PATH": "/usr/bin", "HOME": "/nonexistent"})
            preview = os.pread(output, 2*1024*1024, 0)
            # Re-encode the thumbnail. Drop metadata and enforce the same size limits.
            if not preview.startswith(MAGIC) or max(struct.unpack(">II", preview[16:24])) > size:
                raise ValueError()
            return resize(preview, size)
        finally:
            os.close(output)
    finally:
        os.close(source)


def png_preview(data):
    """The host thumbnailer averages the pixels and is ten times faster. resize() picks single pixels and needs no program."""
    if len(data) < 29 or not data.startswith(MAGIC) or data[12:16] != b"IHDR":
        raise ValueError()
    w, h, depth, kind, compression, filtering, interlace = struct.unpack(">IIBBBBB", data[16:29])
    if not 0 < w <= 8192 or not 0 < h <= 8192 or w*h > 12_000_000 or compression or filtering:
        raise ValueError()
    if max(w, h) > 512 or kind not in (0, 2, 4, 6) or depth not in (8, 16) or interlace:
        try:
            return host_preview(data, min(512, max(w, h)))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return resize(data)


def webp_preview(data):
    """Decode a bounded WebP through the installed system codec in the worker only."""
    webp = ctypes.CDLL("libwebp.so.7")
    webp.WebPGetInfo.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                                 ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    webp.WebPGetInfo.restype = ctypes.c_int
    webp.WebPDecodeRGBAInto.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.c_int]
    webp.WebPDecodeRGBAInto.restype = ctypes.c_void_p
    x, y = ctypes.c_int(), ctypes.c_int()
    if not webp.WebPGetInfo(data, len(data), ctypes.byref(x), ctypes.byref(y)):
        raise ValueError()
    w, h = x.value, y.value
    if not 0 < w <= 8192 or not 0 < h <= 8192 or w*h > 12_000_000:
        raise ValueError()
    rgba = ctypes.create_string_buffer(w*h*4)
    if not webp.WebPDecodeRGBAInto(data, len(data), rgba, len(rgba), w*4):
        raise ValueError()
    # The same way as every other picture: a plain PNG of it, made smaller.
    view, rows = memoryview(rgba), bytearray()
    for start in range(0, w*h*4, w*4):
        rows.append(0)
        rows += view[start:start+w*4]
    header = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return png_preview(MAGIC+chunk(b"IHDR", header)+chunk(b"IDAT", zlib.compress(rows, 0))+chunk(b"IEND", b""))


def preview_name(row):
    def registered_preview(name):
        stem = Path(name).stem.lower().replace("-", "_").split("_")
        return bool(set(stem) & {"thumb", "thumbnail", "preview", "512"})
    candidates = [name for name in row.get("evidence", row["files"])
                  if Path(name).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    return next((name for name in candidates if registered_preview(name)), candidates[0] if candidates else None)


def encode(data):
    if len(data) > MAX:
        raise ValueError()
    job = subprocess.run(["/usr/bin/nice", "-n", "15", "/usr/bin/ionice", "-c", "3",
                          "/usr/bin/python3", "-IB", "-c",
                          "import sys;sys.path.insert(0,'.');from hub.thumbnails import main;main()"],
                         cwd=Path(__file__).resolve().parent.parent, input=data, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, check=True, timeout=35,
                         env={"LANG": "C.UTF-8", "PATH": "/usr/bin", "HOME": "/nonexistent"})
    if not job.stdout.startswith(MAGIC) or max(struct.unpack(">II", job.stdout[16:24])) > 512:
        raise ValueError()
    return job.stdout


# Small pictures of the conversations, by the content of the file, so a changed file gets a new one. They stay in memory: a row in the
# database would need its only writer, for something that takes half a second to make again. 48 MB are about 150 pictures.
KEPT, AGAIN = 48*1024*1024, 600
kept, making, watch, slots = OrderedDict(), {}, threading.Lock(), threading.Semaphore(2)


def small(data):
    """The preview of this picture, or None. Requests for the same picture wait for one worker, and no more than two workers run."""
    name = sha256(data).digest()
    with watch:
        at, preview = kept.get(name, (0, None))
        if preview or at and time.monotonic()-at < AGAIN:
            kept.move_to_end(name)
            return preview
        done = making.get(name)
        mine = done is None
        if mine:
            done = making[name] = threading.Event()
    if not mine:
        done.wait(90)
        with watch:
            return kept.get(name, (0, None))[1]
    preview = None
    try:
        with slots:
            preview = encode(data)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # Not asked for again for a while.
    finally:
        with watch:
            kept[name] = time.monotonic(), preview
            while len(kept) > 1024 or sum(len(p or b"") for _, p in kept.values()) > KEPT:
                kept.popitem(last=False)
            del making[name]
        done.set()
    return preview


def collect(store, cfg, stop):
    from controller.media import local_file
    from .collaboration import root_for
    from .store import Problem
    from .extras import coded
    for space, project in coded().items():
        try:
            root = root_for(cfg, space)
            records, _ = project.submitted(root)
        except (Problem, OSError, ValueError, KeyError, TypeError):
            continue
        for row in reversed(records):
            if stop.is_set():
                return
            item = deliveries.receipt(space, row)
            if not item:
                continue
            name = preview_name(row)
            if not name:
                continue
            cache = key(space, item)
            last, kept = store.cached(cache)
            if last and (kept or time.time()-last < 3600):
                continue
            try:
                _, data = local_file(root, Path(name))
                if sha256(data).hexdigest() != row["files"][name]:
                    continue
                preview = base64.b64encode(encode(data)).decode("ascii")
            except (OSError, ValueError, subprocess.SubprocessError):
                preview = None
            store.cache_put(cache, time.time(), preview)


def main():
    from controller.media import mime
    resource.setrlimit(resource.RLIMIT_AS, (384*1024**2, 384*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (30, 31))
    # Files in memory only: a decoded picture of 12 million pixels is the largest.
    resource.setrlimit(resource.RLIMIT_FSIZE, (64*1024**2, 64*1024**2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    data = sys.stdin.buffer.read(MAX+1)
    if len(data) > MAX:
        raise ValueError()
    convert = {"image/png": png_preview, "image/jpeg": host_preview, "image/webp": webp_preview}
    sys.stdout.buffer.write(convert[mime(data)](data))
