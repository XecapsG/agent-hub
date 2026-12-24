"""Hand one short recording to the local recognizer and return its words. Nothing is kept."""
import base64
import binascii
import json
import math
from pathlib import Path
import re
import socket
import struct

from hub import machine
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

# Words that the recognizer keeps hearing wrong here, from `heard` in config/hub.json: a pattern and what was meant.
MEANT = [(re.compile(heard), word) for heard, word in SETTINGS.get("heard", [])]


# A hesitation in English speech comes back as a Chinese sound, with Chinese marks around it.
HUM = re.compile("[\u55ef\u5443\u554a\u54e6\u5662\u5509\u8bf6]+[\uff0c\u3002\u3001,.]?\\s*")
# By number, because the public copy turns every string that is one Chinese mark into an English one.
MARKS = {0xff0c: ", ", 0x3002: ". ", 0xff1f: "? ", 0xff01: "! ", 0xff1b: "; ", 0xff1a: ": "}


def english(text):
    """English speech without those sounds, with English marks. Everything else stays as it is."""
    bare = HUM.sub("", text)
    if re.search(r"[\u3400-\u9fff]", bare) or len(re.findall("[A-Za-z]+", bare)) < 3:
        return text
    return re.sub(r"\s+", " ", bare.translate(MARKS)).strip()


def spoken(text):
    """Drop the instruction when the recognizer repeats it. It does that for silence and for bare noise."""
    text = "".join(s for s in re.split(r"(?<=\.)(?= )", text) if not any(part in s for part in FRAME)).strip()
    found = [t for t in re.split(r"[,.\s]*,[,.\s]*", text) if t]
    listed = [t for t in found if t in TERMS.split(", ")]
    if len(listed) >= 6 and len(listed) >= .8*len(found):
        return ""
    for heard, word in MEANT:
        text = re.sub(r" (?=\W|$)", "", heard.sub(word, text)) if heard.search(text) else text
    return english(text)


def decode(audio):
    try:
        pcm = base64.b64decode(audio, validate=True)
    except (binascii.Error, ValueError):
        raise Problem(400, "The recording has the wrong format. Please record it again.") from None
    require(0 < len(pcm) <= LIMIT and len(pcm) % 2 == 0, "The recording has the wrong format. Please record it again.")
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
        raise Problem(503, "Speech recognition on this server does not respond. Please try again later.") from None


REPORT = {"outcome": str, "device": str, "seconds": (int, float), "peak": (int, float), "frames": int, "pieces": int,
          "inputs": int, "muted": bool, "switched": bool, "known": bool, "held": int, "english": str}


def report(fields):
    """One log line about a recording: numbers and the microphone's name, never words or sound."""
    require(isinstance(fields, dict))
    fields = {"english": "unknown", **fields}  # A page that was opened before this field came.
    require(fields.keys() == REPORT.keys())
    for key, kind in REPORT.items():
        value = fields[key]
        require(isinstance(value, kind) and (kind is bool or not isinstance(value, bool)))
        require(isinstance(value, str) or math.isfinite(value) and 0 <= value < 100000)
    require(all(re.fullmatch(r"[a-zA-Z-]{1,40}", fields[key]) for key in ("outcome", "english")) and len(fields["device"]) <= 80)
    device = "".join(c if c.isprintable() else " " for c in fields["device"])
    return json.dumps({**fields, "device": device}, ensure_ascii=False, sort_keys=True)
