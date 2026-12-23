"""Owner chat attachments. A browser cannot submit a server path or a fetch URL."""
import base64
import binascii
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
from urllib.parse import unquote

from hub.store import Problem

MIB = 1024 * 1024
MAX_INPUT = 3 * MIB
MAX_FILE = 8 * MIB
MAX_MODEL = 384 * MIB
HEAD = 128 * 1024
RASTER = {".png":"image/png", ".jpg":"image/jpeg", ".jpeg":"image/jpeg", ".webp":"image/webp"}
# Sound and film in an answer. The kind that is sent comes from this table, and the file only has to fit it.
PLAYED = {".mp3":("audio","audio/mpeg"), ".m4a":("audio","audio/mp4"), ".wav":("audio","audio/wav"),
          ".mp4":("video","video/mp4"), ".webm":("video","video/webm")}
MAX_PLAYED = 400 * MIB
TEXT = {".txt",".md",".html",".htm"}
PUBLIC_DIRS = {"docs","out","art","artifacts","reports","public","assets","screenshots",
               "references","test-results","dist","prototypes","concept"}
BLOCKED = re.compile(r"(?i)(?:^\.|credential|password|secret|token|api[-_]?key|private|auth\.json|^id_rsa|^node_modules$)")
LINK = re.compile(r'!?\[[^\]\n]{0,512}\]\(([^()\n]{1,2048})\)')


