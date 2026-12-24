"""The frosted surfaces of the page: hub/static/glass.js and the rules that use it."""
from pathlib import Path
import re
import unittest

from hub import server

STATIC = Path(server.__file__).parent/"static"


class Glass(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
