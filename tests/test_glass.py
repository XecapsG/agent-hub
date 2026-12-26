"""The frosted surfaces of the page: hub/static/glass.js and the rules that use it."""
from pathlib import Path
import re
import unittest

from hub import server

STATIC = Path(server.__file__).parent/"static"


def rules(css):
    """(media, selector, body) for every style rule in CSS text; media is empty outside @media."""
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, at, media = [], 0, ""
    while at < len(text):
        while at < len(text) and text[at].isspace():
            at += 1
        if at >= len(text):
            break
        if text[at] == "}":
            media, at = "", at+1
            continue
        end = min((p for p in (text.find("{", at), text.find(";", at)) if p >= 0), default=len(text))
        head = text[at:end].strip()
        if end == len(text) or text[end] == ";":
            at = end+1
            continue
        if head.startswith("@media"):
            media, at = head[6:].strip(), end+1
            continue
        depth, pos = 1, end+1
        while pos < len(text) and depth:
            depth += (text[pos] == "{")-(text[pos] == "}")
            pos += 1
        if not head.startswith("@"):
            out.append((media, head, text[end+1:pos-1].strip()))
        at = pos
    return out


def _split_top(text, sep=","):
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch in "([") - (ch in ")]")
        if ch == sep and not depth:
            parts.append(text[start:i])
            start = i+1
    parts.append(text[start:])
    return parts


def _tokens(val):
    out, depth, buf = [], 0, []
    for ch in val:
        if ch.isspace() and not depth:
            if buf:
                out.append("".join(buf))
                buf = []
        else:
            depth += (ch == "(") - (ch == ")")
            buf.append(ch)
    if buf:
        out.append("".join(buf))
    return out


def _css_rules(*names):
    rules = []
    for name in names:
        text = re.sub(r"/\*.*?\*/", "", (STATIC/name).read_text(), flags=re.S)
        def walk(i, end, media=""):
            while i < end:
                while i < end and text[i] in " \t\r\n;":
                    i += 1
                if i >= end:
                    break
                if text[i] == "@":
                    head = i
                    while i < end and text[i] not in "{;":
                        i += 1
                    if i >= end or text[i] == ";":
                        i += 1
                        continue
                    at = text[head:i].strip()
                    depth, body, i = 1, i+1, i+1
                    while i < end and depth:
                        depth += (text[i] == "{") - (text[i] == "}")
                        i += 1
                    if at.startswith("@media"):
                        walk(body, i-1, at[6:].strip())
                    continue
                head = i
                while i < end and text[i] != "{":
                    i += 1
                if i >= end:
                    break
                sels = text[head:i].strip()
                depth, body, i = 1, i+1, i+1
                while i < end and depth:
                    depth += (text[i] == "{") - (text[i] == "}")
                    i += 1
                decls = {}
                for part in text[body:i-1].split(";"):
                    if ":" in part:
                        prop, val = part.split(":", 1)
                        decls[prop.strip()] = val.strip()
                for sel in _split_top(sels):
                    if sel.strip():
                        rules.append((media, sel.strip(), decls))
        walk(0, len(text))
    return rules


def _media_matches(media, width, height, coarse=False):
    if "," in media:
        return any(_media_matches(part.strip(), width, height, coarse) for part in media.split(","))
    if not media:
        return True
    for clause in re.split(r"\s+and\s+", media):
        c = clause.strip().strip("()").replace(" ", "")
        if m := re.fullmatch(r"max-width:(\d+)px", c):
            if not width <= int(m[1]): return False
        elif m := re.fullmatch(r"min-width:(\d+)px", c):
            if not width >= int(m[1]): return False
        elif m := re.fullmatch(r"max-height:(\d+)px", c):
            if not height <= int(m[1]): return False
        elif m := re.fullmatch(r"min-height:(\d+)px", c):
            if not height >= int(m[1]): return False
        elif c == "orientation:portrait":
            if not height > width: return False
        elif c == "orientation:landscape":
            if not width >= height: return False
        elif c in ("pointer:coarse", "hover:none"):
            if not coarse: return False
        elif c == "hover:hover":
            if coarse: return False
        else:
            return False
    return True


