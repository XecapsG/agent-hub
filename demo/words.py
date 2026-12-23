"""`bin/hub demo --lang zh`: outside.py, content.py, stage.py and web.py are loaded with the words of chinese.py.

These four are written in one language, so the story stays readable. Loading replaces each text that chinese.py knows in their syntax
tree, also inside an f-string or a sum of texts. tests/test_chinese.py finds an entry without a text.
"""
import ast
from importlib import machinery, util
from pathlib import Path
import re
import sys

from .chinese import MARK, WORDS

FOLDER = Path(__file__).resolve().parent
MODULES = ("outside", "content", "stage", "web")
GAP = re.compile(r"\{(\d+)\}")


def parts(node):
    """The text of a node with {0}, {1} … for its values, and these values. None: not a text."""
    if isinstance(node, ast.Constant):
        return (node.value, []) if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        text, values = "", []
        for part in node.values:
            if isinstance(part, ast.Constant):
                text += part.value
            else:
                text += "{%d}" % len(values)
                values.append(part)
        return text, values
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        sides = [parts(side) for side in (node.left, node.right)]
        if sides == [None, None]:
            return None
        text, values = "", []
        for side, found in zip((node.left, node.right), sides):
            words, inner = found or ("{0}", [ast.FormattedValue(side, -1)])
            shift = len(values)
            text += GAP.sub(lambda m: "{%d}" % (int(m[1])+shift), words) if inner else words
            values += inner
        return text, values
    return None


class Translate(ast.NodeTransformer):
    """`seen` collects every text that was replaced, for the test."""
    def __init__(self, words=WORDS):
        self.words, self.seen = words, []

    def visit_Expr(self, node):
        # A text that stands alone is a description of the code.
        return node if isinstance(node.value, ast.Constant) else self.generic_visit(node)

    def visit(self, node):
        found = parts(node)
        if not found or found[0] not in self.words:
            return super().visit(node)
        text, values = found
        self.seen.append(text)
        if not values:
            return ast.copy_location(ast.Constant(self.words[text]), node)
        values = [self.visit(value) for value in values]
        pieces = GAP.split(self.words[text])
        return ast.copy_location(ast.JoinedStr([values[int(piece)] if number % 2 else ast.Constant(piece) for number, piece in enumerate(pieces)]), node)


class Loader(machinery.SourceFileLoader):
    def get_code(self, name):
        # Without the stored bytecode, which is English.
        tree = Translate().visit(ast.parse(self.get_data(self.path)))
        return compile(ast.fix_missing_locations(tree), self.path, "exec", dont_inherit=True)


class Finder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        package, _, last = name.rpartition(".")
        if package != __package__ or last not in MODULES:
            return None
        file = str(FOLDER/(last+".py"))
        return util.spec_from_file_location(name, file, loader=Loader(name, file))


def use(language):
    """Before any of the four is imported. Returns the folder with the settings of that language."""
    if language == "zh":
        sys.meta_path.insert(0, Finder)
        return FOLDER/"config/zh"
    return FOLDER/"config"


def chinese():
    return Finder in sys.meta_path


def mark():
    """What demo.js writes beside the name: the word, what it means, that a click begins again, and what it says meanwhile."""
    return MARK if chinese() else ["Demo", "The projects, chats and numbers here are invented. No AI or account is connected.",
                                   " Click to begin the story again.", "Starting over…"]


def picture(name):
    """Pictures with writing on them exist twice. web.py and the others ask here, so the Chinese story shows the Chinese one."""
    own = FOLDER/"pictures/zh"/name
    return own if chinese() and own.exists() else FOLDER/"pictures"/name
