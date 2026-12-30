"""The demo as a folder of plain files that needs no server: bin/hub demo --export FOLDER

The real demo is asked for all its answers in both languages, see record.py. demo/page/alone.js gives them to the page again. Any
place that hands out files can serve the folder, also below another address, because every address in it is relative.

With --figures the characters of this server come along: their faces, the helper and the wallpapers with them. Without it the page has
simple drawn faces, as the public copy has. The two folders differ in nothing else. LICENSE-PICTURES.md says why this matters."""
import base64
from concurrent.futures import ThreadPoolExecutor
import ctypes
import ctypes.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from hub import machine, providers
from . import record

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT/"hub/static"
PAGE = Path(__file__).resolve().parent/"page"
LANGUAGES = ("zh", "en")
# The wallpapers that go along, both shapes of each. Landscapes hold no figure.
LANDSCAPES = ("salt-mirror", "lava-aurora", "dunes-river", "agate-river", "ink-gold", "mountain-break")
# These only with --figures. The first three show nobody, but nobody knows where they come from.
OLDER = ("sky-city", "star-sea", "ink-moon-palace")
WITH_FIGURES = ("whale-window", "tide-lantern", "star-tide", "astra-critical-line", "dragon-line-b", "star-hill", "storybook", "glow-forest")
# What hangs in each workspace at the start.
WALLS = {"host": "salt-mirror", "weather": "lava-aurora", "journal": "ink-gold", "pixel": "agate-river"}
ABOUT = {"title": "Agent Hub · Demo",
         "search": "An interactive demo of a dashboard for running AI agents on your own computer. Several projects, their chats, tasks, reports and usage are shown on one page. "
                   "All projects, messages and numbers are invented. The page works in Chinese and English."}
# Movements that the helper can do without, because the number of files is limited: she stays in her place, and a still picture or a
# small turn of it stands for the others.
NOT_MOVED = ("walk", "error", "dizzy", "pout", "shy", "giggle")
LEFT_OUT = {"403.html", "403.css", "login.html", "login.css", "login.js", "app.js", "targets.js", "lane.js"}
FILES, SIZE = 256, 64*2**20  # What one publication can hold.


# ---- texts and numbers that move with the clock

def told(first, later, samples, zero, path, waves, seen):
    """One document as alone.js reads it: values that depend on the time become marked texts. `later` is the same story a week later."""
    def leaf(value, week, row):
        away = record.seconds(value)
        if away is not None and abs(away/(1000 if away > 1e11 else 1)-zero) < 400*record.DAY:
            scale = 1000 if away > 1e11 else 1
            steps = [record.seconds(v) for v in row]
            if all(s is not None and abs((s-away)/scale-10*n) < .01 for n, s in enumerate(steps, 1)):
                seen["n"].add(value)
                return record.moment(value, "n", zero)
            if week == value and all(v == value for v in row):
                seen["x"].add(value)  # A size or a count that only looks like a time.
                return value
            if any(s != away for s in steps):
                return wave(value, row)
            if record.seconds(week) is None or abs((record.seconds(week)-away)/scale-7*record.DAY) > .01:
                raise ValueError(f"{path}: {value} stands for a time and does not move with the story")
            seen["b"].add(value)
            return record.moment(value, "b", zero)
        return wave(value, row) if any(v != value for v in row) else value

    def wave(value, row):
        waves.append([record.moment(v, "b", zero) or v for v in (value, *row)])
        return f"{record.MARK}w{len(waves)-1}"

    def both(value, week, row, place):
        if isinstance(value, dict):
            if any(set(v) != set(value) for v in (week, *row)):
                raise ValueError(f"{place}: other fields after some seconds")
            if any(re.fullmatch(r"1\d{9}", k) for k in value):
                raise ValueError(f"{place}: a time as the name of a field")
            return {k: both(value[k], week[k], [v[k] for v in row], f"{place}.{k}") for k in value}
        if isinstance(value, list):
            if len(week) != len(value):
                raise ValueError(f"{place}: another length in another week")
            if any(len(v) != len(value) for v in row):
                row = [value]*len(row)  # A curve that grows by a point now and then. The page keeps the one of the beginning.
            return [both(v, week[i], [r[i] for r in row], f"{place}[{i}]") for i, v in enumerate(value)]
        return leaf(value, week, row)
    return both(first, later, samples, path)