def mime(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def size(head):
    """Width and height from the first bytes of a picture, the way it is shown, or None."""
    try:
        kind = mime(head)
        if kind == "image/png":
            return struct.unpack(">II", head[16:24])
        if kind == "image/webp" and len(head) >= 30:
            number = lambda start, count: int.from_bytes(head[start:start+count], "little")
            return {b"VP8X": lambda: (number(24, 3)+1, number(27, 3)+1), b"VP8 ": lambda: (number(26, 2) & 0x3fff, number(28, 2) & 0x3fff),
                    b"VP8L": lambda: ((number(21, 4) & 0x3fff)+1, (number(21, 4) >> 14 & 0x3fff)+1)}[head[12:16]]()
        at, turned = 2, False
        while kind and head[at] == 0xff:
            marker, length = struct.unpack(">BH", head[at+1:at+4])
            if marker in range(0xc0, 0xd0) and marker not in (0xc4, 0xc8, 0xcc):
                high, wide = struct.unpack(">HH", head[at+5:at+9])
                return (high, wide) if turned else (wide, high)
            if marker == 0xe1 and head[at+4:at+10] == b"Exif\0\0":
                # A camera held upright writes a lying picture and a mark to turn it.
                exif = head[at+10:at+2+length]
                order = "<" if exif[:2] == b"II" else ">"
                first, = struct.unpack(order+"I", exif[4:8])
                for i in range(struct.unpack(order+"H", exif[first:first+2])[0]):
                    tag, _, _, value = struct.unpack(order+"HHIH", exif[first+2+12*i:first+12+12*i])
                    turned = turned or tag == 0x112 and 5 <= value <= 8
            at += 2+length
    except (IndexError, KeyError, struct.error):
        pass
    return None


def measured(info, head):
    """What the page needs to keep a place for this picture before it has it."""
    found = size(head) if head else None
    return {**info, "width": found[0], "height": found[1]} if found and min(found) > 0 else info


def begins(head, ext):
    """Whether these first bytes belong to a sound or film with this ending."""
    if ext == ".mp3":
        # The last bits: a known version and layer, and neither a bit rate nor a sampling rate that does not exist.
        return head[:3] == b"ID3" or (len(head) > 2 and head[0] == 0xff and head[1] >> 5 == 7 and head[1] >> 3 & 3 != 1
                                      and head[1] >> 1 & 3 != 0 and head[2] >> 4 != 15 and head[2] >> 2 & 3 != 3)
    if ext == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".webm":
        return head[:4] == b"\x1a\x45\xdf\xa3"
    return ext in (".m4a", ".mp4") and head[4:8] == b"ftyp"


def played(root, path):
    """An open sound or film, its type, and a mark that changes with the file. It can be 400 MB, so it is never held in memory."""
    f = opened(root, path, MAX_PLAYED)
    try:
        ext = path.suffix.lower()
        if not begins(f.read(12), ext):
            raise ValueError("not a sound or film")
        f.seek(0)
        info = os.fstat(f.fileno())
        return f, PLAYED[ext][1], f"{info.st_size:x}-{info.st_mtime_ns:x}"
    except BaseException:
        f.close()
        raise


def described(info, source, root):
    """One file of a message. One that is no longer there says so at once. Sound and film get a mark if they can be played."""
    if not (info.get("image") or info.get("play")) or not isinstance(source, Path):
        return info
    try:
        if info.get("play"):
            f, _, mark = played(root, source)
            f.close()
            return {**info, "mark": mark}
        with opened(root, source) as f:
            return measured(info, f.read(HEAD))
    except FileNotFoundError:
        return {**info, "gone": True}
    except (OSError, ValueError):
        return info


def inline(url):
    header, _, encoded = url.partition(",")
    if header not in {"data:"+kind+";base64" for kind in RASTER.values()}:
        raise ValueError("unsupported format")
    data = base64.b64decode(encoded, validate=True)
    if not data or len(data)>MAX_FILE or mime(data)!=header[5:-7]:
        raise ValueError("invalid image")
    return data


def validate(images):
    if not isinstance(images,list) or len(images)>4:
        raise Problem(400,"You can choose up to 4 pictures.")
    total=0
    for image in images:
        try:
            if not isinstance(image,str):
                raise ValueError()
            total+=len(inline(image))
        except (ValueError,binascii.Error):
            raise Problem(400,"Please use a valid PNG, JPEG or WebP picture.") from None
    if total>MAX_INPUT:
        raise Problem(413,"The pictures are over 3 MiB together. Please send fewer.")


def relative(link,root, *, model=False, play=False):
    if not link or "\\" in link or "?" in link or "://" in link:
        return None
    raw=unquote(link.split("#",1)[0])
    if raw.startswith("sandbox:"):
        raw=raw[8:]
    raw=re.sub(r":\d+(?::\d+)?$","",raw)
    if any(ord(c)<32 for c in raw) or ":" in raw:
        return None
    path=Path(raw)
    if path.is_absolute():
        if not path.is_relative_to(root):
            return None
        path=path.relative_to(root)
    if not path.parts or any(BLOCKED.search(p) for p in path.parts):
        return None
    if path.parts[0] not in PUBLIC_DIRS and not (len(path.parts)==1 and path.name=="README.md"):
        return None
    if path.suffix.lower() not in ({".glb"} if model else RASTER.keys() | TEXT | (PLAYED.keys() if play else set())):
        return None
    return path


def opened(root,path,limit=None):
    """Open one regular file. Reopen every component without following links, including the leaf."""
    flags=os.O_RDONLY|os.O_NOFOLLOW
    fd=os.open(root,flags|os.O_DIRECTORY)
    try:
        for part in path.parts[:-1]:
            nxt=os.open(part,flags|os.O_DIRECTORY,dir_fd=fd)
            os.close(fd)
            fd=nxt
        file_fd=os.open(path.name,flags|os.O_NONBLOCK,dir_fd=fd)
    finally:
        os.close(fd)
    f=os.fdopen(file_fd,"rb")
    st=os.fstat(file_fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or limit is not None and st.st_size>limit:
        f.close()
        raise ValueError("file unavailable")
    return f


def checksum(f):
    """SHA-256 of an open file that nobody writes to meanwhile."""
    before=os.fstat(f.fileno())
    f.seek(0)
    found=hashlib.file_digest(f,"sha256").hexdigest()
    after=os.fstat(f.fileno())
    if (before.st_ctime_ns,before.st_size)!=(after.st_ctime_ns,after.st_size):
        raise ValueError("file is changing")
    return found


def model_file(root,path,digest):
    """An open model whose bytes match their registered hash. It can be 384 MB, so it is never held in memory."""
    f=opened(root,path,MAX_MODEL)
    try:
        head=f.read(12)
        if (path.suffix.lower()!=".glb" or head[:8]!=b"glTF\x02\x00\x00\x00"
                or int.from_bytes(head[8:],"little")!=os.fstat(f.fileno()).st_size
                or not digest or not checksum(f).startswith(digest)):
            raise ValueError("model unavailable")
        f.seek(0)
        return "model/gltf-binary",f
    except BaseException:
        f.close()
        raise


def local_file(root,path):
    with opened(root,path,MAX_FILE) as f:
        data=f.read(MAX_FILE+1)
    if len(data)>MAX_FILE:
        raise ValueError("file too large")
    ext=path.suffix.lower()
    if ext in TEXT:
        if b"\0" in data or len(data)>2*MIB:
            raise ValueError("not a document")
        data.decode("utf-8")
        return "text/plain",data
    if not mime(data) or mime(data)!=RASTER.get(ext):
        raise ValueError("image type mismatch")
    return mime(data),data


def sources(item,root,play=False):
    """The files of a message. `play`: also sound and film, for a chat whose messages the Hub itself keeps."""
    kind=item.get("type")
    if kind=="agentMessage":
        for link in dict.fromkeys(LINK.findall(item.get("text",""))):
            path=relative(link,root,play=play)
            if path:
                ext=path.suffix.lower()
                yield {"link":link,"name":path.name,"image":ext in RASTER,**({"play":PLAYED[ext][0]} if ext in PLAYED else {})},path
    elif kind=="userMessage":
        for part in item.get("content",[]):
            url=part.get("url")
            if part.get("type")=="image" and isinstance(url,str) and url.startswith("data:image/"):
                yield {"name":"Picture","image":True},url
    elif kind=="imageGeneration" and item.get("status")=="completed":
        raw=item.get("result")
        if isinstance(raw,str) and raw:
            yield {"name":"Generated picture","image":True},raw if raw.startswith("data:") else "data:image/png;base64,"+raw


def fetch(client,thread,reference,root):
    from .feed import _items
    turn,ident,index=reference
    for item in _items(client,thread,turn):
        if item.get("id")!=ident:
            continue
        for n,(meta,src) in enumerate(sources(item,root)):
            if n!=index:
                continue
            if isinstance(src,Path):
                kind,data=local_file(root,src)
            else:
                data=inline(src)
                kind=mime(data)
            return {"mime":kind,"content":base64.b64encode(data).decode("ascii")}
        break
    raise ValueError("attachment unavailable")
