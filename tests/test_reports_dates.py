"""Report day headings across DST transitions: hub/static/reports.js."""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from hub import machine

from hub.server import STATIC
from page_words import page_words

RUN = """
const spec=JSON.parse(process.argv[2]);
const RealDate=Date;
let clock=spec.now*1000;
globalThis.Date=class extends RealDate{
  constructor(...a){super(...(a.length?a:[clock]));}
  static now(){return clock;}
};
let tick,headings=[];
const node=()=>{const el={className:"",innerHTML:"",textContent:"",hidden:false,isConnected:true,children:[],
  append(...a){el.children.push(...a);},addEventListener(){},insertAdjacentHTML(){},
  querySelector:sel=>sel===".rp-body"?body:null,
  querySelectorAll:sel=>sel==="[data-day]"?headings:[]};return el;};
const body=node();
globalThis.document={documentElement:{lang:"en",classList:{remove(){}}},addEventListener(){},createElement:node};
globalThis.requestAnimationFrame=()=>{};
globalThis.IntersectionObserver=class{observe(){}unobserve(){}};
globalThis.setInterval=fn=>{tick=fn;return 1;};
globalThis.clearInterval=()=>{};
const {setApi}=await import("./ui.js");
setApi(async()=>({items:spec.items.map((at,i)=>({id:i+1,space:"host",title:"T",summary:"S",links:[],pictures:[],tasks:[],fresh:false,read:true,at})),next:null,unread:{}}));
const {reportsPage,moment}=await import("./reports.js");
await reportsPage({tab:"reports",only:"",projects:{host:"Hub"},issues:[],unread:()=>{}});
const list=body.children[0],groups=[];
for(const m of list.innerHTML.matchAll(/<h2 class="rp-day" data-day="([^"]+)">([^<]+)<\\/h2>|data-report="(\\d+)"/g)){
  if(m[2]){groups.push([m[2],[]]);headings.push({dataset:{day:m[1]},textContent:m[2]});}
  else groups.at(-1)[1].push(Number(m[3]));
}
let after=null;
if(spec.later){clock=spec.later*1000;tick();after=headings.map(h=>h.textContent);}
console.log(JSON.stringify({groups,after,legacy:moment("Mar 10, 02:30"),renew:moment("2026-12-31T23:30-08:00")}));
"""

STUBS = {
    "package.json": '{"type":"module"}',
    "targets.js": "export const targets=[];",
    "ui.js": 'export const ago=()=>"",esc=s=>String(s),when=()=>"",scrollStrip=()=>{};export let api=async()=>({items:[],next:null,unread:{}});export const setApi=fn=>{api=fn;};',
    "asks.js": "export const asksPage=()=>{};",
    "pictures.js": "export const gallery=()=>{};",
    "media.js": "export const preview=()=>{},richText=()=>{};",
    "floating.js": 'export const sayThis=()=>"";',
    "shown.js": 'export const other=()=>"",ownFirst=s=>s,toRead=s=>s,whenShown=()=>{};',
    "try.js": RUN,
}


@unittest.skipUnless(shutil.which("node"), "needs node")
class ReportDayTests(unittest.TestCase):
    def draw(self, zone, now, items, later=None):
        local = machine.zone(zone)
        if local is None:
            self.skipTest("No time zone data for "+zone)
        at = lambda text: datetime.fromisoformat(text).replace(tzinfo=local).timestamp()
        spec = {"now": at(now), "items": [at(t) for t in items], "later": at(later) if later else None}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("lang.js", "reports.js", "places.js"):
                shutil.copy(STATIC/name, root/name)
            for name, text in STUBS.items():
                (root/name).write_text(text)
            with (root/"reports.js").open("a") as script:
                script.write("\nexport {moment};")
            page_words(root)
            run = subprocess.run([shutil.which("node"), "try.js", json.dumps(spec)], cwd=root, capture_output=True, text=True, timeout=30,
                                 env={**os.environ, "TZ": zone})
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_old_report_keeps_its_time_and_new_reset_uses_the_device_zone(self):
        old = self.draw("America/Los_Angeles", "2027-03-10 08:00", [])
        self.assertEqual(old["legacy"], "Mar 10, 02:30")
        away = self.draw("Asia/Shanghai", "2027-01-01 16:00", [])
        self.assertEqual(away["renew"], "Jan 1, 2027, 15:30")

    def test_monday_after_fall_back_keeps_sunday_under_one_yesterday_heading(self):
        out = self.draw("America/Los_Angeles", "2026-11-02 10:00",
                        ["2026-11-02 09:00", "2026-11-01 15:00", "2026-11-01 00:30", "2026-10-31 23:30"])
        self.assertEqual(out["groups"], [["Today", [1]], ["Yesterday", [2, 3]], ["Sat, Oct 31", [4]]])
        # A page left open over midnight after the 25-hour Sunday still moves Sunday 00:30 to Yesterday.
        roll = self.draw("America/Los_Angeles", "2026-11-01 23:55", ["2026-11-01 00:30"], later="2026-11-02 00:05")
        self.assertEqual((roll["groups"], roll["after"]), ([["Today", [1]]], ["Yesterday"]))

    def test_monday_after_spring_forward_keeps_saturday_separate_from_yesterday(self):
        out = self.draw("America/Los_Angeles", "2026-03-09 10:00",
                        ["2026-03-09 09:00", "2026-03-08 00:30", "2026-03-07 23:30"])
        self.assertEqual(out["groups"], [["Today", [1]], ["Yesterday", [2]], ["Sat, Mar 7", [3]]])

    def test_midnight_dst_and_year_boundary(self):
        havana = self.draw("America/Havana", "2026-03-09 10:00", ["2026-03-08 01:30", "2026-03-07 23:30"])
        self.assertEqual(havana["groups"], [["Yesterday", [1]], ["Sat, Mar 7", [2]]])
        new_year = self.draw("America/Los_Angeles", "2026-01-01 00:05", ["2025-12-31 23:30", "2025-12-30 23:30"])
        self.assertEqual(new_year["groups"], [["Yesterday", [1]], ["Tue, Dec 30", [2]]])


if __name__ == "__main__":
    unittest.main()
