"""Layout, contrast and touch-target invariants for the responsive stylesheets and sidebar."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

from hub import server
from test_glass import _matches
from test_layout import cascade

STATIC = Path(server.__file__).parent/"static"


def rules(name):
    """Top-level and @media CSS rules of hub/static/<name> as [(media, selector, {prop: value})]."""
    text = re.sub(r"/\*.*?\*/", "", (STATIC/name).read_text(), flags=re.S)
    out, i, end = [], 0, len(text)

    def block(start):
        depth, j = 1, start
        while j < end and depth:
            depth += (text[j] == "{") - (text[j] == "}")
            j += 1
        return text[start:j-1], j

    def parse(chunk, media):
        for head, body in re.findall(r"([^{};]+)\{([^{}]*)\}", chunk):
            props = {}
            for item in body.split(";"):
                if ":" in item:
                    k, v = item.split(":", 1)
                    props[k.strip()] = v.strip()
            out.append((media, " ".join(head.split()), props))

    while i < end:
        at = text.find("{", i)
        if at < 0:
            break
        head = re.sub(r"@media\s+", "@media", " ".join(text[i:at].rsplit(";", 1)[-1].split()))
        body, i = block(at+1)
        if head.startswith("@media"):
            parse(body, head)
        elif not head.startswith("@"):
            parse(head+"{"+body+"}", "")
    return out


def split_selectors(selector):
    parts, cur, depth = [], [], 0
    for ch in selector:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and not depth:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    return parts


def px(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)px(?:\s*!important)?", value.strip())
    if not match:
        raise AssertionError(f"expected pixel length, got {value!r}")
    return float(match[1])


def px0(value):
    val = value.strip().removesuffix("!important").strip()
    return 0.0 if val in ("0", "0px") else px(val)


def hpad(props):
    if "padding-inline" in props:
        return px0(props["padding-inline"].split()[0])
    if "padding" in props:
        parts = props["padding"].split()
        return px0(parts[1] if len(parts) > 1 else parts[0])
    return None


def spec(selector):
    inner = re.sub(r":(?:is|not)\(([^()]*)\)", lambda m: m[1], selector)
    ids = len(re.findall(r"#[a-zA-Z_-][\w-]*", inner))
    classes = len(re.findall(r"\.[a-zA-Z_-][\w-]*|\[[^\]]+\]", inner))
    tags = len(re.findall(r"(?<![#.:\w-])[a-zA-Z][a-zA-Z0-9-]*", re.sub(r"\[[^\]]+\]", "", inner)))
    return (ids, classes, tags)


def media_matches(media, width):
    if not media:
        return True
    if not re.fullmatch(r"@media(?:\((?:min|max)-width:\s*\d+px\)(?: and )?)+", media):
        return False
    for kind, num in re.findall(r"(min|max)-width:\s*(\d+)px", media):
        if kind == "min" and width < int(num) or kind == "max" and width > int(num):
            return False
    return True


def winning(rows, width, selectors, read):
    best = None
    for order, (media, sel, props) in enumerate(rows):
        if not media_matches(media, width):
            continue
        matched = [spec(s) for s in split_selectors(sel) if s in selectors]
        if not matched:
            continue
        val = read(props)
        if val is None:
            continue
        rank = (max(matched), order)
        if best is None or rank > best[0]:
            best = (rank, val)
    if best is None:
        raise AssertionError(f"no matching rule at {width}px for {selectors}")
    return best[1]


def coarse_min_width_selectors():
    found = []
    for media, sel, props in rules("phone.css"):
        val = props.get("min-width", "")
        if media == "@media(pointer:coarse)" and val.endswith("!important") and px(val) >= 44:
            found.extend(split_selectors(sel))
    return found


class Layout(unittest.TestCase):
    def test_top_bar_tool_icons_keep_contrast_drop_shadow(self):
        html = (STATIC/"ultra.html").read_text()
        tools = re.search(r'<div class="tools\b[^>]*>(.*?)</div>', html, re.S)
        self.assertIsNotNone(tools)
        for ident in ("pendingButton", "tasksButton", "briefs"):
            self.assertIn(f'id="{ident}"', tools[1])
        shadowed = [s for media, sel, props in rules("ultra.css") if not media and "drop-shadow" in props.get("filter", "")
                    for s in split_selectors(sel)]
        self.assertTrue(any(re.fullmatch(r"(?:body>)?header \.tools button svg", s) for s in shadowed), shadowed)
        self.assertIn(":is(#rail,body>header) .icon svg", shadowed)

    def test_recent_workspace_faces_stay_at_least_44px_on_touch_tablets(self):
        selectors = coarse_min_width_selectors()
        self.assertIn("header button", selectors)
        heights = [s for media, sel, props in rules("phone.css")
                   if media == "@media(pointer:coarse)" and props.get("min-height", "").endswith("!important") and px(props["min-height"]) >= 44
                   for s in split_selectors(sel)]
        self.assertIn("header button", heights)

    def test_switcher_alert_dot_clears_chevron_on_tablets(self):
        rows = rules("switcher.css")
        chev_h = next(px(props["height"]) for media, sel, props in rows if not media and sel == "#switch .i")
        dot_h = next(px(props["height"]) for media, sel, props in rows if not media and "height" in props
                     and any(s.startswith("#switch") and s.endswith("::after") for s in split_selectors(sel)))
        tablet = "@media(min-width:731px) and (max-width:1420px)"
        switch_h = next(px(props["height"]) for media, sel, props in rows if media == tablet and sel == "#switch")
        dots = [props for media, sel, props in rows if media_matches(media, 731) and media_matches(media, 1420) and sel == "#switch::after"]
        self.assertTrue(dots, "tablet breakpoint must reposition #switch::after")
        dot = dots[-1]
        self.assertLessEqual(px(dot["top"]) + dot_h, (switch_h - chev_h) / 2)
        self.assertLessEqual(px(dot["right"]), 5)

    def test_english_switcher_scales_down_on_tablets(self):
        rows = rules("switcher.css")
        wide = [(i, props) for i, (media, sel, props) in enumerate(rows) if media == "@media(min-width:731px)" and sel == ":lang(en) #switch"]
        tablet = [(i, props) for i, (media, sel, props) in enumerate(rows)
                  if media == "@media(min-width:731px) and (max-width:1420px)" and sel == ":lang(en) #switch"]
        self.assertTrue(wide and tablet, "tablet breakpoint needs :lang(en) #switch override")
        self.assertGreater(tablet[-1][0], wide[-1][0])
        self.assertLessEqual(px(tablet[-1][1]["font-size"]), 15)
        self.assertLessEqual(px(tablet[-1][1]["gap"]), 6)

    def test_putaway_close_button_does_not_overlap_room_content_on_touch(self):
        base_away = [props for media, sel, props in rules("ultra.css") if not media and sel == ".putaway [data-away]"][-1]
        right = px(base_away["right"])
        coarse = [(sel, props) for media, sel, props in rules("phone.css") if media == "@media(pointer:coarse)"]
        away = [props for sel, props in coarse if sel == ".putaway [data-away]"]
        room = [props for sel, props in coarse if "#rail .putaway .room" in split_selectors(sel)]
        stamp = [props for sel, props in coarse if sel == "#rail .putaway .room time"]
        self.assertTrue(away and room and stamp)
        self.assertEqual((away[-1].get("top"), away[-1].get("bottom"), away[-1].get("translate")), ("50%", "auto", "0 -50%"))
        self.assertGreaterEqual(px(room[-1]["padding-right"]), right + 44)
        self.assertEqual(stamp[-1].get("margin-right"), "0")

    def test_controller_sidebar_row_does_not_repeat_controller_and_puts_status_first(self):
        js = (STATIC/"ultra.js").read_text()
        line = next((row for row in js.splitlines() if row.startswith("const hubText=")), "")
        # Controller headings name the role. Sidebar status rows must not repeat it.
        self.assertNotIn("tr`Controller`", line)
        self.assertTrue(line, "hubText helper missing")
        self.assertLess(line.index("statusText"), line.index("newSession"))
        self.assertIn('put($("#hubRoom small"),space,hubText(space))', js)
        self.assertIn('room(chatPath(space),tr`${projects[space]} controller`,hubText(space),', js)
        self.assertIn('hit("chat",chatPath(id),"","",0,title,agents.has(id)?agentText(id):hubText(id),', js)
        with self.subTest("controller status"):
            if not (node := shutil.which("node")):
                self.skipTest("needs node")
            script = (
                "const agentFor=()=>'Claude',statusText=s=>s==='off'?'Disconnected':'Connected',"
                "newSession=s=>s==='fresh'?'New session since 09:30':'';\n"
                f"{line}\n"
                "console.log(JSON.stringify([hubText('ok'),hubText('off'),hubText('fresh')]));"
            )
            run = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True, timeout=15)
            self.assertEqual(json.loads(run.stdout), ["Claude · Connected", "Claude · Disconnected", "Claude · Connected · New session since 09:30"])

    def test_free_vram_word_is_never_hidden_in_top_bar(self):
        self.assertIn("tr`<i>Free</i> VRAM`", (STATIC/"ultra.js").read_text())
        hidden = [(name, media, sel) for name in ("ultra.css", "phone.css", "switcher.css", "overview.css")
                  for media, sel, props in rules(name) if props.get("display") == "none" and re.search(r"#hardware\b[^,]*\bi\b", sel)]
        self.assertEqual(hidden, [])
        plain = [props for media, sel, props in rules("ultra.css") if not media and sel == "#hardware i"]
        self.assertTrue(plain and plain[-1].get("font-style") == "normal")

    def test_top_bar_fits_at_tablet_and_compact_pinch_points(self):
        ultra, switcher, overview = rules("ultra.css"), rules("switcher.css"), rules("overview.css")
        combined = ultra + overview
        dot_media = [media for media, sel, props in ultra
                     if sel == "header[data-bar] #connections .signal" and props.get("font-size") == "0"]
        self.assertEqual(len(dot_media), 1, dot_media)
        compact = re.fullmatch(r"@media\(min-width:731px\) and \(max-width:(\d+)px\)", dot_media[0])
        self.assertIsNotNone(compact, dot_media[0])
        cut = int(compact[1])
        self.assertGreaterEqual(cut, 980)
        self.assertTrue(any(media == dot_media[0] and sel == "#switch" and "width" in props and px(props["width"]) <= 150
                            for media, sel, props in switcher))
        status_sel = {"#status", "header #status", "body>header #status"}
        hw_sel = {"#hardware", "header #hardware", "body>header #hardware"}
        conn_sel = {"#connections", "header #connections", "body>header #connections"}
        icon_sel = {"#status>[data-icon]", "header #status>[data-icon]"}
        for width in (390, 730, 730.5, 731, 1060, 1160, 1440):
            shown = [winning(combined, width, selectors, lambda p: p.get("display")) for selectors in (icon_sel, hw_sel, conn_sel)]
            self.assertEqual(shown, ["flex", "none", "none"] if width < 731 else ["none", "flex", "flex"], width)
        btn_sel = {"#status button", "header #status button"}
        sig_sel = {"#connections .signal", "header #connections .signal", "header:not([data-bar~=line]) #connections .signal"}
        gap = lambda p: px0(p["gap"]) if "gap" in p else None
        pad_left = lambda p: px0(p["padding-left"]) if "padding-left" in p else None
        # Specificity check: compact header #status rules must actually override ultra.css's earlier header #status {gap:9px}.
        self.assertLessEqual(winning(combined, 1200, status_sel, gap), 4)
        self.assertLessEqual(winning(combined, 731, status_sel, gap), 2)
        self.assertEqual(winning(combined, 731, status_sel, hpad), 0)
        self.assertEqual(winning(combined, cut + 1, status_sel, gap), 0)
        self.assertEqual(winning(combined, cut + 1, status_sel, hpad), 0)
        self.assertEqual(winning(combined, 1011, status_sel, gap), 0)
        self.assertEqual(winning(combined, 1011, status_sel, hpad), 0)
        # 731 px touch pinch point (corner mode): middle track must hold #status padding + CPU/GPU/Free VRAM + 5 account dots.
        hw_gap_731, conn_gap_731 = winning(combined, 731, hw_sel, gap), winning(combined, 731, conn_sel, gap)
        btn_pad_731 = winning(combined, 731, btn_sel, hpad)
        status_gap_731, status_pad_731 = winning(combined, 731, status_sel, gap), winning(combined, 731, status_sel, hpad)
        middle_731 = 731 - 2 * max(10.0, 731 * 0.0145) - 20 - (44 + 3 + 150 + 5 + 88) - (4 * 44 + 3 * 5)
        status_731 = 2 * status_pad_731 + (25 + 27 + 62) + 2 * hw_gap_731 + 2 * btn_pad_731 + status_gap_731 + (5 * 8) + 4 * conn_gap_731 + 2 * btn_pad_731
        self.assertLessEqual(status_731, middle_731)
        # 981 px (first width with 5 named accounts) and 1011 px (where overview.css's max-width:1010px ends).
        self.assertLessEqual(winning(combined, cut + 1, sig_sel, pad_left), 8)
        for width in (cut + 1, 1011):
            hw_gap, conn_gap = winning(combined, width, hw_sel, gap), winning(combined, width, conn_sel, gap)
            btn_pad = winning(combined, width, btn_sel, hpad)
            s_gap, s_pad = winning(combined, width, status_sel, gap), winning(combined, width, status_sel, hpad)
            sig_pad = winning(combined, width, sig_sel, pad_left)
            pill = cascade(("switcher.css", "phone.css"), lambda s: s == "#switch", width, coarse=True)
            middle = width - 2 * max(10.0, min(24.0, width * 0.0145)) - 20 - (44 + 3 + px(pill["width"]) + 5 + 88) - (4 * 44 + 3 * 5)
            status = 2 * s_pad + (25 + 27 + 62) + 2 * hw_gap + 2 * btn_pad + s_gap + (39 + 36 + 40 + 28 + 57) + 5 * sig_pad + 4 * conn_gap + 2 * btn_pad
            # Leave at least 15 px of headroom for wider system fonts such as DejaVu Sans.
            self.assertLessEqual(status + 15, middle, f"width={width} status={status} middle={middle}")

    def test_picture_review_buttons_and_columns_avoid_cramping_and_overflow(self):
        rows = rules("ultra.css")
        button = [props for media, sel, props in rows if not media and sel == ".picture-column .row button"][-1]
        self.assertEqual(button.get("flex"), "1 1 auto")
        self.assertEqual(button.get("overflow"), "hidden")
        self.assertEqual(button.get("text-overflow"), "ellipsis")
        self.assertNotIn("min-width", button)
        pad = button["padding"].split()
        self.assertGreaterEqual(px(pad[1] if len(pad) > 1 else pad[0]), 6)
        if "max-width" in button:
            self.assertGreaterEqual(px(button["max-width"]), 105)
        base_cols = [props["grid-template-columns"] for media, sel, props in rows
                     if not media and sel == ".picture-grid,.picture-heads" and "grid-template-columns" in props][-1]
        base_min = re.search(r"minmax\((\d+(?:\.\d+)?)px\s*,\s*1fr\)", base_cols)
        self.assertIsNotNone(base_min, base_cols)
        self.assertGreaterEqual(float(base_min[1]), 215)
        self.assertLessEqual(float(base_min[1]), 224)
        phone_cols = [props["grid-template-columns"] for media, sel, props in rows
                      if media == "@media(max-width:730px)" and sel == ".picture-grid,.picture-heads" and "grid-template-columns" in props][-1]
        phone_min = re.search(r"(?:max|minmax)\((\d+(?:\.\d+)?)px\s*,", phone_cols)
        self.assertIsNotNone(phone_min, phone_cols)
        self.assertGreaterEqual(float(phone_min[1]), 215)

    def test_filter_strip_buttons_stay_at_least_44px_wide_on_touch(self):
        selectors = coarse_min_width_selectors()
        for cls in (".rp-filter", ".ov-filter", ".hs-pick", ".usage-toolbar"):
            chain = [{"tag": "main"}, {"tag": "div", "cls": {cls[1:]}}, {"tag": "button"}]
            covered = any(_matches(s, chain) for s in selectors)
            self.assertTrue(covered, f"{cls} button missing from coarse min-width:44px rule: {selectors}")


if __name__ == "__main__":
    unittest.main()
