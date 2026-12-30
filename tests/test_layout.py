"""Responsive layout and touch-target rules in hub/static/*.css."""
from pathlib import Path
import re
import unittest

from hub import server
from test_glass import _matches

STATIC = Path(server.__file__).parent/"static"


def parse_rules(name):
    """Returns [(media, selector, decls)] for style rules in hub/static/name."""
    text = re.sub(r"/\*.*?\*/", "", (STATIC/name).read_text(), flags=re.S)

    def walk(body, media=""):
        pos, end = 0, len(body)
        while pos < end:
            while pos < end and body[pos].isspace():
                pos += 1
            if pos >= end:
                break
            start = pos
            while pos < end and body[pos] not in "{;":
                pos += 1
            if pos >= end or body[pos] == ";":
                pos += 1
                continue
            head = " ".join(body[start:pos].split())
            pos += 1
            depth, inner = 1, pos
            while pos < end and depth:
                depth += (body[pos] == "{")-(body[pos] == "}")
                pos += 1
            inside = body[inner:pos-1]
            if head.startswith("@media"):
                yield from walk(inside, (media+" and " if media else "")+head[6:].strip())
            elif not head.startswith("@"):
                decls = {}
                for part in inside.split(";"):
                    if ":" in part:
                        prop, val = part.split(":", 1)
                        decls[prop.strip()] = " ".join(val.split())
                yield media, head, decls

    return list(walk(text))


def split_selectors(selector):
    parts, start, depth = [], 0, 0
    for i, ch in enumerate(selector):
        depth += (ch == "(")-(ch == ")")
        if ch == "," and not depth:
            parts.append(selector[start:i].strip())
            start = i+1
    parts.append(selector[start:].strip())
    return parts


def media_matches(media, width, coarse=False, height=900):
    if not media:
        return True
    portrait = height > width
    for key, val in re.findall(r"\(\s*([\w-]+)\s*:\s*([^)]+?)\s*\)", media):
        if key == "min-width" and width < int(val.removesuffix("px")):
            return False
        if key == "max-width" and width > int(val.removesuffix("px")):
            return False
        if key == "max-height" and height > int(val.removesuffix("px")):
            return False
        if key == "pointer" and (val == "coarse") != coarse:
            return False
        if key == "orientation" and (val == "portrait") != portrait:
            return False
        if key == "hover" and (val == "none") != coarse:
            return False
        if key == "prefers-reduced-motion":
            return False
    return True


def specificity(sel):
    while ":is(" in sel:
        start = sel.index(":is(")
        depth, i = 1, start+4
        while depth:
            depth += (sel[i] == "(")-(sel[i] == ")")
            i += 1
        best = max(split_selectors(sel[start+4:i-1]), key=specificity)
        sel = sel[:start]+best+sel[i:]
    sel = re.sub(r":not\(([^()]*)\)", r"\1", sel)
    ids = len(re.findall(r"#[\w-]+", sel))
    pseudo_el = len(re.findall(r"::[\w-]+", sel))
    clean = re.sub(r"::[\w-]+", "", sel)
    attrs = len(re.findall(r"\[[^\]]*\]", clean))
    clean = re.sub(r"\[[^\]]*\]", "", clean)
    classes = len(re.findall(r"\.[\w-]+|:[a-zA-Z][\w-]*(?:\([^)]*\))?", clean))
    clean = re.sub(r"\.[\w-]+|:[a-zA-Z][\w-]*(?:\([^)]*\))?|#[\w-]+", " ", clean)
    elems = len(re.findall(r"\b[a-zA-Z][\w-]*\b", clean))
    return ids, classes+attrs, elems+pseudo_el


def expand(decls):
    out = []
    for prop, raw in decls.items():
        important = raw.endswith("!important")
        val = raw[:-10].strip() if important else raw
        add = lambda p, v: out.append((p, v, important))
        if prop in ("padding", "margin"):
            parts = val.split()
            sides = (parts*4)[:4] if len(parts) == 1 else (parts[0], parts[1], parts[0], parts[1]) if len(parts) == 2 else (parts[0], parts[1], parts[2], parts[1]) if len(parts) == 3 else parts[:4]
            for side, v in zip(("top", "right", "bottom", "left"), sides):
                add(f"{prop}-{side}", v)
        elif prop == "padding-inline":
            parts = val.split()
            add("padding-left", parts[0])
            add("padding-right", parts[1] if len(parts) > 1 else parts[0])
        elif prop == "overflow":
            parts = val.split()
            add("overflow-x", parts[0])
            add("overflow-y", parts[1] if len(parts) > 1 else parts[0])
        else:
            add(prop, val)
    return out


