"""Hand one short recording to the local recognizer and return its words. Nothing is kept."""
import base64
import binascii
import json
import math
import re
import socket
import sqlite3
import struct

from hub import machine, providers, targets
from hub.names import BRAND, RUN, SETTINGS
from hub.store import Problem, require
from hub.targets import BUILT_IN

SOCKET = RUN/"speech.sock"
LIMIT = 30*16000*2  # 30 seconds of 16 kHz mono 16-bit audio
# Names the owner says often. This biases spelling only.
NAMES = dict.fromkeys((BRAND, *(t.title for t in BUILT_IN.values() if t.kind == "controller")))
TERMS = (", ".join(NAMES)+", Claude, Opus, Codex, Gemini, Agent, Tailscale, "
         "prompt, approval, sudo, controller, reasoning effort, Sonnet, Haiku, DeepSeek, "
         "GitHub, token, CPU, GPU")
# In front of the list of terms. For another spoken language write this sentence in that language.
PROMPT = "This is a dictation with product names and technical terms, for example: "+TERMS+". Such terms keep their usual spelling."
FRAME = [part for part in re.split("[,.:] ?", PROMPT.replace(TERMS, "")) if len(part) > 3]
# The English prompt also contains a phrase people use in ordinary dictation.
FRAME = [part for part in FRAME if part != "for example"]

# Each heard pattern has a replacement, null to keep a literal, or a map of sounds
# to registered names. A map also accepts differences in case and word breaks.
MEANT = [(re.compile(heard), word) for heard, word in SETTINGS.get("heard", [])]
AFTER = re.compile(r"[,;)\]}\uff0c\u3002\uff01\uff1f\uff1b\uff1a\u3001\uff09\u3011\u300b\u300d\u300f\u3009\u201d\u2019\u2026]|[.!?:](?![A-Za-z0-9_/=-])|'(?:(?![\w*/.$~-])|(?:s|t|re|ve|ll|d|m)(?!')\b)|$")


# A hesitation in English speech comes back as a Chinese sound, with Chinese marks around it.
HUM = re.compile("(?:^|(?<=[\uff0c\u3002\u3001,.]))( *)[\u55ef\u5443\u554a\u54e6\u5662\u5509\u8bf6]+[\uff0c\u3002\u3001,.] *")
# By number, because the public copy turns every string that is one Chinese mark into an English one.
MARKS = {0xff0c: ", ", 0x3002: ". ", 0xff1f: "? ", 0xff01: "! ", 0xff1b: "; ", 0xff1a: ": "}


def english(text):
    """English speech without those sounds, with English marks. Everything else stays as it is."""
    bare = HUM.sub(r"\1", text)
    if bare == text or re.search(r"[\u3400-\u9fff]", bare) or len(re.findall("[A-Za-z]+", bare)) < 3:
        return text
    return re.sub(r"[\uff0c\u3002\uff1f\uff01\uff1b\uff1a] ?", lambda m: MARKS[ord(m[0][0])], bare).rstrip()


def spellings():
    """Only display labels. Skip a busy registry rather than delaying a preview."""
    try:
        added = targets.TARGETS.added(wait=False)
    except (OSError, sqlite3.Error):
        return {}
    spaces = [t for t in (*BUILT_IN.values(), *added.values()) if t.kind == "controller" and t.ready]
    names = [t.title for t in spaces] + [t.short for t in spaces if t.short.isupper()]
    names.extend(SETTINGS["ledger"].values())
    names.extend(p.called for p in providers.PROVIDERS)
    names.extend(p.name for p in providers.PROVIDERS)
    table = {}
    for name in names:
        if re.fullmatch("[A-Za-z][A-Za-z0-9 ]{2,39}", name):
            key = name.lower().replace(" ", "")
            if table.setdefault(key, name) != name:
                table[key] = None  # Two possible spellings. Keep what we heard.
    return table


def registered(names, aliases):
    def replace(match):
        key = match[0].lower().replace(" ", "")
        name = names.get(key if key in names else aliases.get(key))
        if name and not match[0].isascii():
            return " "+name+" "
        return name or match[0]
    return replace


