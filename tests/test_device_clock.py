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
    def test_server_dates_in_views(self):
        # These views compare server timestamps. The device clock can be days out.
        for name in "asks brief health overview pieces reports switcher timeline usage views".split():
            with self.subTest(view=name):
                self.assertNotIn("Date.now()", (STATIC/(name+".js")).read_text())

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
// The phone slept before the very first response reached the page.
{
  const {syncClock,serverNow}=await import("./clock.js?first");
  const start=wall,reply={ok:true,headers:new Headers({Date:new Date(start).toUTCString()})};
  wall+=7200000;
  syncClock(reply,start);
  assert.equal(serverNow()-start,7200000);
  // A normal slow request can still teach a device with a fast clock the time.
  elapsed=5000;
  syncClock(reply,wall-5000);
  assert.equal(serverNow(),start);
  elapsed=0;wall=start;
}
const signal={dataset:{signal:base,limit:600,code:"active"}};
let expired=false;
const renew={dataset:{renew:base+5},replaceWith:()=>{expired=true;}};
globalThis.document={documentElement:{lang:"en"},querySelectorAll:s=>s==="[data-signal]"?[signal]:s==="[data-renew]"?[renew]:[]};
const ui=await import("./ui.js");
const {age,answer,isOld,reading,sampled,tick,when}=ui;
const reply=at=>answer(Promise.resolve({ok:true,headers:{get:key=>key==="Date"&&at?new Date(at*1000).toUTCString():null},json:async()=>({})}));
const label=when(base), recent=age(base);
await reply(base);
for(const skew of [-180,180,-3600,3600,-172800,172800,31536000]){
  wall=(base+skew)*1000;
  await reply(base);
  assert.equal(ui.ahead,skew);
  assert.equal(when(base),label);
  assert.equal(age(base),recent);
  assert.equal(isOld(sampled(base)),false);
  assert.equal(isOld(sampled(base+31)),true);
  assert.equal(isOld(sampled(base-180)),true);
  assert.notEqual(reading({left:10,reset:base+5},"10%"),"—");
  tick();
  assert.equal(expired,false);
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
assert.equal(expired,true);
assert.equal(signal.dataset.state,"unknown");
assert.equal(reading({left:10,reset:base+5},"10%"),"—");
await reply(base+86400);
assert.equal(age(base+86400),recent);
// A single old reply may arrive late. Two fresh polls confirm a server correction.
await reply(base);
assert.equal(isOld(sampled(base)),true);
elapsed+=5000; wall+=5000;
await reply(base+5);
assert.equal(isOld(sampled(base+5)),false);
assert.equal(age(base+5),recent);
// The response was queued before sleep. Only the wall clock kept running.
const pending=reply(base+5);
wall+=7200000;
await pending;
assert.equal(isOld(sampled(base+5)),true);
// Two old dates can advance together on a slow line or through a cache.
const errors=[];
for(const kind of ["cache","slow","gateway"]){
  const {syncClock,serverNow}=await import("./clock.js?"+kind);
  const sample=(at,age=0,ok=true,start=wall)=>syncClock({ok,headers:new Headers({Date:new Date(at*1000).toUTCString(),Age:String(age)})},start);
  sample(base);
  for(const n of [5,10]){
    elapsed+=5000;wall+=5000;
    const lag=kind==="slow"?5:900;
    sample(base+n-lag,kind==="cache"?lag:0,kind!=="gateway",wall-(kind==="slow"?5000:0));
  }
  errors.push((base+10)-serverNow()/1000);
}
assert.deepEqual(errors,[0,0,0]);
""")
            run = subprocess.run(["node", "check.js"], cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