def played(value, zero, seen):
    """The same for what an action brought. A time that is new belongs to the moment of the click."""
    def leaf(item, _):
        if item in seen["x"]:
            return item
        kind = "t"
        if item in seen["b"] and item not in seen["n"]:
            kind = "b"
        elif item in seen["n"] and abs(record.seconds(item)/(1000 if record.seconds(item) > 1e11 else 1)-zero) > 1:
            kind = "n"
        return record.moment(item, kind, zero) or item
    return record.walk(value, leaf)


def told_all(whole, probe):
    """The recording of one language, split into what the page needs at once and what it needs after a click."""
    zero, waves, seen = whole["zero"], [], {"b": set(), "n": set(), "x": set()}
    docs = {name: told(doc, probe["docs"][name], [s[name] for s in whole["samples"]], zero, name, waves, seen) for name, doc in whole["docs"].items()}
    if any(isinstance(value, str) for value in seen["x"]):
        raise ValueError(f"dates that do not move with the story: {seen['x']}")
    first = {"zero": record.time.strftime("%Y-%m-%dT%H:%M", record.time.localtime(zero)), "docs": docs, "waves": waves, "following": whole["following"], "known": whole["known"],
             "story": played(whole["story"], zero, seen), "busy": whole["busy"], "assets": whole["assets"], "targets": whole["docs"]["targets"], "say": whole["say"], "defaults": whole["defaults"]}
    return first, played({"actions": whole["actions"], "sooner": whole["sooner"]}, zero, seen)


# ---- the files

def relative(text):
    """Addresses from the root of the server become addresses beside the page."""
    return re.sub(r'(["\'`(=])/((?:img|films|client)/|[\w-]+\.(?:css|js|png|webmanifest)\b)', r"\1\2", text)


def order(script, scripts):
    """All parts that a script brings, so that the browser can ask for them at once."""
    found, todo = [], [script]
    while todo:
        name = todo.pop(0)
        if name in found:
            continue
        found.append(name)
        todo += re.findall(r'(?:from|import)\s*"\./([\w-]+\.js)"', scripts[name])
    return found


def lang(text):
    """lang.js waits for the words of the other language in the middle of the module. Older versions of Safari start other modules too early then, so
    here alone.js has them ready before the first module runs."""
    changed = re.sub(r'\(await import\("\./\w+\.js"\)\)\.default', "globalThis.ALONE.table", text, count=1)
    changed = changed.replace('const {targets}=await import("./targets.js");', "const targets=globalThis.ALONE.targets;", 1)
    changed = re.sub(r'\n[^\n]*\n[^\n]*await import\("\./own-\w+\.js"\)[^\n]*', "", changed, count=1)
    if "await" in changed:
        raise ValueError("lang.js has changed: demo/export.py has to know how it waits")
    return changed


def page(html, scripts, figures):
    html = html.replace("%BRAND%", "Agent Hub").replace("%SLUG%", "demo-hub")
    html = html.replace("<!doctype html>", "<!DOCTYPE html>", 1)
    html = re.sub(r"<title>.*?</title>", f'<title>{ABOUT["title"]}</title>\n<meta name="claude:search" content="{ABOUT["search"]}">', html, count=1)
    html = html.replace('<link rel="manifest" href="/app.webmanifest">\n', "")
    sheets = re.findall(r'<link rel="stylesheet" href="/([\w-]+\.css)">\n', html)
    html = re.sub(r'(<link rel="stylesheet" [^\n]*\n)+', '<link rel="stylesheet" href="/page.css">\n', html, count=1)
    html = html.replace('<script src="/boot.js"></script>\n<script type="module" src="/ultra.js"></script>\n',
                        '<script src="/alone.js"></script>\n'+"".join(f'<link rel="modulepreload" href="/{name}">\n' for name in order("ultra.js", scripts)), 1)
    if "alone.js" not in html or "%" in re.sub(r"\d%", "", html):
        raise ValueError("ultra.html has changed: demo/export.py has to know its head")
    if figures:
        # This one goes to people by a link only.
        html = html.replace("<title>", '<meta name="robots" content="noindex,nofollow,noarchive,noimageindex">\n<title>', 1)
    return relative(html), sheets