def _specificity(sel):
    a = b = c = 0
    i, n = 0, len(sel)
    while i < n:
        ch = sel[i]
        if ch == ":":
            if sel.startswith("::", i):
                c += 1
                i += 2
                while i < n and (sel[i].isalnum() or sel[i] in "-_"):
                    i += 1
            elif m := re.match(r":(is|not|has|where)\(", sel[i:]):
                kind, start = m[1], i+len(m[0])
                depth, j = 1, start
                while j < n and depth:
                    depth += (sel[j] == "(") - (sel[j] == ")")
                    j += 1
                if kind != "where":
                    best = max((_specificity(arg.strip()) for arg in _split_top(sel[start:j-1])), default=(0, 0, 0))
                    a, b, c = a+best[0], b+best[1], c+best[2]
                i = j
            else:
                b += 1
                i += 1
                while i < n and (sel[i].isalnum() or sel[i] in "-_"):
                    i += 1
                if i < n and sel[i] == "(":
                    depth, i = 1, i+1
                    while i < n and depth:
                        depth += (sel[i] == "(") - (sel[i] == ")")
                        i += 1
        elif ch == "#":
            a += 1
            i += 1
            while i < n and (sel[i].isalnum() or sel[i] in "-_"):
                i += 1
        elif ch == ".":
            b += 1
            i += 1
            while i < n and (sel[i].isalnum() or sel[i] in "-_"):
                i += 1
        elif ch == "[":
            b += 1
            while i < n and sel[i] != "]":
                i += 1
            i += 1
        elif ch.isalpha():
            c += 1
            while i < n and (sel[i].isalnum() or sel[i] in "-_"):
                i += 1
        else:
            i += 1
    return (a, b, c)


def _split_complex(sel):
    steps, comb, buf, depth = [], None, [], 0
    for ch in sel:
        if ch in "([":
            depth += 1
            buf.append(ch)
        elif ch in ")]":
            depth -= 1
            buf.append(ch)
        elif not depth and ch in " \t\r\n>+~":
            if buf:
                steps.append((comb, "".join(buf)))
                buf, comb = [], " "
            if ch in ">+~":
                comb = ch
        else:
            buf.append(ch)
    if buf:
        steps.append((comb, "".join(buf)))
    return steps


def _match_compound(comp, chain):
    node = chain[-1]
    i, n = 0, len(comp)
    while i < n:
        ch = comp[i]
        if ch == "*":
            i += 1
        elif ch == "#":
            j = i+1
            while j < n and (comp[j].isalnum() or comp[j] in "-_"):
                j += 1
            if node.get("id") != comp[i+1:j]:
                return False
            i = j
        elif ch == ".":
            j = i+1
            while j < n and (comp[j].isalnum() or comp[j] in "-_"):
                j += 1
            if comp[i+1:j] not in node.get("cls", ()):
                return False
            i = j
        elif ch == "[":
            j = comp.index("]", i)+1
            if comp[i:j] not in node.get("attrs", ()):
                return False
            i = j
        elif ch == ":":
            if comp.startswith("::", i):
                return False
            m = re.match(r":(is|not|has)\(", comp[i:])
            if not m:
                return False
            kind, start = m[1], i+len(m[0])
            depth, j = 1, start
            while j < n and depth:
                depth += (comp[j] == "(") - (comp[j] == ")")
                j += 1
            args = [arg.strip() for arg in _split_top(comp[start:j-1])]
            if kind == "is" and not any(_matches(arg, chain) for arg in args):
                return False
            if kind == "not" and any(_matches(arg, chain) for arg in args):
                return False
            if kind == "has" and not any(arg in node.get("has", ()) for arg in args):
                return False
            i = j
        elif ch.isalpha():
            j = i
            while j < n and (comp[j].isalnum() or comp[j] in "-_"):
                j += 1
            if node.get("tag") != comp[i:j]:
                return False
            i = j
        else:
            return False
    return True


