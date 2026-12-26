"""Run the page with separate server, wall and elapsed clocks."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hub.server import STATIC
from page_words import page_words


@unittest.skipUnless(shutil.which("node"), "needs node")
class DeviceClock(unittest.TestCase):
    def test_readings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("ui.js", "lang.js"):
                shutil.copy(STATIC/name, root/name)
            page_words(root)
            (root/"package.json").write_text('{"type":"module"}')
            (root/"check.js").write_text("""
import assert from "node:assert/strict";
const base=1800000000;
let wall=base*1000, elapsed=0;
Date.now=()=>wall;
Object.defineProperty(globalThis,"performance",{value:{now:()=>elapsed}});
const signal={dataset:{signal:base,limit:600,code:"active"}};
globalThis.document={documentElement:{lang:"en"},querySelectorAll:s=>s==="[data-signal]"?[signal]:[]};
const {age,answer,isOld,reading,sampled,tick,when}=await import("./ui.js");
const reply=at=>answer(Promise.resolve({ok:true,headers:{get:key=>key==="Date"&&at?new Date(at*1000).toUTCString():null},json:async()=>({})}));
const label=when(base), recent=age(base);
await reply(base);
for(const skew of [-180,180,-3600,3600,-172800,172800,31536000]){
  wall=(base+skew)*1000;
  await reply(base);
  assert.equal(when(base),label);
  assert.equal(age(base),recent);
  assert.equal(isOld(sampled(base)),false);
  assert.equal(isOld(sampled(base+31)),true);
  assert.equal(isOld(sampled(base-180)),true);
  assert.notEqual(reading({left:10,reset:base+5},"10%"),"—");
  tick();
  assert.equal(signal.dataset.state,"active");
}
// A phone that slept for two hours: the counter of the browser stood still, the readings are old all the same.
wall+=7200000;
assert.equal(isOld(sampled(base)),true);
wall-=7200000;
wall-=31536000000;
elapsed+=600000;
await reply(null);
await reply(base-10);
tick();
assert.equal(signal.dataset.state,"unknown");
assert.equal(reading({left:10,reset:base+5},"10%"),"—");
await reply(base+86400);
assert.equal(age(base+86400),recent);
""")
            run = subprocess.run(["node", "check.js"], cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
