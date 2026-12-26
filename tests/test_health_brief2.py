"""Sessions page layout: hub/static/health.css and hub/static/health.js."""
from pathlib import Path
import re
import unittest

from hub import server

STATIC = Path(server.__file__).parent/"static"


def rule(css, selector):
    """The first top-level declaration block for `selector`."""
    top = css.split("@container", 1)[0]
    found = re.search(r"(?m)^\s*"+re.escape(selector)+r"\s*\{([^}]*)\}", top)
    assert found, selector
    return found[1]


def block(css, header):
    """The body inside `{ ... }` following `header`, respecting nested braces."""
    start = css.index("{", css.index(header))+1
    depth = 1
    for i in range(start, len(css)):
        depth += (css[i] == "{")-(css[i] == "}")
        if not depth:
            return css[start:i]
    raise AssertionError(header)


def tracks(value):
    """Split a CSS grid-template-columns value on top-level spaces."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(value):
        depth += (ch == "(")-(ch == ")")
        if ch.isspace() and not depth:
            if i > start:
                parts.append(value[start:i])
            start = i+1
    if start < len(value):
        parts.append(value[start:])
    return parts


class HealthLayout(unittest.TestCase):
    def test_metrics_columns_grow_for_prefixed_values_with_even_gaps(self):
        css = (STATIC/"health.css").read_text()
        js = (STATIC/"health.js").read_text()
        # health.js prefixes Worked and Compacted with "at least " when earlier records are missing.
        self.assertIn("least(s,hours(s.worked))", js)
        self.assertIn("least(s,tr`${s.compactions}", js)
        body = rule(css, ".hs-row dl")
        cols = tracks(re.search(r"grid-template-columns:([^;]+)", body)[1].strip())
        self.assertEqual(len(cols), 5)
        mins = []
        for col in cols:
            found = re.fullmatch(r"minmax\((\d+)px,\s*(auto|max-content)\)", col)
            self.assertIsNotNone(found, col)
            mins.append(int(found[1]))
        # Running since needs room for English dates; Worked is narrow so short hours do not leave a hole.
        self.assertGreaterEqual(mins[0], 104)
        self.assertLessEqual(mins[1], 76)
        self.assertGreaterEqual(mins[2], 76)
        self.assertGreaterEqual(mins[3], 96)
        self.assertGreaterEqual(mins[4], 80)
        gap = [int(n) for n in re.findall(r"(\d+)px", re.search(r"gap:([^;]+)", body)[1])]
        self.assertGreaterEqual(gap[-1], 14)

    def test_wrapped_role_badge_has_no_left_indent(self):
        css = (STATIC/"health.css").read_text()
        who = rule(css, ".hs-who b")
        role = rule(css, ".hs-role")
        self.assertRegex(who, r"\bdisplay:\s*flex\b")
        self.assertRegex(who, r"\bflex-wrap:\s*wrap\b")
        self.assertRegex(who, r"\bgap:\s*[^;]+")
        self.assertNotRegex(role, r"\bmargin(?:-left)?\s*:")
        self.assertNotRegex(role, r"\bvertical-align\s*:")

    def test_mid_width_metrics_wrap_instead_of_shrinking_below_nowrap_text(self):
        css = (STATIC/"health.css").read_text()
        mid = rule(block(css, "@container(max-width:1020px)"), ".hs-row dl")
        self.assertNotRegex(mid, r"minmax\(\s*0\b")
        self.assertRegex(mid, r"\bdisplay:\s*flex\b")
        self.assertRegex(mid, r"\bflex-wrap:\s*wrap\b")
        gap = [int(n) for n in re.findall(r"(\d+)px", re.search(r"gap:([^;]+)", mid)[1])]
        self.assertGreaterEqual(gap[-1], 14)
        narrow = rule(block(css, "@container(max-width:520px)"), ".hs-row dl")
        self.assertRegex(narrow, r"\bdisplay:\s*grid\b")
        self.assertIn("repeat(2,minmax(0,1fr))", narrow)


if __name__ == "__main__":
    unittest.main()