def encoder():
    """Look up the WebP functions once before the sheets are drawn in parallel."""
    lib = ctypes.CDLL(ctypes.util.find_library("webp") or "libwebp.so.7")
    lib.WebPDecodeRGBA.restype, lib.WebPDecodeRGBA.argtypes = ctypes.c_void_p, [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.WebPEncodeRGBA.restype = ctypes.c_size_t
    lib.WebPEncodeRGBA.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_float, ctypes.POINTER(ctypes.c_void_p)]
    lib.WebPFree.argtypes = [ctypes.c_void_p]
    return lib


def small(lib, path, quality):
    """A picture again as lossy WebP."""
    data, wide, high = path.read_bytes(), ctypes.c_int(), ctypes.c_int()
    pixels, out = lib.WebPDecodeRGBA(data, len(data), ctypes.byref(wide), ctypes.byref(high)), ctypes.c_void_p()
    length = pixels and lib.WebPEncodeRGBA(pixels, wide, high, wide.value*4, quality, ctypes.byref(out))
    if not length:
        raise OSError(f"{path.name} cannot be made smaller")
    result = ctypes.string_at(out, length)
    lib.WebPFree(pixels)
    lib.WebPFree(out)
    return min(result, data, key=len)


def checks():
    """tools/public_copy.py: what may leave this server, and simple figures in the place of its own."""
    if not (ROOT/"tools/public_copy.py").is_file():
        return None
    sys.path.insert(0, str(ROOT/"tools"))
    import public_copy
    return public_copy


def pictures(figures, texts):
    """All pictures with their path in the folder."""
    copy = checks()
    index = json.loads((STATIC/"img/bg/index.json").read_text())
    chosen, files = LANDSCAPES+(OLDER+WITH_FIGURES if figures else ()), {}
    listed = {p["id"]: p for p in index["pictures"]}
    index = {"defaults": WALLS, "faces": index["faces"], "pictures": []}
    for name in chosen:
        if name not in listed:
            continue  # The public gallery may be smaller.
        # Two unnamed ones: the gallery puts the picture with the others that show somebody, and names nobody.
        picture = {**{k: v for k, v in listed[name].items() if k not in ("films", "acts")}, "who": ["", ""] if name in WITH_FIGURES else []}
        for shape in "pl":
            picture[shape] = {k: v for k, v in picture[shape].items() if k != "video"}
            for size in ("", "-small"):
                files[f"img/bg/{name}-{shape}{size}.webp"] = (STATIC/f"img/bg/{name}-{shape}{size}.webp").read_bytes()
        index["pictures"].append(picture)
    if figures:
        for path in sorted((STATIC/"img").glob("*.*")):
            files["img/"+path.name] = path.read_bytes()
        movements = json.loads((STATIC/"img/pet/pet.json").read_text())
        sheets = []
        for states in movements["characters"].values():
            for name in NOT_MOVED:
                states.pop(name, None)
            sheets.extend("img/pet/"+sheet["file"] for sheet in states.values())
        if sheets:
            lib = encoder()
            with ThreadPoolExecutor(max_workers=4) as pool:
                files.update(zip(sheets, pool.map(lambda name: small(lib, STATIC/name, 60), sheets)))
        files["app-192.png"] = (STATIC/"img/app-192.png").read_bytes()
    elif not copy:
        # Only generated pictures, even if the installation has its own art.
        for name in json.loads((ROOT/"demo/plain/index.json").read_text()):
            if not re.fullmatch(r"(?:demo/plain|hub/static/img)/[\w-]+\.(?:png|webp)", name) or (ROOT/name).is_symlink():
                raise ValueError("Unexpected picture in demo/plain/index.json")
            files["img/"+Path(name).name] = (ROOT/name).read_bytes()
        index["faces"] = {model: {"0": "1"} for model in index["faces"]}
        movements = json.loads((STATIC/"img/pet/pet.json").read_text())
        files["app-192.png"] = files["img/app-192.png"]
    else:
        drawn = {name.removeprefix("hub/static/"): data for name, data in copy.drawn(plain=True).items()}
        index["faces"] = json.loads(drawn.pop("img/bg/index.json"))["faces"]
        movements = json.loads(drawn.pop("img/pet/pet.json"))
        files.update({name: data for name, data in drawn.items() if name.startswith("img/")})
        files["app-192.png"] = files["img/app-192.png"]
    # Only what a page can ask for: a name in a text, or one put together from a character and a mood.
    text = "\n".join(texts.values())
    for name in list(files):
        stem = Path(name).stem
        if re.fullmatch(r"img/[^/]*", name) and stem not in text and not re.fullmatch(r"face_[a-z]+_\d+|(claude|codex|gemini|grok|deepseek|whale)_[a-z]+", stem):
            del files[name]
    files["img/bg/index.json"] = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode()
    files["img/pet/pet.json"] = json.dumps(movements, separators=(",", ":")).encode()
    return files