def _matches(sel, chain):
    steps = _split_complex(sel)
    def walk(idx, end):
        comb, comp = steps[idx]
        if not _match_compound(comp, chain[:end]):
            return False
        if idx == 0:
            return True
        if comb == ">":
            return end > 1 and walk(idx-1, end-1)
        if comb == " ":
            return any(walk(idx-1, k) for k in range(1, end))
        return False
    return bool(steps) and walk(len(steps)-1, len(chain))


def _expand_decls(decls):
    out = {}
    for prop, val in decls.items():
        out[prop] = val
        t = _tokens(val)
        if prop == "padding":
            top = t[0]
            right = t[1] if len(t) > 1 else top
            bottom = t[2] if len(t) > 2 else top
            left = t[3] if len(t) > 3 else right
            out.update({"padding-top": top, "padding-right": right, "padding-bottom": bottom, "padding-left": left})
        elif prop == "padding-inline":
            left, right = t[0], t[1] if len(t) > 1 else t[0]
            out.update({"padding-left": left, "padding-right": right})
        elif prop == "padding-block":
            top, bottom = t[0], t[1] if len(t) > 1 else t[0]
            out.update({"padding-top": top, "padding-bottom": bottom})
        elif prop == "gap":
            row, col = t[0], t[1] if len(t) > 1 else t[0]
            out.update({"row-gap": row, "column-gap": col})
        elif prop == "background":
            out["background-image"] = val
        elif prop == "flex":
            out["flex-basis"] = t[2] if len(t) == 3 else "0%" if len(t) == 1 and re.fullmatch(r"\d+(?:\.\d+)?", t[0]) else t[-1]
    return out


def _computed(rules, chain, width=1280, height=800, coarse=False):
    won = {}
    for order, (media, sel, decls) in enumerate(rules):
        if not _media_matches(media, width, height, coarse) or not _matches(sel, chain):
            continue
        key = (_specificity(sel), order)
        for prop, val in _expand_decls(decls).items():
            if prop not in won or key >= won[prop][0]:
                won[prop] = (key, val)
    return {prop: val for prop, (_, val) in won.items()}


def _inherited(rules, chain, prop, width=1280, height=800, coarse=False):
    for end in range(len(chain), 0, -1):
        val = _computed(rules, chain[:end], width, height, coarse).get(prop)
        if val and val != "inherit":
            return val
        if prop == "text-shadow" and not val and chain[end-1].get("tag") == "button":
            return "none"
    return None


