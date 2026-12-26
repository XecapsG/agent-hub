// Before every other script of the page: the time of the story, a clean start for each run, and the mark.
// The server puts START in front: {now, still, run, again, mark}.
{
  const Real=Date,offset=START.now*1000-Real.now();
  const now=()=>START.still?START.now*1000:Real.now()+offset;
  globalThis.Date=class extends Real{
    constructor(...given){given.length?super(...given):super(now());}
    static now(){return now();}
  };
  // Another run is another story. Only what this page itself keeps is thrown away.
  const hub=document.documentElement.dataset.hub+=":demo",key=hub+"-run";
  try{
    for(const place of [localStorage,sessionStorage])if(place.getItem(key)!==START.run){
      for(const name of Object.keys(place))if(name.startsWith(hub+"-"))place.removeItem(name);
      place.setItem(key,START.run);
    }
  }catch{/* Private window: nothing was kept. */}
  addEventListener("DOMContentLoaded",()=>{
    // Beside the small word under the name. On a phone the name is hidden, so there it hangs from the bar.
    for(const [place,kind] of [["#home small","in"],["body","out"]]){
      const mark=document.createElement(START.again?"button":"i");
      mark.className="demo-mark "+kind;
      const [name,about,click,busy]=START.mark;
      [mark.textContent,mark.title]=[name,about];
      if(START.again){
        mark.type="button";mark.title+=click;
        mark.onclick=async()=>{
          mark.disabled=true;mark.textContent=busy;
          await fetch("/demo/again",{method:"POST",headers:{"X-Hub":"1","Content-Type":"application/json"},body:"{}"}).catch(()=>{});
          for(let tries=0;tries<40;tries++){
            await new Promise(done=>setTimeout(done,500));
            const page=await fetch("/demo.js",{cache:"no-store"}).then(r=>r.ok?r.text():"",()=>"");
            if(page&&!page.includes(START.run))break;
          }
          location.assign("/ultra");
        };
      }
      document.querySelector(place).append(mark);
    }
  });
}