def files(recordings, figures=False):
    """{path: content} of the whole folder. `recordings` holds for every language what record.py printed, and that of a week later."""
    out, scripts = {}, {}
    for path in sorted(STATIC.glob("*.js")):
        if path.name not in LEFT_OUT:
            scripts[path.name] = relative(path.read_text())
    # The code is written in one language, and this file holds the words of the other one.
    table = re.search(r'await import\("\./(english|chinese)\.js"\)', scripts["lang.js"])[1]
    scripts["lang.js"] = lang(scripts["lang.js"])
    scripts["targets.js"] = "// The projects of the story, in the language of the page.\nexport const targets=globalThis.ALONE.targets;\n" \
                            "export const providers="+json.dumps(providers.page())+";\n"
    scripts["lane.js"] = "// Without a server there is no connection to share.\nexport const stream=(route,options)=>fetch(route,options);\n"
    used = set(order("ultra.js", scripts))
    # Parts that are only brought when they are needed.
    for name in list(used):
        for more in re.findall(r'import\(\s*"\./([\w-]+\.js)"', scripts[name]):
            # A few parts only exist where a project of the server has a page of its own.
            used |= set(order(more, scripts)) if more in scripts else set()
    texts = {name: scripts[name] for name in sorted(used)}
    # The words are needed before the modules run, so they come as a plain script.
    texts[table+".js"] = scripts[table+".js"].replace("export default", "globalThis.ALONE.table=", 1)
    texts["index.html"], sheets = page((STATIC/"ultra.html").read_text(), scripts, figures)
    # The sheets of the page in one file, in their order. The one that ultra.css imports stays beside it.
    texts["page.css"] = "".join(relative(path.read_text())+"\n" for path in (*(STATIC/name for name in sheets), PAGE/"demo.css", PAGE/"alone.css"))
    texts["app.css"] = relative((STATIC/"app.css").read_text())
    if re.findall(r"@import[^;]*;", texts["page.css"]) != ['@import url("app.css") layer(host);']:
        raise ValueError("a sheet brings another one: demo/export.py has to know it")
    # This one runs first, then boot.js chooses the language, then the page starts.
    texts["alone.js"] = (PAGE/"alone.js").read_text()+scripts["boot.js"]+(PAGE/"start.js").read_text()
    out.update(pictures(figures, texts))
    for language, (now, later) in recordings.items():
        # The small ones travel inside the data. None is so large that it needs a second, smaller file.
        place = {name: f"data:image/{name.rsplit('.', 1)[1].replace('jpg', 'jpeg')};base64,{content}" if len(content) < 6000 else "pictures/"+name for name, content in now["files"].items()}
        art = lambda files: {"full": place[files["full"]], "small": place[files["full"]]}
        now = json.loads(json.dumps(now), object_hook=lambda d: art(d) if set(d) == {"full", "small"} else d)
        for name in {v for v in re.findall(r'"pictures/([^"]+)"', json.dumps(now))} & set(now["files"]):
            out["pictures/"+name] = base64.b64decode(now["files"][name])
        first, rest = told_all(now, later)
        for name, content in ((f"story/{language}.json", first), (f"story/{language}-more.json", rest)):
            # Marks of a version are only compared. A short one does that as well.
            out[name] = re.sub(r'"([0-9a-f]{20})[0-9a-f]{12,44}"', r'"\1"', json.dumps(content, ensure_ascii=False, separators=(",", ":"))).encode()
    texts["alone.js"] = texts["alone.js"].replace("%WORDS%", json.dumps({table[:2].replace("ch", "zh"): table+".js"}), 1).replace("%FILES%", json.dumps(sorted(n for n in out if n.startswith("img/"))), 1)
    out.update({name: text.encode() for name, text in texts.items()})
    return dict(sorted(out.items()))