class Glass(unittest.TestCase):
    def test_picture_note_paragraph_inherits_size_and_color(self):
        style = (STATIC/"ultra.css").read_text()
        details_p = re.search(r"(?m)^details p\{[^}]*\}", style)
        note_p = re.search(r"(?m)^\.picture-note p \{([^}]*)\}", style)
        self.assertIsNotNone(details_p)
        self.assertIsNotNone(note_p)
        self.assertGreater(note_p.start(), details_p.start())
        self.assertIn("font-size:inherit", note_p[1])
        self.assertIn("color:inherit", note_p[1])

    def test_anchor_cards_keep_their_glass_rim(self):
        lines = (STATIC/"ultra.css").read_text().splitlines()
        at = next(i for i, line in enumerate(lines) if "box-shadow:var(--feather);border-radius:var(--r-1)" in line and line.startswith("#thread :is(.picture-head"))
        targets = lines[at-1].split("#thread :is(.workspace,.stream) :is(", 1)[1].split("):not(", 1)[0]
        self.assertIn(",a:not(.card),", targets)
        self.assertNotIn(",a,", targets)

    def test_every_workspace_details_has_a_disclosure_arrow(self):
        style = (STATIC/"ultra.css").read_text()
        self.assertIn(".workspace details>summary {list-style:none}", style)
        self.assertIn(".workspace details:not(.repo,.fl-list *,.mc-page *)>summary::before {", style)
        self.assertIn(".workspace details:not(.repo,.fl-list *,.mc-page *)[open]>summary::before {rotate:45deg}", style)
        self.assertIn(".repo>summary::before {", (STATIC/"repos.css").read_text())
        self.assertIn(".fl-list summary::before,.mc-page summary::before {", (STATIC/"files.css").read_text())

    def test_standalone_section_links_meet_touch_height(self):
        phone = (STATIC/"phone.css").read_text()
        start = phone.index("@media(pointer:coarse) {")
        coarse = phone[start:phone.index("\n}", start)+2]
        tall = re.search(r"(?m)^([^\n]+)\{min-height:40px!important\}", coarse)
        self.assertIsNotNone(tall)
        for selector in (".section-head>a", "#recording a"):
            self.assertIn(selector, tall[1])
        self.assertRegex(coarse, r":is\(\.section-head>a,#recording a\) \{display:inline-flex;align-items:center\}")

    def test_nothing_in_the_top_bar_changes_its_size_slowly(self):
        """fitBar in ultra.js measures the bar. A size that is still on its way lets it jump between two forms for ever."""
        css = (STATIC/"ultra.css").read_text()
        rows = [m[0] for m in re.finditer(r"[^{}]*(?:#switch|header|#status|#connections|#hardware|#recent)[^{}]*\{[^}]*transition:[^;}]*", css)]
        self.assertTrue(rows)
        for row in rows:
            self.assertNotRegex(row.split("transition:")[1], r"font|width|padding|margin|gap|\ball\b", row[-160:])

    def test_every_blur_can_be_switched_off_at_once(self):
        self.assertEqual(server.ASSETS["/glass.js"], ("glass.js", "text/javascript"))
        for name in ("ultra.css", "floating.css", "reports.css", "switcher.css"):
            for value in re.findall(r"backdrop-filter:([^;}]+)", (STATIC/name).read_text()):
                self.assertIn(value, ("var(--frost)", "none"), name)
        style = (STATIC/"ultra.css").read_text()
        self.assertRegex(style, r":root\[data-glass=plain\] \{[^}]*--frost:none")
        # Neither a slow computer nor one whose own transparency effects are off may overrule the slider of the page.
        self.assertEqual(re.findall(r"data-glass=plain\][^{]*\{[^}]*\}", style), ["data-glass=plain] {--frost:none}"])
        self.assertNotIn("prefers-reduced-transparency", style)
        self.assertIn('root.dataset.glass="plain"', (STATIC/"glass.js").read_text())

    def test_one_picture_lies_under_the_whole_window(self):
        page, style = (STATIC/"ultra.html").read_text(), (STATIC/"ultra.css").read_text()
        # Outside the header and the page, so that no pane cuts it off.
        self.assertRegex(page, r'<body[^>]*>\s*<div id="wall" aria-hidden="true"></div>\s*<header')
        self.assertRegex(style, r"#wall \{position:fixed;inset:0;z-index:-1;")
        for size in ("--beside", "--reach"):  # backgrounds.js measures with them and needs pixels, not a formula.
            self.assertIn('@property '+size+' {syntax:"<length>"', style)
        # The panes on it have no blur: the picture stays clear, and a moving one is not blurred again in every frame.
        self.assertRegex(style, r"#rail,#strip,body>header \{background:var\(--sheet\);(?![^}]*backdrop-filter)")
        for pane in ("#thread", "body>header", "#compose", r"#view \.composer\[data-project\]"):
            self.assertNotRegex(style, pane+r" \{[^}]*backdrop-filter")

    def test_most_of_the_picture_comes_through_and_words_bring_their_ground(self):
        style, code = (STATIC/"ultra.css").read_text(), (STATIC/"backgrounds.js").read_text()
        default = {name: int(re.search(name+r":(\d+)", (STATIC/"look.js").read_text())[1]) for name in ("shine", "open")}
        # The slider means what it says, and its default is the last value at which words keep all the ground they need.
        self.assertIn("--clear:%d;--usual:%d;--open:calc(var(--clear)/100);" % (default["open"], default["open"]), style)
        self.assertGreaterEqual((.2+.8*default["shine"]/100)*default["open"]/100, .7)
        self.assertIn('"--lit",((.2+.8*look.shine/100)*strong)', code)
        # Nothing else sets it: no picture, no setting of the system and no slow computer closes a pane.
        self.assertEqual([len(re.findall(name+":", style)) for name in ("--open", "--clear", "--past", "--thick", "--box")], [1]*5)
        self.assertEqual(re.findall(r"--veil:([^;}]+)", style), ["calc(1 - var(--open))"])
        # Every surface has the same strength, so all of them follow together.
        for name in ("ultra.css", "floating.css", "pieces.css", "reports.css", "overview.css", "switcher.css"):
            self.assertNotRegex((STATIC/name).read_text(), r"--(glass|pane|sheer)\b", name)
        for name, place in (("ultra.css", r"#view \.composer\[data-project\]"), ("ultra.css", "#compose"), ("ultra.css", "#miniPanel,#miniPanel.pinned"),
                            ("floating.css", "#floating"), ("switcher.css", "#spaces"), ("ultra.css", r"#helper \.ring-all")):
            self.assertRegex((STATIC/name).read_text(), r"(?m)^"+place+r" \{[^}]*background:var\(--box[,)]", place)
        # What was saved while a setting of the system overruled the slider is not read again.
        self.assertNotRegex(code+(STATIC/"look.js").read_text(), r"look\.(light|clear)\b")
        self.assertNotIn("--open", code)
        for name in ("box", "chat", "page"):
            self.assertIn("--need-"+name, style)

    def test_all_header_tool_icons_keep_their_drop_shadow(self):
        tools = re.search(r'<div class="tools[^"]*">(.*?)</div>', (STATIC/"ultra.html").read_text(), re.S)[1]
        for ident in ("pendingButton", "tasksButton", "briefs", "refresh"):
            self.assertIn(f'id="{ident}"', tools)
        shadows = [sel for media, sel, body in rules((STATIC/"ultra.css").read_text()) if not media and "drop-shadow(" in body and sel.endswith(" svg")]
        self.assertTrue(any("#rail" in s and "body>header" in s and ".icon" in s and ".tools button" in s for s in shadows), shadows)
        for s in shadows:
            self.assertNotIn(".sw-face", s)
            self.assertNotIn("#switch", s)

    def test_brief_button_keeps_box_strength_ground(self):
        parsed = rules((STATIC/"ultra.css").read_text())
        self.assertTrue(any("#topic .mini-wrap #details" in sel and "var(--body)*100%" in body for media, sel, body in parsed if not media))
        own = [body for media, sel, body in parsed if not media and sel == "#topic .mini-wrap #details"]
        self.assertTrue(any("--body:var(--thick)" in body for body in own), own)
        self.assertTrue(any("text-shadow:var(--read)" in body for body in own), own)
        # An older hover/expanded rule must not replace the dark color-mix background-color with a thin fill.
        self.assertEqual([(sel, body) for _, sel, body in parsed if "#details" in sel and "background-color:" in body], [])

    def test_outside_card_soft_buttons_bring_their_own_ground(self):
        parsed = rules((STATIC/"ultra.css").read_text())
        drop = [(i, sel) for i, (media, sel, body) in enumerate(parsed) if not media and ".workspace" in sel and ".soft" in sel and "background:var(--drop);" in body]
        self.assertEqual(len(drop), 1)
        for area in (".workspace", ".stream", "#dock"):
            self.assertIn(area, drop[0][1])
        backed = [(i, sel) for i, (media, sel, body) in enumerate(parsed) if not media and " .soft:not(" in sel and "background:var(--drop),var(--ground)" in body]
        self.assertTrue(backed)
        at, sel = backed[-1]
        self.assertGreater(at, drop[0][0])
        head, _, tail = sel.partition(" .soft:not(")
        # Higher ID specificity than :is(dialog,#miniPanel,#floating,.workspace,.stream,#dock) .soft:not(.ov-line *:not(:hover)).
        self.assertIn("#thread #view ", head)
        for area in (".workspace", ".stream", "#dock"):
            self.assertIn(area, head)
        for inside in (".card", ".column", ".panel", ".u-card", ".u-row", ".rp-card", ".ta-row", ".ov-card", ".ov-group",
                       ".load-card", ".load-rows", ".load-suspect", ".table-scroll", ".picture-head", ".picture-draft", ".fl-view", "#compose"):
            self.assertIn(inside, tail)
        for outside in (".ov-tools", "#flow", "#actions"):
            self.assertNotIn(outside, tail)
        for state in (".soft:hover", ".soft:active"):
            self.assertTrue(any(not media and state in sel and ".stream" in sel and "#dock" in sel for media, sel, _ in parsed), state)
        self.assertRegex((STATIC/"overview.js").read_text(), r'class="soft" data-go="tasks/sessions"')
        code = (STATIC/"ultra.js").read_text()
        self.assertIn('class="soft" id="handoff"', code)
        self.assertIn('class="soft" id="promote"', code)

    def test_chat_presence_line_brings_its_own_ground_and_shadow(self):
        parsed = rules((STATIC/"ultra.css").read_text())
        self.assertTrue(any("#view .chat-head #presence" in sel and "background:var(--ground)" in body and "box-shadow:var(--feather)" in body
                            for media, sel, body in parsed if not media))
        self.assertTrue(any("#thread #view .chat-head #presence" in sel and "text-shadow:0 1px 3px #000a,var(--aura)" in body
                            for media, sel, body in parsed if not media))
        self.assertFalse(any(".chat-head>div" in sel and "background:" in body for _, sel, body in parsed))
        self.assertIn(".shows-work #presence[data-state=busy] {visibility:hidden}", (STATIC/"pieces.css").read_text())

    def test_phone_chat_uses_shallow_top_fade_and_padding(self):
        page = (STATIC/"ultra.html").read_text()
        self.assertLess(page.index('href="/ultra.css"'), page.index('href="/phone.css"'))
        phone = rules((STATIC/"phone.css").read_text())
        masks = [(media, body) for media, sel, body in phone if sel == "#view .dialogue" and "mask-image:" in body]
        self.assertTrue(masks)
        media, body = masks[-1]
        self.assertIn("(max-width:730px)", media)
        self.assertIn("(pointer:coarse) and (max-height:500px)", media)
        fade = re.search(r"mask-image:linear-gradient\(180deg,transparent,#000 (\d+)px\)", body)
        self.assertIsNotNone(fade, body)
        stop = int(fade[1])
        self.assertLessEqual(stop, 16)
        narrow_pad = [int(m[1]) for m_media, sel, m_body in phone if m_media == "(max-width:730px)" and sel == "#view .dialogue"
                      if (m := re.search(r"padding-top:(\d+)px", m_body))]
        self.assertTrue(narrow_pad)
        self.assertGreaterEqual(narrow_pad[-1], stop)
        self.assertLess(narrow_pad[-1], 24)
        side_pad = [int(m[1]) for m_media, sel, m_body in phone if m_media == "(pointer:coarse) and (max-height:500px)" and sel == "#view .dialogue"
                    if (m := re.search(r"padding-block:(\d+)px", m_body))]
        self.assertTrue(side_pad)
        self.assertGreaterEqual(side_pad[-1], stop)

    def test_phone_corner_badges_stay_clear_of_tool_icons(self):
        def number(pattern, text):
            match = re.search(pattern, text)
            self.assertIsNotNone(match, text)
            return float(match[1])

        narrow = [(sel, body) for media, sel, body in rules((STATIC/"ultra.css").read_text()) if media == "(max-width:730px)"]
        badge = [body for sel, body in narrow if sel == "header[data-bar~=corner] .tools :is(#decisionCount,#tasksCount,#reportCount):not(:empty,[hidden])"]
        self.assertTrue(badge)
        got = badge[-1]
        top = number(r"top:(-?\d+(?:\.\d+)?)px", got)
        height = number(r"(?<![-\w])height:(\d+(?:\.\d+)?)px", got)
        width = number(r"min-width:(\d+(?:\.\d+)?)px", got)
        ring = number(r"box-shadow:0 0 0 (\d+(?:\.\d+)?)px", got)
        self.assertIn("right:0", got)
        self.assertLess(top, 0)
        self.assertLessEqual(height, 16)
        self.assertLessEqual(width, 16)
        self.assertLessEqual(ring, 1)
        self.assertLessEqual(number(r"font-size:(\d+(?:\.\d+)?)px", got), 11)
        nudge = [body for sel, body in narrow if sel == "header[data-bar~=corner] .tools button:has(:is(#decisionCount,#tasksCount,#reportCount):not(:empty,[hidden])) .i"]
        self.assertTrue(nudge)
        shift = re.search(r"translate:(-?\d+(?:\.\d+)?)px (-?\d+(?:\.\d+)?)px", nudge[-1])
        self.assertIsNotNone(shift, nudge[-1])
        dx, dy = map(float, shift.groups())
        self.assertLess(dx, 0)
        self.assertGreater(dy, 0)
        # In a 40px button with a 20px icon (viewBox 24, book top at y=4.5), the badge's outer bottom clears the glyph.
        self.assertLess(top+height+ring, 10+dy+4.5*20/24)

    def test_chat_dialogue_top_mask_fits_inside_its_padding(self):
        rules = _css_rules("ultra.css", "phone.css")
        dialogue = [{"tag": "section", "id": "thread"}, {"tag": "div", "id": "view"},
                    {"tag": "div", "cls": {"conversation"}}, {"tag": "div", "cls": {"dialogue"}}]
        for width, height, coarse in ((1280, 800, False), (360, 640, True), (667, 375, True), (844, 390, True)):
            style = _computed(rules, dialogue, width, height, coarse)
            m = re.fullmatch(r"linear-gradient\((?:180deg,)?transparent(?: 0(?:px)?)?,#000 (\d+)px\)", style.get("mask-image", ""))
            self.assertIsNotNone(m, style.get("mask-image"))
            fade = int(m[1])
            pad = int(style["padding-top"].removesuffix("px"))
            self.assertLessEqual(fade, 16)
            self.assertLessEqual(fade, pad, (width, height))
        phone = _computed(rules, dialogue, 360, 640, True)
        self.assertLessEqual(int(phone["padding-top"].removesuffix("px")), 24)

    def test_controller_card_links_keep_glass_card_style(self):
        rules = _css_rules("ultra.css")
        parent = [{"tag": "section", "id": "thread"}, {"tag": "div", "id": "view"},
                  {"tag": "div", "cls": {"workspace", "host"}}, {"tag": "div", "cls": {"rules-page"}}, {"tag": "div", "cls": {"grid"}}]
        card_link = _computed(rules, [*parent, {"tag": "a", "cls": {"card", "rule-session"}}])
        self.assertEqual(card_link["border-radius"], "var(--r-3)")
        self.assertEqual(card_link["box-shadow"], "var(--rim)")
        self.assertEqual(card_link["background-image"], "var(--light),var(--card)")
        plain_link = _computed(rules, [*parent, {"tag": "a"}])
        self.assertEqual(plain_link["box-shadow"], "var(--feather)")

    def test_phone_topic_header_keeps_smaller_type_and_symmetric_spacing(self):
        rules = _css_rules("ultra.css", "phone.css")
        thread = {"tag": "section", "id": "thread"}
        topic = {"tag": "div", "id": "topic", "cls": {"row"}, "has": {".back"}}
        name = {"tag": "div", "cls": {"topic-name", "fill"}, "has": {".back"}}
        for width in (360, 390):
            bar = _computed(rules, [thread, topic], width, 640, True)
            self.assertEqual(bar["padding-left"], bar["padding-right"], width)
            self.assertEqual(bar["column-gap"], "8px", width)
            self.assertEqual(_computed(rules, [thread, topic, name], width, 640, True)["column-gap"], bar["column-gap"], width)
            back = _computed(rules, [thread, topic, name, {"tag": "button", "cls": {"back"}}], width, 640, True)
            self.assertEqual((back["padding-left"], back["padding-right"]), ("8px", "8px"), width)
        for width in (360, 375):
            self.assertEqual(_computed(rules, [thread, topic, name, {"tag": "h1", "cls": {"fade"}}], width, 640, True)["font-size"], "var(--t-3)", width)
        self.assertEqual(_computed(rules, [thread, topic, name, {"tag": "div", "cls": {"meta"}}], 360, 640, True)["font-size"], "var(--t-0)")
        self.assertEqual(_computed(rules, [thread, topic, name, {"tag": "div", "cls": {"meta"}}], 667, 375, True)["display"], "none")
        # Desktop keeps the wider spacing.
        self.assertEqual(_computed(rules, [thread, topic, name], 1280, 800)["column-gap"], "14px")

    def test_glass_cards_keep_text_shadow_over_bright_wallpaper(self):
        rules = _css_rules("ultra.css")
        ws = [{"tag": "section", "id": "thread"}, {"tag": "div", "id": "view"}, {"tag": "div", "cls": {"workspace", "host"}}]
        for tag, cls in (("article", {"card", "quota"}), ("section", {"panel"}), ("section", {"u-card"}),
                         ("article", {"rp-card"}), ("section", {"ov-card"}), ("dl", {"reading-details"})):
            shadow = _inherited(rules, [*ws, {"tag": tag, "cls": cls}], "text-shadow")
            self.assertIn("0 1px 3px #000a", shadow or "", cls)
        for parent, btn in (([], {"tag": "button", "cls": {"u-row"}}),
                            ([{"tag": "section", "cls": {"ov-card"}}], {"tag": "button", "cls": {"ov-task"}}),
                            ([{"tag": "section", "cls": {"ov-card"}}], {"tag": "button", "cls": {"ov-helper"}}),
                            ([{"tag": "article", "cls": {"rp-card"}}], {"tag": "button", "cls": {"dc-option"}}),
                            ([{"tag": "div", "cls": {"ta-row"}}], {"tag": "button", "cls": {"ta-task"}}),
                            ([{"tag": "div", "cls": {"fl-list"}}], {"tag": "button", "cls": {"fl-file"}}),
                            ([{"tag": "article", "cls": {"rp-card"}}], {"tag": "button", "cls": {"tongue"}, "attrs": {"[aria-pressed=false]"}})):
            chain = [*ws, *parent, btn]
            self.assertEqual(_computed(rules, chain).get("text-shadow"), "inherit", btn["cls"])
            self.assertIn("0 1px 3px #000a", _inherited(rules, chain, "text-shadow") or "", btn["cls"])
        for btn in ({"tag": "button", "cls": {"primary"}}, {"tag": "button", "cls": {"fresh"}},
                    {"tag": "button", "cls": {"dc-send"}},
                    {"tag": "button", "cls": {"tongue"}, "attrs": {"[aria-pressed=true]"}}):
            chain = [*ws, {"tag": "article", "cls": {"card"}}, btn]
            self.assertNotEqual(_computed(rules, chain).get("text-shadow"), "inherit", btn)
            self.assertEqual(_inherited(rules, chain, "text-shadow"), "none", btn)

    def test_two_column_task_cards_wrap_decision_buttons(self):
        rules = _css_rules("overview.css")
        col = [{"tag": "div", "cls": {"workspace", "ov-page"}}, {"tag": "section", "cls": {"ov-card"}},
               {"tag": "div", "cls": {"ov-cols"}}, {"tag": "div"}, {"tag": "div", "cls": {"ov-few"}}]
        for line_node in ({"tag": "div", "cls": {"ov-line"}, "has": {".ov-decide"}},
                          {"tag": "div", "cls": {"ov-line"}}):
            line = [*col, line_node]
            task = [*line, {"tag": "button", "cls": {"ov-task"}}]
            for width, height in ((1280, 800), (800, 1280), (360, 640)):
                row = _computed(rules, line, width, height)
                self.assertEqual((row.get("flex-wrap"), row.get("justify-content")), ("wrap", "flex-end"), (line_node, width, height))
                self.assertEqual(_computed(rules, task, width, height).get("flex-basis"), "100%", (line_node, width, height))
        # List-view rows still stay on one line on wide screens and wrap on phones.
        list_line = [{"tag": "div", "cls": {"workspace", "ov-page"}}, {"tag": "section", "cls": {"ov-group"}},
                     {"tag": "div", "cls": {"ov-rows"}}, {"tag": "div", "cls": {"ov-line"}, "has": {".ov-decide"}}]
        self.assertIsNone(_computed(rules, list_line, 1280, 800).get("flex-wrap"))
        self.assertEqual(_computed(rules, list_line, 360, 640).get("flex-wrap"), "wrap")


if __name__ == "__main__":
    unittest.main()
