"""For tests that load a script of the page alone in Node: the words it wants."""
import shutil
from pathlib import Path

from hub.server import STATIC

BROWSER = """globalThis.NodeFilter??={SHOW_TEXT:4};
if(globalThis.document){document.createTreeWalker??=()=>({nextNode:()=>null});document.body??={};document.body.querySelectorAll??=()=>[];document.documentElement.classList??={remove(){}};}
"""


def search_helper():
    source = (STATIC/"ui.js").read_text()
    start = source.index("export function searchFor(")
    return source[start:source.index("\n}", start)+2]+"\n"


def page_words(folder):
    """Supply the other language and the browser methods that lang.js reads at startup."""
    folder = Path(folder)
    shutil.copy(STATIC/"clock.js", folder)
    for name in ("english.js", "chinese.js"):
        if (STATIC/name).exists():
            shutil.copy(STATIC/name, folder)
    # Chinese source needs the real translator even when the test supplies a stub.
    # The public copy can keep its stubs, but its real lang.js needs the same browser.
    translate = (STATIC/"english.js").exists()
    if translate and not (folder/"targets.js").exists():
        (folder/"targets.js").write_text("export const targets=[];")
    script = folder/"lang.js"
    if script.is_file():
        source = (STATIC/"lang.js").read_text()
        if translate or script.read_text() == source:
            script.write_text(BROWSER+source)
