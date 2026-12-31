// Runs demo/page/alone.js without a browser: node alone_check.mjs FOLDER ENDS. FOLDER is an export, ENDS what the real server said after
// each action. Applies the same actions here and compares every document. Then asks for everything that the page asks for.
import fs from "node:fs";
import vm from "node:vm";
const [,,folder,place]=process.argv,ends=JSON.parse(fs.readFileSync(place)),out={different:[],unanswered:[],compared:0,asked:0};
const store=()=>{const kept={};return {getItem:k=>kept[k]??null,setItem(k,v){kept[k]=String(v);},removeItem(k){delete kept[k];}};};
async function page(language,pathname="/a/index.html",shared={}){
  class Thing{get src(){return "";}set src(_){} get innerHTML(){return "";}set innerHTML(_){}}
  const asked=[],world={console,URL,Response,ReadableStream,TextEncoder,TextDecoder,DOMException,AbortSignal,atob,Uint8Array,Date,setTimeout,Intl,WeakMap,
    setInterval(){},history:{pushState(){},replaceState(){}},localStorage:shared.localStorage||store(),sessionStorage:shared.sessionStorage||store(),name:"",HTMLImageElement:class extends Thing{},Element:class extends Thing{},
    HTMLFormElement:class{},CanvasRenderingContext2D:class{getImageData(){}},location:{pathname,reload(){}},
    document:{documentElement:{dataset:{hub:"demo-hub"},lang:language==="en"?"en":"zh-CN"},addEventListener(){}},
    fetch:async path=>{asked.push(path);return fs.existsSync(folder+"/"+path)?new Response(fs.readFileSync(folder+"/"+path)):new Response("",{status:404});}};
  world.globalThis=world.self=world;world.origin="http://demo";
  vm.createContext(world);
  // Only the first part of the file: the rest chooses the language and starts the page.
  vm.runInContext(fs.readFileSync(folder+"/alone.js","utf8").split("\n// The language, before anything is drawn")[0],world);
  await world.ALONE.open();await world.ALONE.more();
  world.asked=asked;
  return world;
}
const same=(a,b,at,found)=>{
  if(typeof a==="number"&&typeof b==="number"){if(Math.abs(a-b)>.002)found.push(`${at}: ${a} here, ${b} there`);return;}
  if(a&&b&&typeof a==="object"&&typeof b==="object"){
    if(Array.isArray(a)&&a.length!==b.length){found.push(`${at}: ${a.length} here, ${b.length} there`);return;}
    for(const k of new Set([...Object.keys(a),...Object.keys(b)]))same(a[k],b[k],at+"."+k,found);
    return;
  }
  // The export shortens the marks of a version.
  if(a!==b&&!(typeof b==="string"&&/^[0-9a-f]{32,64}$/.test(b)&&b.startsWith(a)))found.push(`${at}: ${JSON.stringify(a)} here, ${JSON.stringify(b)} there`);
};
for(const [language,docs] of Object.entries(ends)){
  for(const [action,wanted] of Object.entries(docs)){
    const {ALONE}=await page(language),{story,parts}=ALONE;
    // The recording keeps its own ids and its clock stood still, so the same is done here.
    const ids=Object.keys(story.following).flatMap(kind=>Array.from({length:99},(_,n)=>[String(Number(kind)*100000+n),Number(kind)*100000+n]));
    const all=play=>{while(story.plays.includes(play))parts.step(play);};
    const first=story.plays[0];
    story.now=0;first.own.ids=new Map(ids);all(first);
    if(action)parts.begin(story.more.actions[action],{ids});
    const next=story.plays[0];
    if(next)all(next);
    for(const name in wanted){
      if(name==="targets"&&!action)continue;
      const found=[];
      same(JSON.parse(JSON.stringify(parts.shown(story.docs[name],0)??null)),wanted[name],name,found);
      out.compared++;
      out.different.push(...found.slice(0,3).map(line=>`${language} ${action||"by itself"}: ${line}`));
    }
  }
  // Everything the page can read, and what a visitor can change.
  const world=await page(language),{ALONE}=world,{story}=ALONE;
  const call=async(path,body,method=body?"POST":"GET")=>{
    out.asked++;
    const reply=await world.fetch(path,{method,body:body&&JSON.stringify(body)}),first=(await (path==="/controller/watch"?{text:async()=>new TextDecoder().decode((await reply.body.getReader().read()).value)}:reply).text()).split("\n")[0];
    let value={};try{value=JSON.parse(first);}catch{/* A picture. */}
    if(reply.status!==200)out.unanswered.push(`${language} ${method} ${path} ${JSON.stringify(body||"").slice(0,80)}: ${reply.status} ${first.slice(0,120)}`);
    if(first.includes("\\u0001"))out.unanswered.push(`${path}: a mark of the recording is still in the answer`);
    return value;
  };
  for(const name of Object.keys(story.docs))if(!/^(chat|shift|project)\/|^(targets|accounts|devices)$/.test(name))await call("/api/"+name);
  await call("/login/devices");
  for(const target of story.targets)for(const [action,more] of [["status",{}],["history",{cursor:""}],["watch",{mode:"visible"}]])await call("/controller/"+action,{target:target.id,ticket:"alone",...more});
  await call("/controller/status",{});  // The form for a new project names no chat.
  const history=async target=>(await call("/controller/history",{target})).turns.flatMap(t=>t.messages);
  const original=(await history("host")).find(m=>m.passed?.to);
  const number=Number(original.id),to=original.passed.to[0].space;
  const taken=await call("/controller/back",{target:"host",message:number,to});
  if(!taken.read||taken.back!==number||!(await history(to)).some(m=>m.seal?.number===number&&m.passed?.back)||
     !(await history("host")).some(m=>m.id===original.id&&m.passed?.to[0].state==="back"))out.different.push("take back did not reach both chats");
  const chat=op=>call("/controller/chats",{target:"taste",op}),listed=()=>ALONE.targets.some(t=>t.id==="taste");
  const gone=async()=>!!(await call("/api/overview")).spaces.find(s=>s.space==="pixel").removed?.length;
  if((await chat("look")).id!=="taste"||!listed())out.different.push("looking removed a chat");
  await call("/controller/send",{target:"taste",ticket:"alone",text:"Keep this draft",request:"1"});
  const old=JSON.stringify(await history("taste"));
  if((await chat("look")).waiting!==1)out.different.push("unanswered message missing from confirmation");
  await chat("remove");
  if(listed()||!await gone())out.different.push("chat still listed");
  const reload=await page(language,"/a/",world);
  if(reload.ALONE.targets.some(t=>t.id==="taste"))out.different.push("removed chat returned after reload");
  await chat("back");
  if(!listed()||await gone()||JSON.stringify(await history("taste"))!==old)out.different.push("chat did not return intact");
  if((await chat("look")).link!=="offline"||(await chat("remove")).removed[0].runs)out.different.push("offline chat shown as running");
  await chat("back");
  // Replay after all recorded replies would have arrived. A stopped guest cannot claim either message.
  await call("/controller/send",{target:"taste",text:"Still waiting",ticket:"alone",request:"2"});
  if((await call("/controller/status",{target:"taste"})).state!=="idle")out.different.push("offline guest shown as busy");
  const key=world.document.documentElement.dataset.hub+"-story",saved=JSON.parse(world.sessionStorage.getItem(key));
  world.sessionStorage.setItem(key,JSON.stringify({...saved,began:saved.began-20000}));
  const later=await page(language,"/a/",world);
  const reply=await later.fetch("/controller/chats",{method:"POST",body:JSON.stringify({target:"taste",op:"look"})});
  const info=await reply.json();
  if(info.link!=="offline"||info.waiting!==2)out.different.push(language+" offline guest has "+info.waiting+" waiting instead of two");
  await call("/controller/accounts",{verify:true});
  for(const op of ["index","models"])await call("/controller/consult",{target:"host",op});
  for(const op of ["form","progress"])await call("/controller/project",{op});
  await call("/controller/shift",{target:"weather",op:"form"});
  for(const key of Object.keys(story.assets).filter(name=>name[0]!=="/"))for(const small of [undefined,true])await call("/controller/asset",{target:key.split("/")[0],ticket:"alone",key,small});
  // The test records a part of the actions only.
  const recorded=chat=>Object.keys(story.more.actions).some(name=>name.startsWith(`send/${chat}/`));
  for(const target of story.targets.filter(t=>recorded(t.id))){
    const said=await call("/controller/send",{target:target.id,ticket:"alone",text:"line one <b>\"x\"\\\n\nline two",request:"1"});
    if(!said.accepted||!story.docs["chat/"+target.id].turns.some(t=>t.id===said.turn&&t.messages[0].text==="line one <b>\"x\"\\\n\nline two"))out.unanswered.push(`${language} ${target.id}: the message is not in the chat`);
  }
  await call("/api/look",{shine:50,picks:{host:{id:"star-sea",day:1}}});
  await call("/api/look",{gone:{"salt-mirror":true}});
  if((await call("/api/look",{gone:{"salt-mirror":null}})).choice.gone["salt-mirror"])out.different.push("wallpaper stayed hidden");
  if((await call("/api/look",{picks:{host:null}})).choice.shine!==50)out.unanswered.push("the look is not kept");
  world.localStorage.setItem("probe","kept");
  const other=await page(language,"/b(1/index.html",world);
  if(other.ALONE.story.journal.length)out.different.push("another folder read the first journal");
  if(other.document.documentElement.dataset.hub===world.document.documentElement.dataset.hub)out.different.push("shared draft keys");
  if(world.localStorage.getItem("probe")!=="kept")out.different.push("lost an unrelated key");
  other.ALONE.again();
  new RegExp(other.document.documentElement.dataset.hub);
  const back=await page(language,"/a/",world);
  if(!story.journal.length||back.ALONE.story.journal.length!==story.journal.length)out.different.push("lost the first journal");
  await call("/api/engine",{space:"weather",model:"claude-sonnet-5-6",effort:"high"});
  await call("/api/contexts",{space:"host",role:"manager",provider:"claude",size:300000});
  await call("/api/briefing/seen",{until:1});
  const plan=await call("/api/plans",{key:"a",fields:{title:"New"}});
  const changed=await call("/api/plans/"+plan.id,{version:plan.version,fields:{body:"# A\n- [x] b\n- [ ] `c`"}},"PATCH");
  const detail=await call("/api/plans/"+plan.id);
  if(detail.html!=="<h1>A</h1><ul><li>☑ b</li><li>☐ <code>c</code></li></ul>"||detail.history.length!==2)out.unanswered.push("the plan: "+detail.html);
  await call("/api/plans/"+plan.id,{version:changed.version},"DELETE");
  const rule=(await call("/api/rules")).items[0],{id,updated,...fields}=rule;
  await call("/api/rules/"+id,fields,"PATCH");
  if((await call("/api/rules")).projectRules?.host){
    const entry=await call("/api/project-rules",{action:"add",space:"host",body:"Example",key:"example"});
    await call("/api/project-rules",{action:"delete",space:"host",id:entry.id,version:1});
    if((await call("/api/rules")).projectRules.host.some(r=>r.id===entry.id))out.unanswered.push("project rule remains");
  }
  const wish=await call("/api/requests",{purpose:"a",benefit:"b",scope:"c",budget:"d",fallback:"e",owner_need:"f"});
  await call("/api/requests/"+wish.id,{status:story.defaults.requests[1]},"PATCH");
  await call("/api/usage",{account:"grok-xai",used:40,reset:story.zero+86400});
  await call("/login/devices",{op:"name",id:2,name:"x"});await call("/login/devices",{op:"remove",id:3});
  const index=await call("/api/ultra/weather/index"),pinned=index.rows[0].id;
  if((await call("/api/ultra/weather/index",{version:index.prefs.version,op:"pin",value:pinned})).prefs.pins[0]!==pinned)out.unanswered.push("nothing is pinned");
  if(recorded("weather"))await call("/controller/task",{target:"weather",action:"message",id:"W12",message:"hello",ticket:"alone",request:"2"});
  for(const item of story.docs.asks.asked.slice())if(story.more.actions["decide/"+item.id+"/1/"])await call("/controller/decide",{target:"host",answers:[{id:item.id,choice:1,words:""}]});
  for(const item of story.docs.reports.items)await call("/api/reports/"+item.id,{seen:true});
  out.unanswered.push(...ALONE.missing.map(what=>`${language}: ${what}`));
  for(const path of world.asked)if(!fs.existsSync(folder+"/"+path))out.unanswered.push(`asked outside of the folder: ${path}`);
}
console.log(JSON.stringify(out));
process.exit(0);