def wrong(found):
    """What must not leave with the folder, by the rules of the public copy, and what a publication cannot hold."""
    public_copy = checks()
    if not public_copy:
        yield from limits(found)
        return
    names = ROOT/"private/names.txt"
    if not names.exists():
        yield "private/names.txt is missing, so no name was looked for"
        names = Path("/dev/null")
    pattern = public_copy.words(names) if names.stat().st_size else re.compile(r"(?!)")
    for name, content in found.items():
        if Path(name).suffix not in public_copy.KINDS:
            content = re.sub(rb"(data:image/\w+;base64,)[\w+/=]+", rb"\1", content)
        yield from public_copy.look(name, content, pattern)
        if name.endswith((".js", ".css", ".html")):
            for line in re.findall(r'(?:src|href|url|from|import)[=(\s]*["\'`(]/[^"\'`)\s]*', content.decode()):
                yield f"{name}: an address that needs a server: {line}"
    yield from limits(found)


def limits(found):
    if len(found) > FILES or sum(map(len, found.values())) > SIZE:
        yield f"{len(found)} files with {sum(map(len, found.values()))} bytes are too much for one publication"


def recordings():
    """Both languages, each now and a week later. Four programs, two at a time."""
    out = {}
    with tempfile.TemporaryDirectory(prefix="hub-demo-export-") as folder:
        running = []
        for language in LANGUAGES:
            for more in ((), ("--probe",)):
                place = Path(folder)/(language+"".join(more)+".json")
                with place.open("wb") as target:
                    running.append((language, place, subprocess.Popen([sys.executable, *machine.PYTHON[1:], "-s", "-E", "-m", "demo.record", language, *more], cwd=ROOT, stdout=target)))
        for language, place, program in running:
            if program.wait():
                raise SystemExit(f"The demo in {language} could not be recorded.")
            out.setdefault(language, []).append(json.loads(place.read_text()))
    return out


def write(folder, found):
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} holds something else. Name a new or empty folder.")
    for name, content in found.items():
        path = folder/name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(content)


def main(folder, figures=False):
    print("Recording the demo in both languages. This takes some minutes.", flush=True)
    found = files(recordings(), figures)
    if problems := list(wrong(found)):
        print(*problems, sep="\n")
        return 1
    write(folder, found)
    print(f"{folder}: {len(found)} files, {sum(map(len, found.values()))/2**20:.1f} MB")
    return 0
