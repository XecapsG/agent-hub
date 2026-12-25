"""For tests that load a script of the page alone in Node: the words it wants."""
import shutil
from pathlib import Path

from hub.server import STATIC

BROWSER = """globalThis.NodeFilter??={SHOW_TEXT:4};
if(globalThis.document){document.createTreeWalker??=()=>({nextNode:()=>null});document.body??={};document.body.querySelectorAll??=()=>[];document.documentElement.classList??={remove(){}};}
"""


def page_words(folder):
    """A copy of lang.js in the folder gets the table of the other language, and here, where the keys are Chinese, the parts of a browser it reads at the start."""
    folder = Path(folder)
    for name in ("english.js", "chinese.js"):
        if (STATIC/name).exists():
            shutil.copy(STATIC/name, folder)
    if not (STATIC/"english.js").exists():
        return
    if not (folder/"targets.js").exists():
        (folder/"targets.js").write_text("export const targets=[];")
    if (folder/"lang.js").exists():
        (folder/"lang.js").write_text(BROWSER+(STATIC/"lang.js").read_text())