def cascade(sheets, match_sel, width, coarse=False, height=900):
    won, order = {}, 0
    for name in sheets:
        for media, selector, decls in parse_rules(name):
            if not media_matches(media, width, coarse, height):
                continue
            hits = [s for s in split_selectors(selector) if match_sel(s)]
            if not hits:
                continue
            spec = max(specificity(s) for s in hits)
            order += 1
            for prop, val, important in expand(decls):
                rank = (int(important), spec, order)
                if prop not in won or rank >= won[prop][0]:
                    won[prop] = (rank, val)
    return {prop: val for prop, (_, val) in won.items()}


def px(val):
    return 0.0 if val == "0" else float(val.removesuffix("px"))


class Layout(unittest.TestCase):
    def test_thumb_room_for_chat_text_and_links(self):
        view = [{"tag": "main"}, {"tag": "section", "id": "thread"}, {"tag": "div", "id": "view"}]
        agent = view + [{"tag": "div", "cls": {"dialogue"}}, {"tag": "div", "cls": {"bubble", "agent"}}]
        for width in (360, 390, 430):
            def style(chain):
                return cascade(("ultra.css", "reports.css", "phone.css"), lambda sel: _matches(sel, chain), width, coarse=True)

            with self.subTest(width=width, part="reply"):
                self.assertEqual(style(agent).get("padding-left"), "0")
                label = style(agent + [{"tag": "small"}])
                self.assertEqual(label.get("margin-left"), "var(--indent)")
                self.assertGreaterEqual(px(label.get("min-height", "0")), 29)
            targets = [
                agent + [{"tag": "span", "cls": {"words"}}, {"tag": "a"}],
                agent + [{"tag": "div", "cls": {"chat-table"}}, {"tag": "td"}, {"tag": "a"}],
                [{"tag": "dialog", "cls": {"media-preview"}}, {"tag": "div", "cls": {"row"}}, {"tag": "a"}],
                view[:-1] + [{"tag": "div", "id": "notice"}, {"tag": "a"}],
                view + [{"tag": "div", "cls": {"extraTools"}}, {"tag": "label", "cls": {"original"}}],
                view + [{"tag": "div", "cls": {"reports-page"}}, {"tag": "article", "cls": {"dc-card"}}, {"tag": "textarea"}],
            ]
            for target in targets:
                with self.subTest(width=width, target=target[-2:]):
                    hit = style(target)
                    self.assertGreaterEqual(px(hit.get("min-height", "0")), 44)
                    self.assertGreaterEqual(px(hit.get("min-width", "0")), 44)
                    if target[-1]["tag"] == "a":
                        self.assertIn(hit.get("display"), ("inline-flex", "inline-block", "flex", "block"))

    def test_retired_widgets_have_no_rules(self):
        old = (r"button#status\b|#topic (?:\.soft\b|\.meta span\+span|\.topic-name b\b)|"
               r"\.compose-actions (?:#mic|button\[type=submit\]|small|\.primary)|\.chat-head (?:img|h2|:is\(img,h2\))|\.welcome img|"
               r"\.stream::?(?:before|after)|\.choices button:first-child|#view \.welcome:before|"
               r"nav a\b|\.brand(?: b\b|>div\b| svg\b)|aside:has\(#attention|"
               r"\.(?:mark|numeric|source|alert|hidden)(?![\w-])|"
               r"body\[data-view=briefing\]|\[data-pinned=true\]|"
               r"(?:#controllers|\.(?:skip|showBrief|gauge|g-track|g-scale|g-use|issue|"
               r"chibi\.hop|chat-context|last-sync|account-link))(?![\w-])")
        for name in ("app.css", "ultra.css", "floating.css"):
            with self.subTest(name=name):
                self.assertEqual([s for _, s, _ in parse_rules(name) if re.search(old, s)], [])

    def test_no_wholly_overridden_declarations(self):
        # The approval fixture also uses app.css alone. Check that layer separately.
        # An unconditional rule wins in narrower media too, for the same selector and priority.
        page = (STATIC/"ultra.html").read_text()
        linked = re.findall(r'<link rel="stylesheet" href="/([\w.-]+\.css)"', page)
        self.assertIn("phone.css", linked)
        for group in (["app.css"], linked):
            later = set()
            dead = []
            for name in reversed(group):
                for media, head, props in reversed(parse_rules(name)):
                    selectors = split_selectors(head)
                    for prop, value in props.items():
                        important = value.endswith("!important")
                        if all((s, prop, media, important) in later or (s, prop, "", important) in later
                               for s in selectors):
                            dead.append((name, media, head, prop))
                        later.update((s, prop, media, important) for s in selectors)
            self.assertEqual(dead, [])

    def test_nearby_rules_share_the_same_declarations(self):
        for name in ("ultra.css", "phone.css", "ring.css"):
            rules = parse_rules(name)
            for (media, a, left), (other, b, right) in zip(rules, rules[1:]):
                if media != other:
                    continue
                # Keep vendor selectors and progressive enhancements in separate blocks.
                if "::-" in a+b or (":has(" in a) != (":has(" in b):
                    continue
                with self.subTest(name=name, first=a, second=b):
                    self.assertNotEqual(a, b)
                    self.assertNotEqual(left, right)

    def test_folded_shortcuts_scroll_in_short_windows(self):
        # Controller, six agents, pictures, tasks, search and settings at 962 x 600.
        strip = cascade(("ultra.css", "phone.css"), lambda s: s == "#strip", 962, coarse=True, height=600)
        item = cascade(("ultra.css", "phone.css"), lambda s: s == "#strip :is(button,a)", 962, coarse=True, height=600)
        needed = 11*px(item["height"]) + 10*px(strip["gap"]) + px(strip["padding-top"]) + px(strip["padding-bottom"])
        self.assertGreater(needed, 600-64)
        self.assertEqual(strip.get("overflow-y"), "auto")
        self.assertEqual(item.get("flex"), "none")

    def test_files_leave_room_for_the_preview(self):
        body = cascade(("files.css",), lambda s: s == ".fl-body", 800)
        self.assertEqual(body["grid-template-columns"], "min(40%,340px) minmax(0,1fr)")
        self.assertEqual(cascade(("files.css",), lambda s: s == ".fl-body", 600)["display"], "block")

    def test_tablet_controls(self):
        scope = "@supports not (-webkit-touch-callout:none) {\n  @media (any-pointer:coarse) and (min-width:491px) {"
        css = (STATIC/"ultra.css").read_text()
        self.assertIn(scope, css)
        block = css.split(scope)[1].split("\n  }")[0]
        for selector, rule in [
            ("dialog #settings [type=range]", "height:40px"),
            ("header #status", "overflow-x:auto"),
            ("header #status>button", "flex:none"),
            ("header[data-bar] #status #connections", "min-width:36px"),
            (".hs-page button.hs-task", "min-width:36px"),
            (".extraTools .original", "min-height:36px"),
            ('a[href^="#projects/"]', "min-height:36px"),
            ('a[href^="#plan/"]', "min-height:36px"),
            ('a[href="#plan"]', "min-height:36px"),
            ("#settings #desktopRow a.soft", "min-height:36px"),
        ]:
            with self.subTest(selector=selector):
                self.assertRegex(block, re.escape(selector) + r"[^{}]*\{[^}]*" + rule)

    def test_viewer_chat_ends_at_the_visible_bottom_with_a_keyboard(self):
        for width in (320, 390, 730):
            got = cascade(("floating.css", "phone.css"), lambda s: s == ".typing dialog>#floating", width, coarse=True)
            self.assertEqual(got.get("bottom"), "calc(100% - var(--full))")
        self.assertFalse(cascade(("phone.css",), lambda s: s == ".typing dialog>#floating", 844, coarse=True))

    def test_tight_keyboard_keeps_the_focused_search_and_its_column(self):
        rules = {sel: props for _, sel, props in parse_rules("phone.css") if sel.startswith(".tight.typing")}
        hide, = [sel for sel in rules if "#rail" in sel and "display" in rules[sel]]
        self.assertIn("#rail:not(:focus-within)", hide)
        grid, = [sel for sel in rules if "grid-template-columns" in rules[sel]]
        self.assertIn("main:not(:has(#rail:focus-within))", grid)

    def test_dialog_clears_the_notch_and_fits_above_the_keyboard(self):
        for width in (375, 393, 844):
            got = cascade(("phone.css",), lambda s: s == ".typing dialog[open]:not(:has(>#floating))", width, coarse=True)
            self.assertEqual(got["margin-block"], "calc(6px + env(safe-area-inset-top)) auto")
            self.assertEqual(got["max-height"], "calc(var(--full) - 12px - env(safe-area-inset-top))")

    def test_tablet_workspace_faces_keep_finger_width(self):
        html = (STATIC/"ultra.html").read_text()
        self.assertLess(html.index("/switcher.css"), html.index("/phone.css"))
        face = lambda s: s in (".sw-face", "header .sw-face", "header button") or bool(re.fullmatch(r"body>header :is\([^)]*\.sw-face[^)]*\)", s))
        for width in (731, 800, 1280, 1420):
            got = cascade(("switcher.css", "phone.css"), face, width, coarse=True)
            self.assertGreaterEqual(max(px(got.get("width", "0")), px(got.get("min-width", "0"))), 44, width)
            self.assertGreaterEqual(max(px(got.get("height", "0")), px(got.get("min-height", "0"))), 44, width)

    def test_workspace_picker_uses_the_visible_height_while_typing(self):
        for width in (360, 390, 430, 844):
            got = cascade(("switcher.css", "phone.css"), lambda s: s in ("#spaces", ".typing #spaces"), width, coarse=True)
            self.assertIn("var(--full)", got["max-height"])

    def test_touch_labels_wrap_without_a_mouse_tooltip(self):
        for selector in (".rp-way b", ".picked-file b"):
            got = cascade(("app.css", "reports.css", "phone.css"), lambda s: s == selector, 360, coarse=True)
            self.assertEqual(got.get("white-space"), "normal", selector)
            self.assertEqual(got.get("overflow-wrap"), "anywhere", selector)

    def test_touch_options_clear_the_agent_name(self):
        for width in (360, 390, 430, 800, 844, 932):
            room = cascade(("ultra.css", "phone.css"), lambda s: s == "#hosted .agent-entry .room", width, coarse=True)
            button = cascade(("ultra.css",), lambda s: s == ".agent-entry .chat-options", width)
            self.assertGreaterEqual(px(room["padding-right"]), px(button["right"]) + 44)

    def test_english_switcher_fits_short_names_at_tablet_widths(self):
        pill = lambda s: s in ("#switch", ":lang(en) #switch")
        arrow = lambda s: s in ("#switch .i", ":lang(en) #switch .i")
        for width in (731, 800, 930):
            got = cascade(("switcher.css", "phone.css"), pill, width, coarse=True, height=1280)
            chev = cascade(("switcher.css", "phone.css"), arrow, width, coarse=True, height=1280)
            room = px(got["width"])-px(got["padding-left"])-px(got["padding-right"])-px(got["--face"])-2*px(got["gap"])-px(chev["width"])
            self.assertEqual(px(got["width"]), 150, width)
            self.assertLessEqual(px(got["font-size"]), 15, width)
            self.assertGreaterEqual(room/px(got["font-size"]), 5.2, (width, room, got["font-size"]))

    def test_switcher_dot_clears_chevron_on_tablets_and_phones(self):
        pill = lambda s: s in ("#switch", ":lang(en) #switch")
        arrow = lambda s: s in ("#switch .i", ":lang(en) #switch .i")
        dot = lambda s: s == "#switch::after" or s.startswith("#switch:is(") and s.endswith("::after")
        for width in (360, 730, 731, 800, 1024, 1280, 1420, 1440):
            box = cascade(("switcher.css",), pill, width)
            chev = cascade(("switcher.css",), arrow, width)
            mark = cascade(("switcher.css",), dot, width)
            ring = float(re.search(r"0 0 0 ([\d.]+)px", mark["box-shadow"])[1])
            dot_bottom = px(mark["top"])+px(mark["height"])+ring
            # The chevron SVG path is m6 9 6 6 6-6 in a 24x24 box with stroke-width 2.4.
            chev_top = (px(box["height"])-px(chev["height"]))/2+(9-1.2)/24*px(chev["height"])
            self.assertLess(dot_bottom, chev_top, (width, dot_bottom, chev_top))

    def test_sidebar_hosted_keeps_same_scrollbar_gutter_as_list(self):
        hosted = cascade(("ultra.css",), lambda s: s == "#hosted", 1440)
        listed = cascade(("ultra.css",), lambda s: s == "#list", 1440)
        self.assertEqual((hosted["scrollbar-gutter"], hosted["scrollbar-width"]), (listed["scrollbar-gutter"], listed["scrollbar-width"]))
        self.assertEqual((hosted["scrollbar-gutter"], hosted["scrollbar-width"]), ("stable", "thin"))
        self.assertIn(hosted["overflow-y"], ("auto", "scroll"))
        self.assertEqual(hosted["overflow-x"], "hidden")
        aides = cascade(("ultra.css", "overview.css"), lambda s: s in (".aides", "#hosted>.aides:last-child", "#hosted .aides:last-child"), 1440)
        self.assertEqual(px(aides["margin-bottom"]), 0)

    def test_reports_filter_buttons_keep_finger_width_on_phones(self):
        btn = lambda s: _matches(s, [{"tag": "main"}, {"tag": "div", "cls": {"workspace", "reports-page"}},
                                     {"tag": "div", "cls": {"rp-filter"}}, {"tag": "button"}])
        bar = lambda s: s in (".workspace .rp-filter", ".rp-filter") or bool(re.fullmatch(r"\.workspace :is\([^)]*\.rp-filter[^)]*\)", s))
        for width in (360, 730):
            got = cascade(("ultra.css", "reports.css", "phone.css"), btn, width, coarse=True)
            row = cascade(("ultra.css", "reports.css", "phone.css"), bar, width, coarse=True)
            self.assertGreaterEqual(px(got.get("min-width", "0")), 44, width)
            self.assertGreaterEqual(px(got["padding-left"]), 9, width)
            self.assertGreaterEqual(px(got["padding-right"]), 9, width)
            self.assertEqual(row["overflow-x"], "auto", width)

    def test_picture_review_buttons_fit_send_back_label(self):
        btn = cascade(("ultra.css",), lambda s: s == ".picture-column .row button", 360)
        self.assertEqual(btn["flex"], "1 1 auto")
        self.assertGreaterEqual(px(btn["padding-left"]), 6)
        self.assertGreaterEqual(px(btn["padding-right"]), 6)
        wide = cascade(("ultra.css",), lambda s: s == ".picture-grid", 1200)["grid-template-columns"]
        self.assertEqual(wide, cascade(("ultra.css",), lambda s: s == ".picture-heads", 1200)["grid-template-columns"])
        self.assertGreaterEqual(float(re.search(r"minmax\(([\d.]+)px", wide)[1]), 210)
        phone = cascade(("ultra.css",), lambda s: s == ".picture-grid", 360)["grid-template-columns"]
        self.assertEqual(phone, cascade(("ultra.css",), lambda s: s == ".picture-heads", 360)["grid-template-columns"])
        track = re.search(r"repeat\(var\(--columns\),\s*(.+)\)$", phone)[1]
        for width in (320, 360):
            sizes = [float(n)*(width/100 if unit == "vw" else 1) for n, unit in re.findall(r"([\d.]+)(px|vw)", track)]
            self.assertGreaterEqual(max(sizes) if track.startswith("max(") else sizes[0], 228, (width, phone))

    def test_no_rule_makes_the_browser_style_the_whole_page_for_every_change(self):
        # The browser keeps one list of what all the rules `X:has(…) Y` may change. A Y without a name puts the whole page on it, and an X that
        # holds the chat makes every letter and every line of a chat ask for that list. A class in front of :has() switches a rule off cheaply.
        def outside(selector):  # Without what stands in brackets.
            while (short := re.sub(r"\([^()]*\)|\[[^\]]*\]", "", selector)) != selector:
                selector = short
            return selector

        found = 0
        demo = STATIC.parents[1]/"demo/page"
        for name in sorted((*STATIC.glob("*.css"), *demo.glob("*.css"))):
            for _, head, _ in parse_rules(name):
                self.assertNotIn("body:has(", head, name)
                for selector in re.split(r",(?![^()]*\))", head):
                    plain = outside(re.sub(r":is\([^()]*\)", ".named", selector))
                    if ":has" not in plain:
                        continue
                    found += 1
                    parts = re.split(r"\s*[>+~]\s*|\s+", plain.strip())
                    if ":has" not in parts[-1]:
                        self.assertTrue(re.sub(r"::?[\w-]+", "", parts[-1]), (name, selector))
                    for part in parts[:-1]:
                        if ":has" in part and "(>" not in selector:
                            self.assertNotRegex(part, r"^(body|html|:root|#thread|#view)(:|$)", (name, selector))
        self.assertGreater(found, 20)

    def test_topic_padding_matches_content_gutter_on_phones(self):
        topic = lambda s: s in ("#topic", "#topic.row", "#thread #topic", "#thread #topic.row")
        for width in (320, 360, 365, 412, 730):
            got = cascade(("ultra.css", "phone.css"), topic, width, coarse=True)
            page = cascade(("ultra.css", "phone.css"), lambda s: s == ".workspace", width, coarse=True)
            self.assertEqual((px(got["padding-left"]), px(got["padding-right"])), (12, 12), width)
            self.assertEqual((px(got["padding-left"]), px(got["padding-right"])), (px(page["padding-left"]), px(page["padding-right"])), width)


if __name__ == "__main__":
    unittest.main()