def reword(heard, word, text):
    """Replace one misheard pattern and drop only stray spaces at each match."""
    out, at, gap = "", 0, False

    def closes(tail):
        return bool(AFTER.match(tail)) or tail.startswith('"') and out.count('"') % 2 == 1

    def add(piece, end=False):
        nonlocal out, gap
        if gap:
            if not out:
                piece = piece[1:] if piece.startswith(" ") else piece
            elif out.endswith(" "):
                if piece.startswith(" "):
                    piece = piece[1:]
                elif (piece or end) and closes(piece):
                    out = out[:-1]
        out += piece
        if piece:
            gap = False

    for m in heard.finditer(text):
        add(text[at:m.start()])
        put = word(m) if callable(word) else m.expand(word)
        if put.startswith(" ") and (not out or out.endswith(" ")):
            put = put[1:]
        if out.endswith(" ") and put and closes(put + text[m.end():m.end()+4]):
            out = out[:-1]
        out += put
        at, gap = m.end(), not put or put.endswith(" ")
    add(text[at:], True)
    return out


def spoken(text):
    """Discard prompt echoes from noise, then repair only the local recognizer's draft."""
    def echo(sentence):
        s = sentence.strip().replace(chr(0xff0c), ", ")
        prompt = PROMPT.replace(chr(0xff0c), ", ")
        return (s.rstrip(".\u3002") in FRAME or s.startswith(prompt.partition(TERMS)[0])
                or len(s) >= len(FRAME[0]) and prompt.startswith(s))

    if any(part in text for part in FRAME):
        kept = "".join(s for s in re.split(r"(?<=\.)(?= )", text) if not echo(s))
        # The closing spelling instruction can also follow a real request.
        if kept != text and (not kept.strip() or any(part in text for part in FRAME[:-1])):
            text = kept.strip()
    found = [t.strip() for t in re.split(r",", text.rstrip(".")) if t.strip()]
    # Only a run in prompt order is evidence of an echo.
    if len(found) >= 6 and f", {', '.join(found)}, " in f", {TERMS}, ":
        return ""
    names = None
    for heard, word in MEANT:
        if not heard.search(text):
            continue
        if word is None:
            return text
        if isinstance(word, dict):
            if names is None:
                names = spellings()
            word = registered(names, word)
        text = reword(heard, word, text)
    return english(text)


def decode(audio):
    try:
        pcm = base64.b64decode(audio, validate=True)
    except (binascii.Error, ValueError):
        raise Problem(400, "Recording format unsupported. No text added. Record again.") from None
    require(0 < len(pcm) <= LIMIT and len(pcm) % 2 == 0, "Recording format unsupported. No text added. Record again.")
    return pcm


def transcribe(audio, path=None):
    require("speech" not in machine.LACKS, machine.LACKS.get("speech"))
    pcm = decode(audio)
    try:
        with socket.socket(socket.AF_UNIX) as link:
            link.settimeout(20)
            link.connect(str(path or SOCKET))
            link.sendall(struct.pack(">I", len(pcm))+pcm)
            line = b""
            while not line.endswith(b"\n"):
                part = link.recv(65536)
                if not part or len(line) > 200000:
                    raise ConnectionError("no answer")
                line += part
        text = json.loads(line)["text"]
        if not isinstance(text, str):
            raise ValueError("no text")
        return spoken(text)
    except (OSError, ValueError, KeyError, TypeError):
        raise Problem(503, "Speech recognition did not respond. No text added. Try again later.") from None


# 0 other or old page, 1 empty final, 2 short final, 3 input lost, 4 loop, 5 full, 6 cancelled.
REPORT = {"reason": int, "outcome": str, "device": str, "seconds": (int, float), "peak": (int, float), "frames": int, "pieces": int,
          "inputs": int, "muted": bool, "switched": bool, "known": bool, "held": int, "english": str}


def report(fields):
    """One log line about a recording: numbers and the microphone's name, never words or sound."""
    require(isinstance(fields, dict))
    fields = {"reason": 0, "english": "unknown", **fields}  # A page that was opened before this field came.
    require(fields.keys() == REPORT.keys())
    for key, kind in REPORT.items():
        value = fields[key]
        require(isinstance(value, kind) and (kind is bool or not isinstance(value, bool)))
        require(isinstance(value, str) or math.isfinite(value) and 0 <= value < 100000)
    require(fields["reason"] <= 6)
    require(all(re.fullmatch(r"[a-zA-Z-]{1,40}", fields[key]) for key in ("outcome", "english")) and len(fields["device"]) <= 80)
    device = "".join(c if c.isprintable() else " " for c in fields["device"])
    return json.dumps({**fields, "device": device}, ensure_ascii=False, sort_keys=True)
